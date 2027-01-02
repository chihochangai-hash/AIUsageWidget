from __future__ import annotations

import logging
import sys
import time
from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QObject, QPoint, QRunnable, QThreadPool, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from config import LOG_PATH, load_config, load_secrets, save_config, save_secrets
from i18n import set_language, t
from models import ProviderStatus, TAIPEI_TZ
from providers import (
    PROVIDERS,
    add_antigravity_account_oauth,
    detect_local_providers,
    fetch_provider,
    list_antigravity_accounts,
    switch_antigravity_cockpit_account,
)
from scheduler import (
    ScheduledJob,
    execute_job,
    find_due_jobs,
    find_missed_jobs,
    load_jobs,
    save_jobs,
    set_keep_awake,
)
from tray import AppTrayIcon
from ui_orb import FloatingOrb
from ui_schedule import JobEditorDialog, JobLogDialog
from ui_settings import SettingsDialog
from ui_widget import UsagePanelWidget
from warmup import run_warmup

SERVER_NAME = "AIUsageWidget_SingleInstance_v1"

logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8",
)
logger = logging.getLogger("AIUsageWidget")


class WorkerSignals(QObject):
    finished = Signal(object)


class FetchAllWorker(QRunnable):
    def __init__(self, provider_ids: list[str], cfg: dict[str, Any], secrets: dict[str, str]) -> None:
        super().__init__()
        self.provider_ids = provider_ids
        self.cfg = cfg
        self.secrets = secrets
        self.signals = WorkerSignals()

    def run(self) -> None:
        results: list[ProviderStatus] = []
        for pid in self.provider_ids:
            try:
                results.append(fetch_provider(pid, self.cfg, self.secrets))
            except Exception as exc:
                logger.warning("Provider %s fetch error: %s", pid, exc)
        self.signals.finished.emit(results)


class WarmupWorker(QRunnable):
    def __init__(self, provider_id: str, prompt: str, cfg: dict[str, Any], secrets: dict[str, str]) -> None:
        super().__init__()
        self.provider_id = provider_id
        self.prompt = prompt
        self.cfg = cfg
        self.secrets = secrets
        self.signals = WorkerSignals()

    def run(self) -> None:
        ok, msg = run_warmup(self.provider_id, self.prompt, self.cfg, self.secrets)
        self.signals.finished.emit((self.provider_id, ok, msg))


class JobRunWorker(QRunnable):
    def __init__(self, job: ScheduledJob, secrets: dict[str, str]) -> None:
        super().__init__()
        self.job = job
        self.secrets = secrets
        self.signals = WorkerSignals()

    def run(self) -> None:
        ok, summary, log_file = execute_job(self.job, self.secrets)
        self.signals.finished.emit((self.job.job_id, ok, summary, log_file))


class AddGeminiAccountWorker(QRunnable):
    def __init__(self) -> None:
        super().__init__()
        self.signals = WorkerSignals()

    def run(self) -> None:
        ok, msg = add_antigravity_account_oauth(timeout_sec=180)
        self.signals.finished.emit((ok, msg))


class AppController(QObject):
    def __init__(self, app: QApplication, start_expanded: bool = False, start_tab: int = 0) -> None:
        super().__init__()
        self.app = app
        self.pool = QThreadPool.globalInstance()
        self.pool.setMaxThreadCount(4)

        self.detected = detect_local_providers()
        auto_ids = [p.provider_id for p in PROVIDERS if self.detected.get(p.provider_id)]
        self.cfg = load_config(auto_detected_ids=auto_ids)
        set_language(str(self.cfg.get("language", "zh-TW")))
        self.secrets = load_secrets()
        self.jobs: list[ScheduledJob] = load_jobs()

        self.statuses: list[ProviderStatus] = []
        self.warmup_notes: dict[str, str] = {}
        self.sending_ids: set[str] = set()
        self.running_job_ids: set[str] = set()
        self._fetch_in_flight = False
        self._oauth_in_flight = False
        self._last_collapse_ts = 0.0
        self._modal_open = False

        # Floating orb (collapsed default state)
        self.orb = FloatingOrb()
        self.orb.clicked.connect(self.toggle_panel)
        self.orb.moved.connect(self._on_orb_moved)

        # Expanded semi-transparent panel
        self.panel = UsagePanelWidget()
        self.panel.apply_opacity(self.cfg.get("opacity", 0.92))
        self.panel.set_compact_mode(bool(self.cfg.get("compact_mode", False)))
        self.panel.set_percent_display_mode(str(self.cfg.get("percent_display_mode", "remaining")))
        self.panel.set_collapse_on_outside(bool(self.cfg.get("collapse_on_click_outside", True)))
        self.panel.refresh_requested.connect(self.refresh_all)
        self.panel.settings_requested.connect(self.open_settings)
        self.panel.compact_toggled.connect(self._on_compact_toggled)
        self.panel.percent_mode_toggled.connect(self._on_percent_mode_toggled)
        self.panel.collapse_requested.connect(self.collapse_panel)
        self.panel.warmup_requested.connect(self.trigger_warmup)
        self.panel.orb_pin_toggled.connect(self._on_orb_pin_toggled)
        self.panel.gemini_account_mode_changed.connect(self._on_gemini_account_mode_changed)
        self.panel.gemini_cockpit_switch_requested.connect(self._on_gemini_cockpit_switch)
        self.panel.gemini_add_account_requested.connect(self._on_gemini_add_account)

        # Schedule panel signals
        self.panel.job_add_requested.connect(self.add_job)
        self.panel.job_toggle_requested.connect(self.toggle_job)
        self.panel.job_run_requested.connect(self.run_job_now)
        self.panel.job_log_requested.connect(self.view_job_log)
        self.panel.job_edit_requested.connect(self.edit_job)
        self.panel.job_delete_requested.connect(self.delete_job)

        # Tray icon
        self.tray = AppTrayIcon(
            on_toggle_panel=self.toggle_panel,
            on_toggle_compact=self._toggle_compact_from_tray,
            on_refresh=self.refresh_all,
            on_settings=self.open_settings,
            on_reset_pos=self.reset_orb_to_primary,
            on_exit=self.quit_app,
            parent=self,
        )
        self.tray.show()

        # Restore orb position safely (NO display polling; passive screenRemoved listener only)
        self._restore_orb_position()
        self.app.screenRemoved.connect(lambda _scr: QTimer.singleShot(300, self._ensure_orb_visible))
        self.orb.show()

        # Low-CPU timers
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.refresh_all)
        self._apply_poll_interval()

        self.countdown_timer = QTimer(self)
        self.countdown_timer.timeout.connect(self._tick_countdowns)
        self.countdown_timer.start(15_000)

        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self._check_scheduled_jobs)
        self.schedule_timer.start(10_000)

        self.auto_warmup_timer = QTimer(self)
        self.auto_warmup_timer.timeout.connect(self._check_auto_warmup)
        self.auto_warmup_timer.start(60_000)

        # Initial fetch & missed-job check
        self.refresh_all()
        self.panel.update_jobs(self.jobs, self.running_job_ids)
        QTimer.singleShot(800, self._handle_missed_jobs_on_startup)

        if start_expanded:
            def _open_initial() -> None:
                self.panel.set_active_tab(start_tab)
                self.expand_panel()
            QTimer.singleShot(450, _open_initial)

    def _apply_poll_interval(self) -> None:
        mins = max(1, int(self.cfg.get("refresh_interval_min", 3)))
        self.poll_timer.start(mins * 60 * 1000)

    def _default_orb_pos(self) -> QPoint:
        primary = QGuiApplication.primaryScreen()
        geo = primary.availableGeometry() if primary else None
        if not geo:
            return QPoint(100, 100)
        return QPoint(geo.right() - self.orb.width() - 24, geo.top() + 80)

    def _is_point_on_any_screen(self, pt: QPoint) -> bool:
        center = QPoint(pt.x() + self.orb.width() // 2, pt.y() + self.orb.height() // 2)
        for scr in QGuiApplication.screens():
            if scr.availableGeometry().contains(center):
                return True
        return False

    def _restore_orb_position(self) -> None:
        saved = self.cfg.get("orb_pos")
        if isinstance(saved, list) and len(saved) == 2:
            pt = QPoint(int(saved[0]), int(saved[1]))
            if self._is_point_on_any_screen(pt):
                self.orb.move(pt)
                return
        self.reset_orb_to_primary()

    def _ensure_orb_visible(self) -> None:
        if not self._is_point_on_any_screen(self.orb.pos()):
            logger.info("Saved monitor unavailable; relocating orb to primary monitor.")
            self.reset_orb_to_primary()

    def reset_orb_to_primary(self) -> None:
        pt = self._default_orb_pos()
        self.orb.move(pt)
        self.cfg["orb_pos"] = [pt.x(), pt.y()]
        save_config(self.cfg)
        if self.panel.isVisible():
            self._position_panel_near_orb()

    def _on_orb_moved(self, pos: QPoint) -> None:
        self.cfg["orb_pos"] = [pos.x(), pos.y()]
        save_config(self.cfg)
        if self.panel.isVisible():
            self._position_panel_near_orb()

    def _position_panel_near_orb(self) -> None:
        orb_geo = self.orb.frameGeometry()
        scr = QGuiApplication.screenAt(orb_geo.center()) or QGuiApplication.primaryScreen()
        avail = scr.availableGeometry()
        pw, ph = self.panel.width(), self.panel.height()

        if orb_geo.center().x() > avail.center().x():
            px = orb_geo.left() - pw - 10
        else:
            px = orb_geo.right() + 10
        py = orb_geo.top()

        px = max(avail.left() + 8, min(px, avail.right() - pw - 8))
        py = max(avail.top() + 8, min(py, avail.bottom() - ph - 8))
        self.panel.move(px, py)

    def expand_panel(self) -> None:
        self._render_ui()
        self._position_panel_near_orb()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        self.orb.set_expanded_state(True)

    def collapse_panel(self) -> None:
        if self.panel.isVisible():
            self._last_collapse_ts = time.monotonic()
            self.panel.hide()
            self.orb.set_expanded_state(False)

    def toggle_panel(self) -> None:
        if self.panel.isVisible():
            self.collapse_panel()
        elif (time.monotonic() - self._last_collapse_ts) > 0.25:
            self.expand_panel()

    def _toggle_compact_from_tray(self) -> None:
        new_val = not bool(self.cfg.get("compact_mode", False))
        self.panel.set_compact_mode(new_val)
        self._on_compact_toggled(new_val)

    def _on_compact_toggled(self, compact: bool) -> None:
        self.cfg["compact_mode"] = compact
        save_config(self.cfg)
        self._render_ui()
        if self.panel.isVisible():
            self._position_panel_near_orb()

    def _on_percent_mode_toggled(self, mode: str) -> None:
        self.cfg["percent_display_mode"] = "remaining" if mode == "remaining" else "used"
        save_config(self.cfg)
        self._render_ui()

    def _enabled_provider_ids(self) -> list[str]:
        enabled = self.cfg.get("enabled_providers") or {}
        return [p.provider_id for p in PROVIDERS if enabled.get(p.provider_id, False)]

    def refresh_all(self) -> None:
        if self._fetch_in_flight:
            return
        pids = self._enabled_provider_ids()
        if not pids:
            self.statuses = []
            self._render_ui()
            return
        self._fetch_in_flight = True
        worker = FetchAllWorker(pids, dict(self.cfg), dict(self.secrets))
        worker.signals.finished.connect(self._on_fetch_finished)
        self.pool.start(worker)

    def _on_fetch_finished(self, results: list[ProviderStatus]) -> None:
        self._fetch_in_flight = False
        self.statuses = results
        self._render_ui()
        self._check_scheduled_jobs()

    def _on_gemini_account_mode_changed(self, mode: str, account_id: str) -> None:
        self.cfg["gemini_account_mode"] = mode
        if mode == "single" and account_id:
            self.cfg["gemini_selected_account"] = account_id
        save_config(self.cfg)
        self.warmup_notes.pop("gemini", None)
        self._render_ui()
        if self.panel.isVisible():
            self._position_panel_near_orb()
        if self._fetch_in_flight:
            QTimer.singleShot(800, self.refresh_all)
        else:
            self.refresh_all()

    def _on_gemini_cockpit_switch(self, account_id: str) -> None:
        ok, msg = switch_antigravity_cockpit_account(account_id)
        logger.info("Switch Cockpit account %s ok=%s msg=%s", account_id, ok, msg)
        self.warmup_notes["gemini"] = msg
        self._render_ui()
        if ok:
            if self._fetch_in_flight:
                QTimer.singleShot(800, self.refresh_all)
            else:
                self.refresh_all()

    def _on_orb_pin_toggled(self, provider_id: str, pinned: bool) -> None:
        enabled_ids = self._enabled_provider_ids()
        current = list(self.cfg.get("orb_pinned_providers") or [])
        if not current:
            # Empty meant "all enabled providers pinned"; materialize before modifying
            current = list(enabled_ids)
        if pinned:
            if provider_id not in current:
                current.append(provider_id)
        else:
            current = [pid for pid in current if pid != provider_id]
            # Keep a sentinel if user explicitly unchecked everything so it doesn't revert to "all"
            if not current:
                current = ["__none__"]
        # Clean up sentinel if any real provider is pinned
        real = [pid for pid in current if pid != "__none__"]
        if real and set(real) >= set(enabled_ids):
            self.cfg["orb_pinned_providers"] = []
        else:
            self.cfg["orb_pinned_providers"] = real if real else ["__none__"]
        save_config(self.cfg)
        self._render_ui()

    def _on_gemini_add_account(self) -> None:
        if self._oauth_in_flight:
            return
        self._oauth_in_flight = True
        self.warmup_notes["gemini"] = t("oauth_opening_browser")
        self._render_ui()
        worker = AddGeminiAccountWorker()
        worker.signals.finished.connect(self._on_gemini_add_account_finished)
        self.pool.start(worker)

    def _on_gemini_add_account_finished(self, payload: tuple[bool, str]) -> None:
        ok, msg = payload
        self._oauth_in_flight = False
        logger.info("Add Gemini account ok=%s msg=%s", ok, msg)
        self.warmup_notes["gemini"] = msg
        self._render_ui()
        if ok:
            if self._fetch_in_flight:
                QTimer.singleShot(800, self.refresh_all)
            else:
                self.refresh_all()

    def _sync_keep_awake(self) -> int:
        """Keep display/system awake while any desktop UIA job is pending; return active count."""
        allow = bool(self.cfg.get("keep_awake_for_uia_jobs", True))
        pending_uia = [
            j
            for j in self.jobs
            if j.enabled and j.send_mode == "desktop_uia" and j.status in ("等待中", "執行中")
        ]
        should_keep = allow and bool(pending_uia)
        set_keep_awake(should_keep)
        return len(pending_uia) if should_keep else 0

    def _render_ui(self) -> None:
        gemini_accounts = list_antigravity_accounts()
        keep_awake_cnt = self._sync_keep_awake()
        self.panel.update_providers(
            self.statuses,
            self.secrets,
            self.warmup_notes,
            self.sending_ids,
            cfg=self.cfg,
            gemini_accounts=gemini_accounts,
        )
        self.panel.update_jobs(self.jobs, self.running_job_ids, keep_awake_count=keep_awake_cnt)

        pinned_raw = list(self.cfg.get("orb_pinned_providers") or [])
        pinned_set = set(pinned_raw)
        show_remaining = str(self.cfg.get("percent_display_mode") or "remaining") == "remaining"
        max_pct: Optional[float] = None
        tip_lines = [t("orb_tooltip_header")]
        for st in self.statuses:
            is_pinned = (not pinned_set) or (st.provider_id in pinned_set)
            if is_pinned:
                mp = st.max_used_percent()
                if mp is not None and (max_pct is None or mp > max_pct):
                    max_pct = mp
            pin_mark = "📌 " if is_pinned else "• "
            if st.windows:
                w0 = st.windows[0]
                if w0.used_percent is not None:
                    if show_remaining:
                        disp = max(0.0, min(100.0, 100.0 - w0.used_percent))
                        pct_s = t("pct_rem_fmt", pct=f"{disp:.0f}")
                    else:
                        pct_s = t("pct_used_fmt", pct=f"{w0.used_percent:.0f}")
                else:
                    pct_s = "--"
                tip_lines.append(f"{pin_mark}{st.short_name}: {pct_s} (⏳ {w0.format_countdown()})")
            elif st.error:
                tip_lines.append(f"{pin_mark}{st.short_name}: {st.error}")

        active_jobs = sum(1 for j in self.jobs if j.enabled and j.status == "等待中")
        if active_jobs:
            tip_lines.append(t("pending_jobs_tip", count=active_jobs))

        tooltip = "\n".join(tip_lines)
        self.orb.set_status(max_pct, tooltip, show_remaining=show_remaining)
        self.tray.update_color(max_pct)
        self.tray.setToolTip(tooltip[:120])

    def _tick_countdowns(self) -> None:
        if self.panel.isVisible():
            self.panel.refresh_countdowns()

    # ---- Warmup ----
    def trigger_warmup(self, provider_id: str) -> None:
        if provider_id in self.sending_ids:
            return
        self.sending_ids.add(provider_id)
        self.warmup_notes[provider_id] = t("warmup_sending")
        self._render_ui()

        prompt = str(self.cfg.get("warmup_prompt") or "hi")
        worker = WarmupWorker(provider_id, prompt, self.cfg, dict(self.secrets))
        worker.signals.finished.connect(self._on_warmup_finished)
        self.pool.start(worker)

    def _on_warmup_finished(self, payload: tuple[str, bool, str]) -> None:
        pid, ok, msg = payload
        self.sending_ids.discard(pid)
        self.warmup_notes[pid] = msg
        logger.info("Warmup %s ok=%s msg=%s", pid, ok, msg)
        self._render_ui()
        QTimer.singleShot(2000, self.refresh_all)

    def _check_auto_warmup(self) -> None:
        now = datetime.now(TAIPEI_TZ)
        today_str = now.strftime("%Y-%m-%d")
        hhmm = now.strftime("%H:%M")
        auto_map = self.cfg.get("auto_warmup") or {}
        enabled_map = self.cfg.get("enabled_providers") or {}
        changed = False
        for pid, rule in auto_map.items():
            if not enabled_map.get(pid, False):
                continue
            if not isinstance(rule, dict) or not rule.get("enabled"):
                continue
            if rule.get("last_date") == today_str:
                continue
            if rule.get("time") == hhmm:
                rule["last_date"] = today_str
                changed = True
                logger.info("Auto-warmup triggered for %s at %s", pid, hhmm)
                self.trigger_warmup(pid)
        if changed:
            save_config(self.cfg)

    # ---- Scheduled Prompt Jobs ----
    def _find_job(self, job_id: str) -> Optional[ScheduledJob]:
        for j in self.jobs:
            if j.job_id == job_id:
                return j
        return None

    def _handle_missed_jobs_on_startup(self) -> None:
        missed = find_missed_jobs(self.jobs)
        if not missed:
            return
        policy = str(self.cfg.get("missed_job_policy", "ask"))
        if policy == "run_once":
            for j in missed:
                self._start_job_worker(j)
            return
        if policy == "skip":
            for j in missed:
                j.status = "已錯過"
                j.enabled = False
            save_jobs(self.jobs)
            self._render_ui()
            return

        # Default: ask user
        self._modal_open = True
        self.panel.set_suppress_auto_collapse(True)
        try:
            names = "\n".join(f"• {j.name} ({j.trigger_summary()})" for j in missed[:6])
            ans = QMessageBox.question(
                self.panel if self.panel.isVisible() else None,
                t("missed_dlg_title"),
                t("missed_dlg_body", count=len(missed), names=names),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                for j in missed:
                    self._start_job_worker(j)
            else:
                for j in missed:
                    j.status = "已錯過"
                    j.enabled = False
                save_jobs(self.jobs)
                self._render_ui()
        finally:
            self._modal_open = False
            self.panel.set_suppress_auto_collapse(False)

    def _check_scheduled_jobs(self) -> None:
        prev_states = [(j.job_id, j.status) for j in self.jobs]
        due = find_due_jobs(self.jobs, self.statuses, self.running_job_ids)
        save_jobs(self.jobs)  # persist armed cooldown timestamps / unlock-deferred status
        if [(j.job_id, j.status) for j in self.jobs] != prev_states:
            self._render_ui()
        for j in due:
            self._start_job_worker(j)

    def _start_job_worker(self, job: ScheduledJob) -> None:
        if job.job_id in self.running_job_ids:
            return
        self.running_job_ids.add(job.job_id)
        job.status = "執行中"
        if job.trigger_type == "daily":
            job.daily_last_date = datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d")
        save_jobs(self.jobs)
        self._render_ui()

        logger.info("Starting scheduled job %s (%s)", job.job_id, job.name)
        worker = JobRunWorker(job, dict(self.secrets))
        worker.signals.finished.connect(self._on_job_finished)
        self.pool.start(worker)

    def _on_job_finished(self, payload: tuple[str, bool, str, str]) -> None:
        job_id, ok, summary, log_file = payload
        self.running_job_ids.discard(job_id)
        job = self._find_job(job_id)
        if job:
            job.last_run_at = datetime.now(TAIPEI_TZ).strftime("%m/%d %H:%M")
            job.last_result = summary
            job.last_log_file = log_file
            if job.trigger_type == "daily":
                job.status = "等待中" if ok else "失敗"
            else:
                job.status = "已完成" if ok else "失敗"
                job.enabled = False
            save_jobs(self.jobs)
        logger.info("Job %s finished ok=%s summary=%s", job_id, ok, summary)
        self._render_ui()
        QTimer.singleShot(2500, self.refresh_all)

    def add_job(self) -> None:
        if self._modal_open:
            return
        self._modal_open = True
        self.panel.set_suppress_auto_collapse(True)
        try:
            dlg = JobEditorDialog(parent=self.panel if self.panel.isVisible() else None)
            if dlg.exec() and dlg.result_job:
                self.jobs.append(dlg.result_job)
                save_jobs(self.jobs)
                self._render_ui()
        finally:
            self._modal_open = False
            self.panel.set_suppress_auto_collapse(False)

    def edit_job(self, job_id: str) -> None:
        job = self._find_job(job_id)
        if not job or self._modal_open:
            return
        self._modal_open = True
        self.panel.set_suppress_auto_collapse(True)
        try:
            dlg = JobEditorDialog(job, parent=self.panel if self.panel.isVisible() else None)
            if dlg.exec() and dlg.result_job:
                idx = self.jobs.index(job)
                self.jobs[idx] = dlg.result_job
                save_jobs(self.jobs)
                self._render_ui()
        finally:
            self._modal_open = False
            self.panel.set_suppress_auto_collapse(False)

    def delete_job(self, job_id: str) -> None:
        self.jobs = [j for j in self.jobs if j.job_id != job_id]
        save_jobs(self.jobs)
        self._render_ui()

    def toggle_job(self, job_id: str, enabled: bool) -> None:
        job = self._find_job(job_id)
        if job:
            job.enabled = enabled
            if enabled and job.status in ("已完成", "失敗", "已錯過"):
                job.status = "等待中"
            save_jobs(self.jobs)
            self._render_ui()

    def run_job_now(self, job_id: str) -> None:
        job = self._find_job(job_id)
        if job:
            self._start_job_worker(job)

    def view_job_log(self, job_id: str) -> None:
        job = self._find_job(job_id)
        if not job or self._modal_open:
            return
        self._modal_open = True
        self.panel.set_suppress_auto_collapse(True)
        try:
            dlg = JobLogDialog(job, parent=self.panel if self.panel.isVisible() else None)
            dlg.exec()
        finally:
            self._modal_open = False
            self.panel.set_suppress_auto_collapse(False)

    # ---- Settings & Quit ----
    def open_settings(self) -> None:
        if self._modal_open:
            return
        self._modal_open = True
        self.panel.set_suppress_auto_collapse(True)
        try:
            dlg = SettingsDialog(
                self.cfg,
                self.secrets,
                self.detected,
                on_reset_position=self.reset_orb_to_primary,
                parent=self.panel if self.panel.isVisible() else None,
            )
            if dlg.exec():
                self.secrets = dlg.secrets
                save_config(self.cfg)
                save_secrets(self.secrets)
                set_language(str(self.cfg.get("language", "zh-TW")))
                self.panel.retranslate()
                self.tray.retranslate()
                self.panel.apply_opacity(self.cfg.get("opacity", 0.92))
                self.panel.set_compact_mode(bool(self.cfg.get("compact_mode", False)))
                self.panel.set_collapse_on_outside(bool(self.cfg.get("collapse_on_click_outside", True)))
                self._apply_poll_interval()
                self.refresh_all()
        finally:
            self._modal_open = False
            self.panel.set_suppress_auto_collapse(False)

    def quit_app(self) -> None:
        set_keep_awake(False)
        self.tray.hide()
        self.panel.close()
        self.orb.close()
        self.app.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("AIUsageWidget")

    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(200):
        probe.write(b"toggle")
        probe.flush()
        probe.waitForBytesWritten(200)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    start_expanded = "--start-expanded" in sys.argv
    start_tab = 1 if "--start-schedule" in sys.argv else 0
    controller = AppController(app, start_expanded=start_expanded, start_tab=start_tab)

    def on_new_connection() -> None:
        sock = server.nextPendingConnection()
        if sock:
            sock.readyRead.connect(lambda: (sock.readAll(), controller.toggle_panel(), sock.close()))

    server.newConnection.connect(on_new_connection)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QDateTime, Qt, QTime, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from i18n import t, translate_status
from models import TAIPEI_TZ
from providers import PROVIDERS, PROVIDER_MAP
from scheduler import ScheduledJob


class JobLogDialog(QDialog):
    def __init__(self, job: ScheduledJob, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("log_title", name=job.name))
        self.setMinimumSize(560, 380)
        self.setStyleSheet(
            """
            QDialog { background: #0f172a; color: #f1f5f9; }
            QPlainTextEdit { background: #020617; color: #e2e8f0; border: 1px solid #334155; border-radius: 6px; font-family: Consolas, monospace; font-size: 11px; }
            QPushButton { background: #334155; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 5px 14px; }
            QPushButton:hover { background: #475569; }
            """
        )
        lay = QVBoxLayout(self)
        lp = Path(job.last_log_file) if job.last_log_file else job.log_path()
        lbl = QLabel(t("log_file_lbl", path=lp))
        lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay.addWidget(lbl)

        view = QPlainTextEdit()
        view.setReadOnly(True)
        if lp.exists():
            view.setPlainText(lp.read_text(encoding="utf-8", errors="replace")[-30000:])
        else:
            view.setPlainText(t("log_empty"))
        lay.addWidget(view)

        btn = QPushButton(t("btn_close"))
        btn.clicked.connect(self.accept)
        lay.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)


class JobEditorDialog(QDialog):
    def __init__(self, job: Optional[ScheduledJob] = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("job_edit_title") if job else t("job_new_title"))
        self.setMinimumWidth(500)
        self._existing = job
        self.result_job: Optional[ScheduledJob] = None

        self.setStyleSheet(
            """
            QDialog { background: #0f172a; color: #f1f5f9; }
            QLabel { color: #e2e8f0; }
            QCheckBox { color: #f1f5f9; }
            QLineEdit, QComboBox, QDateTimeEdit, QTimeEdit, QSpinBox, QPlainTextEdit {
                background: #1e293b; color: #f8fafc; border: 1px solid #475569;
                border-radius: 5px; padding: 4px 6px;
            }
            QPushButton { background: #334155; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 5px 12px; }
            QPushButton:hover { background: #475569; }
            """
        )

        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)

        self.ed_name = QLineEdit(job.name if job else t("job_default_name"))
        form.addRow(t("lbl_job_name"), self.ed_name)

        self.cmb_provider = QComboBox()
        for p in PROVIDERS:
            self.cmb_provider.addItem(p.name, p.provider_id)
        if job:
            idx = self.cmb_provider.findData(job.provider_id)
            if idx >= 0:
                self.cmb_provider.setCurrentIndex(idx)
        form.addRow(t("lbl_job_provider"), self.cmb_provider)

        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem(t("mode_cli"), "cli_resume")
        self.cmb_mode.addItem(t("mode_uia"), "desktop_uia")
        if job:
            idx = self.cmb_mode.findData(job.send_mode)
            if idx >= 0:
                self.cmb_mode.setCurrentIndex(idx)
        self.cmb_mode.currentIndexChanged.connect(self._update_mode_fields)
        form.addRow(t("lbl_job_mode"), self.cmb_mode)

        # Desktop UIA sub-fields
        self.uia_box = QWidget()
        uia_form = QFormLayout(self.uia_box)
        uia_form.setContentsMargins(0, 0, 0, 0)
        uia_form.setSpacing(6)

        self.cmb_uia_agent = QComboBox()
        for k, lbl in (
            ("chatgpt", "ChatGPT 桌面版"),
            ("claude", "Claude 桌面版"),
            ("antigravity", "Antigravity"),
            ("cursor", "Cursor"),
            ("custom", "自訂 .exe / .lnk"),
        ):
            self.cmb_uia_agent.addItem(lbl, k)
        if job:
            idx = self.cmb_uia_agent.findData(job.uia_agent)
            if idx >= 0:
                self.cmb_uia_agent.setCurrentIndex(idx)
        uia_form.addRow(t("lbl_uia_agent"), self.cmb_uia_agent)

        self.ed_uia_title = QLineEdit(job.uia_window_title if job else "")
        self.ed_uia_title.setPlaceholderText(t("ph_uia_title"))
        uia_form.addRow(t("lbl_uia_title"), self.ed_uia_title)

        launch_row = QHBoxLayout()
        self.ed_uia_launch = QLineEdit(job.uia_launch_path if job else "")
        self.ed_uia_launch.setPlaceholderText(t("ph_uia_launch"))
        btn_pick_exe = QPushButton(t("btn_pick"))
        btn_pick_exe.clicked.connect(self._pick_exe)
        launch_row.addWidget(self.ed_uia_launch)
        launch_row.addWidget(btn_pick_exe)
        uia_form.addRow(t("lbl_uia_launch"), launch_row)

        self.cb_uia_new_chat = QCheckBox(t("cb_uia_new_chat"))
        self.cb_uia_new_chat.setChecked(bool(job.uia_new_chat) if job else False)
        uia_form.addRow(self.cb_uia_new_chat)
        uia_note = QLabel(t("uia_lock_note"))
        uia_note.setWordWrap(True)
        uia_note.setStyleSheet("color: #fbbf24; font-size: 10px;")
        uia_form.addRow(uia_note)
        form.addRow(self.uia_box)

        # Project folder picker
        dir_row = QHBoxLayout()
        self.ed_dir = QLineEdit(job.project_dir if job else str(Path.home()))
        btn_pick_dir = QPushButton(t("btn_browse_dir"))
        btn_pick_dir.clicked.connect(self._pick_dir)
        dir_row.addWidget(self.ed_dir)
        dir_row.addWidget(btn_pick_dir)
        form.addRow(t("lbl_project_dir"), dir_row)

        # Trigger type
        self.cmb_trigger = QComboBox()
        self.cmb_trigger.addItem(t("trig_cooldown"), "after_cooldown")
        self.cmb_trigger.addItem(t("trig_datetime"), "datetime")
        self.cmb_trigger.addItem(t("trig_delay"), "delay")
        self.cmb_trigger.addItem(t("trig_daily"), "daily")
        if job:
            idx = self.cmb_trigger.findData(job.trigger_type)
            if idx >= 0:
                self.cmb_trigger.setCurrentIndex(idx)
        self.cmb_trigger.currentIndexChanged.connect(self._update_trigger_fields)
        form.addRow(t("lbl_trigger"), self.cmb_trigger)

        # Specific datetime
        self.dt_edit = QDateTimeEdit()
        self.dt_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.dt_edit.setCalendarPopup(True)
        if job and job.run_at_ts > 0:
            local_dt = datetime.fromtimestamp(job.run_at_ts, tz=timezone.utc).astimezone(TAIPEI_TZ)
        else:
            local_dt = datetime.now(TAIPEI_TZ) + timedelta(minutes=10)
        self.dt_edit.setDateTime(
            QDateTime(local_dt.year, local_dt.month, local_dt.day, local_dt.hour, local_dt.minute, 0)
        )
        form.addRow(t("lbl_datetime"), self.dt_edit)

        # Delay minutes
        self.sp_delay = QSpinBox()
        self.sp_delay.setRange(1, 10080)
        self.sp_delay.setSuffix(t("suffix_minutes"))
        self.sp_delay.setValue(30)
        form.addRow(t("lbl_delay"), self.sp_delay)

        # Daily time
        self.tm_daily = QTimeEdit()
        self.tm_daily.setDisplayFormat("HH:mm")
        try:
            hh, mm = [int(x) for x in (job.daily_time if job else "08:00").split(":")[:2]]
            self.tm_daily.setTime(QTime(hh, mm))
        except Exception:
            self.tm_daily.setTime(QTime(8, 0))
        form.addRow(t("lbl_daily_time"), self.tm_daily)

        # Prompt text
        self.ed_prompt = QPlainTextEdit(job.prompt if job else t("job_default_prompt"))
        self.ed_prompt.setFixedHeight(88)
        form.addRow(t("lbl_prompt"), self.ed_prompt)

        self.cb_enabled = QCheckBox(t("cb_job_enabled"))
        self.cb_enabled.setChecked(job.enabled if job else True)
        form.addRow(self.cb_enabled)

        lay.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Save).setText(t("btn_save_job"))
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText(t("btn_cancel"))
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self._update_mode_fields()
        self._update_trigger_fields()

    def _pick_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "選擇專案資料夾", self.ed_dir.text() or str(Path.home()))
        if d:
            self.ed_dir.setText(d)

    def _pick_exe(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "選擇程式或捷徑", "", "程式與捷徑 (*.exe *.lnk);;所有檔案 (*.*)")
        if f:
            self.ed_uia_launch.setText(f)

    def _update_mode_fields(self) -> None:
        is_uia = self.cmb_mode.currentData() == "desktop_uia"
        self.uia_box.setVisible(is_uia)

    def _update_trigger_fields(self) -> None:
        t = self.cmb_trigger.currentData()
        self.dt_edit.setVisible(t == "datetime")
        self.sp_delay.setVisible(t == "delay")
        self.tm_daily.setVisible(t == "daily")

    def _on_save(self) -> None:
        t = self.cmb_trigger.currentData()
        run_at_ts = 0.0
        if t == "datetime":
            qdt = self.dt_edit.dateTime()
            d = qdt.date()
            tm = qdt.time()
            local_dt = datetime(d.year(), d.month(), d.day(), tm.hour(), tm.minute(), tzinfo=TAIPEI_TZ)
            run_at_ts = local_dt.astimezone(timezone.utc).timestamp()
        elif t == "delay":
            run_at_ts = (datetime.now(timezone.utc) + timedelta(minutes=int(self.sp_delay.value()))).timestamp()

        tm_d = self.tm_daily.time()
        daily_str = f"{tm_d.hour():02d}:{tm_d.minute():02d}"

        ex = self._existing
        self.result_job = ScheduledJob(
            job_id=ex.job_id if ex else ScheduledJob.new_id(),
            name=self.ed_name.text().strip() or "未命名排程",
            provider_id=str(self.cmb_provider.currentData()),
            send_mode=str(self.cmb_mode.currentData()),
            project_dir=self.ed_dir.text().strip(),
            prompt=self.ed_prompt.toPlainText().strip() or "繼續完成剩下的工作",
            trigger_type=str(t),
            run_at_ts=run_at_ts,
            daily_time=daily_str,
            daily_last_date="",
            cooldown_armed_reset_ts=0.0,
            uia_agent=str(self.cmb_uia_agent.currentData()),
            uia_launch_path=self.ed_uia_launch.text().strip(),
            uia_window_title=self.ed_uia_title.text().strip(),
            uia_new_chat=self.cb_uia_new_chat.isChecked(),
            enabled=self.cb_enabled.isChecked(),
            status="等待中" if self.cb_enabled.isChecked() else (ex.status if ex else "等待中"),
            last_run_at=ex.last_run_at if ex else "",
            last_result=ex.last_result if ex else "",
            last_log_file=ex.last_log_file if ex else "",
        )
        self.accept()


class JobRowWidget(QFrame):
    toggle_enabled = Signal(str, bool)
    run_now = Signal(str)
    view_log = Signal(str)
    edit_job = Signal(str)
    delete_job = Signal(str)

    def __init__(self, job: ScheduledJob, running: bool = False) -> None:
        super().__init__()
        self.job_id = job.job_id
        self.job = job
        self.setObjectName("jobRow")
        self.setStyleSheet(
            """
            #jobRow {
                background-color: rgba(30, 41, 59, 165);
                border: 1px solid rgba(148, 163, 184, 42);
                border-radius: 10px;
            }
            #jobRow:hover { border: 1px solid rgba(148, 163, 184, 95); }
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(9, 7, 9, 7)
        outer.setSpacing(4)

        # Row 1: checkbox + name + action buttons
        top = QHBoxLayout()
        top.setSpacing(5)

        cb = QCheckBox()
        cb.setChecked(job.enabled)
        cb.setToolTip(t("tip_toggle_job"))
        cb.toggled.connect(lambda checked: self.toggle_enabled.emit(self.job_id, checked))
        top.addWidget(cb)

        name_lbl = QLabel(job.name)
        name_lbl.setStyleSheet("color: #f8fafc; font-weight: 700; font-size: 12px;")
        top.addWidget(name_lbl, 1)

        top.addWidget(self._icon_btn("…" if running else "▶", t("tip_run_now"), lambda: self.run_now.emit(self.job_id), not running))
        top.addWidget(self._icon_btn("📄", t("tip_view_log"), lambda: self.view_log.emit(self.job_id), True))
        top.addWidget(self._icon_btn("✎", t("tip_edit_job"), lambda: self.edit_job.emit(self.job_id), True))
        top.addWidget(self._icon_btn("🗑", t("tip_delete_job"), lambda: self.delete_job.emit(self.job_id), True))
        outer.addLayout(top)

        # Row 2: provider/mode badge + trigger summary + status
        meta_row = QHBoxLayout()
        meta_row.setSpacing(6)
        p = PROVIDER_MAP.get(job.provider_id)
        p_label = p.short_name if p else job.provider_id
        mode_lbl = t("badge_mode_uia") if job.send_mode == "desktop_uia" else t("badge_mode_cli")
        badge = QLabel(f"{p_label} · {mode_lbl}")
        badge.setStyleSheet("background: rgba(56, 189, 248, 35); color: #bae6fd; border-radius: 4px; padding: 1px 5px; font-size: 10px;")
        meta_row.addWidget(badge)

        self.trig_lbl = QLabel(job.trigger_summary())
        self.trig_lbl.setStyleSheet("color: #cbd5e1; font-size: 10px;")
        meta_row.addWidget(self.trig_lbl)
        meta_row.addStretch(1)

        st_color = {
            "等待中": "#94a3b8",
            "等待解鎖": "#fbbf24",
            "執行中": "#38bdf8",
            "已完成": "#4ade80",
            "失敗": "#f87171",
            "已錯過": "#fbbf24",
        }.get(job.status, "#cbd5e1")
        st_lbl = QLabel(t("st_running") + "…" if running else translate_status(job.status))
        st_lbl.setStyleSheet(f"color: {st_color}; font-weight: 700; font-size: 10px;")
        meta_row.addWidget(st_lbl)
        outer.addLayout(meta_row)

        # Row 3: prompt / last result
        sub_text = job.last_result if job.last_result else f"Prompt: {job.prompt[:42]}"
        if job.last_run_at and job.last_result:
            sub_text = f"[{job.last_run_at}] {job.last_result}"
        sub = QLabel(sub_text)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #94a3b8; font-size: 10px;")
        outer.addWidget(sub)

    def _icon_btn(self, text: str, tip: str, slot, enabled: bool) -> QPushButton:
        b = QPushButton(text)
        b.setFixedSize(22, 20)
        b.setToolTip(tip)
        b.setEnabled(enabled)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            """
            QPushButton { background: rgba(51,65,85,150); color: #e2e8f0; border: 1px solid rgba(148,163,184,50); border-radius: 5px; font-size: 10px; padding: 0px; }
            QPushButton:hover { background: rgba(71,85,105,220); }
            QPushButton:disabled { opacity: 0.5; }
            """
        )
        b.clicked.connect(slot)
        return b

    def refresh_trigger_text(self) -> None:
        self.trig_lbl.setText(self.job.trigger_summary())

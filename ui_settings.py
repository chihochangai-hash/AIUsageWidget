from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from config import is_start_with_windows_enabled, set_start_with_windows
from i18n import t
from providers import PROVIDERS
from warmup import can_warmup


class SettingsDialog(QDialog):
    def __init__(
        self,
        cfg: dict[str, Any],
        secrets: dict[str, str],
        detected: dict[str, bool],
        on_reset_position,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("settings_title"))
        self.setMinimumSize(560, 520)
        self.cfg = cfg
        self.secrets = dict(secrets)
        self.detected = detected
        self.on_reset_position = on_reset_position

        self.setStyleSheet(
            """
            QDialog { background-color: #0f172a; color: #f1f5f9; }
            QTabWidget::pane { border: 1px solid #334155; border-radius: 6px; padding: 6px; }
            QTabBar::tab { background: #1e293b; color: #cbd5e1; padding: 7px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
            QTabBar::tab:selected { background: #334155; color: #ffffff; font-weight: bold; }
            QGroupBox { border: 1px solid #334155; border-radius: 8px; margin-top: 10px; padding-top: 10px; color: #e2e8f0; font-weight: bold; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
            QLabel { color: #e2e8f0; }
            QCheckBox { color: #f1f5f9; spacing: 6px; }
            QLineEdit, QComboBox, QDoubleSpinBox, QTimeEdit {
                background: #1e293b; color: #f8fafc; border: 1px solid #475569;
                border-radius: 5px; padding: 4px 6px;
            }
            QPushButton {
                background: #334155; color: #f8fafc; border: 1px solid #475569;
                border-radius: 6px; padding: 5px 12px;
            }
            QPushButton:hover { background: #475569; }
            """
        )

        main_lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        main_lay.addWidget(self.tabs)

        self._provider_checks: dict[str, QCheckBox] = {}
        self._auto_warmup_checks: dict[str, QCheckBox] = {}
        self._auto_warmup_times: dict[str, QTimeEdit] = {}
        self._secret_inputs: dict[str, QLineEdit] = {}
        self._budget_inputs: dict[str, QDoubleSpinBox] = {}

        self._build_providers_tab()
        self._build_keys_tab()
        self._build_schedule_tab()
        self._build_appearance_tab()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(t("btn_save_apply"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("btn_cancel"))
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        main_lay.addWidget(buttons)

    def _build_providers_tab(self) -> None:
        tab = QWidget()
        outer = QVBoxLayout(tab)

        hint = QLabel(t("providers_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        outer.addWidget(hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(8)

        enabled_map = self.cfg.get("enabled_providers") or {}
        auto_map = self.cfg.get("auto_warmup") or {}

        for p in PROVIDERS:
            box = QWidget()
            box.setStyleSheet("background: #1e293b; border-radius: 8px;")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 8, 10, 8)
            bl.setSpacing(4)

            top = QHBoxLayout()
            cb = QCheckBox(p.name)
            cb.setChecked(bool(enabled_map.get(p.provider_id, False)))
            cb.setStyleSheet("font-weight: bold; font-size: 12px;")
            self._provider_checks[p.provider_id] = cb
            top.addWidget(cb)

            badge_txt = t("badge_detected") if self.detected.get(p.provider_id) else t("badge_manual")
            badge_bg = "rgba(34,197,94,45)" if self.detected.get(p.provider_id) else "rgba(148,163,184,35)"
            badge_fg = "#86efac" if self.detected.get(p.provider_id) else "#cbd5e1"
            badge = QLabel(badge_txt)
            badge.setStyleSheet(f"background: {badge_bg}; color: {badge_fg}; border-radius: 4px; padding: 1px 6px; font-size: 10px;")
            top.addWidget(badge)
            top.addStretch(1)

            # Optional per-provider daily auto-warmup HH:MM
            ok_warmup, w_tip = can_warmup(p.provider_id, self.secrets)
            aw_cfg = auto_map.get(p.provider_id) or {}
            aw_cb = QCheckBox(t("cb_daily_warmup"))
            aw_cb.setChecked(bool(aw_cfg.get("enabled", False)))
            aw_cb.setToolTip(w_tip)
            aw_cb.setEnabled(ok_warmup or p.supports_api_key or p.provider_id == "custom")
            self._auto_warmup_checks[p.provider_id] = aw_cb
            top.addWidget(aw_cb)

            te = QTimeEdit()
            te.setDisplayFormat("HH:mm")
            t_str = str(aw_cfg.get("time") or "08:00")
            try:
                hh, mm = [int(x) for x in t_str.split(":")[:2]]
                te.setTime(QTime(hh, mm))
            except Exception:
                te.setTime(QTime(8, 0))
            te.setEnabled(aw_cb.isEnabled())
            self._auto_warmup_times[p.provider_id] = te
            top.addWidget(te)

            bl.addLayout(top)

            desc = QLabel(p.source_summary)
            desc.setStyleSheet("color: #94a3b8; font-size: 11px;")
            bl.addWidget(desc)
            lay.addWidget(box)

        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.tabs.addTab(tab, t("tab_s_providers"))

    def _build_keys_tab(self) -> None:
        tab = QWidget()
        outer = QVBoxLayout(tab)

        sec_note = QLabel(t("keys_security_note"))
        sec_note.setWordWrap(True)
        sec_note.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        outer.addWidget(sec_note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(10)

        # API keys & optional session tokens
        grp_keys = QGroupBox(t("grp_keys"))
        form = QFormLayout(grp_keys)
        form.setSpacing(8)

        for p in PROVIDERS:
            if p.supports_api_key:
                key_name = f"{p.provider_id}_api_key"
                le = QLineEdit(self.secrets.get(key_name, ""))
                le.setEchoMode(QLineEdit.EchoMode.Password)
                le.setPlaceholderText(t("ph_empty_clear"))
                self._secret_inputs[key_name] = le
                form.addRow(p.api_key_label, le)
            if p.supports_session_token:
                key_name = f"{p.provider_id}_session_token"
                le = QLineEdit(self.secrets.get(key_name, ""))
                le.setEchoMode(QLineEdit.EchoMode.Password)
                le.setPlaceholderText(t("ph_optional_session"))
                self._secret_inputs[key_name] = le
                form.addRow(p.session_token_label, le)

        self.cb_gh_cli = QCheckBox(t("cb_gh_cli"))
        self.cb_gh_cli.setChecked(bool(self.cfg.get("copilot_use_gh_cli", True)))
        form.addRow(self.cb_gh_cli)
        lay.addWidget(grp_keys)

        # Monthly budgets for API providers
        grp_budget = QGroupBox(t("grp_budget"))
        bform = QFormLayout(grp_budget)
        budgets = self.cfg.get("budgets_usd") or {}
        for p in PROVIDERS:
            if p.supports_budget:
                sp = QDoubleSpinBox()
                sp.setRange(1.0, 100000.0)
                sp.setDecimals(2)
                sp.setPrefix("$ ")
                sp.setValue(float(budgets.get(p.provider_id, p.default_budget_usd)))
                self._budget_inputs[p.provider_id] = sp
                bform.addRow(t("lbl_budget_row", name=p.name), sp)
        lay.addWidget(grp_budget)

        # Custom / manual entry
        grp_custom = QGroupBox(t("grp_custom"))
        cform = QFormLayout(grp_custom)
        centry = (self.cfg.get("manual_entries") or {}).get("custom") or {}
        self.ed_custom_name = QLineEdit(str(centry.get("custom_name") or "自訂 AI 服務"))
        self.sp_custom_used = QDoubleSpinBox()
        self.sp_custom_used.setRange(0, 1000000)
        self.sp_custom_used.setDecimals(0)
        self.sp_custom_used.setValue(float(centry.get("used") or 0))

        self.sp_custom_limit = QDoubleSpinBox()
        self.sp_custom_limit.setRange(1, 1000000)
        self.sp_custom_limit.setDecimals(0)
        self.sp_custom_limit.setValue(float(centry.get("limit") or 50))

        self.ed_custom_unit = QLineEdit(str(centry.get("unit") or "次"))
        self.sp_custom_hours = QDoubleSpinBox()
        self.sp_custom_hours.setRange(0.5, 744.0)
        self.sp_custom_hours.setDecimals(1)
        self.sp_custom_hours.setSuffix(t("suffix_hours"))
        self.sp_custom_hours.setValue(float(centry.get("cooldown_hours") or 5.0))

        cform.addRow(t("lbl_custom_name"), self.ed_custom_name)
        cform.addRow(t("lbl_custom_used"), self.sp_custom_used)
        cform.addRow(t("lbl_custom_limit"), self.sp_custom_limit)
        cform.addRow(t("lbl_custom_unit"), self.ed_custom_unit)
        cform.addRow(t("lbl_custom_hours"), self.sp_custom_hours)
        lay.addWidget(grp_custom)

        lay.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.tabs.addTab(tab, t("tab_s_keys"))


    def _build_schedule_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        note = QLabel(
            "定時送出 Prompt 排程整合自 AgentPromptTimer，支援兩種模式：\n"
            "• 背景 CLI 續跑：在指定專案目錄無黑窗執行（如 claude -c -p、codex exec resume --last）。\n"
            "• 桌面視窗 UIA 送出：自動找 ChatGPT / Claude / Antigravity / Cursor 或自訂視窗貼上送出。\n"
            "• 支援「冷卻結束後自動送出」，可在 AI 重置倒數歸零時自動接續專案。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        lay.addWidget(note)

        form = QFormLayout()
        self.cmb_missed = QComboBox()
        self.cmb_missed.addItem(t("missed_ask"), "ask")
        self.cmb_missed.addItem(t("missed_run_once"), "run_once")
        self.cmb_missed.addItem(t("missed_skip"), "skip")
        cur_pol = str(self.cfg.get("missed_job_policy", "ask"))
        idx = self.cmb_missed.findData(cur_pol)
        self.cmb_missed.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow(t("lbl_missed_policy"), self.cmb_missed)
        lay.addLayout(form)

        tip = QLabel("提示：請直接點擊主懸浮面板上的「⏰ 排程送出」分頁來新增、編輯、立即執行或檢視各排程的執行紀錄。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        lay.addWidget(tip)
        lay.addStretch(1)
        self.tabs.addTab(tab, t("tab_s_schedule"))

    def _build_appearance_tab(self) -> None:
        tab = QWidget()
        form = QFormLayout(tab)
        form.setSpacing(12)

        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("繁體中文 (zh-TW)", "zh-TW")
        self.cmb_lang.addItem("English", "en")
        cur_lang = str(self.cfg.get("language", "zh-TW"))
        lidx = self.cmb_lang.findData(cur_lang)
        self.cmb_lang.setCurrentIndex(lidx if lidx >= 0 else 0)
        form.addRow(t("lbl_language"), self.cmb_lang)

        self.cmb_interval = QComboBox()
        for mins in (1, 2, 3, 5, 10, 15):
            self.cmb_interval.addItem(t("interval_fmt", mins=mins), mins)
        cur_min = int(self.cfg.get("refresh_interval_min", 3))
        idx = self.cmb_interval.findData(cur_min)
        self.cmb_interval.setCurrentIndex(idx if idx >= 0 else 2)
        form.addRow(t("lbl_interval"), self.cmb_interval)

        op_row = QHBoxLayout()
        self.sld_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sld_opacity.setRange(55, 100)
        cur_op = int(round(float(self.cfg.get("opacity", 0.92)) * 100))
        self.sld_opacity.setValue(cur_op)
        self.lbl_opacity = QLabel(f"{cur_op}%")
        self.sld_opacity.valueChanged.connect(lambda v: self.lbl_opacity.setText(f"{v}%"))
        op_row.addWidget(self.sld_opacity)
        op_row.addWidget(self.lbl_opacity)
        form.addRow(t("lbl_opacity"), op_row)

        self.ed_warmup_prompt = QLineEdit(str(self.cfg.get("warmup_prompt") or "hi"))
        self.ed_warmup_prompt.setPlaceholderText("預設: hi")
        form.addRow(t("lbl_warmup_prompt"), self.ed_warmup_prompt)

        self.cb_compact = QCheckBox(t("cb_default_compact"))
        self.cb_compact.setChecked(bool(self.cfg.get("compact_mode", False)))
        form.addRow(self.cb_compact)

        self.cb_click_outside = QCheckBox(t("cb_click_outside"))
        self.cb_click_outside.setChecked(bool(self.cfg.get("collapse_on_click_outside", True)))
        form.addRow(self.cb_click_outside)

        self.cb_autostart = QCheckBox(t("cb_autostart"))
        self.cb_autostart.setChecked(is_start_with_windows_enabled())
        form.addRow(self.cb_autostart)

        btn_reset_pos = QPushButton(t("btn_reset_pos"))
        btn_reset_pos.clicked.connect(self.on_reset_position)
        form.addRow(btn_reset_pos)

        self.tabs.addTab(tab, t("tab_s_appearance"))

    def _on_save(self) -> None:
        self.cfg["enabled_providers"] = {
            pid: cb.isChecked() for pid, cb in self._provider_checks.items()
        }
        auto_map = self.cfg.get("auto_warmup") or {}
        for pid, cb in self._auto_warmup_checks.items():
            prev = auto_map.get(pid) or {}
            t = self._auto_warmup_times[pid].time()
            auto_map[pid] = {
                "enabled": cb.isChecked(),
                "time": f"{t.hour():02d}:{t.minute():02d}",
                "last_date": prev.get("last_date", ""),
            }
        self.cfg["auto_warmup"] = auto_map

        for key_name, le in self._secret_inputs.items():
            self.secrets[key_name] = le.text().strip()

        self.cfg["copilot_use_gh_cli"] = self.cb_gh_cli.isChecked()
        budgets = self.cfg.get("budgets_usd") or {}
        for pid, sp in self._budget_inputs.items():
            budgets[pid] = float(sp.value())
        self.cfg["budgets_usd"] = budgets

        manual = self.cfg.setdefault("manual_entries", {})
        centry = manual.setdefault("custom", {})
        centry["custom_name"] = self.ed_custom_name.text().strip() or "自訂 AI 服務"
        centry["used"] = float(self.sp_custom_used.value())
        centry["limit"] = float(self.sp_custom_limit.value())
        centry["unit"] = self.ed_custom_unit.text().strip() or "次"
        centry["cooldown_hours"] = float(self.sp_custom_hours.value())
        if not centry.get("reset_at_ts"):
            centry["reset_at_ts"] = (
                datetime.now(timezone.utc) + timedelta(hours=centry["cooldown_hours"])
            ).timestamp()

        self.cfg["language"] = str(self.cmb_lang.currentData())
        self.cfg["refresh_interval_min"] = int(self.cmb_interval.currentData())
        self.cfg["opacity"] = self.sld_opacity.value() / 100.0
        self.cfg["warmup_prompt"] = self.ed_warmup_prompt.text().strip() or "hi"
        self.cfg["missed_job_policy"] = str(self.cmb_missed.currentData())
        self.cfg["compact_mode"] = self.cb_compact.isChecked()
        self.cfg["collapse_on_click_outside"] = self.cb_click_outside.isChecked()
        self.cfg["start_with_windows"] = self.cb_autostart.isChecked()
        set_start_with_windows(self.cb_autostart.isChecked())

        self.accept()

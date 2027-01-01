from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from i18n import t
from models import ProviderStatus, TAIPEI_TZ
from scheduler import ScheduledJob
from ui_schedule import JobRowWidget
from warmup import can_warmup


def bar_color_css(pct: Optional[float]) -> str:
    if pct is None:
        return "#38bdf8"
    if pct >= 90.0:
        return "#ef4444"
    if pct >= 70.0:
        return "#f59e0b"
    return "#22c55e"


class ProviderRowWidget(QFrame):
    warmup_clicked = Signal(str)

    def __init__(
        self,
        status: ProviderStatus,
        compact: bool,
        can_send_warmup: bool,
        warmup_tooltip: str,
        warmup_note: str = "",
        sending: bool = False,
    ) -> None:
        super().__init__()
        self.provider_id = status.provider_id
        self.status = status
        self.compact = compact
        self.setObjectName("providerRow")
        self.setStyleSheet(
            """
            #providerRow {
                background-color: rgba(30, 41, 59, 155);
                border: 1px solid rgba(148, 163, 184, 38);
                border-radius: 10px;
            }
            #providerRow:hover {
                border: 1px solid rgba(148, 163, 184, 90);
            }
            """
        )

        tip_lines = [f"{status.name}" + (f" ({status.plan})" if status.plan else "")]
        if status.source_label:
            tip_lines.append(t("tip_source", src=status.source_label))
        for w in status.windows:
            pct_s = f"{w.used_percent:.0f}%" if w.used_percent is not None else t("unknown_pct")
            tip_lines.append(f"• {w.label}: {pct_s} | " + t("tip_reset", dt=w.format_reset_taipei()))
            if w.detail:
                tip_lines.append(f"  {w.detail}")
        if status.status_text:
            tip_lines.append(status.status_text)
        if status.error:
            tip_lines.append(t("tip_status", err=status.error))
        if status.last_updated:
            tip_lines.append(t("tip_updated", dt=status.last_updated.astimezone(TAIPEI_TZ).strftime("%H:%M:%S (UTC+8)")))
        self.setToolTip("\n".join(tip_lines))

        self._countdown_labels: list[tuple[QLabel, Any]] = []

        if compact:
            self._build_compact(status, can_send_warmup, warmup_tooltip, sending)
        else:
            self._build_detailed(status, can_send_warmup, warmup_tooltip, warmup_note, sending)

    def _make_warmup_btn(self, enabled: bool, tooltip: str, sending: bool) -> QPushButton:
        btn = QPushButton("…" if sending else "⚡")
        btn.setFixedSize(24, 22)
        btn.setEnabled(enabled and not sending)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ForbiddenCursor)
        btn.setStyleSheet(
            """
            QPushButton {
                background-color: rgba(56, 189, 248, 38);
                color: #e0f2fe;
                border: 1px solid rgba(56, 189, 248, 95);
                border-radius: 6px;
                font-size: 11px;
                font-weight: bold;
                padding: 0px;
            }
            QPushButton:hover { background-color: rgba(56, 189, 248, 85); }
            QPushButton:disabled {
                background-color: rgba(71, 85, 105, 45);
                color: rgba(148, 163, 184, 110);
                border: 1px solid rgba(100, 116, 139, 40);
            }
            """
        )
        btn.clicked.connect(lambda: self.warmup_clicked.emit(self.provider_id))
        return btn

    def _build_compact(self, st: ProviderStatus, can_send: bool, tip: str, sending: bool) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 6, 8, 6)
        lay.setSpacing(7)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {st.color}; font-size: 10px;")
        lay.addWidget(dot)

        name_lbl = QLabel(st.short_name)
        name_lbl.setFixedWidth(72)
        name_lbl.setStyleSheet("color: #f1f5f9; font-weight: 600; font-size: 12px;")
        lay.addWidget(name_lbl)

        primary = st.windows[0] if st.windows else None
        if primary and primary.used_percent is not None:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(round(primary.clamped_percent())))
            bar.setTextVisible(False)
            bar.setFixedHeight(7)
            bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            col = bar_color_css(primary.used_percent)
            bar.setStyleSheet(
                f"""
                QProgressBar {{ background: rgba(15, 23, 42, 180); border-radius: 3px; border: none; }}
                QProgressBar::chunk {{ background: {col}; border-radius: 3px; }}
                """
            )
            lay.addWidget(bar, 1)

            pct_lbl = QLabel(f"{int(round(primary.used_percent))}%")
            pct_lbl.setFixedWidth(34)
            pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            pct_lbl.setStyleSheet(f"color: {col}; font-weight: 700; font-size: 11px;")
            lay.addWidget(pct_lbl)
        else:
            msg = st.error or (primary.detail if primary and primary.detail else st.status_text or t("not_configured"))
            info = QLabel(msg)
            info.setStyleSheet("color: #94a3b8; font-size: 11px;")
            info.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            lay.addWidget(info, 1)

        cd_lbl = QLabel(primary.format_countdown() if primary else "--:--")
        cd_lbl.setFixedWidth(68)
        cd_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        cd_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px; font-family: Consolas, monospace;")
        if primary:
            self._countdown_labels.append((cd_lbl, primary))
        lay.addWidget(cd_lbl)

        lay.addWidget(self._make_warmup_btn(can_send, tip, sending))

    def _build_detailed(
        self, st: ProviderStatus, can_send: bool, tip: str, warmup_note: str, sending: bool
    ) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(5)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {st.color}; font-size: 10px;")
        hdr.addWidget(dot)

        name_lbl = QLabel(st.name)
        name_lbl.setStyleSheet("color: #f8fafc; font-weight: 700; font-size: 12px;")
        hdr.addWidget(name_lbl)

        if st.plan:
            badge = QLabel(st.plan)
            badge.setStyleSheet(
                "background: rgba(148, 163, 184, 38); color: #cbd5e1; "
                "border-radius: 4px; padding: 1px 5px; font-size: 10px;"
            )
            hdr.addWidget(badge)

        hdr.addStretch(1)
        hdr.addWidget(self._make_warmup_btn(can_send, tip, sending))
        outer.addLayout(hdr)

        if st.windows:
            for w in st.windows:
                row = QHBoxLayout()
                row.setSpacing(6)

                w_lbl = QLabel(w.label)
                w_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px;")
                row.addWidget(w_lbl)

                row.addStretch(1)
                if w.detail:
                    det = QLabel(w.detail)
                    det.setStyleSheet("color: #94a3b8; font-size: 10px;")
                    row.addWidget(det)

                col = bar_color_css(w.used_percent)
                if w.used_percent is not None:
                    pct_lbl = QLabel(f"{w.used_percent:.0f}%")
                    pct_lbl.setStyleSheet(f"color: {col}; font-weight: 700; font-size: 11px;")
                    row.addWidget(pct_lbl)

                cd_lbl = QLabel(f"⏳ {w.format_countdown()}")
                cd_lbl.setStyleSheet("color: #e2e8f0; font-size: 11px; font-family: Consolas, monospace;")
                self._countdown_labels.append((cd_lbl, w))
                row.addWidget(cd_lbl)
                outer.addLayout(row)

                if w.used_percent is not None:
                    bar = QProgressBar()
                    bar.setRange(0, 100)
                    bar.setValue(int(round(w.clamped_percent())))
                    bar.setTextVisible(False)
                    bar.setFixedHeight(6)
                    bar.setStyleSheet(
                        f"""
                        QProgressBar {{ background: rgba(15, 23, 42, 190); border-radius: 3px; border: none; }}
                        QProgressBar::chunk {{ background: {col}; border-radius: 3px; }}
                        """
                    )
                    outer.addWidget(bar)
        elif st.error:
            err_lbl = QLabel(st.error)
            err_lbl.setWordWrap(True)
            err_lbl.setStyleSheet("color: #fca5a5; font-size: 11px;")
            outer.addWidget(err_lbl)
        elif st.status_text:
            st_lbl = QLabel(st.status_text)
            st_lbl.setWordWrap(True)
            st_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
            outer.addWidget(st_lbl)

        if st.windows and (st.status_text or warmup_note):
            note = QLabel(warmup_note or st.status_text)
            note.setWordWrap(True)
            note.setStyleSheet("color: #7dd3fc; font-size: 10px;")
            outer.addWidget(note)
        elif warmup_note:
            note = QLabel(warmup_note)
            note.setWordWrap(True)
            note.setStyleSheet("color: #7dd3fc; font-size: 10px;")
            outer.addWidget(note)

    def refresh_countdowns(self) -> None:
        for lbl, win in self._countdown_labels:
            prefix = "" if self.compact else "⏳ "
            lbl.setText(f"{prefix}{win.format_countdown()}")


class UsagePanelWidget(QWidget):
    """Expanded semi-transparent floating panel with Usage and Schedule tabs."""

    refresh_requested = Signal()
    settings_requested = Signal()
    compact_toggled = Signal(bool)
    collapse_requested = Signal()
    warmup_requested = Signal(str)

    # Schedule actions
    job_add_requested = Signal()
    job_toggle_requested = Signal(str, bool)
    job_run_requested = Signal(str)
    job_log_requested = Signal(str)
    job_edit_requested = Signal(str)
    job_delete_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(404)

        self._compact = False
        self._opacity = 0.92
        self._collapse_on_outside = True
        self._suppress_auto_collapse = False
        self._drag_pos: Optional[QPoint] = None
        self._rows: list[ProviderRowWidget] = []
        self._job_rows: list[JobRowWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame()
        self.card.setObjectName("mainCard")
        root.addWidget(self.card)

        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(12, 10, 12, 10)
        card_lay.setSpacing(8)

        # Title bar
        header = QHBoxLayout()
        header.setSpacing(6)

        self.title_lbl = QLabel(t("app_title"))
        self.title_lbl.setStyleSheet("color: #f8fafc; font-weight: 700; font-size: 13px;")
        header.addWidget(self.title_lbl)

        self.updated_lbl = QLabel(t("updating"))
        self.updated_lbl.setStyleSheet("color: #94a3b8; font-size: 10px;")
        header.addWidget(self.updated_lbl)

        header.addStretch(1)

        self.btn_compact = self._header_btn(t("btn_compact"), t("tip_compact"))
        self.btn_compact.clicked.connect(self._toggle_compact)
        header.addWidget(self.btn_compact)

        self.btn_refresh = self._header_btn("↻", t("tip_refresh"))
        self.btn_refresh.setFixedWidth(26)
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.btn_refresh)

        self.btn_settings = self._header_btn("⚙", t("tip_settings"))
        self.btn_settings.setFixedWidth(26)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        header.addWidget(self.btn_settings)

        self.btn_close = self._header_btn("×", t("tip_collapse"))
        self.btn_close.setFixedWidth(26)
        self.btn_close.clicked.connect(self.collapse_requested.emit)
        header.addWidget(self.btn_close)

        card_lay.addLayout(header)

        # Segmented view switcher: 用量 | 排程
        tab_bar = QHBoxLayout()
        tab_bar.setSpacing(6)
        self.btn_tab_usage = QPushButton(t("tab_usage"))
        self.btn_tab_schedule = QPushButton(t("tab_schedule"))
        self.btn_tab_usage.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_schedule.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tab_usage.clicked.connect(lambda: self.set_active_tab(0))
        self.btn_tab_schedule.clicked.connect(lambda: self.set_active_tab(1))
        tab_bar.addWidget(self.btn_tab_usage, 1)
        tab_bar.addWidget(self.btn_tab_schedule, 1)
        card_lay.addLayout(tab_bar)

        # Stacked content: page 0 = usage, page 1 = schedule
        self.stack = QStackedWidget()
        card_lay.addWidget(self.stack)

        # ---- Page 0: Usage ----
        usage_page = QWidget()
        usage_lay = QVBoxLayout(usage_page)
        usage_lay.setContentsMargins(0, 0, 0, 0)
        usage_lay.setSpacing(6)

        self.scroll = self._make_scroll()
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 2, 0)
        self.list_layout.setSpacing(6)
        self.scroll.setWidget(self.list_container)
        usage_lay.addWidget(self.scroll)

        self.footer_lbl = QLabel(t("footer_hint"))
        self.footer_lbl.setStyleSheet("color: #64748b; font-size: 10px;")
        usage_lay.addWidget(self.footer_lbl)
        self.stack.addWidget(usage_page)

        # ---- Page 1: Schedule ----
        sched_page = QWidget()
        sched_lay = QVBoxLayout(sched_page)
        sched_lay.setContentsMargins(0, 0, 0, 0)
        sched_lay.setSpacing(6)

        self.sched_scroll = self._make_scroll()
        self.sched_container = QWidget()
        self.sched_layout = QVBoxLayout(self.sched_container)
        self.sched_layout.setContentsMargins(0, 0, 2, 0)
        self.sched_layout.setSpacing(6)
        self.sched_scroll.setWidget(self.sched_container)
        sched_lay.addWidget(self.sched_scroll)

        self.add_job_btn = QPushButton(t("btn_add_job"))
        add_btn = self.add_job_btn
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.setStyleSheet(
            """
            QPushButton {
                background-color: rgba(56, 189, 248, 50);
                color: #e0f2fe;
                border: 1px solid rgba(56, 189, 248, 120);
                border-radius: 8px;
                padding: 7px 10px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover { background-color: rgba(56, 189, 248, 90); }
            """
        )
        add_btn.clicked.connect(self.job_add_requested.emit)
        sched_lay.addWidget(add_btn)
        self.stack.addWidget(sched_page)

        self.set_active_tab(0)
        self.apply_opacity(self._opacity)

    def _make_scroll(self) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setStyleSheet(
            """
            QScrollArea { background: transparent; }
            QScrollArea > QWidget > QWidget { background: transparent; }
            QScrollBar:vertical { width: 5px; background: transparent; }
            QScrollBar::handle:vertical { background: rgba(148,163,184,90); border-radius: 2px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            """
        )
        return sc

    def _header_btn(self, text: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setFixedHeight(24)
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            """
            QPushButton {
                background-color: rgba(51, 65, 85, 140);
                color: #e2e8f0;
                border: 1px solid rgba(148, 163, 184, 55);
                border-radius: 6px;
                padding: 0px 7px;
                font-size: 11px;
            }
            QPushButton:hover { background-color: rgba(71, 85, 105, 210); color: #ffffff; }
            """
        )
        return b


    def retranslate(self) -> None:
        self.title_lbl.setText(t("app_title"))
        self.btn_compact.setText(t("btn_detailed") if self._compact else t("btn_compact"))
        self.btn_compact.setToolTip(t("tip_compact"))
        self.btn_refresh.setToolTip(t("tip_refresh"))
        self.btn_settings.setToolTip(t("tip_settings"))
        self.btn_close.setToolTip(t("tip_collapse"))
        self.btn_tab_usage.setText(t("tab_usage"))
        self.footer_lbl.setText(t("footer_hint"))
        self.add_job_btn.setText(t("btn_add_job"))

    def set_active_tab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        active_css = (
            "QPushButton { background: rgba(56, 189, 248, 55); color: #f0f9ff; "
            "border: 1px solid rgba(56, 189, 248, 130); border-radius: 7px; padding: 5px; font-size: 11px; font-weight: 700; }"
        )
        idle_css = (
            "QPushButton { background: rgba(30, 41, 59, 130); color: #94a3b8; "
            "border: 1px solid rgba(148, 163, 184, 40); border-radius: 7px; padding: 5px; font-size: 11px; }"
            "QPushButton:hover { color: #e2e8f0; }"
        )
        self.btn_tab_usage.setStyleSheet(active_css if idx == 0 else idle_css)
        self.btn_tab_schedule.setStyleSheet(active_css if idx == 1 else idle_css)
        self.btn_compact.setVisible(idx == 0)

    def apply_opacity(self, opacity: float) -> None:
        self._opacity = max(0.55, min(1.0, float(opacity)))
        alpha = int(round(self._opacity * 240))
        self.card.setStyleSheet(
            f"""
            #mainCard {{
                background-color: rgba(15, 23, 42, {alpha});
                border: 1px solid rgba(148, 163, 184, 72);
                border-radius: 14px;
            }}
            """
        )

    def set_compact_mode(self, compact: bool) -> None:
        self._compact = compact
        self.btn_compact.setText(t("btn_detailed") if compact else t("btn_compact"))

    def set_collapse_on_outside(self, enabled: bool) -> None:
        self._collapse_on_outside = enabled

    def set_suppress_auto_collapse(self, suppress: bool) -> None:
        self._suppress_auto_collapse = suppress

    def _toggle_compact(self) -> None:
        self._compact = not self._compact
        self.btn_compact.setText(t("btn_detailed") if self._compact else t("btn_compact"))
        self.compact_toggled.emit(self._compact)

    def update_providers(
        self,
        statuses: list[ProviderStatus],
        secrets: dict[str, str],
        warmup_notes: dict[str, str],
        sending_ids: set[str],
    ) -> None:
        self._rows.clear()
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not statuses:
            empty = QLabel(t("empty_providers"))
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #94a3b8; font-size: 12px; padding: 18px 8px;")
            self.list_layout.addWidget(empty)
        else:
            for st in statuses:
                ok, tip = can_warmup(st.provider_id, secrets)
                row = ProviderRowWidget(
                    st,
                    compact=self._compact,
                    can_send_warmup=ok,
                    warmup_tooltip=tip,
                    warmup_note=warmup_notes.get(st.provider_id, ""),
                    sending=(st.provider_id in sending_ids),
                )
                row.warmup_clicked.connect(self.warmup_requested.emit)
                self._rows.append(row)
                self.list_layout.addWidget(row)

        self.list_layout.addStretch(1)
        now_s = datetime.now(TAIPEI_TZ).strftime("%H:%M")
        self.updated_lbl.setText(t("updated_at", time=now_s))

        row_h = 42 if self._compact else 92
        desired_h = min(610, max(280, 126 + max(1, len(statuses)) * row_h))
        self.setFixedHeight(desired_h)

    def update_jobs(self, jobs: list[ScheduledJob], running_ids: set[str]) -> None:
        self._job_rows.clear()
        while self.sched_layout.count():
            item = self.sched_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        active_cnt = sum(1 for j in jobs if j.enabled and j.status == "等待中")
        self.btn_tab_schedule.setText(t("tab_schedule_count", count=active_cnt) if active_cnt else t("tab_schedule"))

        if not jobs:
            empty = QLabel(t("empty_jobs"))
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #94a3b8; font-size: 12px; padding: 24px 10px;")
            self.sched_layout.addWidget(empty)
        else:
            for j in jobs:
                row = JobRowWidget(j, running=(j.job_id in running_ids))
                row.toggle_enabled.connect(self.job_toggle_requested.emit)
                row.run_now.connect(self.job_run_requested.emit)
                row.view_log.connect(self.job_log_requested.emit)
                row.edit_job.connect(self.job_edit_requested.emit)
                row.delete_job.connect(self.job_delete_requested.emit)
                self._job_rows.append(row)
                self.sched_layout.addWidget(row)

        self.sched_layout.addStretch(1)

    def refresh_countdowns(self) -> None:
        for row in self._rows:
            row.refresh_countdowns()
        for jrow in self._job_rows:
            jrow.refresh_trigger_text()

    def changeEvent(self, event: QEvent) -> None:
        if (
            event.type() == QEvent.Type.ActivationChange
            and not self.isActiveWindow()
            and self._collapse_on_outside
            and not self._suppress_auto_collapse
            and self.isVisible()
        ):
            self.collapse_requested.emit()
        super().changeEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

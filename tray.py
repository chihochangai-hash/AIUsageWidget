from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from i18n import t


def create_mascot_icon(ring_hex: str = "#22c55e", size: int = 64) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    s = float(size)
    cx, cy = s / 2.0, s / 2.0
    ring = QColor(ring_hex)

    p.setPen(QPen(ring, s * 0.09))
    p.setBrush(QBrush(QColor("#0f172a")))
    p.drawEllipse(QRectF(s * 0.08, s * 0.08, s * 0.84, s * 0.84))

    p.setPen(QPen(QColor("#e2e8f0"), s * 0.03))
    p.setBrush(QBrush(QColor("#1e293b")))
    p.drawRoundedRect(QRectF(cx - s * 0.24, cy - s * 0.16, s * 0.48, s * 0.36), s * 0.14, s * 0.14)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(ring))
    p.drawEllipse(QRectF(cx - s * 0.13, cy - s * 0.05, s * 0.09, s * 0.10))
    p.drawEllipse(QRectF(cx + s * 0.04, cy - s * 0.05, s * 0.09, s * 0.10))
    p.drawEllipse(QRectF(cx - s * 0.05, cy - s * 0.34, s * 0.10, s * 0.10))
    p.end()
    return QIcon(pix)


class AppTrayIcon(QSystemTrayIcon):
    def __init__(
        self,
        on_toggle_panel,
        on_toggle_compact,
        on_refresh,
        on_settings,
        on_reset_pos,
        on_exit,
        parent=None,
    ) -> None:
        super().__init__(create_mascot_icon(), parent)
        self._callbacks = (
            on_toggle_panel,
            on_toggle_compact,
            on_refresh,
            on_settings,
            on_reset_pos,
            on_exit,
        )
        self._on_toggle_panel = on_toggle_panel
        self._menu: QMenu | None = None
        self.retranslate()
        self.activated.connect(self._on_activated)

    def retranslate(self) -> None:
        on_toggle_panel, on_toggle_compact, on_refresh, on_settings, on_reset_pos, on_exit = self._callbacks
        self.setToolTip(t("app_title"))

        menu = QMenu()
        menu.setStyleSheet(
            """
            QMenu { background: #0f172a; color: #f1f5f9; border: 1px solid #334155; padding: 4px; }
            QMenu::item { padding: 6px 18px; border-radius: 4px; }
            QMenu::item:selected { background: #334155; }
            """
        )

        act_toggle = QAction(t("tray_toggle"), menu)
        act_toggle.triggered.connect(on_toggle_panel)
        menu.addAction(act_toggle)

        act_compact = QAction(t("tray_compact"), menu)
        act_compact.triggered.connect(on_toggle_compact)
        menu.addAction(act_compact)

        act_refresh = QAction(t("tray_refresh"), menu)
        act_refresh.triggered.connect(on_refresh)
        menu.addAction(act_refresh)

        menu.addSeparator()

        act_settings = QAction(t("tray_settings"), menu)
        act_settings.triggered.connect(on_settings)
        menu.addAction(act_settings)

        act_reset = QAction(t("tray_reset_pos"), menu)
        act_reset.triggered.connect(on_reset_pos)
        menu.addAction(act_reset)

        menu.addSeparator()

        act_exit = QAction(t("tray_exit"), menu)
        act_exit.triggered.connect(on_exit)
        menu.addAction(act_exit)

        self._menu = menu
        self.setContextMenu(menu)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._on_toggle_panel()

    def update_color(self, max_pct: float | None) -> None:
        if max_pct is None:
            col = "#38bdf8"
        elif max_pct >= 90.0:
            col = "#ef4444"
        elif max_pct >= 70.0:
            col = "#f59e0b"
        else:
            col = "#22c55e"
        self.setIcon(create_mascot_icon(col))

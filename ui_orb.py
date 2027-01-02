from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from i18n import t


def status_color_for_percent(pct: Optional[float]) -> QColor:
    if pct is None:
        return QColor("#38bdf8")  # calm cyan when no percentage yet
    if pct >= 90.0:
        return QColor("#ef4444")  # red warning
    if pct >= 70.0:
        return QColor("#f59e0b")  # amber warning
    return QColor("#22c55e")      # emerald green


class FloatingOrb(QWidget):
    """Collapsed floating cute AI mascot orb with status progress ring.

    Distinguishes click (toggle expand) vs drag (reposition).
    """

    clicked = Signal()
    moved = Signal(QPoint)
    settings_requested = Signal()
    refresh_requested = Signal()

    SIZE = 58
    DRAG_THRESHOLD = 6

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._max_percent: Optional[float] = None  # always stored as used_percent (0-100) for health color
        self._show_remaining: bool = False
        self._expanded: bool = False
        self._hovered: bool = False
        self._press_global: Optional[QPoint] = None
        self._press_window: Optional[QPoint] = None
        self._dragging: bool = False
        self.setToolTip(t("orb_tooltip_default"))

    def set_status(self, max_percent: Optional[float], tooltip: str, show_remaining: bool = False) -> None:
        self._max_percent = max_percent
        self._show_remaining = show_remaining
        self.setToolTip(tooltip)
        self.update()

    def set_expanded_state(self, expanded: bool) -> None:
        self._expanded = expanded
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_window = self.pos()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_global is not None and self._press_window is not None:
            cur = event.globalPosition().toPoint()
            delta = cur - self._press_global
            if not self._dragging and (abs(delta.x()) + abs(delta.y())) >= self.DRAG_THRESHOLD:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragging:
                new_pos = self._press_window + delta
                self.move(new_pos)
                self.moved.emit(new_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            was_dragging = self._dragging
            self._press_global = None
            self._press_window = None
            self._dragging = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if not was_dragging:
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        s = float(self.SIZE)
        cx, cy = s / 2.0, s / 2.0
        ring_color = status_color_for_percent(self._max_percent)

        # Soft outer glow when hovered or expanded
        if self._hovered or self._expanded:
            glow = QRadialGradient(cx, cy, s / 2.0)
            c1 = QColor(ring_color)
            c1.setAlpha(95 if self._expanded else 65)
            c2 = QColor(ring_color)
            c2.setAlpha(0)
            glow.setColorAt(0.55, c1)
            glow.setColorAt(1.0, c2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(glow))
            p.drawEllipse(QRectF(1, 1, s - 2, s - 2))

        # Main dark glass circle
        margin = 5.0
        circle_rect = QRectF(margin, margin, s - margin * 2, s - margin * 2)
        bg = QRadialGradient(cx - 5, cy - 6, s * 0.55)
        bg.setColorAt(0.0, QColor(40, 48, 68, 240))
        bg.setColorAt(1.0, QColor(17, 22, 34, 242))
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.2))
        p.setBrush(QBrush(bg))
        p.drawEllipse(circle_rect)

        # Background track ring
        ring_rect = QRectF(margin + 1.5, margin + 1.5, s - (margin + 1.5) * 2, s - (margin + 1.5) * 2)
        track_pen = QPen(QColor(255, 255, 255, 28), 3.2)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ring_rect)

        # Foreground status progress arc (color always follows health: high used = red)
        if self._max_percent is None:
            display_pct: Optional[float] = None
            arc_pct = 100.0
        elif self._show_remaining:
            display_pct = max(0.0, min(100.0, 100.0 - self._max_percent))
            arc_pct = max(4.0, display_pct)
        else:
            display_pct = max(0.0, min(100.0, self._max_percent))
            arc_pct = max(4.0, display_pct)
        arc_pen = QPen(ring_color, 3.4)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        span = int(-round(arc_pct / 100.0 * 360.0 * 16))
        p.drawArc(ring_rect, 90 * 16, span)

        # Cute AI mascot face (little cloud-bot head + glowing eyes + tiny antenna sparkle)
        # Antenna stem + sparkle dot
        p.setPen(QPen(QColor(203, 213, 225, 210), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(int(cx), int(cy - 11), int(cx), int(cy - 16))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(ring_color))
        p.drawEllipse(QRectF(cx - 2.6, cy - 19.2, 5.2, 5.2))

        # Cute rounded bot head pill
        head_rect = QRectF(cx - 12.5, cy - 9.5, 25.0, 19.5)
        p.setPen(QPen(QColor(226, 232, 240, 180), 1.2))
        p.setBrush(QBrush(QColor(30, 41, 59, 230)))
        p.drawRoundedRect(head_rect, 8.0, 8.0)

        # Glowing eyes
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(ring_color))
        p.drawEllipse(QRectF(cx - 6.8, cy - 3.6, 4.0, 4.6))
        p.drawEllipse(QRectF(cx + 2.8, cy - 3.6, 4.0, 4.6))

        # Cute tiny smile arc
        smile_pen = QPen(QColor(226, 232, 240, 210), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(smile_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(cx - 4.5, cy + 0.5, 9.0, 5.5), 205 * 16, 130 * 16)

        # Tiny numeric badge at bottom if percentage known
        if display_pct is not None:
            p.setPen(QColor(248, 250, 252, 230))
            font = p.font()
            font.setPointSize(7)
            font.setBold(True)
            p.setFont(font)
            p.drawText(QRectF(0, s - 16.5, s, 12), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, f"{int(round(display_pct))}%")

        p.end()

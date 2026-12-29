"""Tactile analog rotary tuning knob widget (drag, scroll wheel, and fine detents)."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from sdrad.ui.theme import PALETTE


class RotaryDialWidget(QWidget):
    """Weighted tabletop-radio tuning knob emitting integer step deltas."""

    stepped = pyqtSignal(int)  # +1 / -1 per detent

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(112, 112)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag or scroll to tune frequency")

        self._angle_deg: float = -45.0
        self._dragging: bool = False
        self._last_drag_angle: float = 0.0
        self._accum_deg: float = 0.0
        self._deg_per_step: float = 14.0

    def _point_angle_deg(self, pos: QPointF) -> float:
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        return math.degrees(math.atan2(pos.y() - cy, pos.x() - cx))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._last_drag_angle = self._point_angle_deg(event.position())
            self._accum_deg = 0.0
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._dragging:
            return
        cur = self._point_angle_deg(event.position())
        delta = cur - self._last_drag_angle
        if delta > 180.0:
            delta -= 360.0
        elif delta < -180.0:
            delta += 360.0
        self._last_drag_angle = cur
        self._angle_deg = (self._angle_deg + delta) % 360.0
        self._accum_deg += delta

        steps = int(self._accum_deg / self._deg_per_step)
        if steps != 0:
            self._accum_deg -= steps * self._deg_per_step
            self.stepped.emit(steps)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            return
        steps = 1 if delta_y > 0 else -1
        self._angle_deg = (self._angle_deg + steps * self._deg_per_step) % 360.0
        self.stepped.emit(steps)
        self.update()
        event.accept()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        outer_r = min(cx, cy) - 6.0

        # Outer detent ring ticks
        for i in range(24):
            a = math.radians(i * 15.0)
            r0 = outer_r + 1.0
            r1 = outer_r + 5.0
            p.setPen(QPen(QColor("#36485e" if i % 3 == 0 else "#233040"), 1.5))
            p.drawLine(
                QPointF(cx + r0 * math.cos(a), cy + r0 * math.sin(a)),
                QPointF(cx + r1 * math.cos(a), cy + r1 * math.sin(a)),
            )

        # Machined bezel
        bezel_grad = QConicalGradient(cx, cy, 135.0)
        bezel_grad.setColorAt(0.0, QColor("#324256"))
        bezel_grad.setColorAt(0.5, QColor("#18212d"))
        bezel_grad.setColorAt(1.0, QColor("#324256"))
        p.setPen(QPen(QColor(PALETTE["border"]), 1.5))
        p.setBrush(bezel_grad)
        p.drawEllipse(QPointF(cx, cy), outer_r - 2.0, outer_r - 2.0)

        # Inner brushed dial face
        face_r = outer_r - 9.0
        face_grad = QRadialGradient(cx - 8, cy - 8, face_r * 1.4)
        face_grad.setColorAt(0.0, QColor("#293647"))
        face_grad.setColorAt(1.0, QColor("#121822"))
        p.setPen(QPen(QColor("#2c3c50"), 1.0))
        p.setBrush(face_grad)
        p.drawEllipse(QPointF(cx, cy), face_r, face_r)

        # Glowing indicator dimple
        rad = math.radians(self._angle_deg)
        dot_r = face_r - 11.0
        dx = cx + dot_r * math.cos(rad)
        dy = cy + dot_r * math.sin(rad)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(PALETTE["accent_cyan"]))
        p.drawEllipse(QPointF(dx, dy), 4.5, 4.5)

        # Center subtle label
        p.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        p.setPen(QColor(PALETTE["text_secondary"]))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "TUNE")
        p.end()

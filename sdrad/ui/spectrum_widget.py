"""Unified Radio Band Scale + 60 FPS FFT Spectrum + Phosphor Waterfall widget."""

from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from sdrad.bands import Channel
from sdrad.ui.theme import PALETTE


def _build_waterfall_lut() -> np.ndarray:
    """256x4 BGRA lookup table: deep obsidian -> navy -> cyan -> warm amber -> bright cream."""
    stops = [
        (0, (24, 17, 13)),       # #0d1118 (BGR)
        (60, (56, 32, 16)),      # #102038
        (125, (145, 92, 14)),    # #0e5c91
        (180, (248, 189, 56)),   # #38bdf8 cyan
        (225, (11, 158, 245)),   # #f59e0b amber
        (255, (215, 242, 254)),  # #fef2d7 warm cream
    ]
    lut = np.zeros((256, 4), dtype=np.uint8)
    for idx in range(len(stops) - 1):
        i0, c0 = stops[idx]
        i1, c1 = stops[idx + 1]
        span = max(1, i1 - i0)
        for v in range(i0, i1 + 1):
            t = (v - i0) / float(span)
            lut[v, 0] = int(c0[0] + t * (c1[0] - c0[0]))
            lut[v, 1] = int(c0[1] + t * (c1[1] - c0[1]))
            lut[v, 2] = int(c0[2] + t * (c1[2] - c0[2]))
            lut[v, 3] = 255
    return lut


_WF_LUT = _build_waterfall_lut()


class SpectrumWidget(QWidget):
    """Click-to-tune radio dial scale + live spectrum curve + phosphor waterfall."""

    freq_clicked = pyqtSignal(int)
    wheel_stepped = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(185)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

        self._hw_center_hz: int = 99_750_000
        self._sample_rate_hz: int = 2_048_000
        self._tune_freq_hz: int = 99_500_000
        self._bandwidth_hz: int = 200_000
        self._noise_floor_db: float = -65.0
        self._squelch_threshold_db: float = 8.0

        self._psd_db: Optional[np.ndarray] = None
        self._peak_hold_db: Optional[np.ndarray] = None
        self._visible_channels: list[Channel] = []
        self._hover_freq_hz: Optional[int] = None

        self._wf_rows = 110
        self._wf_cols = 512
        self._wf_buf = np.zeros((self._wf_rows, self._wf_cols, 4), dtype=np.uint8)
        self._wf_buf[:, :, 0] = 24
        self._wf_buf[:, :, 1] = 17
        self._wf_buf[:, :, 2] = 13
        self._wf_buf[:, :, 3] = 255

        self._db_min = -85.0
        self._db_max = -5.0

    def update_spectrum(
        self,
        psd_db: np.ndarray,
        peak_hold_db: np.ndarray,
        hw_center_hz: int,
        sample_rate_hz: int,
        tune_freq_hz: int,
        bandwidth_hz: int,
        noise_floor_db: float,
        squelch_threshold_db: float,
        visible_channels: Optional[list[Channel]] = None,
    ) -> None:
        self._psd_db = psd_db
        self._peak_hold_db = peak_hold_db
        self._hw_center_hz = int(hw_center_hz)
        self._sample_rate_hz = max(256_000, int(sample_rate_hz))
        self._tune_freq_hz = int(tune_freq_hz)
        self._bandwidth_hz = int(bandwidth_hz)
        self._noise_floor_db = float(noise_floor_db)
        self._squelch_threshold_db = float(squelch_threshold_db)
        if visible_channels is not None:
            self._visible_channels = visible_channels

        # Auto-range floor smoothly around noise floor so signals pop cleanly
        self._db_min = max(-105.0, min(-55.0, self._noise_floor_db - 12.0))
        self._db_max = self._db_min + 72.0

        # Push one row into waterfall buffer
        if len(psd_db) > 0:
            x_old = np.linspace(0.0, 1.0, len(psd_db), dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, self._wf_cols, dtype=np.float32)
            row_db = np.interp(x_new, x_old, psd_db)
            norm = np.clip((row_db - self._db_min) / max(1.0, self._db_max - self._db_min), 0.0, 1.0)
            lut_idx = (norm * 255.0).astype(np.uint8)
            self._wf_buf[1:] = self._wf_buf[:-1]
            self._wf_buf[0] = _WF_LUT[lut_idx]

        self.update()

    def _freq_to_x(self, freq_hz: float, width: float) -> float:
        f_start = self._hw_center_hz - self._sample_rate_hz * 0.5
        return ((freq_hz - f_start) / float(self._sample_rate_hz)) * width

    def _x_to_freq(self, x: float, width: float) -> int:
        f_start = self._hw_center_hz - self._sample_rate_hz * 0.5
        frac = max(0.0, min(1.0, x / max(1.0, width)))
        return int(round(f_start + frac * self._sample_rate_hz))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            clicked_hz = self._x_to_freq(event.position().x(), float(self.width()))
            self.freq_clicked.emit(clicked_hz)
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover_freq_hz = self._x_to_freq(event.position().x(), float(self.width()))
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_freq_hz = None
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy != 0:
            self.wheel_stepped.emit(1 if dy > 0 else -1)
            event.accept()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        scale_h = 28.0
        spec_h = max(72.0, (h - scale_h) * 0.52)
        wf_y = scale_h + spec_h
        wf_h = max(30.0, h - wf_y)

        # Base background
        p.fillRect(QRectF(0, 0, w, h), QColor("#0d1219"))

        # 1. Horizontal Radio Band Scale header
        p.fillRect(QRectF(0, 0, w, scale_h), QColor("#131b26"))
        p.setPen(QPen(QColor(PALETTE["border"]), 1))
        p.drawLine(QPointF(0, scale_h), QPointF(w, scale_h))

        f_start = self._hw_center_hz - self._sample_rate_hz * 0.5
        f_end = self._hw_center_hz + self._sample_rate_hz * 0.5
        tick_step = 250_000 if self._sample_rate_hz >= 1_500_000 else 100_000
        first_tick = int(np.ceil(f_start / tick_step) * tick_step)

        mono_sm = QFont("JetBrains Mono", 9)
        p.setFont(mono_sm)
        t_freq = first_tick
        while t_freq <= f_end:
            tx = self._freq_to_x(t_freq, w)
            p.setPen(QPen(QColor("#334459"), 1))
            p.drawLine(QPointF(tx, scale_h - 6), QPointF(tx, scale_h))
            # Faint vertical grid line in spectrum
            p.setPen(QPen(QColor("#182230"), 1))
            p.drawLine(QPointF(tx, scale_h), QPointF(tx, wf_y))
            p.setPen(QColor(PALETTE["text_secondary"]))
            p.drawText(QRectF(tx - 34, 3, 68, 18), Qt.AlignmentFlag.AlignCenter, f"{t_freq / 1e6:.2f}")
            t_freq += tick_step

        # 2. Waterfall image
        wf_img = QImage(
            self._wf_buf.data,
            self._wf_cols,
            self._wf_rows,
            self._wf_cols * 4,
            QImage.Format.Format_ARGB32,
        )
        p.drawImage(QRectF(0, wf_y, w, wf_h), wf_img)

        # 3. Spectrum horizontal dB grid & Squelch threshold line
        for frac in (0.25, 0.5, 0.75):
            gy = scale_h + frac * spec_h
            p.setPen(QPen(QColor("#182230"), 1))
            p.drawLine(QPointF(0, gy), QPointF(w, gy))

        # Squelch threshold line
        if self._squelch_threshold_db > 0.1:
            sq_db = self._noise_floor_db + self._squelch_threshold_db
            sq_norm = np.clip((sq_db - self._db_min) / max(1.0, self._db_max - self._db_min), 0.0, 1.0)
            sq_y = scale_h + spec_h * (1.0 - float(sq_norm))
            pen_sq = QPen(QColor(PALETTE["accent_amber"]), 1, Qt.PenStyle.DashLine)
            p.setPen(pen_sq)
            p.drawLine(QPointF(0, sq_y), QPointF(w, sq_y))

        # 4. Live FFT Spectrum curve + translucent fill
        if self._psd_db is not None and len(self._psd_db) > 4:
            pts_count = min(384, max(64, int(w)), len(self._psd_db))
            x_old = np.linspace(0.0, 1.0, len(self._psd_db), dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, pts_count, dtype=np.float32)
            vals = np.interp(x_new, x_old, self._psd_db)
            norm = np.clip((vals - self._db_min) / max(1.0, self._db_max - self._db_min), 0.0, 1.0)
            ys = scale_h + spec_h * (1.0 - norm)
            xs = x_new * w

            path = QPainterPath()
            path.moveTo(float(xs[0]), float(ys[0]))
            for i in range(1, pts_count):
                path.lineTo(float(xs[i]), float(ys[i]))

            fill_path = QPainterPath(path)
            fill_path.lineTo(w, wf_y)
            fill_path.lineTo(0, wf_y)
            fill_path.closeSubpath()

            grad = QLinearGradient(0, scale_h, 0, wf_y)
            grad.setColorAt(0.0, QColor(56, 189, 248, 95))
            grad.setColorAt(1.0, QColor(56, 189, 248, 12))
            p.fillPath(fill_path, grad)

            p.setPen(QPen(QColor(PALETTE["accent_cyan"]), 1.5))
            p.drawPath(path)

        # 5. Visible named channel markers along top of spectrum
        if self._visible_channels:
            p.setFont(QFont("JetBrains Mono", 8))
            last_label_x = -100.0
            for ch in self._visible_channels:
                if f_start <= ch.freq_hz <= f_end:
                    cx = self._freq_to_x(ch.freq_hz, w)
                    if cx - last_label_x < 54:
                        continue
                    last_label_x = cx
                    p.setPen(QPen(QColor("#f59e0b"), 1, Qt.PenStyle.DotLine))
                    p.drawLine(QPointF(cx, scale_h), QPointF(cx, scale_h + 18))
                    p.setPen(QColor("#fde68a"))
                    p.drawText(QRectF(cx - 26, scale_h + 2, 52, 14), Qt.AlignmentFlag.AlignCenter, ch.code)

        # 6. Tuned Passband Window & Glowing Tuning Needle
        tx = self._freq_to_x(self._tune_freq_hz, w)
        bw_px = max(6.0, (self._bandwidth_hz / float(self._sample_rate_hz)) * w)
        p.fillRect(QRectF(tx - bw_px / 2.0, scale_h, bw_px, h - scale_h), QColor(56, 189, 248, 38))
        p.setPen(QPen(QColor(PALETTE["accent_cyan"]), 2))
        p.drawLine(QPointF(tx, 0), QPointF(tx, h))

        # 7. Hover cursor readout
        if self._hover_freq_hz is not None:
            hx = self._freq_to_x(self._hover_freq_hz, w)
            p.setPen(QPen(QColor(234, 240, 246, 90), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(hx, scale_h), QPointF(hx, h))
            tag = f"{self._hover_freq_hz / 1e6:.4f} MHz"
            tag_x = min(w - 118, max(6.0, hx + 8))
            tag_rect = QRectF(tag_x, scale_h + 6, 110, 20)
            p.setPen(QPen(QColor(PALETTE["border"]), 1))
            p.setBrush(QColor(16, 23, 33, 225))
            p.drawRoundedRect(tag_rect, 4, 4)
            p.setFont(QFont("JetBrains Mono", 9))
            p.setPen(QColor(PALETTE["text_primary"]))
            p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)

        p.end()

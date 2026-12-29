"""Custom QPainter S-Meter widget (S1..S9+30dB bar, SNR readout, and squelch status)."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from sdrad.ui.theme import PALETTE


class SMeterWidget(QWidget):
    """Crisp segmented tabletop-radio S-Meter + SNR + Squelch badge."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(210, 102)
        self.setMaximumHeight(110)

        self._s_units: float = 0.0
        self._s_label: str = "S0"
        self._snr_db: float = 0.0
        self._squelch_open: bool = False
        self._muted: bool = False
        self._audio_rms: float = 0.0

    def set_reading(
        self,
        s_units: float,
        s_label: str,
        snr_db: float,
        squelch_open: bool,
        muted: bool = False,
        audio_rms: float = 0.0,
    ) -> None:
        self._s_units = max(0.0, min(13.0, float(s_units)))
        self._s_label = s_label
        self._snr_db = max(0.0, float(snr_db))
        self._squelch_open = bool(squelch_open)
        self._muted = bool(muted)
        self._audio_rms = max(0.0, min(1.0, float(audio_rms)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = self.width()
        h = self.height()

        # Background well
        p.setPen(QPen(QColor(PALETTE["border"]), 1))
        p.setBrush(QColor(PALETTE["bg_input"]))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)

        # Header row: S-unit readout | SNR | Squelch pill
        mono_bold = QFont("JetBrains Mono", 12, QFont.Weight.Bold)
        mono_sm = QFont("JetBrains Mono", 10)
        p.setFont(mono_bold)
        p.setPen(QColor(PALETTE["accent_cyan"]))
        p.drawText(10, 22, self._s_label)

        p.setFont(mono_sm)
        p.setPen(QColor(PALETTE["text_secondary"]))
        p.drawText(66, 22, f"SNR +{self._snr_db:4.1f} dB")

        # Squelch / Mute badge on top right
        if self._muted:
            badge_bg = QColor(PALETTE["accent_red_dim"])
            badge_fg = QColor("#fca5a5")
            badge_txt = "MUTED"
        elif self._squelch_open:
            badge_bg = QColor(PALETTE["accent_green_dim"])
            badge_fg = QColor("#86efac")
            badge_txt = "RX OPEN"
        else:
            badge_bg = QColor("#1c2533")
            badge_fg = QColor(PALETTE["text_muted"])
            badge_txt = "SQUELCH"

        badge_rect = QRectF(w - 76, 7, 66, 20)
        p.setPen(QPen(badge_fg, 1))
        p.setBrush(badge_bg)
        p.drawRoundedRect(badge_rect, 4, 4)
        p.setFont(QFont("JetBrains Mono", 8, QFont.Weight.Bold))
        p.setPen(badge_fg)
        p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)

        # Segmented S-Meter bar (18 segments spanning S0..S9+30)
        num_segs = 18
        margin_x = 10
        bar_y = 36
        bar_h = 22
        gap = 3
        total_w = w - 2 * margin_x
        seg_w = (total_w - gap * (num_segs - 1)) / num_segs
        lit_count = int(round((self._s_units / 13.0) * num_segs))

        for i in range(num_segs):
            x = margin_x + i * (seg_w + gap)
            rect = QRectF(x, bar_y, seg_w, bar_h)
            if i < lit_count:
                if i < 11:
                    col = QColor(PALETTE["accent_green"]) if self._squelch_open else QColor(PALETTE["accent_cyan"])
                elif i < 15:
                    col = QColor(PALETTE["accent_amber"])
                else:
                    col = QColor(PALETTE["accent_red"])
            else:
                col = QColor("#202b3a")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(rect, 2, 2)

        # Scale labels below bar
        p.setFont(QFont("JetBrains Mono", 8))
        p.setPen(QColor(PALETTE["text_muted"]))
        labels = [("S1", 0.08), ("S3", 0.23), ("S5", 0.38), ("S7", 0.54), ("S9", 0.69), ("+20", 0.85), ("+30", 0.96)]
        for text, frac in labels:
            tx = int(margin_x + frac * total_w) - 10
            p.drawText(tx, 72, text)

        # Mini AF (Audio Output) level bar at bottom
        af_y = 82
        af_h = 8
        p.setFont(QFont("JetBrains Mono", 7, QFont.Weight.Bold))
        p.setPen(QColor(PALETTE["text_secondary"]))
        p.drawText(margin_x, af_y + 7, "AF")
        af_bar_x = margin_x + 20
        af_bar_w = total_w - 20
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#202b3a"))
        p.drawRoundedRect(QRectF(af_bar_x, af_y, af_bar_w, af_h), 3, 3)
        af_frac = 0.0 if self._muted else min(1.0, self._audio_rms * 3.0)
        if af_frac > 0.01:
            af_col = QColor(PALETTE["accent_green"] if af_frac < 0.78 else PALETTE["accent_amber"])
            p.setBrush(af_col)
            p.drawRoundedRect(QRectF(af_bar_x, af_y, af_bar_w * af_frac, af_h), 3, 3)

        p.end()

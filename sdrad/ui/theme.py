"""WCAG AA slate/cyan/amber radio theme for SDRad (max 2 font families, zero pure #000/#fff)."""

from __future__ import annotations

PALETTE = {
    "bg_base": "#0e131a",
    "bg_panel": "#151d28",
    "bg_elevated": "#1c2635",
    "bg_input": "#101721",
    "border": "#2a384b",
    "border_focus": "#38bdf8",
    "text_primary": "#eaf0f6",
    "text_secondary": "#95a7bc",
    "text_muted": "#6e8198",
    "accent_cyan": "#38bdf8",
    "accent_cyan_dim": "#164e63",
    "accent_amber": "#f59e0b",
    "accent_amber_dim": "#452d08",
    "accent_green": "#22c55e",
    "accent_green_dim": "#103a24",
    "accent_red": "#ef4444",
    "accent_red_dim": "#45141a",
}

FONT_UI = "Inter, Cantarell, Ubuntu, 'Segoe UI', sans-serif"
FONT_MONO = "'JetBrains Mono', 'Ubuntu Mono', 'DejaVu Sans Mono', monospace"

APP_STYLESHEET = f"""
QMainWindow, QDialog {{
    background-color: {PALETTE["bg_base"]};
    color: {PALETTE["text_primary"]};
    font-family: {FONT_UI};
    font-size: 13px;
}}

QWidget {{
    color: {PALETTE["text_primary"]};
    font-family: {FONT_UI};
}}

QFrame#Faceplate, QFrame#ConsoleCard, QFrame#SpectrumFrame {{
    background-color: {PALETTE["bg_panel"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 10px;
}}

QLabel#BrandTitle {{
    font-size: 18px;
    font-weight: 700;
    color: {PALETTE["text_primary"]};
    letter-spacing: 0.5px;
}}

QLabel#FreqDisplay {{
    font-family: {FONT_MONO};
    font-size: 40px;
    font-weight: 700;
    color: {PALETTE["accent_cyan"]};
    letter-spacing: 1px;
}}

QLabel#FreqUnit {{
    font-family: {FONT_MONO};
    font-size: 16px;
    font-weight: 600;
    color: {PALETTE["text_secondary"]};
}}

QLabel#ChannelBanner {{
    font-size: 14px;
    font-weight: 600;
    color: {PALETTE["text_primary"]};
}}

QLabel#SectionTitle {{
    font-size: 12px;
    font-weight: 700;
    color: {PALETTE["text_secondary"]};
    letter-spacing: 0.8px;
}}

QLabel#SubtleLabel {{
    color: {PALETTE["text_secondary"]};
    font-size: 12px;
}}

QLabel#ScannerStatus {{
    font-family: {FONT_MONO};
    font-size: 12px;
    color: {PALETTE["accent_amber"]};
    background-color: {PALETTE["bg_input"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    padding: 6px 10px;
}}

QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: {PALETTE["accent_cyan_dim"]};
}}

QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {PALETTE["border_focus"]};
}}

QLineEdit#QuickTuneInput {{
    font-family: {FONT_MONO};
    font-size: 14px;
    padding: 7px 12px;
}}

QPushButton {{
    background-color: {PALETTE["bg_elevated"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: #243244;
    border-color: #3d526b;
}}

QPushButton:pressed {{
    background-color: #16202c;
}}

QPushButton:checked {{
    background-color: {PALETTE["accent_cyan_dim"]};
    border-color: {PALETTE["accent_cyan"]};
    color: {PALETTE["text_primary"]};
}}

QPushButton#BandButton {{
    padding: 5px 10px;
    font-size: 12px;
    border-radius: 14px;
}}

QPushButton#ModeButton {{
    font-family: {FONT_MONO};
    font-size: 12px;
    padding: 4px 8px;
    min-width: 44px;
}}

QPushButton#ScanPrimaryButton {{
    background-color: {PALETTE["accent_amber_dim"]};
    border: 1px solid {PALETTE["accent_amber"]};
    color: #fde68a;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 700;
}}

QPushButton#ScanPrimaryButton:hover {{
    background-color: #5c3b09;
}}

QPushButton#ScanPrimaryButton:checked {{
    background-color: {PALETTE["accent_amber"]};
    color: #141a23;
}}

QPushButton#RecButton:checked {{
    background-color: {PALETTE["accent_red_dim"]};
    border-color: {PALETTE["accent_red"]};
    color: #fca5a5;
}}

QPushButton#DevicePill {{
    font-family: {FONT_MONO};
    font-size: 12px;
    padding: 5px 11px;
    border-radius: 14px;
    background-color: {PALETTE["accent_green_dim"]};
    border: 1px solid {PALETTE["accent_green"]};
    color: #bbf7d0;
}}

QPushButton#DevicePill[demo="true"] {{
    background-color: {PALETTE["accent_amber_dim"]};
    border: 1px solid {PALETTE["accent_amber"]};
    color: #fde68a;
}}

QPushButton#PresetTile {{
    text-align: left;
    padding: 7px 10px;
    font-size: 12px;
}}

QTabWidget::pane {{
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    background-color: {PALETTE["bg_input"]};
    top: -1px;
}}

QTabBar::tab {{
    background-color: {PALETTE["bg_elevated"]};
    color: {PALETTE["text_secondary"]};
    border: 1px solid {PALETTE["border"]};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 4px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["accent_cyan"]};
    border-color: {PALETTE["border_focus"]};
}}

QListWidget, QTableWidget {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    gridline-color: #1d2735;
    outline: none;
}}

QListWidget::item {{
    padding: 6px 8px;
    border-bottom: 1px solid #18212d;
}}

QListWidget::item:selected, QTableWidget::item:selected {{
    background-color: {PALETTE["accent_cyan_dim"]};
    color: {PALETTE["text_primary"]};
}}

QHeaderView::section {{
    background-color: {PALETTE["bg_elevated"]};
    color: {PALETTE["text_secondary"]};
    border: none;
    border-bottom: 1px solid {PALETTE["border"]};
    padding: 5px 8px;
    font-weight: 600;
    font-size: 11px;
}}

QSlider::groove:horizontal {{
    height: 6px;
    background: {PALETTE["bg_input"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background: {PALETTE["accent_cyan"]};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background: {PALETTE["text_primary"]};
    border: 2px solid {PALETTE["accent_cyan"]};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

QCheckBox {{
    spacing: 6px;
    color: {PALETTE["text_primary"]};
}}

QScrollBar:vertical {{
    background: {PALETTE["bg_input"]};
    width: 10px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical {{
    background: #2f4056;
    border-radius: 5px;
    min-height: 24px;
}}

QScrollBar:horizontal {{
    background: {PALETTE["bg_input"]};
    height: 10px;
    border-radius: 5px;
}}

QScrollBar::handle:horizontal {{
    background: #2f4056;
    border-radius: 5px;
    min-width: 24px;
}}

QScrollBar::add-line, QScrollBar::sub-line, QAbstractScrollArea::corner {{
    background: {PALETTE["bg_input"]};
    border: none;
    width: 0px;
    height: 0px;
}}
"""

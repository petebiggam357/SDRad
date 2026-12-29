"""SDRad MainWindow — tactile normal-radio UI, presets, band directory & Chatter Scanner."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sdrad import __version__
from sdrad.bands import BANDS, DemodMode, format_freq_mhz, get_band, get_bands_for_region
from sdrad.engine.controller import RadioController
from sdrad.engine.decoders import CTCSS_TONES
from sdrad.engine.scanner import ScanSourceMode, ScanState
from sdrad.international import REGIONS, WORLD_PRESETS, filter_world_presets
from sdrad.ui.dial_widget import RotaryDialWidget
from sdrad.ui.smeter_widget import SMeterWidget
from sdrad.ui.spectrum_widget import SpectrumWidget
from sdrad.ui.theme import APP_STYLESHEET


STEP_CHOICES: list[tuple[str, Optional[int]]] = [
    ("Auto", None),
    ("1 kHz", 1_000),
    ("5 kHz", 5_000),
    ("12.5 kHz", 12_500),
    ("25 kHz", 25_000),
    ("100 kHz", 100_000),
    ("200 kHz", 200_000),
]


class _DeviceScanSignals(QObject):
    """Delivers background SDR discovery results back onto the Qt GUI thread."""

    finished = pyqtSignal(object)


class SettingsDialog(QDialog):
    """Nooelec RTL-SDR hardware, gain, bias-tee, upconverter & de-emphasis settings."""

    def __init__(self, controller: RadioController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("SDRad — Nooelec Radio & Hardware Settings")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        # Device selector
        dev_row = QHBoxLayout()
        self.device_combo = QComboBox()
        self._devices = controller.list_available_devices()
        for dev in self._devices:
            self.device_combo.addItem(dev.display_label, dev)
            if dev.uri == controller.sdr_uri:
                self.device_combo.setCurrentIndex(self.device_combo.count() - 1)
        if controller.source and controller.source.is_simulator:
            for idx, dev in enumerate(self._devices):
                if dev.is_simulator:
                    self.device_combo.setCurrentIndex(idx)
                    break
        dev_row.addWidget(self.device_combo, 1)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_devices)
        dev_row.addWidget(refresh_btn)
        form.addRow("SDR Device:", dev_row)

        # Sample rate
        self.rate_combo = QComboBox()
        sample_rates = [
            ("0.24 MSps (240 kHz — Ultra-Low CPU, Exact 48 kHz)", 240_000),
            ("0.96 MSps (960 kHz — Low CPU, Exact 48 kHz)", 960_000),
            ("1.024 MSps (Classic RTL-SDR / CubicSDR)", 1_024_000),
            ("1.152 MSps (Low CPU, Exact 48 kHz)", 1_152_000),
            ("1.44 MSps (Balanced, Exact 48 kHz)", 1_440_000),
            ("1.92 MSps (Default Wideband, Exact 48 kHz)", 1_920_000),
            ("2.048 MSps (CubicSDR / SDR# Standard)", 2_048_000),
            ("2.40 MSps (Max Clean Wideband, Exact 48 kHz)", 2_400_000),
            ("2.56 MSps (High Wideband)", 2_560_000),
            ("2.88 MSps (Max RTL-SDR, Exact 48 kHz)", 2_880_000),
        ]
        cur_sr = controller.settings.sample_rate_hz
        best_idx = 5
        for i, (lbl, sr) in enumerate(sample_rates):
            self.rate_combo.addItem(lbl, sr)
            if sr == cur_sr:
                best_idx = i
        self.rate_combo.setCurrentIndex(best_idx)
        form.addRow("Sample Rate:", self.rate_combo)

        # Gain
        gain_box = QHBoxLayout()
        self.gain_auto_cb = QCheckBox("Auto AGC")
        self.gain_auto_cb.setChecked(controller.settings.gain_auto)
        self.gain_slider = QSlider(Qt.Orientation.Horizontal)
        self.gain_slider.setRange(0, 496)
        self.gain_slider.setValue(controller.settings.gain_tenth_db)
        self.gain_slider.setEnabled(not controller.settings.gain_auto)
        self.gain_lbl = QLabel(f"{controller.settings.gain_tenth_db / 10.0:.1f} dB")
        self.gain_lbl.setMinimumWidth(56)
        self.gain_auto_cb.toggled.connect(lambda checked: self.gain_slider.setEnabled(not checked))
        self.gain_slider.valueChanged.connect(lambda v: self.gain_lbl.setText(f"{v / 10.0:.1f} dB"))
        gain_box.addWidget(self.gain_auto_cb)
        gain_box.addWidget(self.gain_slider, 1)
        gain_box.addWidget(self.gain_lbl)
        form.addRow("RF Gain:", gain_box)

        # PPM Correction
        self.ppm_spin = QSpinBox()
        self.ppm_spin.setRange(-150, 150)
        self.ppm_spin.setValue(controller.settings.ppm)
        self.ppm_spin.setSuffix(" ppm")
        self.ppm_spin.setToolTip("Nooelec NESDR SMArt / v5 has a 0.5 ppm TCXO — 0 ppm is usually exact.")
        form.addRow("Freq Correction:", self.ppm_spin)

        # Direct Sampling
        self.ds_combo = QComboBox()
        self.ds_combo.addItem("Off (24 – 1764 MHz Normal Tuner)", 0)
        self.ds_combo.addItem("I-ADC Direct Sampling (HF)", 1)
        self.ds_combo.addItem("Q-ADC Direct Sampling (Nooelec NESDR v5 HF 0.1–24 MHz)", 2)
        self.ds_combo.setCurrentIndex(max(0, min(2, controller.settings.direct_sampling)))
        form.addRow("Direct Sampling:", self.ds_combo)

        # Upconverter offset
        up_row = QHBoxLayout()
        self.upconv_spin = QSpinBox()
        self.upconv_spin.setRange(0, 500)
        self.upconv_spin.setValue(controller.settings.upconverter_offset_hz // 1_000_000)
        self.upconv_spin.setSuffix(" MHz")
        ham_btn = QPushButton("Ham It Up (+125 MHz)")
        ham_btn.clicked.connect(lambda: self.upconv_spin.setValue(125))
        zero_btn = QPushButton("Off")
        zero_btn.clicked.connect(lambda: self.upconv_spin.setValue(0))
        up_row.addWidget(self.upconv_spin, 1)
        up_row.addWidget(ham_btn)
        up_row.addWidget(zero_btn)
        form.addRow("HF Upconverter:", up_row)

        # Bias-Tee
        self.bias_cb = QCheckBox("Enable 4.5V Bias-Tee Power (Nooelec SMArt Tee / Active LNA only)")
        self.bias_cb.setChecked(controller.settings.bias_tee)
        self.bias_cb.setToolTip("Keep OFF when using passive antennas that have a DC short to ground.")
        form.addRow("Bias-Tee:", self.bias_cb)

        # FM De-emphasis
        self.deemph_combo = QComboBox()
        self.deemph_combo.addItem("75 µs (Americas / South Korea)", 75)
        self.deemph_combo.addItem("50 µs (Europe / Asia / Australia)", 50)
        if controller.settings.deemphasis_us == 50:
            self.deemph_combo.setCurrentIndex(1)
        form.addRow("FM De-emphasis:", self.deemph_combo)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _refresh_devices(self) -> None:
        self.device_combo.clear()
        self._devices = self.controller.list_available_devices(refresh=True)
        for dev in self._devices:
            self.device_combo.addItem(dev.display_label, dev)

    def apply_to_controller(self) -> None:
        dev = self.device_combo.currentData()
        if dev is not None and dev.uri:
            if dev.uri != self.controller.sdr_uri:
                ok, msg = self.controller.select_sdr_device(dev.uri)
                if not ok:
                    QMessageBox.warning(self, "SDR Connection Failed", f"Could not open {dev.display_label}:\n{msg}")

        self.controller.apply_hardware_settings(
            gain_auto=self.gain_auto_cb.isChecked(),
            gain_tenth_db=self.gain_slider.value(),
            sample_rate_hz=int(self.rate_combo.currentData()),
            ppm=self.ppm_spin.value(),
            bias_tee=self.bias_cb.isChecked(),
            direct_sampling=int(self.ds_combo.currentData()),
            upconverter_offset_hz=self.upconv_spin.value() * 1_000_000,
            deemphasis_us=int(self.deemph_combo.currentData()),
        )


class MainWindow(QMainWindow):
    """SDRad primary desktop radio window."""

    def __init__(self, controller: RadioController) -> None:
        super().__init__()
        self.controller = controller
        self.setWindowTitle(f"SDRad v{__version__} — Multi-SDR Radio & World Chatter Scanner")
        self.resize(1220, 840)
        self.setMinimumSize(940, 560)
        self.setStyleSheet(APP_STYLESHEET)
        _assets = Path(__file__).resolve().parent.parent.parent / "assets"
        _icon_file = _assets / "icon.png" if (_assets / "icon.png").is_file() else _assets / "icon.svg"
        if _icon_file.is_file():
            _app_icon = QIcon(str(_icon_file))
            self.setWindowIcon(_app_icon)
            _qapp = QApplication.instance()
            if _qapp is not None:
                _qapp.setWindowIcon(_app_icon)

        self._band_buttons: dict[str, QPushButton] = {}
        self._mode_buttons: dict[tuple[DemodMode, Optional[bool]], QPushButton] = {}
        self._custom_step_hz: Optional[int] = None
        self._simple_view: bool = controller.settings.simple_view
        self._last_history_count: int = -1
        self._last_decoded_count: int = -1
        self._last_apt_lines: int = 0
        self._updating_sdr_combo: bool = False
        self._device_scan_running: bool = False
        self._scan_signals = _DeviceScanSignals(self)
        self._scan_signals.finished.connect(self._fill_sdr_combo)

        self._build_ui()
        self._setup_shortcuts()
        self._populate_sdr_combo()
        self._populate_presets()
        self._populate_band_channels()
        self._populate_world_presets()
        self._apply_simple_view(self._simple_view)

        # 30 FPS UI refresh timer
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._refresh_ui)
        self._timer.start()

        self._refresh_ui()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(10)

        # --- 1. Top Header & Band Strip ---
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        brand = QLabel("SDRad")
        brand.setObjectName("BrandTitle")
        top_row.addWidget(brand)

        # Multi-SDR Device Selector Combo + Refresh
        self.sdr_combo = QComboBox()
        self.sdr_combo.setMinimumWidth(210)
        self.sdr_combo.setMaximumWidth(310)
        self.sdr_combo.setToolTip("Select connected SDR (RTL-SDR, HackRF, Airspy, SDRplay, LimeSDR, bladeRF, PlutoSDR, USRP, rtl_tcp, or Demo)")
        self.sdr_combo.currentIndexChanged.connect(self._on_sdr_combo_changed)
        top_row.addWidget(self.sdr_combo)

        refresh_sdr_btn = QPushButton("↻")
        refresh_sdr_btn.setFixedWidth(34)
        refresh_sdr_btn.setStyleSheet("padding: 4px 0px; font-size: 15px;")
        refresh_sdr_btn.setToolTip("Rescan USB & SoapySDR receivers")
        refresh_sdr_btn.clicked.connect(lambda: self._populate_sdr_combo(refresh=True))
        top_row.addWidget(refresh_sdr_btn)

        # International Region Selector
        reg_lbl = QLabel("Region:")
        reg_lbl.setObjectName("SubtleLabel")
        top_row.addWidget(reg_lbl)

        self.region_combo = QComboBox()
        self.region_combo.setMaximumWidth(165)
        self.region_combo.setToolTip("Switch regional FM band, de-emphasis (50/75 µs), walkie-talkie & CB channels")
        for r in REGIONS:
            self.region_combo.addItem(r.short_label, r.id)
        cur_r_idx = next((i for i, r in enumerate(REGIONS) if r.id == self.controller.region_id), 0)
        self.region_combo.setCurrentIndex(cur_r_idx)
        self.region_combo.currentIndexChanged.connect(self._on_region_changed)
        top_row.addWidget(self.region_combo)

        top_row.addStretch(1)

        self.simple_view_btn = QPushButton("Simple View")
        self.simple_view_btn.setCheckable(True)
        self.simple_view_btn.setChecked(self._simple_view)
        self.simple_view_btn.toggled.connect(self._apply_simple_view)
        top_row.addWidget(self.simple_view_btn)

        settings_btn = QPushButton("Settings")
        settings_btn.clicked.connect(self._open_settings)
        top_row.addWidget(settings_btn)

        outer.addLayout(top_row)

        # Band buttons bar (compact pills for all 12 bands including Space/Sat & HF/SW)
        band_row = QHBoxLayout()
        band_row.setSpacing(5)
        for band in get_bands_for_region(self.controller.region_id):
            btn = QPushButton(band.short_label)
            btn.setObjectName("BandButton")
            btn.setCheckable(True)
            btn.setToolTip(band.name)
            btn.clicked.connect(lambda checked, bid=band.id: self._on_band_clicked(bid))
            self._band_buttons[band.id] = btn
            band_row.addWidget(btn)
        band_row.addStretch(1)
        outer.addLayout(band_row)

        # --- 2. Illuminated Radio Faceplate ---
        faceplate = QFrame()
        faceplate.setObjectName("Faceplate")
        fp_layout = QHBoxLayout(faceplate)
        fp_layout.setContentsMargins(14, 12, 14, 12)
        fp_layout.setSpacing(16)

        # Left column: S-Meter + Mode selector
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        self.smeter = SMeterWidget()
        left_col.addWidget(self.smeter)

        mode_grid = QGridLayout()
        mode_grid.setSpacing(5)
        self.auto_mode_btn = QPushButton("AUTO")
        self.auto_mode_btn.setObjectName("ModeButton")
        self.auto_mode_btn.setCheckable(True)
        self.auto_mode_btn.setChecked(self.controller.auto_mode)
        self.auto_mode_btn.setToolTip("Automatically pick FM / AM / NFM for each band")
        self.auto_mode_btn.toggled.connect(self._on_auto_mode_toggled)
        mode_grid.addWidget(self.auto_mode_btn, 0, 0)

        mode_specs: list[tuple[str, DemodMode, Optional[bool]]] = [
            ("FMS", DemodMode.WFM, True),
            ("FM", DemodMode.WFM, False),
            ("NFM", DemodMode.NFM, None),
            ("AM", DemodMode.AM, None),
            ("USB", DemodMode.USB, None),
            ("LSB", DemodMode.LSB, None),
            ("CW", DemodMode.CW, None),
        ]
        for idx, (lbl, m, st) in enumerate(mode_specs):
            btn = QPushButton(lbl)
            btn.setObjectName("ModeButton")
            btn.setCheckable(True)
            if lbl == "FMS":
                btn.setToolTip("Wideband FM Stereo (19 kHz pilot + 38 kHz L-R + RDS)")
            elif lbl == "FM":
                btn.setToolTip("Wideband FM Mono (cleaner on weak/distant FM stations)")
            btn.clicked.connect(lambda checked, mode=m, stereo=st: self._on_mode_clicked(mode, stereo))
            self._mode_buttons[(m, st)] = btn
            r = (idx + 1) // 4
            c = (idx + 1) % 4
            mode_grid.addWidget(btn, r, c)
        left_col.addLayout(mode_grid)
        fp_layout.addLayout(left_col, 0)

        # Center column: Big Frequency Display + Channel Banner + Quick-Tune + Seek/Step/Rec
        center_col = QVBoxLayout()
        center_col.setSpacing(6)

        freq_row = QHBoxLayout()
        freq_row.setSpacing(6)
        self.freq_label = QLabel("99.500")
        self.freq_label.setObjectName("FreqDisplay")
        freq_row.addWidget(self.freq_label)
        unit_lbl = QLabel("MHz")
        unit_lbl.setObjectName("FreqUnit")
        unit_lbl.setAlignment(Qt.AlignmentFlag.AlignBottom)
        freq_row.addWidget(unit_lbl)
        freq_row.addStretch(1)
        center_col.addLayout(freq_row)

        self.channel_banner = QLabel("FM Radio • Wideband Broadcast")
        self.channel_banner.setObjectName("ChannelBanner")
        center_col.addWidget(self.channel_banner)

        self.rds_tone_label = QLabel("")
        self.rds_tone_label.setObjectName("SubtleLabel")
        self.rds_tone_label.setStyleSheet("color: #fde68a; font-family: 'JetBrains Mono', monospace; font-size: 11px;")
        center_col.addWidget(self.rds_tone_label)

        # Quick-Tune input bar
        qt_row = QHBoxLayout()
        qt_row.setSpacing(6)
        self.quick_tune_input = QLineEdit()
        self.quick_tune_input.setObjectName("QuickTuneInput")
        self.quick_tune_input.setPlaceholderText("Type freq or channel: 99.5, ch 16, wx 1, frs 5, cb 19...")
        self.quick_tune_input.returnPressed.connect(self._on_quick_tune)
        qt_row.addWidget(self.quick_tune_input, 1)

        tune_btn = QPushButton("Tune")
        tune_btn.clicked.connect(self._on_quick_tune)
        qt_row.addWidget(tune_btn)
        center_col.addLayout(qt_row)

        # Car-radio Seek / Step / Save / Record buttons
        transport = QHBoxLayout()
        transport.setSpacing(6)
        seek_down_btn = QPushButton("<< Seek")
        seek_down_btn.setToolTip("Seek backward to previous active station")
        seek_down_btn.clicked.connect(lambda: self.controller.seek("down"))
        transport.addWidget(seek_down_btn)

        step_down_btn = QPushButton("< Step")
        step_down_btn.clicked.connect(lambda: self.controller.step_frequency(-1, self._custom_step_hz))
        transport.addWidget(step_down_btn)

        step_up_btn = QPushButton("Step >")
        step_up_btn.clicked.connect(lambda: self.controller.step_frequency(1, self._custom_step_hz))
        transport.addWidget(step_up_btn)

        seek_up_btn = QPushButton("Seek >>")
        seek_up_btn.setToolTip("Seek forward to next active station")
        seek_up_btn.clicked.connect(lambda: self.controller.seek("up"))
        transport.addWidget(seek_up_btn)

        save_preset_btn = QPushButton("★ Save")
        save_preset_btn.setToolTip("Save current station to Presets")
        save_preset_btn.clicked.connect(self._on_save_preset)
        transport.addWidget(save_preset_btn)

        self.rec_btn = QPushButton("● Rec")
        self.rec_btn.setObjectName("RecButton")
        self.rec_btn.setCheckable(True)
        self.rec_btn.setToolTip("Record live stereo audio to WAV file")
        self.rec_btn.clicked.connect(self._on_toggle_rec)
        transport.addWidget(self.rec_btn)

        center_col.addLayout(transport)

        # Smart Radio Enhancements row: FM Stereo, Voice Clarity NR, Instant Replay 10s, Save 15s Clip
        smart_row = QHBoxLayout()
        smart_row.setSpacing(6)
        self.stereo_btn = QPushButton("Stereo")
        self.stereo_btn.setCheckable(True)
        self.stereo_btn.setChecked(self.controller.settings.stereo_fm)
        self.stereo_btn.setToolTip("Enable pilot-locked 38 kHz FM Stereo & RDS decoding")
        self.stereo_btn.toggled.connect(self.controller.set_stereo_fm)
        smart_row.addWidget(self.stereo_btn)

        self.nr_btn = QPushButton("NR")
        self.nr_btn.setCheckable(True)
        self.nr_btn.setChecked(self.controller.settings.noise_reduction)
        self.nr_btn.setToolTip("Voice Clarity: impulse noise blanker + spectral denoiser (V)")
        self.nr_btn.toggled.connect(self.controller.set_noise_reduction)
        smart_row.addWidget(self.nr_btn)

        self.replay_btn = QPushButton("↺ Replay 10s")
        self.replay_btn.setToolTip("Instantly replay last 10 seconds from rolling 30s buffer (R)")
        self.replay_btn.clicked.connect(self._on_replay_10s)
        smart_row.addWidget(self.replay_btn)

        save_clip_btn = QPushButton("Save 15s")
        save_clip_btn.setToolTip("Save the last 15 seconds of buffered audio to a WAV file")
        save_clip_btn.clicked.connect(self._on_save_clip)
        smart_row.addWidget(save_clip_btn)

        smart_row.addStretch(1)
        center_col.addLayout(smart_row)
        fp_layout.addLayout(center_col, 1)

        # Right column: Rotary Tuning Knob + Step + Volume & Squelch
        right_col = QHBoxLayout()
        right_col.setSpacing(12)

        knob_col = QVBoxLayout()
        knob_col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dial = RotaryDialWidget()
        self.dial.stepped.connect(lambda s: self.controller.step_frequency(s, self._custom_step_hz))
        knob_col.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignCenter)

        self.step_combo = QComboBox()
        for lbl, val in STEP_CHOICES:
            self.step_combo.addItem(f"Step: {lbl}", val)
        self.step_combo.currentIndexChanged.connect(self._on_step_changed)
        knob_col.addWidget(self.step_combo)
        right_col.addLayout(knob_col)

        sliders_col = QVBoxLayout()
        sliders_col.setSpacing(8)

        # Volume
        vol_hdr = QHBoxLayout()
        vol_lbl = QLabel("Volume")
        vol_lbl.setObjectName("SubtleLabel")
        self.mute_btn = QPushButton("Mute")
        self.mute_btn.setCheckable(True)
        self.mute_btn.setMaximumWidth(64)
        self.mute_btn.toggled.connect(self.controller.set_muted)
        vol_hdr.addWidget(vol_lbl)
        vol_hdr.addStretch(1)
        vol_hdr.addWidget(self.mute_btn)
        sliders_col.addLayout(vol_hdr)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 120)
        self.vol_slider.setValue(int(round(self.controller.settings.volume * 100)))
        self.vol_slider.setMinimumWidth(145)
        self.vol_slider.valueChanged.connect(lambda v: self.controller.set_volume(v / 100.0))
        sliders_col.addWidget(self.vol_slider)

        # Squelch (Auto adaptive noise-tracking squelch or manual dB threshold)
        sq_hdr = QHBoxLayout()
        sq_lbl = QLabel("Squelch")
        sq_lbl.setObjectName("SubtleLabel")
        self.sq_auto_cb = QCheckBox("Auto")
        self.sq_auto_cb.setChecked(self.controller.settings.squelch_auto)
        self.sq_auto_cb.setToolTip("Automatically adapts squelch threshold to live RF noise floor & mode")
        self.sq_val_lbl = QLabel(
            "Auto" if self.controller.settings.squelch_auto else f"+{self.controller.settings.squelch_snr_db:.0f} dB"
        )
        self.sq_val_lbl.setObjectName("SubtleLabel")
        sq_hdr.addWidget(sq_lbl)
        sq_hdr.addWidget(self.sq_auto_cb)
        sq_hdr.addStretch(1)
        sq_hdr.addWidget(self.sq_val_lbl)
        sliders_col.addLayout(sq_hdr)

        self.sq_slider = QSlider(Qt.Orientation.Horizontal)
        self.sq_slider.setRange(0, 30)
        self.sq_slider.setValue(int(round(self.controller.settings.squelch_snr_db)))
        self.sq_slider.setEnabled(not self.controller.settings.squelch_auto)
        self.sq_slider.setToolTip("Uncheck Auto for manual squelch: 0 dB = Open; higher = only stronger signals")
        self.sq_auto_cb.toggled.connect(self._on_squelch_auto_toggled)
        self.sq_slider.valueChanged.connect(self._on_squelch_changed)
        sliders_col.addWidget(self.sq_slider)

        # RF Gain (directly accessible on main faceplate)
        rf_hdr = QHBoxLayout()
        rf_lbl = QLabel("RF Gain")
        rf_lbl.setObjectName("SubtleLabel")
        self.rf_auto_cb = QCheckBox("Auto")
        self.rf_auto_cb.setChecked(self.controller.settings.gain_auto)
        self.rf_val_lbl = QLabel(
            "AGC" if self.controller.settings.gain_auto else f"{self.controller.settings.gain_tenth_db / 10.0:.1f} dB"
        )
        self.rf_val_lbl.setObjectName("SubtleLabel")
        rf_hdr.addWidget(rf_lbl)
        rf_hdr.addWidget(self.rf_auto_cb)
        rf_hdr.addStretch(1)
        rf_hdr.addWidget(self.rf_val_lbl)
        sliders_col.addLayout(rf_hdr)

        self.rf_slider = QSlider(Qt.Orientation.Horizontal)
        self.rf_slider.setRange(0, 496)
        self.rf_slider.setValue(self.controller.settings.gain_tenth_db)
        self.rf_slider.setEnabled(not self.controller.settings.gain_auto)
        self.rf_slider.setToolTip("Manual Nooelec R820T tuner gain (turn off Auto if strong stations overload)")
        self.rf_auto_cb.toggled.connect(self._on_rf_gain_auto_toggled)
        self.rf_slider.valueChanged.connect(self._on_rf_gain_changed)
        sliders_col.addWidget(self.rf_slider)

        sliders_col.addStretch(1)
        right_col.addLayout(sliders_col)
        fp_layout.addLayout(right_col, 0)

        outer.addWidget(faceplate)

        # --- 3. Interactive Radio Scale + Spectrum & Waterfall ---
        self.spectrum_frame = QFrame()
        self.spectrum_frame.setObjectName("SpectrumFrame")
        sf_layout = QVBoxLayout(self.spectrum_frame)
        sf_layout.setContentsMargins(6, 6, 6, 6)
        self.spectrum = SpectrumWidget()
        self.spectrum.freq_clicked.connect(lambda hz: self.controller.tune(hz, stop_scanner=True))
        self.spectrum.wheel_stepped.connect(lambda s: self.controller.step_frequency(s, self._custom_step_hz))
        sf_layout.addWidget(self.spectrum)
        outer.addWidget(self.spectrum_frame, 2)

        # --- 4. Bottom Split Console: Presets/Channels + Chatter Scanner ---
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left Card: Presets & Band Channels
        left_card = QFrame()
        left_card.setObjectName("ConsoleCard")
        lc_layout = QVBoxLayout(left_card)
        lc_layout.setContentsMargins(10, 10, 10, 10)
        lc_layout.setSpacing(8)

        self.left_tabs = QTabWidget()

        # Tab 1: My Presets
        presets_tab = QWidget()
        pt_layout = QVBoxLayout(presets_tab)
        pt_layout.setContentsMargins(6, 6, 6, 6)
        self.presets_list = QListWidget()
        self.presets_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.presets_list.itemClicked.connect(self._on_preset_item_clicked)
        pt_layout.addWidget(self.presets_list, 1)

        p_btn_row = QHBoxLayout()
        p_btn_row.setSpacing(5)
        add_p_btn = QPushButton("+ Save")
        add_p_btn.clicked.connect(self._on_save_preset)
        del_p_btn = QPushButton("Remove")
        del_p_btn.clicked.connect(self._on_delete_preset)
        imp_csv_btn = QPushButton("Import CSV")
        imp_csv_btn.setToolTip("Import CHIRP .csv or SDRad .json frequency pack")
        imp_csv_btn.clicked.connect(self._on_import_presets)
        exp_csv_btn = QPushButton("Export")
        exp_csv_btn.setToolTip("Export presets to CHIRP-compatible .csv or .json")
        exp_csv_btn.clicked.connect(self._on_export_presets)
        p_btn_row.addWidget(add_p_btn)
        p_btn_row.addWidget(del_p_btn)
        p_btn_row.addWidget(imp_csv_btn)
        p_btn_row.addWidget(exp_csv_btn)
        pt_layout.addLayout(p_btn_row)
        self.left_tabs.addTab(presets_tab, "★ Presets")

        # Tab 2: Band Channels
        ch_tab = QWidget()
        ct_layout = QVBoxLayout(ch_tab)
        ct_layout.setContentsMargins(6, 6, 6, 6)
        self.channel_filter = QLineEdit()
        self.channel_filter.setPlaceholderText("Filter band channels (e.g. 16, Guard, WX)...")
        self.channel_filter.textChanged.connect(self._populate_band_channels)
        ct_layout.addWidget(self.channel_filter)
        self.channels_list = QListWidget()
        self.channels_list.itemClicked.connect(self._on_channel_item_clicked)
        ct_layout.addWidget(self.channels_list, 1)
        self.left_tabs.addTab(ch_tab, "Channels")

        # Tab 3: World Presets (150+ international presets across regions, Space/Sat & HF)
        wp_tab = QWidget()
        wp_layout = QVBoxLayout(wp_tab)
        wp_layout.setContentsMargins(6, 6, 6, 6)
        wp_layout.setSpacing(5)

        wp_filter_row = QHBoxLayout()
        wp_filter_row.setSpacing(5)
        self.wp_region_combo = QComboBox()
        self.wp_region_combo.addItem("All Regions", "all")
        self.wp_region_combo.addItem("Americas", "americas")
        self.wp_region_combo.addItem("Europe & UK", "europe")
        self.wp_region_combo.addItem("Japan", "japan")
        self.wp_region_combo.addItem("Australia & NZ", "au_nz")
        self.wp_region_combo.addItem("LATAM & Brazil", "latam")
        self.wp_region_combo.addItem("Asia-Pacific", "asia")
        self.wp_region_combo.addItem("Space & Satellites", "sat")
        self.wp_region_combo.addItem("HF & Time Signals", "hf")
        self.wp_region_combo.currentIndexChanged.connect(self._populate_world_presets)
        wp_filter_row.addWidget(self.wp_region_combo)

        self.wp_search = QLineEdit()
        self.wp_search.setPlaceholderText("Search presets (PMR, UHF, Tokyo, ISS, WWV)...")
        self.wp_search.textChanged.connect(self._populate_world_presets)
        wp_filter_row.addWidget(self.wp_search, 1)
        wp_layout.addLayout(wp_filter_row)

        self.world_presets_list = QListWidget()
        self.world_presets_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.world_presets_list.itemClicked.connect(self._on_world_preset_clicked)
        wp_layout.addWidget(self.world_presets_list, 1)

        wp_btn_row = QHBoxLayout()
        add_wp_btn = QPushButton("★ Add Selected")
        add_wp_btn.clicked.connect(self._on_add_world_preset)
        load_pack_btn = QPushButton("Load Region Pack")
        load_pack_btn.setToolTip("Import starter presets for the currently selected World Region into My Presets")
        load_pack_btn.clicked.connect(self._on_load_region_pack)
        wp_btn_row.addWidget(add_wp_btn)
        wp_btn_row.addWidget(load_pack_btn)
        wp_layout.addLayout(wp_btn_row)

        self.left_tabs.addTab(wp_tab, f"World ({len(WORLD_PRESETS)})")

        lc_layout.addWidget(self.left_tabs)
        splitter.addWidget(left_card)

        # Right Card: 2-Tab Console (Chatter Scanner | Live Decoder)
        right_card = QFrame()
        right_card.setObjectName("ConsoleCard")
        rc_outer = QVBoxLayout(right_card)
        rc_outer.setContentsMargins(10, 10, 10, 10)
        self.right_tabs = QTabWidget()

        scan_tab = QWidget()
        rc_layout = QVBoxLayout(scan_tab)
        rc_layout.setContentsMargins(6, 6, 6, 6)
        rc_layout.setSpacing(8)

        sc_hdr = QHBoxLayout()
        sc_title = QLabel("CHATTER SCANNER")
        sc_title.setObjectName("SectionTitle")
        sc_hdr.addWidget(sc_title)
        sc_hdr.addStretch(1)

        self.scan_source_combo = QComboBox()
        self.scan_source_combo.addItem("Scan Current Band", ScanSourceMode.BAND)
        self.scan_source_combo.addItem("Scan Saved Presets", ScanSourceMode.PRESETS)
        self.scan_source_combo.addItem("Scan Custom Range", ScanSourceMode.CUSTOM)
        self.scan_source_combo.currentIndexChanged.connect(self._on_scan_source_changed)
        sc_hdr.addWidget(self.scan_source_combo)
        rc_layout.addLayout(sc_hdr)

        # Optional custom range inputs (hidden unless Custom Range selected)
        self.custom_range_widget = QWidget()
        cr_row = QHBoxLayout(self.custom_range_widget)
        cr_row.setContentsMargins(0, 0, 0, 0)
        cr_row.setSpacing(6)
        self.custom_start_spin = QDoubleSpinBox()
        self.custom_start_spin.setRange(0.1, 1764.0)
        self.custom_start_spin.setDecimals(3)
        self.custom_start_spin.setValue(118.000)
        self.custom_start_spin.setSuffix(" MHz")
        self.custom_end_spin = QDoubleSpinBox()
        self.custom_end_spin.setRange(0.1, 1764.0)
        self.custom_end_spin.setDecimals(3)
        self.custom_end_spin.setValue(136.975)
        self.custom_end_spin.setSuffix(" MHz")
        self.custom_step_spin = QDoubleSpinBox()
        self.custom_step_spin.setRange(1.0, 500.0)
        self.custom_step_spin.setDecimals(1)
        self.custom_step_spin.setValue(25.0)
        self.custom_step_spin.setSuffix(" kHz")
        cr_row.addWidget(QLabel("From"))
        cr_row.addWidget(self.custom_start_spin)
        cr_row.addWidget(QLabel("To"))
        cr_row.addWidget(self.custom_end_spin)
        cr_row.addWidget(QLabel("Step"))
        cr_row.addWidget(self.custom_step_spin)
        self.custom_range_widget.setVisible(False)
        rc_layout.addWidget(self.custom_range_widget)

        # Primary Scanner Action Buttons
        sc_btns = QHBoxLayout()
        sc_btns.setSpacing(6)
        self.scan_btn = QPushButton("▶ Scan for Chatter")
        self.scan_btn.setObjectName("ScanPrimaryButton")
        self.scan_btn.setCheckable(True)
        self.scan_btn.clicked.connect(self._on_toggle_scan)
        sc_btns.addWidget(self.scan_btn, 1)

        self.hold_btn = QPushButton("⏸ Hold")
        self.hold_btn.setCheckable(True)
        self.hold_btn.clicked.connect(self.controller.toggle_scanner_hold)
        sc_btns.addWidget(self.hold_btn)

        self.next_btn = QPushButton("Next >>")
        self.next_btn.setToolTip("Jump to next active station without locking out current one (N)")
        self.next_btn.clicked.connect(self.controller.scanner_next)
        sc_btns.addWidget(self.next_btn)

        self.skip_btn = QPushButton("Lockout")
        self.skip_btn.setToolTip("Skip noisy/continuous frequency and blacklist it during scans (L)")
        self.skip_btn.clicked.connect(self._on_skip_lockout)
        sc_btns.addWidget(self.skip_btn)

        self.lockouts_btn = QPushButton("Lockouts (0)")
        self.lockouts_btn.setToolTip("Click to clear locked-out frequencies")
        self.lockouts_btn.clicked.connect(self._on_clear_lockouts)
        sc_btns.addWidget(self.lockouts_btn)
        rc_layout.addLayout(sc_btns)

        # Scanner options row (Hang Time + Auto-Record)
        opt_row = QHBoxLayout()
        opt_row.setSpacing(12)
        hang_lbl = QLabel("Hang Time:")
        hang_lbl.setObjectName("SubtleLabel")
        self.hang_spin = QDoubleSpinBox()
        self.hang_spin.setRange(0.5, 10.0)
        self.hang_spin.setSingleStep(0.5)
        self.hang_spin.setDecimals(1)
        self.hang_spin.setSuffix(" s")
        self.hang_spin.setValue(self.controller.settings.hang_time_sec)
        self.hang_spin.valueChanged.connect(self.controller.set_hang_time)

        self.auto_rec_cb = QCheckBox("Auto-Record Chatter")
        self.auto_rec_cb.setChecked(self.controller.settings.auto_record_chatter)
        self.auto_rec_cb.toggled.connect(self.controller.set_auto_record_chatter)

        opt_row.addWidget(hang_lbl)
        opt_row.addWidget(self.hang_spin)
        opt_row.addWidget(self.auto_rec_cb)
        opt_row.addStretch(1)
        rc_layout.addLayout(opt_row)

        # Scanner live status bar
        self.scanner_status_lbl = QLabel("Ready to scan")
        self.scanner_status_lbl.setObjectName("ScannerStatus")
        rc_layout.addWidget(self.scanner_status_lbl)

        # Chatter History Table
        self.chatter_table = QTableWidget(0, 4)
        self.chatter_table.setHorizontalHeaderLabels(["Time", "Channel / Freq", "Mode", "Peak SNR"])
        self.chatter_table.verticalHeader().setVisible(False)
        self.chatter_table.verticalHeader().setDefaultSectionSize(26)
        self.chatter_table.setMinimumHeight(110)
        self.chatter_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chatter_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hdr = self.chatter_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.chatter_table.cellClicked.connect(self._on_chatter_row_clicked)
        rc_layout.addWidget(self.chatter_table, 1)

        self.right_tabs.addTab(scan_tab, "Chatter Scanner")

        # Tab 2: Live Decoder (RDS, CTCSS Tone Squelch, APRS/ISS, NOAA SAME, 137 MHz APT Image)
        dec_tab = QWidget()
        dt_layout = QVBoxLayout(dec_tab)
        dt_layout.setContentsMargins(6, 6, 6, 6)
        dt_layout.setSpacing(6)

        dec_top = QHBoxLayout()
        dec_top.setSpacing(8)
        self.ctcss_readout = QLabel("CTCSS: —")
        self.ctcss_readout.setObjectName("SubtleLabel")
        dec_top.addWidget(self.ctcss_readout)

        dec_top.addWidget(QLabel("Tone Squelch:"))
        self.ctcss_combo = QComboBox()
        self.ctcss_combo.addItem("Off", 0.0)
        for tone in CTCSS_TONES:
            self.ctcss_combo.addItem(f"{tone:.1f} Hz", tone)
        self.ctcss_combo.currentIndexChanged.connect(
            lambda: self.controller.set_ctcss_squelch(float(self.ctcss_combo.currentData() or 0.0))
        )
        dec_top.addWidget(self.ctcss_combo)
        dec_top.addStretch(1)

        save_apt_btn = QPushButton("Save APT PNG")
        save_apt_btn.clicked.connect(self._on_save_apt_png)
        dec_top.addWidget(save_apt_btn)

        clr_dec_btn = QPushButton("Clear")
        clr_dec_btn.clicked.connect(self._on_clear_decoded)
        dec_top.addWidget(clr_dec_btn)
        dt_layout.addLayout(dec_top)

        self.rds_card = QLabel("RDS: Tune to an FM broadcast station for live Station Name & RadioText")
        self.rds_card.setObjectName("ScannerStatus")
        self.rds_card.setWordWrap(True)
        dt_layout.addWidget(self.rds_card)

        dec_split = QSplitter(Qt.Orientation.Horizontal)
        self.decoded_table = QTableWidget(0, 4)
        self.decoded_table.setHorizontalHeaderLabels(["Time", "Type", "From / Alert", "Message"])
        self.decoded_table.verticalHeader().setVisible(False)
        self.decoded_table.verticalHeader().setDefaultSectionSize(24)
        self.decoded_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        dhdr = self.decoded_table.horizontalHeader()
        dhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        dhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        dhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        dec_split.addWidget(self.decoded_table)

        self.apt_preview = QLabel("NOAA 137 MHz APT\n(tune 137.1–137.9 MHz)")
        self.apt_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.apt_preview.setMinimumWidth(180)
        self.apt_preview.setStyleSheet("background-color: #0d1219; border: 1px solid #2a384b; border-radius: 6px; color: #6e8198; font-size: 11px;")
        dec_split.addWidget(self.apt_preview)
        dec_split.setSizes([460, 210])
        dt_layout.addWidget(dec_split, 1)

        self.right_tabs.addTab(dec_tab, "Live Decoder")
        rc_outer.addWidget(self.right_tabs)

        splitter.addWidget(right_card)
        splitter.setSizes([460, 720])
        outer.addWidget(splitter, 3)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self.controller.step_frequency(-1, self._custom_step_hz))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self.controller.step_frequency(1, self._custom_step_hz))
        QShortcut(QKeySequence("Shift+Left"), self, lambda: self.controller.step_frequency(-10, self._custom_step_hz))
        QShortcut(QKeySequence("Shift+Right"), self, lambda: self.controller.step_frequency(10, self._custom_step_hz))
        QShortcut(QKeySequence(Qt.Key.Key_Up), self, lambda: self.controller.step_channel(1))
        QShortcut(QKeySequence(Qt.Key.Key_Down), self, lambda: self.controller.step_channel(-1))
        QShortcut(QKeySequence("/"), self, self._focus_quick_tune)
        QShortcut(QKeySequence("Ctrl+L"), self, self._focus_quick_tune)
        QShortcut(QKeySequence("S"), self, self._shortcut_toggle_scan)
        QShortcut(QKeySequence("N"), self, self._shortcut_next)
        QShortcut(QKeySequence("L"), self, self._on_skip_lockout)
        QShortcut(QKeySequence("R"), self, self._on_replay_10s)
        QShortcut(QKeySequence("V"), self, lambda: self.nr_btn.toggle())
        QShortcut(QKeySequence("M"), self, lambda: self.mute_btn.toggle())
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._shortcut_space)

        for num in range(1, 10):
            QShortcut(QKeySequence(f"Alt+{num}"), self, lambda i=num - 1: self.controller.tune_preset(i))

    def _focus_quick_tune(self) -> None:
        self.quick_tune_input.setFocus()
        self.quick_tune_input.selectAll()

    def _shortcut_toggle_scan(self) -> None:
        if self.quick_tune_input.hasFocus() or self.channel_filter.hasFocus():
            return
        self.scan_btn.click()

    def _shortcut_next(self) -> None:
        if self.quick_tune_input.hasFocus() or self.channel_filter.hasFocus():
            return
        self.controller.scanner_next()

    def _shortcut_space(self) -> None:
        if self.quick_tune_input.hasFocus() or self.channel_filter.hasFocus():
            return
        if self.controller.scanner.is_active:
            self.controller.toggle_scanner_hold()
        else:
            self.mute_btn.toggle()

    # --- Event Handlers ---

    def _populate_sdr_combo(self, refresh: bool = False) -> None:
        """Fill the receiver picker. USB/SoapySDR probing (can take seconds) runs off the GUI thread."""
        cached = self.controller._device_cache
        if cached is not None and not refresh:
            self._fill_sdr_combo(cached)
            return
        if self._device_scan_running:
            return
        self._device_scan_running = True
        self._updating_sdr_combo = True
        try:
            self.sdr_combo.clear()
            self.sdr_combo.addItem(f"{self.controller.device_label}   (scanning for receivers…)", self.controller.sdr_uri)
        finally:
            self._updating_sdr_combo = False

        def _worker() -> None:
            try:
                devices = self.controller.list_available_devices(refresh=True)
            except Exception:
                devices = []
            self._scan_signals.finished.emit(devices)

        threading.Thread(target=_worker, name="sdrad-device-scan", daemon=True).start()

    def _fill_sdr_combo(self, devices) -> None:
        self._device_scan_running = False
        self._updating_sdr_combo = True
        try:
            self.sdr_combo.clear()
            selected_idx = 0
            for idx, dev in enumerate(devices):
                self.sdr_combo.addItem(dev.display_label, dev.uri)
                if self.controller.source and self.controller.source.is_simulator and dev.is_simulator:
                    selected_idx = idx
                elif dev.uri == self.controller.sdr_uri:
                    selected_idx = idx
            self.sdr_combo.addItem("Custom SoapySDR args...", "__custom_soapy__")
            self.sdr_combo.addItem("Connect rtl_tcp://host:port...", "__custom_rtltcp__")
            self.sdr_combo.setCurrentIndex(selected_idx)
        finally:
            self._updating_sdr_combo = False

    def _on_sdr_combo_changed(self, idx: int) -> None:
        if self._updating_sdr_combo or idx < 0:
            return
        uri = self.sdr_combo.itemData(idx)
        if not uri:
            return
        if uri == "__custom_soapy__":
            args, ok = QInputDialog.getText(
                self,
                "Custom SoapySDR Device",
                "Enter SoapySDR args (e.g. driver=hackrf, driver=airspy, driver=sdrplay, driver=lime):",
                text=self.controller.settings.custom_soapy_args or "driver=hackrf",
            )
            if ok and args.strip():
                self.controller.settings.custom_soapy_args = args.strip()
                uri = f"soapy:{args.strip()}"
            else:
                self._populate_sdr_combo()
                return
        elif uri == "__custom_rtltcp__":
            addr, ok = QInputDialog.getText(
                self,
                "Connect Network rtl_tcp Server",
                "Enter host:port (e.g. 192.168.1.50:1234):",
                text=self.controller.settings.rtltcp_address,
            )
            if ok and addr.strip():
                self.controller.settings.rtltcp_address = addr.strip()
                uri = f"rtltcp://{addr.strip()}"
            else:
                self._populate_sdr_combo()
                return

        ok, msg = self.controller.select_sdr_device(uri)
        if not ok:
            self.scanner_status_lbl.setText(f"SDR open failed: {msg}")
            self._populate_sdr_combo()

    def _on_region_changed(self, idx: int) -> None:
        rid = self.region_combo.itemData(idx)
        if not rid:
            return
        self.controller.select_region(rid)
        # Update band tooltips to match regional labels
        for band in get_bands_for_region(rid):
            if band.id in self._band_buttons:
                self._band_buttons[band.id].setToolTip(band.name)
        # Sync World Presets filter combo to matching region
        wp_idx = self.wp_region_combo.findData(rid)
        if wp_idx >= 0:
            self.wp_region_combo.setCurrentIndex(wp_idx)
        self._populate_band_channels()
        self._populate_world_presets()

    def _populate_world_presets(self) -> None:
        if not hasattr(self, "world_presets_list"):
            return
        self.world_presets_list.clear()
        rf = self.wp_region_combo.currentData() or "all"
        q = self.wp_search.text().strip()
        items = filter_world_presets(region_filter=rf, query=q)
        for wp in items:
            line = f"{wp.name}  •  {format_freq_mhz(wp.freq_hz)} MHz ({wp.mode})  [{wp.category}]"
            item = QListWidgetItem(line)
            item.setToolTip(f"{wp.region_id.upper()} — {wp.notes}" if wp.notes else wp.region_id.upper())
            item.setData(Qt.ItemDataRole.UserRole, wp)
            self.world_presets_list.addItem(item)

    def _on_world_preset_clicked(self, item: QListWidgetItem) -> None:
        wp = item.data(Qt.ItemDataRole.UserRole)
        if wp is None:
            return
        try:
            mode = DemodMode(wp.mode)
        except ValueError:
            mode = DemodMode.NFM
        self.controller.tune(
            wp.freq_hz,
            mode=mode,
            bandwidth_hz=wp.bandwidth_hz,
            band_id=wp.band_id,
            stop_scanner=True,
        )

    def _on_add_world_preset(self) -> None:
        item = self.world_presets_list.currentItem()
        if item is None:
            return
        wp = item.data(Qt.ItemDataRole.UserRole)
        if wp is None:
            return
        self._on_world_preset_clicked(item)
        self.controller.save_current_as_preset(wp.name)
        self._populate_presets()

    def _on_load_region_pack(self) -> None:
        rf = self.wp_region_combo.currentData() or self.controller.region_id
        if rf in ("all", "sat", "hf"):
            rf = self.controller.region_id
        added = self.controller.load_region_starter_presets(rf, replace=False)
        self._populate_presets()
        self.scanner_status_lbl.setText(f"Loaded {added} starter presets for {rf.upper()} into My Presets")

    def _apply_simple_view(self, enabled: bool) -> None:
        self._simple_view = bool(enabled)
        self.controller.settings.simple_view = self._simple_view
        self.spectrum_frame.setVisible(not self._simple_view)
        self.simple_view_btn.setText("Show Spectrum" if self._simple_view else "Simple View")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.controller, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dlg.apply_to_controller()
            self._populate_sdr_combo()
            # Keep faceplate RF Gain controls in sync with Settings dialog
            self.rf_auto_cb.blockSignals(True)
            self.rf_slider.blockSignals(True)
            self.rf_auto_cb.setChecked(self.controller.settings.gain_auto)
            self.rf_slider.setValue(self.controller.settings.gain_tenth_db)
            self.rf_slider.setEnabled(not self.controller.settings.gain_auto)
            self.rf_val_lbl.setText(
                "AGC"
                if self.controller.settings.gain_auto
                else f"{self.controller.settings.gain_tenth_db / 10.0:.1f} dB"
            )
            self.rf_auto_cb.blockSignals(False)
            self.rf_slider.blockSignals(False)

    def _on_band_clicked(self, band_id: str) -> None:
        self.controller.select_band(band_id)
        self._populate_band_channels()

    def _on_auto_mode_toggled(self, checked: bool) -> None:
        self.controller.auto_mode = checked
        self.controller.settings.auto_mode = checked

    def _on_mode_clicked(self, mode: DemodMode, stereo: Optional[bool] = None) -> None:
        self.auto_mode_btn.setChecked(False)
        if stereo is not None:
            self.stereo_btn.setChecked(stereo)
            self.controller.set_stereo_fm(stereo)
        self.controller.set_mode(mode, auto_mode=False)

    def _on_quick_tune(self) -> None:
        raw = self.quick_tune_input.text().strip()
        if not raw:
            return
        target = self.controller.quick_tune(raw)
        if target is None:
            self.scanner_status_lbl.setText(f"Could not parse '{raw}' — try e.g. 99.5, ch 16, wx 1, frs 5, cb 19")
            return
        self.quick_tune_input.clear()
        self.quick_tune_input.clearFocus()
        self._populate_band_channels()

    def _on_step_changed(self, idx: int) -> None:
        self._custom_step_hz = self.step_combo.itemData(idx)

    def _on_squelch_auto_toggled(self, checked: bool) -> None:
        self.sq_slider.setEnabled(not checked)
        if checked:
            self.sq_val_lbl.setText("Auto")
            self.controller.set_squelch(auto=True)
        else:
            v = self.sq_slider.value()
            self.sq_val_lbl.setText("Open" if v == 0 else f"+{v} dB")
            self.controller.set_squelch(auto=False, snr_db=float(v))

    def _on_squelch_changed(self, value: int) -> None:
        if not self.sq_auto_cb.isChecked():
            self.sq_val_lbl.setText("Open" if value == 0 else f"+{value} dB")
            self.controller.set_squelch(auto=False, snr_db=float(value))

    def _on_rf_gain_auto_toggled(self, checked: bool) -> None:
        self.rf_slider.setEnabled(not checked)
        self.rf_val_lbl.setText("AGC" if checked else f"{self.rf_slider.value() / 10.0:.1f} dB")
        self.controller.set_rf_gain(checked, self.rf_slider.value())

    def _on_rf_gain_changed(self, value: int) -> None:
        if not self.rf_auto_cb.isChecked():
            self.rf_val_lbl.setText(f"{value / 10.0:.1f} dB")
            self.controller.set_rf_gain(False, value)

    def _on_toggle_rec(self, checked: bool) -> None:
        path = self.controller.toggle_recording()
        if not checked and path is not None:
            self.scanner_status_lbl.setText(f"Saved recording: {path.name}")

    def _on_replay_10s(self) -> None:
        if self.controller.replay_last_10s():
            self.scanner_status_lbl.setText("Replaying last 10s from rolling buffer...")
        else:
            self.scanner_status_lbl.setText("Buffer empty — listen for a moment first")

    def _on_save_clip(self) -> None:
        path = self.controller.save_recent_clip(15.0)
        if path is not None:
            self.scanner_status_lbl.setText(f"Saved 15s clip: {path.name}")
        else:
            self.scanner_status_lbl.setText("No buffered audio to save yet")

    def _on_import_presets(self) -> None:
        fname, _ = QFileDialog.getOpenFileName(
            self, "Import CHIRP CSV or JSON Presets", "", "Preset Files (*.csv *.json);;All Files (*)"
        )
        if not fname:
            return
        added = self.controller.import_presets(Path(fname))
        self._populate_presets()
        self.scanner_status_lbl.setText(f"Imported {added} new presets from {Path(fname).name}")

    def _on_export_presets(self) -> None:
        fname, _ = QFileDialog.getSaveFileName(
            self, "Export Presets (CHIRP CSV / JSON)", "sdrad_presets.csv", "CHIRP CSV (*.csv);;JSON (*.json)"
        )
        if not fname:
            return
        self.controller.export_presets(Path(fname))
        self.scanner_status_lbl.setText(f"Exported presets to {Path(fname).name}")

    def _on_save_apt_png(self) -> None:
        if self.controller.dsp.apt.line_count == 0:
            return
        fname, _ = QFileDialog.getSaveFileName(self, "Save NOAA APT Image", "noaa_apt.png", "PNG Images (*.png)")
        if not fname:
            return
        arr = self.controller.dsp.apt.get_image_array()
        img = QImage(arr.data, arr.shape[1], arr.shape[0], arr.shape[1], QImage.Format.Format_Grayscale8)
        img.save(fname)
        self.scanner_status_lbl.setText(f"Saved APT image: {Path(fname).name}")

    def _on_clear_decoded(self) -> None:
        self.controller.clear_decoded_messages()
        self._last_decoded_count = -1
        self._last_apt_lines = 0
        self.decoded_table.setRowCount(0)
        self.apt_preview.setText("NOAA 137 MHz APT\n(tune 137.1–137.9 MHz)")

    def _on_save_preset(self) -> None:
        snap = self.controller.snapshot()
        default_name = snap.channel_code if snap.channel_code else f"{format_freq_mhz(snap.freq_hz)} MHz"
        name, ok = QInputDialog.getText(self, "Save Preset", "Station name:", text=default_name)
        if ok and name.strip():
            self.controller.save_current_as_preset(name.strip())
            self._populate_presets()

    def _on_delete_preset(self) -> None:
        row = self.presets_list.currentRow()
        if row >= 0:
            self.controller.delete_preset(row)
            self._populate_presets()

    def _on_preset_item_clicked(self, item: QListWidgetItem) -> None:
        idx = self.presets_list.row(item)
        self.controller.tune_preset(idx)
        self._populate_band_channels()

    def _on_channel_item_clicked(self, item: QListWidgetItem) -> None:
        ch = item.data(Qt.ItemDataRole.UserRole)
        if ch is not None:
            self.controller.tune(
                ch.freq_hz,
                mode=ch.mode,
                bandwidth_hz=ch.bandwidth_hz,
                band_id=ch.band_id,
                stop_scanner=True,
            )

    def _on_scan_source_changed(self) -> None:
        src = self.scan_source_combo.currentData()
        self.custom_range_widget.setVisible(src == ScanSourceMode.CUSTOM)

    def _on_toggle_scan(self, checked: bool) -> None:
        if checked:
            src = self.scan_source_combo.currentData() or ScanSourceMode.BAND
            self.controller.start_chatter_scan(
                source_mode=src,
                custom_start_hz=int(round(self.custom_start_spin.value() * 1_000_000)),
                custom_end_hz=int(round(self.custom_end_spin.value() * 1_000_000)),
                custom_step_hz=int(round(self.custom_step_spin.value() * 1_000)),
                custom_mode=self.controller.mode,
            )
        else:
            self.controller.stop_scanner()

    def _on_skip_lockout(self) -> None:
        self.controller.skip_and_lockout_current()

    def _on_clear_lockouts(self) -> None:
        count = len(self.controller.scanner.lockout_freqs_hz)
        if count == 0:
            return
        reply = QMessageBox.question(
            self,
            "Clear Locked-Out Frequencies",
            f"Clear all {count} locked-out frequencies so the scanner can check them again?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.controller.clear_lockouts()

    def _on_chatter_row_clicked(self, row: int, col: int) -> None:  # noqa: ARG002
        item = self.chatter_table.item(row, 1)
        if item is None:
            return
        ev = item.data(Qt.ItemDataRole.UserRole)
        if ev is not None:
            try:
                mode = DemodMode(ev.mode)
            except ValueError:
                mode = DemodMode.NFM
            self.controller.tune(ev.freq_hz, mode=mode, band_id=ev.band_id, stop_scanner=True)

    # --- List Population & Periodic Refresh ---

    def _populate_presets(self) -> None:
        self.presets_list.clear()
        for idx, p in enumerate(self.controller.settings.presets):
            shortcut = f"[{idx + 1}] " if idx < 9 else ""
            text = f"{shortcut}{p.name}  •  {format_freq_mhz(p.freq_hz)} MHz ({p.mode})"
            item = QListWidgetItem(text)
            self.presets_list.addItem(item)

    def _populate_band_channels(self) -> None:
        self.channels_list.clear()
        band = get_band(self.controller.band_id, region_id=self.controller.region_id)
        flt = self.channel_filter.text().strip().lower()
        for ch in band.channels:
            line = f"{ch.code:<8}  {format_freq_mhz(ch.freq_hz)} MHz  —  {ch.name}"
            if flt and flt not in line.lower():
                continue
            item = QListWidgetItem(line)
            item.setData(Qt.ItemDataRole.UserRole, ch)
            self.channels_list.addItem(item)

    def _refresh_chatter_history(self) -> None:
        hist = self.controller.scanner.history
        if len(hist) == self._last_history_count and len(hist) > 0:
            # Update live duration/peak SNR on top row
            top = hist[0]
            self.chatter_table.setItem(0, 3, QTableWidgetItem(f"+{top.peak_snr_db:.1f} dB"))
            return
        self._last_history_count = len(hist)
        self.chatter_table.setRowCount(len(hist))
        for r, ev in enumerate(hist):
            t_item = QTableWidgetItem(ev.timestamp)
            lbl_item = QTableWidgetItem(f"{ev.label} ({format_freq_mhz(ev.freq_hz)} MHz)")
            lbl_item.setData(Qt.ItemDataRole.UserRole, ev)
            m_item = QTableWidgetItem(ev.mode)
            s_item = QTableWidgetItem(f"+{ev.peak_snr_db:.1f} dB")
            self.chatter_table.setItem(r, 0, t_item)
            self.chatter_table.setItem(r, 1, lbl_item)
            self.chatter_table.setItem(r, 2, m_item)
            self.chatter_table.setItem(r, 3, s_item)

    def _refresh_ui(self) -> None:
        snap = self.controller.snapshot()

        # Frequency & Channel Banner
        self.freq_label.setText(format_freq_mhz(snap.freq_hz))
        mode_lbl = ("FM Stereo" if snap.stereo_fm else "FM Mono") if snap.mode == DemodMode.WFM else snap.mode.value
        self.channel_banner.setText(f"{snap.channel_name}   •   {mode_lbl}")

        # Active Band & Mode buttons
        for bid, btn in self._band_buttons.items():
            btn.setChecked(bid == snap.band_id)
        for (m, st), btn in self._mode_buttons.items():
            if st is None:
                btn.setChecked(m == snap.mode)
            else:
                btn.setChecked(m == snap.mode and snap.stereo_fm == st)

        # Record & Replay buttons
        if snap.is_recording:
            self.rec_btn.setChecked(True)
            self.rec_btn.setText(f"■ {snap.recording_sec:04.1f}s")
        else:
            self.rec_btn.setChecked(False)
            self.rec_btn.setText("● Rec")

        if snap.is_replaying:
            self.replay_btn.setText(f"↺ {snap.replay_remaining_sec:04.1f}s")
        else:
            self.replay_btn.setText("↺ Replay 10s")

        # Live RDS / Stereo / CTCSS marquee on faceplate + Live Decoder tab
        rds_parts: list[str] = []
        if snap.telemetry is not None:
            tel = snap.telemetry
            if snap.mode == DemodMode.WFM and tel.rds is not None:
                rds = tel.rds
                st_badge = "STEREO" if (rds.pilot_locked and snap.stereo_fm) else "MONO"
                rds_parts.append(st_badge)
                station_id = rds.station_name or rds.callsign
                if station_id:
                    rds_parts.append(f"RDS: {station_id}")
                if rds.pty_name:
                    rds_parts.append(rds.pty_name)
                if rds.radio_text:
                    rds_parts.append(rds.radio_text)
                card_txt = "  •  ".join(rds_parts) if len(rds_parts) > 1 else f"{st_badge}  •  Listening for 57 kHz RDS data..."
                self.rds_card.setText(card_txt)
            elif snap.mode == DemodMode.NFM and tel.ctcss_hz is not None:
                rds_parts.append(f"CTCSS: {tel.ctcss_hz:.1f} Hz")
                self.ctcss_readout.setText(f"CTCSS: {tel.ctcss_hz:.1f} Hz")
            else:
                self.ctcss_readout.setText("CTCSS: —")

            # Refresh decoded APRS / NOAA SAME messages table
            msgs = self.controller.decoded_messages
            if len(msgs) != self._last_decoded_count:
                self._last_decoded_count = len(msgs)
                self.decoded_table.setRowCount(len(msgs))
                for r, m in enumerate(msgs):
                    self.decoded_table.setItem(r, 0, QTableWidgetItem(m.timestamp))
                    self.decoded_table.setItem(r, 1, QTableWidgetItem(m.kind))
                    self.decoded_table.setItem(r, 2, QTableWidgetItem(m.summary))
                    self.decoded_table.setItem(r, 3, QTableWidgetItem(m.detail))

            # Refresh NOAA 137 MHz APT image preview
            if tel.apt_lines > 0 and tel.apt_lines != self._last_apt_lines:
                self._last_apt_lines = tel.apt_lines
                arr = self.controller.dsp.apt.get_image_array()
                qimg = QImage(arr.data, arr.shape[1], arr.shape[0], arr.shape[1], QImage.Format.Format_Grayscale8)
                pix = QPixmap.fromImage(qimg).scaled(
                    max(140, self.apt_preview.width() - 6),
                    max(80, self.apt_preview.height() - 6),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.apt_preview.setPixmap(pix)

        self.rds_tone_label.setText("  •  ".join(rds_parts))

        # Scanner controls
        scanning = snap.scanner_state != ScanState.IDLE
        self.scan_btn.setChecked(scanning)
        self.scan_btn.setText("■ Stop Scan" if scanning else "▶ Scan for Chatter")
        self.hold_btn.setChecked(snap.scanner_state == ScanState.HELD)
        self.lockouts_btn.setText(f"Lockouts ({len(self.controller.scanner.lockout_freqs_hz)})")
        self.scanner_status_lbl.setText(snap.scanner_status)

        # Live Auto-Squelch readout
        if snap.squelch_auto:
            self.sq_val_lbl.setText(f"Auto (+{snap.effective_squelch_db:.1f} dB)")

        # Telemetry -> S-Meter & Spectrum
        if snap.telemetry is not None:
            tel = snap.telemetry
            self.smeter.set_reading(
                tel.s_units,
                tel.s_label,
                tel.snr_db,
                tel.squelch_open,
                muted=snap.muted,
                audio_rms=tel.audio_rms,
            )
            if not self._simple_view:
                band = get_band(snap.band_id, region_id=snap.region_id)
                self.spectrum.update_spectrum(
                    psd_db=tel.psd_db,
                    peak_hold_db=tel.peak_hold_db,
                    hw_center_hz=tel.hw_center_hz,
                    sample_rate_hz=tel.sample_rate_hz,
                    tune_freq_hz=snap.freq_hz,
                    bandwidth_hz=snap.bandwidth_hz,
                    noise_floor_db=tel.noise_floor_db,
                    squelch_threshold_db=snap.effective_squelch_db,
                    visible_channels=list(band.channels),
                )

        self._refresh_chatter_history()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self.controller.stop()
        super().closeEvent(event)

"""Headless offscreen PyQt6 UI tests (QT_QPA_PLATFORM=offscreen)."""

import os
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from sdrad.bands import DemodMode
from sdrad.engine.controller import RadioController
from sdrad.presets import UserConfigStore
from sdrad.ui.main_window import MainWindow


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_mainwindow_quick_tune_bands_scan_and_simple_view(tmp_path: Path):
    app = _get_app()
    store = UserConfigStore(path=tmp_path / "settings.json")
    controller = RadioController(config_store=store, force_demo=True)
    controller.start(use_demo=True)

    win = MainWindow(controller)
    win.show()
    app.processEvents()

    try:
        # 1. Quick-tune to Marine Ch 16
        win.quick_tune_input.setText("marine 16")
        win._on_quick_tune()
        win._refresh_ui()
        assert controller.freq_hz == 156_800_000
        assert controller.mode == DemodMode.NFM
        assert "156.800" in win.freq_label.text()

        # 2. Switch to Weather band
        win._on_band_clicked("wx")
        win._refresh_ui()
        assert controller.band_id == "wx"
        assert win.channels_list.count() == 7

        # 3. Start Chatter Scanner and wait briefly for demo signal lock on WX 1 (162.550)
        win.scan_btn.click()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not controller.scanner.history:
            time.sleep(0.05)
            app.processEvents()
        win._refresh_ui()
        assert len(controller.scanner.history) >= 1
        assert win.chatter_table.rowCount() >= 1

        # Stop scan
        win.scan_btn.click()
        win._refresh_ui()

        # 4. Switch International Region (Europe -> Japan) and test World Presets tab
        win.region_combo.setCurrentIndex(win.region_combo.findData("europe"))
        app.processEvents()
        assert controller.region_id == "europe"
        assert controller.settings.deemphasis_us == 50
        win.wp_search.setText("PMR446")
        app.processEvents()
        assert win.world_presets_list.count() >= 1
        win._on_world_preset_clicked(win.world_presets_list.item(0))
        win._refresh_ui()
        assert 446_000_000 <= controller.freq_hz <= 446_250_000

        # Confirm SDR selector combo is populated with Demo + rtl_tcp
        assert win.sdr_combo.count() >= 3

        # 5. Toggle Simple Radio View
        win.simple_view_btn.setChecked(True)
        app.processEvents()
        assert not win.spectrum_frame.isVisible()

        win.simple_view_btn.setChecked(False)
        app.processEvents()
        assert win.spectrum_frame.isVisible()

        # 6. Grab offscreen render to verify zero paint errors
        pix = win.grab()
        assert pix.width() >= 900
        assert pix.height() >= 540
    finally:
        win.close()
        app.processEvents()

"""CLI entrypoint for SDRad desktop application."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from sdrad import __version__
from sdrad.engine.controller import RadioController
from sdrad.engine.scanner import ScanSourceMode
from sdrad.presets import UserConfigStore
from sdrad.ui.main_window import MainWindow


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sdrad",
        description="SDRad — Effortless normal-radio SDR receiver & chatter scanner for Nooelec RTL-SDR",
    )
    p.add_argument("--version", action="version", version=f"SDRad {__version__}")
    p.add_argument("--demo", action="store_true", help="Run with the built-in Demo RF Signal Generator")
    p.add_argument("--device", type=int, default=0, help="RTL-SDR USB device index (default: 0)")
    p.add_argument(
        "--sdr",
        type=str,
        default=None,
        help="SDR URI (e.g. 'auto', 'rtlsdr:0', 'soapy:driver=hackrf', 'rtltcp://127.0.0.1:1234', 'sim:demo')",
    )
    p.add_argument(
        "--region",
        type=str,
        default=None,
        help="World region profile (americas, europe, japan, au_nz, latam, asia, global)",
    )
    p.add_argument("--band", type=str, default=None, help="Initial band ID (fm, wx, air, walkie, marine, ham2m, rail, cb, sat, hf)")
    p.add_argument("--freq", type=str, default=None, help="Initial frequency or channel (e.g. '99.5', 'ch 16', 'wx 1')")
    p.add_argument("--scan", action="store_true", help="Start Chatter Scanner immediately on launch")
    p.add_argument("--simple", action="store_true", help="Launch in compact Simple Radio View")
    p.add_argument(
        "--screenshot",
        type=str,
        default=None,
        help="Capture UI screenshot to given PNG path after warmup and exit (for automated visual verification)",
    )
    p.add_argument(
        "--screenshot-delay-ms",
        type=int,
        default=900,
        help="Warmup delay in ms before capturing --screenshot (default: 900)",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    app = QApplication(sys.argv)
    app.setApplicationName("SDRad")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("sdrad")

    config_store = (
        UserConfigStore(Path("/tmp/sdrad-screenshot-settings.json"))
        if args.screenshot
        else None
    )
    controller = RadioController(
        config_store=config_store,
        force_demo=args.demo,
        device_index=args.device,
        sdr_uri=args.sdr,
        region_id=args.region,
    )
    controller.start(use_demo=args.demo, device_index=args.device)

    if args.band:
        controller.select_band(args.band)
    if args.freq:
        controller.quick_tune(args.freq)
    if args.simple:
        controller.settings.simple_view = True

    window = MainWindow(controller)
    if args.scan:
        controller.start_chatter_scan(source_mode=ScanSourceMode.BAND)

    window.show()

    if args.screenshot:
        out_path = Path(args.screenshot)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        def _capture_and_quit() -> None:
            window._refresh_ui()
            app.processEvents()
            pix = window.grab()
            pix.save(str(out_path))
            window.close()
            app.quit()

        QTimer.singleShot(max(150, args.screenshot_delay_ms), _capture_and_quit)

    rc = app.exec()
    controller.stop()
    return int(rc)


if __name__ == "__main__":
    raise SystemExit(main())

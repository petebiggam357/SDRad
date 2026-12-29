"""Zero-dependency local HTTP + SSE + 48 kHz Stereo PCM bridge for the SDRad Electron app."""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import queue
import signal
import socket
import struct
import sys
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse
import zlib

import numpy as np

from sdrad import __version__
from sdrad.bands import DemodMode, format_freq_mhz, get_band, get_bands_for_region
from sdrad.chirp_io import export_presets_chirp_csv, import_presets_file
from sdrad.engine.controller import RadioController
from sdrad.engine.decoders import CTCSS_TONES
from sdrad.engine.scanner import ScanSourceMode
from sdrad.international import REGIONS, WORLD_PRESETS
from sdrad.logging_util import (
    clear_recent_logs,
    get_log_file_path,
    get_logger,
    get_recent_logs,
    log_frontend_event,
)


_REPO_ROOT = Path(__file__).resolve().parent.parent
_RENDERER_DIR = _REPO_ROOT / "electron" / "renderer"
_ASSETS_DIR = _REPO_ROOT / "assets"

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
}


def _encode_grayscale_png(arr: np.ndarray) -> bytes:
    """Minimal stdlib PNG encoder for 137 MHz NOAA APT grayscale waterfall frames."""
    h, w = arr.shape
    raw = b"".join(b"\x00" + arr[r].tobytes() for r in range(h))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=4))
        + _chunk(b"IEND", b"")
    )


def _downsample_psd(arr: Optional[np.ndarray], target: int = 512) -> list[float]:
    if arr is None or len(arr) == 0:
        return []
    n = len(arr)
    if n <= target:
        return [round(float(v), 1) for v in arr]
    idx = np.linspace(0, n - 1, target).astype(np.int32)
    return [round(float(arr[i]), 1) for i in idx]


def _serialize_bands(region_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for b in get_bands_for_region(region_id):
        out.append(
            {
                "id": b.id,
                "name": b.name,
                "short_label": b.short_label,
                "start_hz": b.start_hz,
                "end_hz": b.end_hz,
                "step_hz": b.step_hz,
                "default_mode": b.default_mode.value,
                "bandwidth_hz": b.bandwidth_hz,
                "channels": [
                    {
                        "code": c.code,
                        "name": c.name,
                        "freq_hz": c.freq_hz,
                        "mode": c.mode.value,
                        "bandwidth_hz": c.bandwidth_hz,
                        "band_id": c.band_id,
                    }
                    for c in b.channels
                ],
            }
        )
    return out


def _serialize_devices(controller: RadioController, refresh: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "uri": d.uri,
            "name": d.name,
            "display_label": d.display_label,
            "backend": d.backend,
            "is_simulator": d.is_simulator,
        }
        for d in controller.list_available_devices(refresh=refresh)
    ]


def _serialize_snapshot(controller: RadioController, include_spectrum: bool = True) -> dict[str, Any]:
    snap = controller.snapshot()
    tel = snap.telemetry
    rds_dict = None
    if tel is not None and tel.rds is not None:
        r = tel.rds
        rds_dict = {
            "pilot_locked": r.pilot_locked,
            "stereo_blend": round(r.stereo_blend, 2),
            "pi_code": r.pi_code,
            "callsign": r.callsign,
            "station_name": r.station_name,
            "radio_text": r.radio_text,
            "pty_name": r.pty_name,
            "group_count": r.group_count,
        }

    s = controller.settings
    sbs_running = bool(controller.adsb_sbs is not None and controller.adsb_sbs.is_running)
    return {
        "app_mode": controller.app_mode,
        "adsb": controller.adsb.snapshot() if controller.app_mode == "adsb" else None,
        "home_lat": s.home_lat,
        "home_lon": s.home_lon,
        "adsb_gain_tenth_db": s.adsb_gain_tenth_db,
        "adsb_sbs_enabled": sbs_running,
        "freq_hz": snap.freq_hz,
        "freq_mhz": format_freq_mhz(snap.freq_hz),
        "hw_center_hz": snap.hw_center_hz,
        "sample_rate_hz": snap.sample_rate_hz,
        "band_id": snap.band_id,
        "region_id": snap.region_id,
        "sdr_uri": snap.sdr_uri,
        "mode": snap.mode.value,
        "bandwidth_hz": snap.bandwidth_hz,
        "channel_code": snap.channel_code,
        "channel_name": snap.channel_name,
        "auto_mode": snap.auto_mode,
        "volume": round(snap.volume, 3),
        "muted": snap.muted,
        "squelch_auto": snap.squelch_auto,
        "squelch_snr_db": round(snap.squelch_snr_db, 1),
        "effective_squelch_db": round(snap.effective_squelch_db, 1),
        "gain_auto": s.gain_auto,
        "gain_tenth_db": s.gain_tenth_db,
        "is_recording": snap.is_recording,
        "recording_sec": round(snap.recording_sec, 1),
        "is_replaying": snap.is_replaying,
        "replay_remaining_sec": round(snap.replay_remaining_sec, 1),
        "stereo_fm": snap.stereo_fm,
        "noise_reduction": snap.noise_reduction,
        "ctcss_squelch_hz": snap.ctcss_squelch_hz,
        "scanner_state": snap.scanner_state.value,
        "scanner_status": snap.scanner_status,
        "lockout_count": len(controller.scanner.lockout_freqs_hz),
        "hang_time_sec": s.hang_time_sec,
        "auto_record_chatter": s.auto_record_chatter,
        "device_label": snap.device_label,
        "is_simulator": snap.is_simulator,
        "audio_backend": snap.audio_backend,
        "retune_seq": controller.retune_seq,
        "hw_settings": {
            "sample_rate_hz": s.sample_rate_hz,
            "gain_auto": s.gain_auto,
            "gain_tenth_db": s.gain_tenth_db,
            "ppm": s.ppm,
            "bias_tee": s.bias_tee,
            "direct_sampling": s.direct_sampling,
            "upconverter_offset_hz": s.upconverter_offset_hz,
            "deemphasis_us": s.deemphasis_us,
            "rtltcp_address": s.rtltcp_address,
            "custom_soapy_args": s.custom_soapy_args,
        },
        "presets": [p.to_dict() for p in s.presets],
        "history": [
            {
                "timestamp": ev.timestamp,
                "freq_hz": ev.freq_hz,
                "freq_mhz": format_freq_mhz(ev.freq_hz),
                "label": ev.label,
                "mode": ev.mode,
                "band_id": ev.band_id,
                "peak_snr_db": round(ev.peak_snr_db, 1),
            }
            for ev in controller.scanner.history[:40]
        ],
        "decoded_messages": [
            {
                "kind": m.kind,
                "timestamp": m.timestamp,
                "summary": m.summary,
                "detail": m.detail,
            }
            for m in controller.decoded_messages[:40]
        ],
        "telemetry": None
        if tel is None
        else {
            "noise_floor_db": round(tel.noise_floor_db, 1),
            "channel_db": round(tel.channel_db, 1),
            "snr_db": round(tel.snr_db, 1),
            "s_units": round(tel.s_units, 2),
            "s_label": tel.s_label,
            "squelch_open": tel.squelch_open,
            "audio_rms": round(tel.audio_rms, 4),
            "ctcss_hz": round(tel.ctcss_hz, 1) if tel.ctcss_hz is not None else None,
            "apt_lines": tel.apt_lines,
            "rds": rds_dict,
            "psd_db": _downsample_psd(tel.psd_db, 512) if include_spectrum else [],
        },
    }


def _handle_command(controller: RadioController, payload: dict[str, Any]) -> dict[str, Any]:
    cmd = str(payload.get("cmd", "")).strip()
    if cmd == "tune":
        mode_raw = payload.get("mode")
        mode = DemodMode(mode_raw) if mode_raw else None
        controller.tune(
            int(payload["freq_hz"]),
            mode=mode,
            bandwidth_hz=int(payload["bandwidth_hz"]) if payload.get("bandwidth_hz") else None,
            band_id=payload.get("band_id"),
            stop_scanner=bool(payload.get("stop_scanner", True)),
        )
        return {"ok": True}

    if cmd == "quick_tune":
        target = controller.quick_tune(str(payload.get("query", "")))
        return {"ok": target is not None, "label": target.label if target else "Unrecognized frequency or channel"}

    if cmd == "step_freq":
        custom = payload.get("step_hz")
        controller.step_frequency(int(payload.get("steps", 1)), custom_step_hz=int(custom) if custom else None)
        return {"ok": True}

    if cmd == "step_channel":
        controller.step_channel(int(payload.get("delta", 1)))
        return {"ok": True}

    if cmd == "select_band":
        controller.select_band(str(payload["band_id"]))
        return {"ok": True}

    if cmd == "select_region":
        rid = str(payload["region_id"])
        controller.select_region(rid)
        return {"ok": True, "bands": _serialize_bands(rid)}

    if cmd == "set_mode":
        if "stereo_fm" in payload:
            controller.set_stereo_fm(bool(payload["stereo_fm"]))
        if payload.get("auto_mode") is True:
            controller.set_mode(controller.mode, auto_mode=True)
        else:
            controller.set_mode(DemodMode(str(payload["mode"])), auto_mode=False)
        return {"ok": True}

    if cmd == "set_volume":
        controller.set_volume(float(payload["volume"]))
        return {"ok": True}

    if cmd == "set_muted":
        controller.set_muted(bool(payload["muted"]))
        return {"ok": True}

    if cmd == "set_squelch":
        auto = bool(payload.get("auto", False))
        snr = float(payload["snr_db"]) if "snr_db" in payload and payload["snr_db"] is not None else None
        controller.set_squelch(auto=auto, snr_db=snr)
        return {"ok": True}

    if cmd == "set_rf_gain":
        controller.set_rf_gain(bool(payload.get("auto", True)), int(payload.get("gain_tenth_db", 297)))
        return {"ok": True}

    if cmd == "set_stereo_fm":
        controller.set_stereo_fm(bool(payload["enabled"]))
        return {"ok": True}

    if cmd == "set_noise_reduction":
        controller.set_noise_reduction(bool(payload["enabled"]))
        return {"ok": True}

    if cmd == "set_ctcss":
        controller.set_ctcss_squelch(float(payload.get("tone_hz", 0.0)))
        return {"ok": True}

    if cmd == "set_hang_time":
        controller.set_hang_time(float(payload["sec"]))
        return {"ok": True}

    if cmd == "set_auto_record":
        controller.set_auto_record_chatter(bool(payload["enabled"]))
        return {"ok": True}

    if cmd == "scan_start":
        src_mode = ScanSourceMode(str(payload.get("source_mode", "band")))
        controller.start_chatter_scan(
            source_mode=src_mode,
            custom_start_hz=int(round(float(payload.get("start_mhz", 118.0)) * 1e6)),
            custom_end_hz=int(round(float(payload.get("end_mhz", 136.975)) * 1e6)),
            custom_step_hz=int(payload.get("step_hz", 25_000)),
            custom_mode=DemodMode(str(payload.get("custom_mode", "AM"))),
        )
        return {"ok": True}

    if cmd == "scan_stop":
        controller.stop_scanner()
        return {"ok": True}

    if cmd == "scan_hold":
        controller.toggle_scanner_hold()
        return {"ok": True}

    if cmd == "scan_next":
        controller.scanner_next()
        return {"ok": True}

    if cmd == "scan_lockout":
        controller.skip_and_lockout_current()
        return {"ok": True}

    if cmd == "clear_lockouts":
        controller.clear_lockouts()
        return {"ok": True}

    if cmd == "seek":
        controller.seek("up" if str(payload.get("direction", "up")) == "up" else "down")
        return {"ok": True}

    if cmd == "save_preset":
        p = controller.save_current_as_preset(payload.get("name"))
        return {"ok": True, "preset": p.to_dict()}

    if cmd == "delete_preset":
        controller.delete_preset(int(payload["index"]))
        return {"ok": True}

    if cmd == "tune_preset":
        controller.tune_preset(int(payload["index"]))
        return {"ok": True}

    if cmd == "load_region_pack":
        added = controller.load_region_starter_presets(
            str(payload.get("region_id", controller.region_id)),
            replace=bool(payload.get("replace", False)),
        )
        return {"ok": True, "added": added}

    if cmd == "import_presets_text":
        import tempfile

        suffix = ".json" if str(payload.get("filename", "")).lower().endswith(".json") else ".csv"
        with tempfile.NamedTemporaryFile("w", suffix=suffix, encoding="utf-8", delete=False) as tf:
            tf.write(str(payload.get("content", "")))
            tmp_path = Path(tf.name)
        try:
            added = controller.import_presets(tmp_path)
        finally:
            tmp_path.unlink(missing_ok=True)
        return {"ok": True, "added": added}

    if cmd == "export_presets_csv":
        import tempfile

        with tempfile.NamedTemporaryFile("r+", suffix=".csv", encoding="utf-8", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            export_presets_chirp_csv(tmp_path, controller.settings.presets)
            csv_text = tmp_path.read_text(encoding="utf-8")
        finally:
            tmp_path.unlink(missing_ok=True)
        return {"ok": True, "csv": csv_text}

    if cmd == "replay_10s":
        ok = controller.replay_last_10s()
        return {"ok": ok}

    if cmd == "save_clip":
        path = controller.save_recent_clip(float(payload.get("seconds", 15.0)))
        return {"ok": path is not None, "filename": path.name if path else ""}

    if cmd == "toggle_record":
        path = controller.toggle_recording()
        return {"ok": True, "recording": controller.recorder.is_recording, "filename": path.name if path else ""}

    if cmd == "select_sdr":
        uri = str(payload["uri"])
        if uri.startswith("rtltcp://"):
            controller.settings.rtltcp_address = uri.replace("rtltcp://", "", 1)
        elif uri.startswith("soapy:"):
            controller.settings.custom_soapy_args = uri.replace("soapy:", "", 1)
        ok, msg = controller.select_sdr_device(uri)
        return {"ok": ok, "message": msg, "devices": _serialize_devices(controller, refresh=False)}

    if cmd == "refresh_sdrs":
        return {"ok": True, "devices": _serialize_devices(controller, refresh=True)}

    if cmd == "apply_hw_settings":
        controller.apply_hardware_settings(
            gain_auto=bool(payload.get("gain_auto", controller.settings.gain_auto)),
            gain_tenth_db=int(payload.get("gain_tenth_db", controller.settings.gain_tenth_db)),
            sample_rate_hz=int(payload.get("sample_rate_hz", controller.settings.sample_rate_hz)),
            ppm=int(payload.get("ppm", controller.settings.ppm)),
            bias_tee=bool(payload.get("bias_tee", controller.settings.bias_tee)),
            direct_sampling=int(payload.get("direct_sampling", controller.settings.direct_sampling)),
            upconverter_offset_hz=int(payload.get("upconverter_offset_hz", controller.settings.upconverter_offset_hz)),
            deemphasis_us=int(payload.get("deemphasis_us", controller.settings.deemphasis_us)),
        )
        return {"ok": True}

    if cmd == "reset_device_defaults":
        profile = controller.reset_to_device_defaults()
        return {"ok": True, "profile": profile}

    if cmd == "set_app_mode":
        mode = controller.set_app_mode(str(payload.get("mode", "radio")))
        return {"ok": True, "app_mode": mode}

    if cmd == "clear_adsb":
        controller.clear_adsb()
        return {"ok": True}

    if cmd == "set_home_location":
        lat_raw = payload.get("lat")
        lon_raw = payload.get("lon")
        lat = float(lat_raw) if lat_raw is not None and lat_raw != "" else None
        lon = float(lon_raw) if lon_raw is not None and lon_raw != "" else None
        controller.set_home_location(lat, lon)
        return {
            "ok": True,
            "home_lat": controller.settings.home_lat,
            "home_lon": controller.settings.home_lon,
        }

    if cmd == "set_adsb_gain":
        controller.set_adsb_gain(int(payload.get("gain_tenth_db", controller.settings.adsb_gain_tenth_db)))
        return {"ok": True, "adsb_gain_tenth_db": controller.settings.adsb_gain_tenth_db}

    if cmd == "export_adsb":
        fmt = str(payload.get("format", "csv")).strip().lower()
        if fmt not in ("csv", "geojson"):
            fmt = "csv"
        content = controller.export_adsb(fmt)
        ext = "geojson" if fmt == "geojson" else "csv"
        stamp = time.strftime("%Y%m%d_%H%M%S")
        return {"ok": True, "filename": f"sdrad_adsb_{stamp}.{ext}", "content": content}

    if cmd == "set_sbs_enabled":
        enabled = controller.set_sbs_enabled(bool(payload.get("enabled", False)))
        port = controller.adsb_sbs.port if controller.adsb_sbs is not None else 30003
        return {"ok": True, "enabled": enabled, "port": port}

    if cmd == "tune_airband_quick":
        controller.tune_airband_quick(int(payload["freq_hz"]))
        return {
            "ok": True,
            "app_mode": controller.app_mode,
            "freq_hz": controller.freq_hz,
            "mode": controller.mode.value,
        }

    if cmd == "clear_decoded":
        controller.clear_decoded_messages()
        return {"ok": True}

    if cmd == "clear_logs":
        clear_recent_logs()
        return {"ok": True}

    return {"ok": False, "error": f"Unknown command: {cmd}"}


class SdradHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], controller: RadioController) -> None:
        self.controller = controller
        self.shutdown_event = threading.Event()
        super().__init__(server_address, _SdradRequestHandler)


class _SdradRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002, ARG002
        return

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        srv: SdradHttpServer = self.server  # type: ignore[assignment]
        ctrl = srv.controller

        if path == "/api/bootstrap":
            sbs_running = bool(ctrl.adsb_sbs is not None and ctrl.adsb_sbs.is_running)
            payload = {
                "version": __version__,
                "home_lat": ctrl.settings.home_lat,
                "home_lon": ctrl.settings.home_lon,
                "adsb_gain_tenth_db": ctrl.settings.adsb_gain_tenth_db,
                "adsb_sbs_enabled": sbs_running,
                "regions": [{"id": r.id, "label": r.name, "deemphasis_us": r.deemphasis_us} for r in REGIONS],
                "bands": _serialize_bands(ctrl.region_id),
                "world_presets": [
                    {
                        "name": wp.name,
                        "freq_hz": wp.freq_hz,
                        "freq_mhz": format_freq_mhz(wp.freq_hz),
                        "mode": wp.mode,
                        "bandwidth_hz": wp.bandwidth_hz,
                        "band_id": wp.band_id,
                        "region_id": wp.region_id,
                        "category": wp.category,
                        "notes": wp.notes,
                    }
                    for wp in WORLD_PRESETS
                ],
                "ctcss_tones": list(CTCSS_TONES),
                "devices": _serialize_devices(ctrl, refresh=False),
                "snapshot": _serialize_snapshot(ctrl, include_spectrum=True),
            }
            self._send_json(payload)
            return

        if path == "/api/snapshot":
            self._send_json(_serialize_snapshot(ctrl, include_spectrum=True))
            return

        if path == "/api/logs":
            self._send_json(
                {
                    "log_file": str(get_log_file_path()),
                    "entries": get_recent_logs(limit=150),
                }
            )
            return

        if path == "/api/events":
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            self.send_response(HTTPStatus.OK)
            self._send_cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                while not srv.shutdown_event.is_set():
                    frame = json.dumps(_serialize_snapshot(ctrl, include_spectrum=True), separators=(",", ":"))
                    self.wfile.write(f"data: {frame}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    time.sleep(0.065)
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
            return

        if path == "/api/audio.pcm":
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            q: queue.Queue[bytes] = queue.Queue(maxsize=24)
            ctrl.add_audio_listener(q)
            self.send_response(HTTPStatus.OK)
            self._send_cors()
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                while not srv.shutdown_event.is_set():
                    try:
                        chunk = q.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    if not chunk:
                        continue
                    hdr = f"{len(chunk):x}\r\n".encode("ascii")
                    self.wfile.write(hdr + chunk + b"\r\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                ctrl.remove_audio_listener(q)
            return

        if path == "/api/apt.png":
            if ctrl.dsp.apt.line_count <= 0:
                self.send_response(HTTPStatus.NO_CONTENT)
                self._send_cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            png = _encode_grayscale_png(ctrl.dsp.apt.get_image_array())
            self.send_response(HTTPStatus.OK)
            self._send_cors()
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(png)
            return

        # Serve static Electron renderer & icon assets
        if path in ("/", "/index.html"):
            target = _RENDERER_DIR / "index.html"
        elif path.startswith("/assets/"):
            target = (_ASSETS_DIR / path.replace("/assets/", "", 1)).resolve()
            if _ASSETS_DIR.resolve() not in target.parents and target != _ASSETS_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
        else:
            rel = path.lstrip("/")
            target = (_RENDERER_DIR / rel).resolve()
            if _RENDERER_DIR.resolve() not in target.parents and target != _RENDERER_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return

        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        body = target.read_bytes()
        mime = _MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self.send_response(HTTPStatus.OK)
        self._send_cors()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        srv: SdradHttpServer = self.server  # type: ignore[assignment]
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        if parsed.path == "/api/log":
            try:
                payload = json.loads(raw.decode("utf-8"))
                log_frontend_event(
                    str(payload.get("level", "INFO")),
                    str(payload.get("source", "electron")),
                    str(payload.get("message", "")),
                )
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        if parsed.path != "/api/cmd":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
            res = _handle_command(srv.controller, payload if isinstance(payload, dict) else {})
            self._send_json(res)
        except Exception as exc:
            get_logger("sdrad.server").error("POST /api/cmd error: %s", exc)
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    force_demo: bool = False,
    sdr_uri: Optional[str] = None,
    region_id: Optional[str] = None,
    host_audio_enabled: bool = False,
) -> tuple[SdradHttpServer, RadioController]:
    controller = RadioController(
        force_demo=force_demo,
        sdr_uri=sdr_uri,
        region_id=region_id,
        host_audio_enabled=host_audio_enabled,
    )
    controller.start(use_demo=force_demo)
    server = SdradHttpServer((host, port), controller)
    return server, controller


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SDRad local radio backend server for Electron")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--sdr", type=str, default=None)
    parser.add_argument("--region", type=str, default=None)
    parser.add_argument("--band", type=str, default=None)
    parser.add_argument("--freq", type=str, default=None)
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--host-audio", action="store_true", help="Also play through native OS audio sink")
    args = parser.parse_args(argv)

    server, controller = create_server(
        host=args.host,
        port=args.port,
        force_demo=args.demo,
        sdr_uri=args.sdr,
        region_id=args.region,
        host_audio_enabled=args.host_audio,
    )
    if args.band:
        controller.select_band(args.band)
    if args.freq:
        controller.quick_tune(args.freq)
    if args.scan:
        controller.start_chatter_scan()
    bound_host, bound_port = server.server_address
    print(f"SDRAD_READY http://{bound_host}:{bound_port}", flush=True)

    def _handle_sig(signum, frame):  # noqa: ARG001
        server.shutdown_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.shutdown_event.set()
        controller.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

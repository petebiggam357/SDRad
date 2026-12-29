"""Tests for the Electron cross-platform app package & Python HTTP/SSE/PCM radio server."""

import json
from pathlib import Path
import threading
import urllib.request

from sdrad.server import create_server


REPO_ROOT = Path(__file__).resolve().parent.parent


def test_electron_app_manifest_launchers_and_renderer_assets():
    pkg_path = REPO_ROOT / "electron" / "package.json"
    assert pkg_path.is_file()
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    assert pkg["version"] == "0.0.1-alpha"
    assert pkg["main"] == "main.js"
    assert "linux" in pkg["build"] and "win" in pkg["build"] and "mac" in pkg["build"]

    for rel in (
        "electron/main.js",
        "electron/preload.js",
        "electron/renderer/index.html",
        "electron/renderer/styles.css",
        "electron/renderer/app.js",
        "sdrad-electron",
        "sdrad-electron.bat",
        "sdrad-launcher.bat",
    ):
        assert (REPO_ROOT / rel).is_file(), f"Missing {rel}"

    css = (REPO_ROOT / "electron" / "renderer" / "styles.css").read_text(encoding="utf-8")
    assert "transition: all" not in css
    assert "prefers-reduced-motion" in css


def test_electron_radio_server_bootstrap_cmd_sse_and_pcm_stream():
    server, controller = create_server(host="127.0.0.1", port=0, force_demo=True, host_audio_enabled=False)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    t.start()
    try:
        # 1. Static HTML renderer served cleanly
        with urllib.request.urlopen(f"{base}/index.html", timeout=3.0) as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "SDRad" in html
            assert "sqAutoCb" in html
            assert "hfWarnBanner" in html
            assert "resetHwDefaultsBtn" in html

        # 2. Bootstrap payload
        with urllib.request.urlopen(f"{base}/api/bootstrap", timeout=3.0) as resp:
            boot = json.loads(resp.read().decode("utf-8"))
            assert boot["version"] == "0.0.1-alpha"
            assert len(boot["regions"]) == 7
            assert len(boot["world_presets"]) >= 200
            assert boot["snapshot"]["squelch_auto"] is True

        # 3. Command RPC: quick_tune + toggle auto-squelch
        def _post_cmd(payload: dict) -> dict:
            req = urllib.request.Request(
                f"{base}/api/cmd",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3.0) as r:
                return json.loads(r.read().decode("utf-8"))

        res = _post_cmd({"cmd": "quick_tune", "query": "marine 16"})
        assert res["ok"] is True
        assert controller.freq_hz == 156_800_000

        res_sq = _post_cmd({"cmd": "set_squelch", "auto": False, "snr_db": 9.0})
        assert res_sq["ok"] is True
        assert controller.settings.squelch_auto is False
        assert controller.settings.squelch_snr_db == 9.0

        res_sq_auto = _post_cmd({"cmd": "set_squelch", "auto": True})
        assert res_sq_auto["ok"] is True
        assert controller.settings.squelch_auto is True

        # Reset to auto-detected optimal defaults clears accidental HF overrides
        _post_cmd({
            "cmd": "apply_hw_settings",
            "gain_auto": True,
            "gain_tenth_db": 200,
            "sample_rate_hz": 2_400_000,
            "ppm": 0,
            "bias_tee": False,
            "direct_sampling": 2,
            "upconverter_offset_hz": 125_000_000,
            "deemphasis_us": 75,
        })
        assert controller.settings.direct_sampling == 2
        res_def = _post_cmd({"cmd": "reset_device_defaults"})
        assert res_def["ok"] is True
        assert controller.settings.direct_sampling == 0
        assert controller.settings.upconverter_offset_hz == 0
        assert controller.settings.sample_rate_hz == 1_440_000
        assert controller.settings.gain_auto is False
        assert controller.settings.gain_tenth_db == 328

        # 4. SSE /api/events delivers a valid live frame
        with urllib.request.urlopen(f"{base}/api/events", timeout=3.0) as sse:
            line = sse.readline().decode("utf-8")
            assert line.startswith("data: ")
            frame = json.loads(line[6:])
            assert frame["freq_hz"] == 156_800_000
            assert frame["squelch_auto"] is True

        # 5. Live 48 kHz stereo Int16 PCM stream delivers real audio bytes
        with urllib.request.urlopen(f"{base}/api/audio.pcm", timeout=3.0) as pcm_resp:
            chunk = pcm_resp.read(4096)
            assert len(chunk) == 4096

        # 6. Diagnostic & error logging API (/api/log + /api/logs)
        log_req = urllib.request.Request(
            f"{base}/api/log",
            data=json.dumps({"level": "WARNING", "source": "webaudio", "message": "test diag event"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(log_req, timeout=3.0) as lr:
            assert json.loads(lr.read().decode("utf-8"))["ok"] is True

        with urllib.request.urlopen(f"{base}/api/logs", timeout=3.0) as lg:
            logs_data = json.loads(lg.read().decode("utf-8"))
            assert logs_data["log_file"].endswith("sdrad.log")
            assert any("test diag event" in e["message"] for e in logs_data["entries"])
    finally:
        server.shutdown_event.set()
        server.shutdown()
        controller.stop()
        server.server_close()
        t.join(timeout=2.0)

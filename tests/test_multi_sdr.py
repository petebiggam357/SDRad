"""Tests for multi-SDR discovery (RTL-SDR, SoapySDR, rtl_tcp, Demo) and loopback rtl_tcp streaming."""

import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time

import numpy as np

from sdrad.engine.controller import RadioController
from sdrad.engine.hardware import DeviceInfo, discover_all_sdr_devices
from sdrad.engine.rtltcp_driver import RtlTcpDevice, parse_rtltcp_address
from sdrad.engine.soapy_driver import _pick_best_sample_rate, list_soapy_devices, soapy_probe_driver_list
from sdrad.presets import UserConfigStore


def test_discover_all_sdr_devices_excludes_audio_soundcards():
    devices = discover_all_sdr_devices()
    assert len(devices) >= 2  # At least rtl_tcp + Demo simulator
    for d in devices:
        assert d.uri
        assert "audio" not in d.soapy_args.lower()
        assert "hw:hd-audio" not in d.name.lower()
    backends = {d.backend for d in devices}
    assert "rtltcp" in backends
    assert "sim" in backends

    # Verify clean vendor-aware display labels
    n_info = DeviceInfo(0, "NESDR", "Nooelec", "NESDR SMArt v5", "1", uri="rtlsdr:0", backend="rtlsdr")
    assert "Nooelec" in n_info.display_label
    b_info = DeviceInfo(0, "Blog", "RTL-SDR Blog", "Blog V4", "2", uri="rtlsdr:0", backend="rtlsdr")
    assert "RTL-SDR Blog" in b_info.display_label
    h_info = DeviceInfo(0, "HackRF One", "Great Scott", "HackRF", "3", uri="soapy:driver=hackrf", backend="soapysdr")
    assert "SoapySDR" in h_info.display_label


def test_soapy_sample_rate_selection_prefers_48k_multiple():
    rates = [1_000_000.0, 1_920_000.0, 2_000_000.0, 2_400_000.0, 10_000_000.0]
    assert _pick_best_sample_rate(1_920_000, rates) == 1_920_000
    assert _pick_best_sample_rate(2_500_000, rates) == 2_400_000
    # Soapy enumeration runs safely without throwing
    _ = list_soapy_devices(dedup_rtlsdr_serials={"*"})


def test_soapy_probe_driver_list_never_probes_audio_or_rtlsdr_when_excluded(tmp_path: Path):
    drivers = soapy_probe_driver_list(include_rtlsdr=False)
    assert "audio" not in drivers
    assert "rtlsdr" not in drivers
    assert "hackrf" in drivers

    store = UserConfigStore(path=tmp_path / "settings.json")
    controller = RadioController(config_store=store, force_demo=True)
    stderr_fd = 2
    saved_fd = os.dup(stderr_fd)
    with tempfile.TemporaryFile() as cap:
        os.dup2(cap.fileno(), stderr_fd)
        try:
            controller.start(use_demo=True)
            t0 = time.monotonic()
            devs = controller.list_available_devices(refresh=True)
            elapsed = time.monotonic() - t0
            controller.stop()
        finally:
            os.dup2(saved_fd, stderr_fd)
            os.close(saved_fd)
        cap.seek(0)
        c_stderr = cap.read().decode("utf-8", errors="replace")

    assert len(devs) >= 2
    assert elapsed < 1.5, f"Device enumeration took too long: {elapsed:.2f}s"
    assert "RtApiJack" not in c_stderr
    assert "usb_claim_interface" not in c_stderr


def test_rtltcp_loopback_server_protocol_and_streaming():
    assert parse_rtltcp_address("192.168.1.50:1234") == ("192.168.1.50", 1234)
    assert parse_rtltcp_address("rtltcp://10.0.0.2:4321") == ("10.0.0.2", 4321)

    received_cmds: list[tuple[int, int]] = []
    stop_srv = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)
    srv.settimeout(2.0)

    def _server_loop():
        try:
            conn, _ = srv.accept()
        except OSError:
            srv.close()
            return
        with conn:
            conn.settimeout(0.5)
            # Send standard 12-byte RTL0 header (tuner=5 R820T, 29 gains)
            conn.sendall(struct.pack(">4sII", b"RTL0", 5, 29))
            # Push fake IQ blocks (alternating I/Q around 128)
            payload = bytes([128, 160] * 8192)
            while not stop_srv.is_set():
                try:
                    data = conn.recv(5)
                    if len(data) == 5:
                        cmd, param = struct.unpack(">BI", data)
                        received_cmds.append((cmd, param))
                except socket.timeout:
                    pass
                except OSError:
                    break
                try:
                    conn.sendall(payload)
                except OSError:
                    break
                time.sleep(0.02)
        srv.close()

    t = threading.Thread(target=_server_loop, daemon=True)
    t.start()

    client = RtlTcpDevice(address=f"127.0.0.1:{port}", sample_rate_hz=1_920_000, block_samples=4096)
    try:
        client.open()
        assert client.is_open
        assert "R820T" in client.tuner_name
        client.set_center_freq(145_800_000)
        iq = client.read_block()
        assert iq.dtype == np.complex64
        assert len(iq) == 4096
        assert float(np.std(iq.imag)) >= 0.0
        time.sleep(0.1)
    finally:
        client.close()
        stop_srv.set()
        t.join(timeout=2.0)

    # Confirm 0x01 set_center_freq(145_800_000) was transmitted
    assert any(cmd == 0x01 and param == 145_800_000 for cmd, param in received_cmds)

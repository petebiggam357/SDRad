"""Hardware tests: SimulatedRFSource + live Nooelec RTL-SDR (librtlsdr.so.2) capture."""

import os
from pathlib import Path
import tempfile
import time

import numpy as np
import pytest

from sdrad.engine.controller import RadioController
from sdrad.engine.dsp import DspPipeline
from sdrad.engine.hardware import RtlSdrDevice, SimulatedRFSource, list_rtlsdr_devices
from sdrad.presets import UserConfigStore


def test_simulated_rf_source_generates_station_peak():
    sim = SimulatedRFSource(sample_rate_hz=1_024_000, block_samples=32_768, pace_realtime=False)
    sim.open()
    sim.set_center_freq(99_750_000)
    iq = sim.read_block()
    sim.close()

    assert iq.dtype == np.complex64
    assert len(iq) == 32_768

    dsp = DspPipeline(sample_rate_hz=1_024_000)
    _, tel = dsp.process_block(iq, hw_center_hz=99_750_000, tune_freq_hz=99_500_000)
    assert tel.snr_db > 15.0


def test_live_nooelec_rtlsdr_capture_and_clean_close():
    devices = list_rtlsdr_devices()
    if not devices:
        pytest.skip("No RTL-SDR / Nooelec USB hardware connected")

    dev = RtlSdrDevice(device_index=0, sample_rate_hz=1_920_000, block_samples=32_768)
    dev.open()
    try:
        assert dev.is_open
        assert dev.sample_rate_hz in (1_920_000, 1_152_000)
        assert len(dev.available_gains_tenth_db) > 0
        dev.set_center_freq(99_750_000)
        iq = dev.read_block()
        assert iq.dtype == np.complex64
        assert len(iq) == 32_768
        # Verify real RF noise/signal variance (not all zeros)
        assert float(np.std(iq.real)) > 1e-4

        dsp = DspPipeline(sample_rate_hz=dev.sample_rate_hz)
        _, tel = dsp.process_block(iq, hw_center_hz=99_750_000, tune_freq_hz=99_500_000)
        assert np.all(np.isfinite(tel.psd_db))
        assert -120.0 < tel.noise_floor_db < 0.0
    finally:
        dev.close()
        assert not dev.is_open


def test_live_nooelec_multithreaded_retune_zero_i2c_errors(tmp_path: Path):
    """Verify live retuning & scanning across threads produces zero libusb -9 I2C errors."""
    devices = list_rtlsdr_devices()
    if not devices:
        pytest.skip("No RTL-SDR / Nooelec USB hardware connected")

    store = UserConfigStore(path=tmp_path / "settings.json")
    controller = RadioController(config_store=store, force_demo=False)

    # Capture C-level stderr (fd 2) where librtlsdr logs register errors
    stderr_fd = 2
    saved_fd = os.dup(stderr_fd)
    with tempfile.TemporaryFile() as cap:
        os.dup2(cap.fileno(), stderr_fd)
        try:
            controller.start(use_demo=False)
            assert controller.source is not None and not controller.source.is_simulator
            time.sleep(0.12)
            for freq_hz in (99_500_000, 101_500_000, 162_550_000, 156_800_000, 123_450_000):
                controller.tune(freq_hz)
                time.sleep(0.06)
            controller.select_band("fm")
            controller.start_chatter_scan()
            time.sleep(0.45)
            controller.stop()
        finally:
            os.dup2(saved_fd, stderr_fd)
            os.close(saved_fd)

        cap.seek(0)
        c_stderr = cap.read().decode("utf-8", errors="replace")

    assert "r82xx_set_freq: failed" not in c_stderr, f"Unexpected r82xx_set_freq failure:\n{c_stderr}"
    assert "reg=17" not in c_stderr, f"Unexpected runtime tuning failure:\n{c_stderr}"
    assert controller.freq_hz > 0


def test_live_nooelec_coalesced_burst_and_streaming_throughput(tmp_path: Path):
    """Rapid GUI tune/gain bursts + device enumeration while streaming: zero USB/JACK errors & full throughput."""
    devices = list_rtlsdr_devices()
    if not devices:
        pytest.skip("No RTL-SDR / Nooelec USB hardware connected")

    store = UserConfigStore(path=tmp_path / "settings.json")
    controller = RadioController(config_store=store, force_demo=False)
    blocks = [0]
    orig_cb = controller._on_iq_block

    def _counting_cb(iq, hw_center_hz, sample_rate_hz):
        blocks[0] += 1
        orig_cb(iq, hw_center_hz, sample_rate_hz)

    stderr_fd = 2
    saved_fd = os.dup(stderr_fd)
    with tempfile.TemporaryFile() as cap:
        os.dup2(cap.fileno(), stderr_fd)
        try:
            controller.start(use_demo=False)
            src = controller.source
            assert isinstance(src, RtlSdrDevice)
            src._callback = _counting_cb

            # Measure clean real-time throughput first
            time.sleep(0.20)
            b0 = blocks[0]
            t0 = time.monotonic()
            time.sleep(1.0)
            elapsed = time.monotonic() - t0
            samples_per_sec = ((blocks[0] - b0) * src.block_samples) / max(elapsed, 1e-3)

            # Re-enumerate devices while streaming (must not collide with open dongle or JACK)
            t_enum = time.monotonic()
            devs = controller.list_available_devices(refresh=True)
            enum_elapsed = time.monotonic() - t_enum

            # Simulate rapid GUI dial spins and RF gain slider drags
            max_call_ms = 0.0
            for freq_hz in (96_900_000, 99_500_000, 101_500_000, 107_500_000, 146_520_000, 162_550_000):
                tc = time.monotonic()
                controller.tune(freq_hz)
                max_call_ms = max(max_call_ms, (time.monotonic() - tc) * 1000.0)
            for g in range(0, 497, 25):
                tc = time.monotonic()
                controller.set_rf_gain(False, g)
                max_call_ms = max(max_call_ms, (time.monotonic() - tc) * 1000.0)
            assert src.wait_control_idle(2.0)
            expected_lo = controller._compute_lo_for_target(controller.freq_hz, src.sample_rate_hz)
            applied_lo = src._applied_hw_freq
            applied_gain_auto = src._applied_gain_auto
            controller.stop()
        finally:
            os.dup2(saved_fd, stderr_fd)
            os.close(saved_fd)

        cap.seek(0)
        c_stderr = cap.read().decode("utf-8", errors="replace")

    assert len(devs) >= 2
    assert enum_elapsed < 2.0, f"Enumeration took {enum_elapsed:.2f}s"
    assert max_call_ms < 50.0, f"GUI tune/gain call blocked for {max_call_ms:.1f} ms"
    assert samples_per_sec >= 0.88 * src.sample_rate_hz, (
        f"Streaming throughput dropped to {samples_per_sec / 1e6:.2f} MSps "
        f"(expected >= {0.88 * src.sample_rate_hz / 1e6:.2f} MSps)"
    )
    assert applied_lo == expected_lo, f"Hardware LO {applied_lo} != expected {expected_lo}"
    assert applied_gain_auto is False
    assert c_stderr.count("reg=17") <= 1, f"Cascading reg=17 errors:\n{c_stderr}"
    assert c_stderr.count("reg=05") <= 1, f"Cascading reg=05 errors:\n{c_stderr}"
    assert "usb_claim_interface" not in c_stderr, f"Unexpected usb_claim_interface error:\n{c_stderr}"
    assert "RtApiJack" not in c_stderr, f"Unexpected RtApiJack error:\n{c_stderr}"
    assert "[UHD]" not in c_stderr, f"Unexpected UHD startup spam:\n{c_stderr}"

"""Tests for 1090 MHz Mode-S (DF17/DF18) ADS-B decoder, CPR lat/lon, 1-bit FEC, and Radio/ADS-B mode switch."""

from pathlib import Path
import time

from sdrad.engine.adsb import (
    ADSB_FREQ_HZ,
    ADSB_SAMPLE_RATE_HZ,
    AdsbDecoder,
    encode_df17_ident,
    encode_df17_position,
    encode_df17_velocity,
    modes_crc24,
    synthesize_adsb_iq,
)
from sdrad.engine.controller import RadioController
from sdrad.presets import UserConfigStore


def test_adsb_modes_crc24_and_1bit_error_correction():
    frame = encode_df17_ident("A5F1C2", "UAL482")
    assert len(frame) == 14
    assert modes_crc24(frame) == 0

    # Flip 1 bit inside payload and verify 1-bit FEC recovers the exact callsign
    corrupted = bytearray(frame)
    corrupted[5] ^= 0x04
    assert modes_crc24(bytes(corrupted)) != 0

    dec = AdsbDecoder()
    ac = dec.decode_frame(bytes(corrupted))
    assert ac is not None
    assert ac.icao == "A5F1C2"
    assert ac.callsign == "UAL482"


def test_adsb_rf_iq_roundtrip_ident_cpr_position_and_velocity():
    lat_true, lon_true = 36.9123, -121.6543
    frames = [
        encode_df17_ident("A5F1C2", "UAL482"),
        encode_df17_position("A5F1C2", lat_true, lon_true, 34000, odd=False),
        encode_df17_position("A5F1C2", lat_true, lon_true, 34000, odd=True),
        encode_df17_velocity("A5F1C2", 462.0, 138.0, -1216),
    ]
    iq = synthesize_adsb_iq(frames, n_samples=65_536, amp=0.55, noise_std=0.015)

    dec = AdsbDecoder()
    n_ok = dec.process_iq(iq)
    assert n_ok == 4

    snap = dec.snapshot()
    assert snap["tracked_count"] == 1
    assert snap["with_position"] == 1
    ac = snap["aircraft"][0]
    assert ac["icao"] == "A5F1C2"
    assert ac["callsign"] == "UAL482"
    assert ac["altitude_ft"] == 34000
    assert abs(ac["lat"] - lat_true) < 0.005
    assert abs(ac["lon"] - lon_true) < 0.005
    assert abs(ac["speed_kt"] - 462.0) < 3.0
    assert abs(ac["heading_deg"] - 138.0) < 2.0
    assert abs(ac["vrate_fpm"] - (-1216)) <= 64


def test_controller_switches_between_radio_and_adsb_1090_demo(tmp_path: Path):
    store = UserConfigStore(path=tmp_path / "settings.json")
    ctrl = RadioController(config_store=store, force_demo=True, host_audio_enabled=False)
    ctrl.start(use_demo=True)
    try:
        ctrl.tune(88_100_000)
        assert ctrl.app_mode == "radio"

        # Switch to 1090 MHz ADS-B radar mode
        ctrl.set_app_mode("adsb")
        assert ctrl.app_mode == "adsb"
        assert ctrl.source is not None
        assert ctrl.source.sample_rate_hz == ADSB_SAMPLE_RATE_HZ
        assert ctrl.source.center_freq_hz == ADSB_FREQ_HZ

        # Wait briefly for demo RF traffic to decode live flights with CPR positions
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if ctrl.adsb.snapshot()["with_position"] >= 2:
                break
            time.sleep(0.05)

        adsb_snap = ctrl.adsb.snapshot()
        assert adsb_snap["tracked_count"] >= 3
        assert adsb_snap["with_position"] >= 2

        # Switch back to Radio mode and confirm 88.1 MHz & 1.44 MSps default are restored
        ctrl.set_app_mode("radio")
        assert ctrl.app_mode == "radio"
        assert ctrl.freq_hz == 88_100_000
        assert ctrl.source.sample_rate_hz == 1_440_000
    finally:
        ctrl.stop()

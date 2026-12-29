"""Tests for wideband Chatter Scanner: detection, DC avoidance, hang-time, hold, lockout & seek."""

import numpy as np

from sdrad.bands import get_band
from sdrad.engine.scanner import (
    ChatterScanner,
    ScanSourceMode,
    ScanState,
    build_band_candidates,
    group_candidates_into_windows,
)


def _make_psd(n: int, hw_center_hz: int, sample_rate_hz: int, peaks: list[tuple[int, float]]) -> np.ndarray:
    psd = np.full(n, -70.0, dtype=np.float32)
    bin_hz = sample_rate_hz / float(n)
    for freq_hz, db_val in peaks:
        offset = freq_hz - hw_center_hz
        b = int(round(n / 2.0 + offset / bin_hz))
        if 2 <= b < n - 2:
            psd[b - 1 : b + 2] = db_val
    return psd


def test_window_grouping_packs_noaa_and_marine_into_single_window():
    wx_cands = build_band_candidates(get_band("wx"))
    wx_wins = group_candidates_into_windows(wx_cands, sample_rate_hz=2_048_000)
    assert len(wx_wins) == 1
    # Ensure no channel sits on the 0 Hz DC spike
    for c in wx_wins[0].candidates:
        assert abs(c.freq_hz - wx_wins[0].hw_center_hz) >= 15_000

    marine_cands = build_band_candidates(get_band("marine"))
    marine_wins = group_candidates_into_windows(marine_cands, sample_rate_hz=2_048_000)
    assert len(marine_wins) == 1


def test_scanner_detects_chatter_holds_during_hang_and_lockouts():
    fs = 1_920_000
    cands = build_band_candidates(get_band("marine"))
    scanner = ChatterScanner(threshold_db=10.0, hang_time_sec=2.0, settle_frames=1, avg_frames=2)

    act0 = scanner.start_scan(cands, fs, ScanSourceMode.BAND)
    assert act0 is not None and act0.tune_hw_center_hz is not None
    hw_c = act0.tune_hw_center_hz
    assert scanner.state == ScanState.SCANNING

    # Inject strong signal on Marine Ch 16 (156.800 MHz)
    psd_hit = _make_psd(4096, hw_c, fs, [(156_800_000, -45.0)])
    # Frame 1: settle
    assert scanner.on_frame(psd_hit, hw_c, fs, 0.0, now=10.0) is None
    # Frame 2: avg 1/2
    assert scanner.on_frame(psd_hit, hw_c, fs, 0.0, now=10.05) is None
    # Frame 3: avg 2/2 -> triggers hit!
    act_hit = scanner.on_frame(psd_hit, hw_c, fs, 0.0, now=10.1)
    assert act_hit is not None
    assert act_hit.tune_target is not None
    assert act_hit.tune_target.freq_hz == 156_800_000
    assert act_hit.unmute_audio is True
    assert scanner.state == ScanState.LISTENING
    assert len(scanner.history) == 1

    # Signal drops -> enters HANG_WAIT
    scanner.on_frame(psd_hit, hw_c, fs, current_snr_db=2.0, now=11.0)
    assert scanner.state == ScanState.HANG_WAIT

    # Still within 2.0s hang time -> stays in HANG_WAIT
    assert scanner.on_frame(psd_hit, hw_c, fs, current_snr_db=2.0, now=12.5) is None
    assert scanner.state == ScanState.HANG_WAIT

    # Speaker replies before hang expires -> back to LISTENING!
    scanner.on_frame(psd_hit, hw_c, fs, current_snr_db=14.0, now=12.8)
    assert scanner.state == ScanState.LISTENING

    # Toggle HOLD
    hold_act = scanner.toggle_hold()
    assert hold_act is not None
    assert scanner.state == ScanState.HELD

    # Lockout Ch 16 -> resumes SCANNING and ignores Ch 16 on subsequent frames
    lo_act = scanner.skip_and_lockout()
    assert lo_act is not None
    assert scanner.state == ScanState.SCANNING
    assert scanner.is_locked_out(156_800_000)

    # Feed Ch 16 peak again -> must NOT lock onto 156.800 MHz anymore
    for k in range(4):
        res = scanner.on_frame(psd_hit, hw_c, fs, 0.0, now=15.0 + k * 0.05)
        if res is not None:
            assert res.tune_target is None or res.tune_target.freq_hz != 156_800_000


def test_scanner_round_robin_next_station_and_anti_skirt():
    fs = 1_920_000
    cands = build_band_candidates(get_band("fm"))
    scanner = ChatterScanner(threshold_db=6.0, hang_time_sec=2.0, settle_frames=0, avg_frames=1)
    act0 = scanner.start_scan(cands, fs, ScanSourceMode.BAND)
    assert act0 is not None and act0.tune_hw_center_hz is not None
    hw_c = act0.tune_hw_center_hz

    # Two real FM stations in the same window: 88.1 (with sideband skirt at 88.3) and 88.9 (stronger)
    bin_hz = fs / 4096.0
    psd = np.full(4096, -70.0, dtype=np.float32)

    def _paint_wfm(freq_hz: int, peak_db: float):
        cb = int(round(2048 + (freq_hz - hw_c) / bin_hz))
        hb = int(round(90_000 / bin_hz))
        if 0 <= cb - hb and cb + hb < 4096:
            xs = np.linspace(-1.0, 1.0, 2 * hb + 1)
            psd[cb - hb : cb + hb + 1] = np.maximum(
                psd[cb - hb : cb + hb + 1], peak_db - 18.0 * (xs ** 2)
            )

    _paint_wfm(88_100_000, -35.0)
    _paint_wfm(88_900_000, -28.0)

    hit1 = scanner.on_frame(psd, hw_c, fs, 0.0, now=1.0)
    assert hit1 is not None and hit1.tune_target is not None
    assert hit1.tune_target.freq_hz == 88_100_000

    # Next >> must skip to 88.9 MHz without locking out 88.1
    next_act = scanner.next_station()
    assert next_act is not None
    assert not scanner.is_locked_out(88_100_000)

    hit2 = scanner.on_frame(psd, hw_c, fs, 0.0, now=1.2)
    assert hit2 is not None and hit2.tune_target is not None
    assert hit2.tune_target.freq_hz == 88_900_000

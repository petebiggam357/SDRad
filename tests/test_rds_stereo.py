"""Tests for 19 kHz pilot-locked FM Stereo separation and 57 kHz RDS/RBDS decoding."""

import math
import numpy as np

from sdrad.engine.rds_stereo import (
    OFFSET_A,
    OFFSET_B,
    OFFSET_C,
    OFFSET_D,
    FmStereoRdsProcessor,
    encode_rds_block,
    pi_to_us_callsign,
    rds_crc10,
)


def test_rds_crc10_and_pi_callsign():
    blk = encode_rds_block(0x1234, OFFSET_A)
    assert (rds_crc10(blk >> 10) ^ (blk & 0x3FF)) == OFFSET_A
    # Verify known K/W callsign round-trip math
    assert pi_to_us_callsign(0x1000).startswith("K")
    assert pi_to_us_callsign(0x54A8).startswith("W")
    assert pi_to_us_callsign(0x0000) == ""


def test_fm_stereo_pilot_lock_and_lr_separation():
    fs = 240_000
    n = 240_000  # 1.0 s
    t = np.arange(n, dtype=np.float64) / fs

    # Left channel = 1 kHz tone, Right channel = silence (0.0)
    left_in = 0.5 * np.sin(2.0 * math.pi * 1000.0 * t)
    right_in = np.zeros_like(left_in)
    mono = 0.5 * (left_in + right_in)
    diff = 0.5 * (left_in - right_in)
    pilot = 0.09 * np.sin(2.0 * math.pi * 19_000.0 * t)
    c38 = np.sin(2.0 * math.pi * 38_000.0 * t)
    mpx = mono + pilot + diff * c38

    # Note: pilot = sin(wt) has phase -pi/2 relative to cos(wt); use cos so 38kHz = cos(2wt) matches
    pilot = 0.09 * np.cos(2.0 * math.pi * 19_000.0 * t)
    c38 = np.cos(2.0 * math.pi * 38_000.0 * t)
    mpx = mono + pilot + diff * c38

    proc = FmStereoRdsProcessor(stage1_rate=fs, decim2=5, deemphasis_us=75)
    chunks = []
    for i in range(0, len(mpx), 12_000):
        chunks.append(proc.process_mpx(mpx[i : i + 12_000]))
    stereo = np.vstack(chunks)
    info = proc.get_info()

    assert info.pilot_locked is True
    assert info.stereo_blend > 0.8
    # Measure RMS after filter settle
    settled = stereo[len(stereo) // 2 :]
    l_rms = float(np.sqrt(np.mean(settled[:, 0] ** 2)))
    r_rms = float(np.sqrt(np.mean(settled[:, 1] ** 2)))
    assert l_rms > 0.08
    sep_db = 20.0 * math.log10((l_rms + 1e-9) / (r_rms + 1e-9))
    assert sep_db > 15.0


def test_rds_group_0a_ps_and_2a_radiotext_decoding():
    proc = FmStereoRdsProcessor(stage1_rate=240_000, decim2=5, deemphasis_us=75)

    def _feed_group(a: int, b: int, c: int, d: int):
        for val, off in ((a, OFFSET_A), (b, OFFSET_B), (c, OFFSET_C), (d, OFFSET_D)):
            blk = encode_rds_block(val, off)
            for shift in range(25, -1, -1):
                proc.push_rds_bit((blk >> shift) & 1)

    # Encode Group 0A Station Name "SDRad FM" across 4 segments (repeat twice for confirmation)
    ps = "SDRad FM"
    pi = 0x54A8
    pty = 5  # Rock
    for _ in range(2):
        for seg in range(4):
            b = (0 << 12) | (pty << 5) | seg
            d = (ord(ps[seg * 2]) << 8) | ord(ps[seg * 2 + 1])
            _feed_group(pi, b, 0x0000, d)

    # Encode Group 2A RadioText "Live SDRad Radio"
    rt = "Live SDRad Radio\r"
    rt_padded = rt.ljust(20, " ")
    for seg in range(5):
        b = (2 << 12) | (pty << 5) | seg
        c = (ord(rt_padded[seg * 4]) << 8) | ord(rt_padded[seg * 4 + 1])
        d = (ord(rt_padded[seg * 4 + 2]) << 8) | ord(rt_padded[seg * 4 + 3])
        _feed_group(pi, b, c, d)

    info = proc.get_info()
    assert info.pi_code == pi
    assert info.pty_name == "Rock"
    assert info.station_name == "SDRad FM"
    assert "Live SDRad Radio" in info.radio_text

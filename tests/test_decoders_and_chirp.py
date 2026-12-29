"""Tests for CTCSS detector, APRS/ISS AFSK1200, NOAA SAME, APT, Timeshift, NR & CHIRP CSV."""

import math
from pathlib import Path
import numpy as np

from sdrad.chirp_io import export_presets_chirp_csv, import_presets_file
from sdrad.engine.decoders import (
    AptImageDecoder,
    AprsDecoder,
    CtcssDetector,
    NoaaSameDecoder,
    encode_ax25_afsk1200,
    encode_noaa_same_afsk,
)
from sdrad.engine.timeshift import SpectralVoiceDenoiser, TimeshiftBuffer, impulse_noise_blanker
from sdrad.presets import default_starter_presets


def test_ctcss_detector_locks_100hz_and_141_3hz():
    fs = 48_000
    t = np.arange(fs * 2, dtype=np.float32) / fs
    for target in (100.0, 141.3):
        tone = 0.25 * np.sin(2.0 * math.pi * target * t)
        voice = 0.15 * np.sin(2.0 * math.pi * 1200.0 * t)
        det = CtcssDetector(sample_rate=fs)
        found = det.process(tone + voice)
        assert found is not None
        assert abs(found - target) <= 0.2


def test_aprs_afsk1200_roundtrip_decode():
    audio = encode_ax25_afsk1200("N0CALL-9", "APRS", "!3746.50N/12225.10W>SDRad Test")
    dec = AprsDecoder(sample_rate=48_000)
    pad = np.zeros(4000, dtype=np.float32)
    msgs = dec.process(np.concatenate((pad, audio, pad)))
    assert len(msgs) >= 1
    assert "N0CALL-9" in msgs[0].summary
    assert "SDRad Test" in msgs[0].detail


def test_noaa_same_roundtrip_decode():
    hdr = "ZCZC-WXR-RWT-006075+0030-3621200-KMTR/NWS-"
    audio = encode_noaa_same_afsk(hdr)
    dec = NoaaSameDecoder(sample_rate=48_000)
    pad = np.zeros(4000, dtype=np.float32)
    msgs = dec.process(np.concatenate((pad, audio, pad)))
    assert len(msgs) >= 1
    assert "Required Weekly Test" in msgs[0].summary
    assert "ZCZC-WXR-RWT" in msgs[0].detail


def test_apt_image_decoder_produces_lines():
    fs = 48_000
    t = np.arange(fs * 2, dtype=np.float64) / fs
    # 2400 Hz AM subcarrier modulated by slow image wave
    env = 0.5 + 0.4 * np.sin(2.0 * math.pi * 2.0 * t)
    audio = (env * np.sin(2.0 * math.pi * 2400.0 * t)).astype(np.float32)
    apt = AptImageDecoder(sample_rate=fs)
    lines = apt.process(audio)
    assert lines >= 2
    img = apt.get_image_array()
    assert img.ndim == 2 and img.shape[1] == apt.LINE_WIDTH


def test_timeshift_replay_and_wav_export(tmp_path: Path):
    ts = TimeshiftBuffer(sample_rate=48_000, max_seconds=5.0)
    block = np.ones((24_000, 2), dtype=np.float32) * 0.25
    for _ in range(4):
        ts.push_live(block)
    assert ts.available_seconds >= 1.9
    assert ts.start_replay(1.0) is True
    assert ts.is_replaying is True
    popped = ts.pop_replay(12_000)
    assert popped is not None and popped.shape == (12_000, 2)
    wav_path = ts.export_recent_wav(tmp_path / "clip.wav", seconds=1.0)
    assert wav_path is not None and wav_path.exists() and wav_path.stat().st_size > 10_000


def test_noise_blanker_and_voice_denoiser():
    rng = np.random.default_rng(1)
    clean_iq = (rng.normal(0, 0.05, 4096) + 1j * rng.normal(0, 0.05, 4096)).astype(np.complex64)
    spiked = clean_iq.copy()
    spiked[100] = 5.0 + 0j
    blanked = impulse_noise_blanker(spiked, threshold_mult=4.0)
    assert abs(blanked[100]) < 1.0

    # Spectral denoiser attenuates stationary noise floor
    noise = rng.normal(0, 0.2, 48_000).astype(np.float32)
    dn = SpectralVoiceDenoiser(sample_rate=48_000)
    out = dn.process(noise)
    assert len(out) > 20_000
    assert float(np.std(out[10_000:])) < float(np.std(noise[10_000:])) * 0.75


def test_chirp_csv_roundtrip_and_sample_packs(tmp_path: Path):
    starter = default_starter_presets()
    out_csv = tmp_path / "export.csv"
    export_presets_chirp_csv(starter, out_csv)
    loaded = import_presets_file(out_csv)
    assert len(loaded) == len(starter)
    assert loaded[0].freq_hz == starter[0].freq_hz

    presets_dir = Path(__file__).resolve().parent.parent / "presets"
    for name in ("airband_international.csv", "marine_vhf_international.csv", "space_satellites_iss.csv"):
        pack = import_presets_file(presets_dir / name)
        assert len(pack) >= 6

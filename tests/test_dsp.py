"""DSP demodulator verification for WFM, NFM, AM, USB, LSB, CW and clickless squelch."""

import math
import numpy as np

from sdrad.bands import DemodMode
from sdrad.engine.dsp import AUDIO_SAMPLE_RATE, DspPipeline


def _dominant_audio_freq_hz(audio: np.ndarray, fs: int = AUDIO_SAMPLE_RATE) -> tuple[float, float]:
    # Collapse stereo (N, 2) to mono for spectral tone check
    if audio.ndim == 2:
        audio = np.mean(audio, axis=1)
    # Ignore initial filter warmup samples
    seg = audio[len(audio) // 3 :]
    win = np.hanning(len(seg))
    spec = np.abs(np.fft.rfft(seg * win))
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / fs)
    # Restrict above 150 Hz
    mask = freqs >= 150.0
    spec_m = spec[mask]
    freqs_m = freqs[mask]
    idx = int(np.argmax(spec_m))
    peak = float(spec_m[idx])
    median = float(np.median(spec_m) + 1e-12)
    snr_db = 20.0 * math.log10(peak / median)
    return float(freqs_m[idx]), snr_db


def _run_blocks(dsp: DspPipeline, iq: np.ndarray, hw_center_hz: int, tune_hz: int, block_size: int = 32_768) -> np.ndarray:
    chunks = []
    for i in range(0, len(iq), block_size):
        aud, _ = dsp.process_block(iq[i : i + block_size], hw_center_hz=hw_center_hz, tune_freq_hz=tune_hz)
        chunks.append(aud)
    return np.concatenate(chunks)


def test_wfm_exact_48k_integer_decimation_no_seams():
    fs = 1_920_000
    n = 32_768 * 6
    t = np.arange(n, dtype=np.float64) / fs
    hw_center = 99_750_000
    tune_hz = 99_500_000
    offset = tune_hz - hw_center
    tone_hz = 1_000.0
    fm_dev = 40_000.0
    phase = 2.0 * math.pi * offset * t + (fm_dev / tone_hz) * np.sin(2.0 * math.pi * tone_hz * t)
    iq = (0.4 * np.exp(1j * phase)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs, fft_size=4096)
    assert dsp._exact_48k is True
    dsp.configure(mode=DemodMode.WFM, bandwidth_hz=200_000, squelch_threshold_db=0.0, volume=1.0)
    audio = _run_blocks(dsp, iq, hw_center, tune_hz)

    freq, snr_db = _dominant_audio_freq_hz(audio)
    assert abs(freq - tone_hz) < 25.0
    assert snr_db > 32.0


def test_wfm_demod_recovers_1khz_tone_with_lo_offset():
    fs = 1_024_000
    n = 32_768 * 6
    t = np.arange(n, dtype=np.float64) / fs
    hw_center = 99_750_000
    tune_hz = 99_500_000
    offset = tune_hz - hw_center  # -250 kHz
    tone_hz = 1_000.0
    fm_dev = 40_000.0
    phase = 2.0 * math.pi * offset * t + (fm_dev / tone_hz) * np.sin(2.0 * math.pi * tone_hz * t)
    iq = (0.4 * np.exp(1j * phase)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.WFM, bandwidth_hz=200_000, squelch_threshold_db=0.0, volume=1.0)
    audio = _run_blocks(dsp, iq, hw_center, tune_hz)

    freq, snr_db = _dominant_audio_freq_hz(audio)
    assert abs(freq - tone_hz) < 35.0
    assert snr_db > 25.0


def test_nfm_demod_recovers_1khz_tone():
    fs = 1_024_000
    n = 32_768 * 6
    t = np.arange(n, dtype=np.float64) / fs
    hw_center = 157_050_000
    tune_hz = 156_800_000
    offset = tune_hz - hw_center
    tone_hz = 1_000.0
    fm_dev = 3_000.0
    phase = 2.0 * math.pi * offset * t + (fm_dev / tone_hz) * np.sin(2.0 * math.pi * tone_hz * t)
    iq = (0.3 * np.exp(1j * phase)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.NFM, bandwidth_hz=12_500, squelch_threshold_db=0.0, volume=1.0)
    audio = _run_blocks(dsp, iq, hw_center, tune_hz)

    freq, snr_db = _dominant_audio_freq_hz(audio)
    assert abs(freq - tone_hz) < 35.0
    assert snr_db > 22.0


def test_am_demod_recovers_1khz_tone():
    fs = 1_024_000
    n = 32_768 * 6
    t = np.arange(n, dtype=np.float64) / fs
    hw_center = 123_700_000
    tune_hz = 123_450_000
    offset = tune_hz - hw_center
    tone_hz = 1_000.0
    env = 1.0 + 0.75 * np.sin(2.0 * math.pi * tone_hz * t)
    iq = (0.25 * env * np.exp(1j * 2.0 * math.pi * offset * t)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.AM, bandwidth_hz=10_000, squelch_threshold_db=0.0, volume=1.0)
    audio = _run_blocks(dsp, iq, hw_center, tune_hz)

    freq, snr_db = _dominant_audio_freq_hz(audio)
    assert abs(freq - tone_hz) < 35.0
    assert snr_db > 22.0


def test_usb_lsb_cw_demodulators():
    fs = 1_024_000
    n = 32_768 * 6
    t = np.arange(n, dtype=np.float64) / fs
    hw_center = 144_450_000
    tune_hz = 144_200_000
    offset = tune_hz - hw_center

    # USB: single tone at +1200 Hz above carrier
    iq_usb = (0.25 * np.exp(1j * 2.0 * math.pi * (offset + 1200.0) * t)).astype(np.complex64)
    dsp_usb = DspPipeline(sample_rate_hz=fs)
    dsp_usb.configure(mode=DemodMode.USB, bandwidth_hz=2_800, squelch_threshold_db=0.0, volume=1.0)
    aud_usb = _run_blocks(dsp_usb, iq_usb, hw_center, tune_hz)
    f_usb, snr_usb = _dominant_audio_freq_hz(aud_usb)
    assert abs(f_usb - 1200.0) < 40.0
    assert snr_usb > 18.0

    # LSB: single tone at -1200 Hz below carrier
    iq_lsb = (0.25 * np.exp(1j * 2.0 * math.pi * (offset - 1200.0) * t)).astype(np.complex64)
    dsp_lsb = DspPipeline(sample_rate_hz=fs)
    dsp_lsb.configure(mode=DemodMode.LSB, bandwidth_hz=2_800, squelch_threshold_db=0.0, volume=1.0)
    aud_lsb = _run_blocks(dsp_lsb, iq_lsb, hw_center, tune_hz)
    f_lsb, snr_lsb = _dominant_audio_freq_hz(aud_lsb)
    assert abs(f_lsb - 1200.0) < 40.0
    assert snr_lsb > 18.0

    # CW: carrier at 0 Hz offset should beat at +700 Hz BFO
    iq_cw = (0.25 * np.exp(1j * 2.0 * math.pi * offset * t)).astype(np.complex64)
    dsp_cw = DspPipeline(sample_rate_hz=fs)
    dsp_cw.configure(mode=DemodMode.CW, bandwidth_hz=800, squelch_threshold_db=0.0, volume=1.0)
    aud_cw = _run_blocks(dsp_cw, iq_cw, hw_center, tune_hz)
    f_cw, snr_cw = _dominant_audio_freq_hz(aud_cw)
    assert abs(f_cw - 700.0) < 40.0
    assert snr_cw > 18.0


def test_squelch_mutes_pure_noise_and_opens_on_signal():
    fs = 1_024_000
    rng = np.random.default_rng(7)
    noise = (rng.normal(0, 0.002, 32_768) + 1j * rng.normal(0, 0.002, 32_768)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.NFM, bandwidth_hz=12_500, squelch_threshold_db=10.0, volume=1.0)

    aud_noise, tel_noise = dsp.process_block(noise, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert not tel_noise.squelch_open
    assert float(np.max(np.abs(aud_noise))) < 1e-4

    # Inject strong signal at 156.800 MHz
    t = np.arange(32_768, dtype=np.float64) / fs
    sig = noise + (0.25 * np.exp(1j * 2.0 * math.pi * (-250_000.0) * t)).astype(np.complex64)
    aud_sig, tel_sig = dsp.process_block(sig, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert tel_sig.squelch_open
    assert tel_sig.snr_db > 15.0
    assert len(aud_sig) > 0


def test_auto_squelch_adapts_to_noise_and_holds_syllables():
    fs = 1_920_000
    rng = np.random.default_rng(19)
    noise = (rng.normal(0, 0.002, 65_536) + 1j * rng.normal(0, 0.002, 65_536)).astype(np.complex64)
    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.NFM, bandwidth_hz=12_500, squelch_auto=True, volume=1.0)

    # Pure noise stays muted under Auto-Squelch
    for _ in range(3):
        aud_n, tel_n = dsp.process_block(noise, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert tel_n.squelch_auto is True
    assert 5.5 <= tel_n.effective_squelch_db <= 14.0
    assert not tel_n.squelch_open
    assert float(np.max(np.abs(aud_n))) < 1e-4

    # Strong carrier opens Auto-Squelch immediately
    t = np.arange(65_536, dtype=np.float64) / fs
    sig = noise + (0.25 * np.exp(1j * 2.0 * math.pi * (-250_000.0) * t)).astype(np.complex64)
    _, tel_open = dsp.process_block(sig, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert tel_open.squelch_open

    # Brief 1-block dip stays open via syllable/flutter holdover, then closes after hold expires
    _, tel_dip = dsp.process_block(noise, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert tel_dip.squelch_open
    for _ in range(8):
        _, tel_closed = dsp.process_block(noise, hw_center_hz=157_050_000, tune_freq_hz=156_800_000)
    assert not tel_closed.squelch_open


def test_locked_stereo_rds_65k_block_well_under_realtime_budget():
    import time

    fs = 1_920_000
    n = 65_536 * 6
    t = np.arange(n, dtype=np.float64) / fs
    mpx = (
        0.45 * np.sin(2.0 * math.pi * 1000.0 * t)
        + 0.10 * np.sin(2.0 * math.pi * 19_000.0 * t)
        + 0.25 * np.sin(2.0 * math.pi * 1000.0 * t) * np.cos(2.0 * math.pi * 38_000.0 * t)
    )
    ph = 2.0 * math.pi * 75_000.0 * np.cumsum(mpx) / fs - 2.0 * math.pi * 250_000.0 * t
    iq = (0.7 * np.exp(1j * ph)).astype(np.complex64)

    dsp = DspPipeline(sample_rate_hz=fs)
    dsp.configure(mode=DemodMode.WFM, stereo_fm=True, squelch_auto=True)
    for i in range(2):
        dsp.process_block(iq[i * 65_536 : (i + 1) * 65_536], 99_750_000, 99_500_000, fs)

    t0 = time.perf_counter()
    for i in range(2, 6):
        _, tel = dsp.process_block(iq[i * 65_536 : (i + 1) * 65_536], 99_750_000, 99_500_000, fs)
    avg_ms = (time.perf_counter() - t0) / 4.0 * 1000.0

    assert tel.rds is not None and tel.rds.pilot_locked
    # Real-time budget for 65,536 samples @ 1.92 MSps is 34.13 ms
    assert avg_ms < 18.0, f"Locked Stereo+RDS block took {avg_ms:.1f} ms (budget 34.1 ms)"

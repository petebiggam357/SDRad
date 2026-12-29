"""Stateful real-time SDR DSP pipeline: DC removal, NCO, exact integer decimation, demodulators, squelch, Welch FFT."""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
from typing import Optional

import numpy as np
from numpy.lib.stride_tricks import as_strided
from scipy import signal

from sdrad.bands import DEFAULT_BANDWIDTH_HZ, DemodMode
from sdrad.engine.decoders import AptImageDecoder, AprsDecoder, CtcssDetector, DecodedMessage, NoaaSameDecoder
from sdrad.engine.rds_stereo import FmStereoRdsProcessor, RdsInfo
from sdrad.engine.timeshift import SpectralVoiceDenoiser, impulse_noise_blanker


AUDIO_SAMPLE_RATE = 48_000


@dataclass
class DspTelemetry:
    """Per-block metrics and spectrum snapshot for UI and scanner."""

    psd_db: np.ndarray
    peak_hold_db: np.ndarray
    noise_floor_db: float
    channel_db: float
    snr_db: float
    s_units: float          # 0.0 .. 13.0 (9.0 = S9, 10.0 = S9+10dB, etc.)
    s_label: str            # e.g. "S7", "S9+20"
    squelch_open: bool
    audio_rms: float
    hw_center_hz: int
    sample_rate_hz: int
    rds: Optional[RdsInfo] = None
    ctcss_hz: Optional[float] = None
    new_messages: tuple[DecodedMessage, ...] = ()
    apt_lines: int = 0
    squelch_auto: bool = True
    effective_squelch_db: float = 6.0


def db_to_s_meter(signal_db: float) -> tuple[float, str]:
    """Map dBFS receiver power to an intuitive IARU-style S-unit reading (S0 .. S9+40)."""
    if signal_db <= -30.0:
        s_val = max(0.0, 9.0 + (signal_db + 30.0) / 6.0)
        return s_val, f"S{int(round(s_val))}"
    over_db = min(40.0, signal_db + 30.0)
    s_val = 9.0 + over_db / 10.0
    over_round = int(round(over_db / 5.0) * 5)
    if over_round <= 0:
        return 9.0, "S9"
    return s_val, f"S9+{over_round}"


def measure_channel_snr_db(
    psd_db: np.ndarray,
    noise_floor_db: float,
    offset_hz: float,
    bw_hz: float,
    sample_rate_hz: int,
) -> tuple[float, float]:
    """Spur-immune channel power & SNR measurement shared by DSP squelch and Chatter Scanner.

    - Wideband channels (WFM, bw >= 80 kHz): linear power average across the ±55 kHz core.
      Immune to single-bin clock birdies and Rayleigh noise-max spikes.
    - Narrowband channels (NFM/AM/SSB/CW): mean of top 3 linear-power bins in the core
      minus a 1.8 dB small-window noise bias so empty noise stays near ~0–1.5 dB SNR
      while real voice carriers pop clearly at +7 to +45 dB SNR.
    """
    n = len(psd_db)
    if n == 0 or sample_rate_hz <= 0:
        return noise_floor_db, 0.0

    bin_hz = sample_rate_hz / float(n)
    center_bin = n / 2.0 + offset_hz / bin_hz

    if bw_hz >= 80_000.0:
        half_hz = 55_000.0
    else:
        half_hz = max(2_500.0, bw_hz * 0.40)

    half_bins = max(1, int(round(half_hz / bin_hz)))
    lo = max(0, int(round(center_bin)) - half_bins)
    hi = min(n, int(round(center_bin)) + half_bins + 1)
    if lo >= hi:
        val = float(psd_db[max(0, min(n - 1, int(round(center_bin))))])
        return val, max(0.0, val - noise_floor_db)

    slice_db = psd_db[lo:hi].astype(np.float64, copy=False)
    lin_pwr = np.power(10.0, slice_db * 0.1)

    if bw_hz >= 80_000.0:
        ch_lin = float(np.mean(lin_pwr))
        ch_db = 10.0 * math.log10(ch_lin + 1e-18)
        snr_db = max(0.0, ch_db - noise_floor_db)
    else:
        if len(lin_pwr) >= 3:
            top3 = np.sort(lin_pwr)[-3:]
            ch_lin = float(np.mean(top3))
        else:
            ch_lin = float(np.mean(lin_pwr))
        ch_db = 10.0 * math.log10(ch_lin + 1e-18)
        # Compensate for selecting top-3 of a small Rayleigh-distributed noise slice
        snr_db = max(0.0, ch_db - noise_floor_db - 1.8)

    return ch_db, snr_db


def _choose_decimation_factors(sample_rate_hz: int) -> tuple[int, int, int, bool]:
    """Return `(decim1, decim2, stage1_rate, is_exact_48k)`."""
    if sample_rate_hz == 1_920_000:
        return 8, 5, 240_000, True
    if sample_rate_hz == 1_152_000:
        return 4, 6, 288_000, True
    if sample_rate_hz % AUDIO_SAMPLE_RATE == 0:
        total = sample_rate_hz // AUDIO_SAMPLE_RATE
        for d2 in (5, 6, 4, 8, 3, 2, 1):
            if total % d2 == 0:
                d1 = total // d2
                s1_rate = sample_rate_hz // d1
                if s1_rate >= 192_000:
                    return d1, d2, s1_rate, True
        return 1, total, sample_rate_hz, True
    # Fallback for arbitrary non-48k-multiple rates (e.g., unit tests at 1_024_000)
    d1 = max(1, sample_rate_hz // 256_000)
    s1_rate = sample_rate_hz // d1
    return d1, 1, s1_rate, False


class _ComplexSosFilter:
    """Stateful complex SOS IIR filter (maintains separate real/imag filter states)."""

    def __init__(self, sos: np.ndarray) -> None:
        self.sos = np.asarray(sos, dtype=np.float64)
        self.zi_re = np.zeros((self.sos.shape[0], 2), dtype=np.float64)
        self.zi_im = np.zeros((self.sos.shape[0], 2), dtype=np.float64)

    def reset(self) -> None:
        self.zi_re.fill(0.0)
        self.zi_im.fill(0.0)

    def filter(self, x: np.ndarray) -> np.ndarray:
        # Single complex pass (scipy filters complex data natively) halves per-block overhead
        zi = self.zi_re + 1j * self.zi_im
        y, zo = signal.sosfilt(self.sos, x.astype(np.complex128, copy=False), zi=zi)
        self.zi_re = zo.real.copy()
        self.zi_im = zo.imag.copy()
        return y.astype(np.complex64)


class _FirDecimator:
    """Stateful strided-BLAS polyphase FIR low-pass + integer decimator (~6x faster than upfirdn)."""

    def __init__(self, decim: int, input_rate_hz: float, cutoff_hz: float, taps_per_phase: int = 12) -> None:
        self.decim = max(1, int(decim))
        ntaps = taps_per_phase * self.decim + 1  # (ntaps - 1) divisible by decim keeps phase math exact
        taps = signal.firwin(
            ntaps, cutoff_hz, window=("kaiser", 6.5), fs=float(input_rate_hz)
        ).astype(np.float32)
        self.taps = taps
        self._taps_rev = np.ascontiguousarray(taps[::-1], dtype=np.complex64)
        self._ntaps = ntaps
        self._tail = np.zeros(ntaps - 1, dtype=np.complex64)
        self._phase = 0

    def reset(self) -> None:
        self._tail.fill(0.0)
        self._phase = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        if len(x) == 0:
            return np.zeros(0, dtype=np.complex64)
        xe = np.ascontiguousarray(np.concatenate((self._tail, x.astype(np.complex64, copy=False))))
        n_win = len(xe) - self._ntaps + 1
        start = self._phase
        if start >= n_win:
            out = np.zeros(0, dtype=np.complex64)
            count = 0
        else:
            count = (n_win - 1 - start) // self.decim + 1
            sub = xe[start:]
            item = sub.strides[0]
            win_view = as_strided(sub, shape=(count, self._ntaps), strides=(self.decim * item, item))
            out = (win_view @ self._taps_rev).astype(np.complex64, copy=False)
        self._phase = start + count * self.decim - n_win
        self._tail = xe[-(self._ntaps - 1):].copy()
        return out


class _RealSosFilter:
    """Stateful real SOS IIR filter."""

    def __init__(self, sos: np.ndarray) -> None:
        self.sos = np.asarray(sos, dtype=np.float64)
        self.zi = np.zeros((self.sos.shape[0], 2), dtype=np.float64)

    def reset(self) -> None:
        self.zi.fill(0.0)

    def filter(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = signal.sosfilt(self.sos, x.astype(np.float64, copy=False), zi=self.zi)
        return y.astype(np.float32)


class DspPipeline:
    """Stateful SDR DSP pipeline producing click-free 48 kHz float32 audio and Welch FFT telemetry."""

    def __init__(
        self,
        sample_rate_hz: int = 1_920_000,
        fft_size: int = 4096,
        deemphasis_us: int = 75,
    ) -> None:
        self.sample_rate_hz = int(sample_rate_hz)
        self.fft_size = int(fft_size)
        self.deemphasis_us = int(deemphasis_us)
        # Serializes GUI-thread configure()/notify_retune() against the real-time DSP thread
        self._lock = threading.RLock()
        self._nco_cache: tuple[float, int, Optional[np.ndarray]] = (0.0, 0, None)

        self.mode: DemodMode = DemodMode.WFM
        self.bandwidth_hz: int = DEFAULT_BANDWIDTH_HZ[DemodMode.WFM]
        self.squelch_auto: bool = False
        self.squelch_threshold_db: float = 6.0
        self._auto_sq_sigma_db: float = 2.5
        self._squelch_hold_blocks: int = 0
        self.volume: float = 0.70
        self.muted: bool = False
        self.stereo_fm: bool = True
        self.noise_reduction: bool = False
        self.ctcss_squelch_hz: float = 0.0
        self.enable_digital_decoders: bool = True

        # Continuous phase & decimation states
        self._dc_est: complex = 0j
        self._nco_phase: float = 0.0
        self._ssb_phase: float = 0.0
        self._cw_phase: float = 0.0
        self._prev_iq_wfm: complex = 1.0 + 0j
        self._prev_iq_nfm: complex = 1.0 + 0j
        self._decim1_offset: int = 0
        self._decim2_offset: int = 0
        self._wfm_decim2_offset: int = 0
        self._last_hw_center_hz: int = 0

        # AGC & squelch states
        self._agc_gain: float = 1.0
        self._squelch_open: bool = False
        self._current_audio_gain: float = 0.0

        # Welch FFT state
        self._fft_window = np.hanning(self.fft_size).astype(np.float32)
        self._fft_win_pow = float(np.sum(self._fft_window.astype(np.float64)) ** 2)
        self._psd_smooth: Optional[np.ndarray] = None
        self._peak_hold: Optional[np.ndarray] = None

        # Decimation geometry & filter banks
        self._decim1, self._decim2, self._stage1_rate, self._exact_48k = _choose_decimation_factors(
            self.sample_rate_hz
        )
        self._if_rate = AUDIO_SAMPLE_RATE if self._exact_48k else 32_000
        self._build_stage1_filter()
        self._build_wfm_filters()
        self._build_narrow_filters()

        # Advanced audio / decoder subsystems
        self.stereo_rds = FmStereoRdsProcessor(
            stage1_rate=self._stage1_rate,
            decim2=max(1, self._decim2),
            deemphasis_us=self.deemphasis_us,
        )
        self.denoiser = SpectralVoiceDenoiser(sample_rate=AUDIO_SAMPLE_RATE)
        self.ctcss = CtcssDetector(sample_rate=AUDIO_SAMPLE_RATE)
        self.aprs = AprsDecoder(sample_rate=AUDIO_SAMPLE_RATE)
        self.same = NoaaSameDecoder(sample_rate=AUDIO_SAMPLE_RATE)
        self.apt = AptImageDecoder(sample_rate=AUDIO_SAMPLE_RATE)

    def _build_stage1_filter(self) -> None:
        self._decim1, self._decim2, self._stage1_rate, self._exact_48k = _choose_decimation_factors(
            self.sample_rate_hz
        )
        self._if_rate = AUDIO_SAMPLE_RATE if self._exact_48k else 32_000
        # Cutoff at the stage-1 Nyquist: transition-band aliases land above the 85 kHz WFM
        # channel filter, and everything that could alias into a channel is >= 65 dB down.
        cutoff_hz = min(0.5 * self._stage1_rate, 0.45 * self.sample_rate_hz)
        self._stage1_flt = _FirDecimator(self._decim1, self.sample_rate_hz, cutoff_hz)

    def _build_wfm_filters(self) -> None:
        s1_nyq = self._stage1_rate / 2.0
        # 6th-order Butterworth channel LPF 85 kHz
        sos_ch = signal.butter(6, min(0.95, 85_000.0 / s1_nyq), btype="low", output="sos")
        self._wfm_ch_flt = _ComplexSosFilter(sos_ch)

        # 1-pole de-emphasis IIR at stage1_rate
        tau = max(1e-6, self.deemphasis_us * 1e-6)
        alpha = 1.0 / (1.0 + self._stage1_rate * tau)
        self._deemph_b = np.array([alpha], dtype=np.float64)
        self._deemph_a = np.array([1.0, -(1.0 - alpha)], dtype=np.float64)
        self._deemph_zi = np.zeros(1, dtype=np.float64)

        # 15 kHz audio LPF cleanly rejects 19 kHz stereo pilot + hiss before integer ÷decim2
        sos_aud = signal.butter(6, min(0.95, 15_000.0 / s1_nyq), btype="low", output="sos")
        self._wfm_aud_flt = _RealSosFilter(sos_aud)

    def _build_narrow_filters(self) -> None:
        s1_nyq = self._stage1_rate / 2.0
        if_nyq = self._if_rate / 2.0
        bw_half = min(max(self.bandwidth_hz * 0.52, 600.0), 14_000.0)
        sos_s2 = signal.butter(6, min(0.95, bw_half / s1_nyq), btype="low", output="sos")
        self._narrow_ch_flt = _ComplexSosFilter(sos_s2)

        # NFM voice bandpass 280 - 3400 Hz at if_rate (48 kHz)
        sos_nfm = signal.butter(4, [280.0 / if_nyq, 3400.0 / if_nyq], btype="band", output="sos")
        self._nfm_aud_flt = _RealSosFilter(sos_nfm)

        # AM DC-blocking HPF (90 Hz) + LPF (4200 Hz) at if_rate
        sos_am = signal.butter(4, [90.0 / if_nyq, 4200.0 / if_nyq], btype="band", output="sos")
        self._am_aud_flt = _RealSosFilter(sos_am)

        # SSB half-band LPF (1275 Hz) for analytic passband [250..2800 Hz]
        sos_ssb = signal.butter(5, 1275.0 / if_nyq, btype="low", output="sos")
        self._ssb_lpf = _ComplexSosFilter(sos_ssb)

        # CW narrow LPF (350 Hz)
        sos_cw = signal.butter(4, 350.0 / if_nyq, btype="low", output="sos")
        self._cw_lpf = _ComplexSosFilter(sos_cw)

    def notify_retune(self) -> None:
        """Reset transient discriminator/filter state cleanly on frequency change."""
        with self._lock:
            self._notify_retune_unlocked()

    def _notify_retune_unlocked(self) -> None:
        self._prev_iq_wfm = 1.0 + 0j
        self._prev_iq_nfm = 1.0 + 0j
        self._deemph_zi.fill(0.0)
        self._stage1_flt.reset()
        self._wfm_ch_flt.reset()
        self._wfm_aud_flt.reset()
        self._narrow_ch_flt.reset()
        self._nfm_aud_flt.reset()
        self._am_aud_flt.reset()
        self._ssb_lpf.reset()
        self._cw_lpf.reset()
        self._agc_gain = 1.0
        self._current_audio_gain = 0.0
        self._squelch_hold_blocks = 0
        self.stereo_rds.reset()
        self.denoiser.reset()
        self.ctcss.reset()
        self.aprs.reset()
        self.same.reset()

    def configure(
        self,
        *,
        sample_rate_hz: Optional[int] = None,
        mode: Optional[DemodMode] = None,
        bandwidth_hz: Optional[int] = None,
        squelch_auto: Optional[bool] = None,
        squelch_threshold_db: Optional[float] = None,
        volume: Optional[float] = None,
        muted: Optional[bool] = None,
        deemphasis_us: Optional[int] = None,
        stereo_fm: Optional[bool] = None,
        noise_reduction: Optional[bool] = None,
        ctcss_squelch_hz: Optional[float] = None,
        enable_digital_decoders: Optional[bool] = None,
    ) -> None:
        with self._lock:
            self._configure_unlocked(
                sample_rate_hz=sample_rate_hz,
                mode=mode,
                bandwidth_hz=bandwidth_hz,
                squelch_auto=squelch_auto,
                squelch_threshold_db=squelch_threshold_db,
                volume=volume,
                muted=muted,
                deemphasis_us=deemphasis_us,
                stereo_fm=stereo_fm,
                noise_reduction=noise_reduction,
                ctcss_squelch_hz=ctcss_squelch_hz,
                enable_digital_decoders=enable_digital_decoders,
            )

    def _configure_unlocked(
        self,
        *,
        sample_rate_hz: Optional[int] = None,
        mode: Optional[DemodMode] = None,
        bandwidth_hz: Optional[int] = None,
        squelch_auto: Optional[bool] = None,
        squelch_threshold_db: Optional[float] = None,
        volume: Optional[float] = None,
        muted: Optional[bool] = None,
        deemphasis_us: Optional[int] = None,
        stereo_fm: Optional[bool] = None,
        noise_reduction: Optional[bool] = None,
        ctcss_squelch_hz: Optional[float] = None,
        enable_digital_decoders: Optional[bool] = None,
    ) -> None:
        if sample_rate_hz is not None and int(sample_rate_hz) != self.sample_rate_hz:
            self.sample_rate_hz = int(sample_rate_hz)
            self._build_stage1_filter()
            self._build_wfm_filters()
            self._build_narrow_filters()
            self.stereo_rds.configure(
                stage1_rate=self._stage1_rate,
                decim2=max(1, self._decim2),
                deemphasis_us=self.deemphasis_us,
            )
            self._decim1_offset = 0
            self._decim2_offset = 0
            self._wfm_decim2_offset = 0
            self.reset_spectrum()
        if mode is not None and mode != self.mode:
            self.mode = mode
            self._agc_gain = 1.0
        if bandwidth_hz is not None and int(bandwidth_hz) != self.bandwidth_hz:
            self.bandwidth_hz = max(400, int(bandwidth_hz))
            self._build_narrow_filters()
        if deemphasis_us is not None and int(deemphasis_us) != self.deemphasis_us:
            self.deemphasis_us = int(deemphasis_us)
            self._build_wfm_filters()
            self.stereo_rds.configure(deemphasis_us=self.deemphasis_us)
        if squelch_auto is not None:
            self.squelch_auto = bool(squelch_auto)
        if squelch_threshold_db is not None:
            self.squelch_threshold_db = max(0.0, float(squelch_threshold_db))
        if volume is not None:
            self.volume = max(0.0, min(1.5, float(volume)))
        if muted is not None:
            self.muted = bool(muted)
        if stereo_fm is not None:
            self.stereo_fm = bool(stereo_fm)
            self.stereo_rds.configure(stereo_enabled=self.stereo_fm)
        if noise_reduction is not None:
            self.noise_reduction = bool(noise_reduction)
            if not self.noise_reduction:
                self.denoiser.reset()
        if ctcss_squelch_hz is not None:
            self.ctcss_squelch_hz = max(0.0, float(ctcss_squelch_hz))
        if enable_digital_decoders is not None:
            self.enable_digital_decoders = bool(enable_digital_decoders)

    def reset_spectrum(self) -> None:
        self._psd_smooth = None
        self._peak_hold = None

    def _compute_psd(self, iq: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        """Compute Welch-averaged PSD across up to 4 segments for low-variance spectrum & SNR."""
        n = self.fft_size
        total = len(iq)
        if total < n:
            seg = np.zeros(n, dtype=np.complex64)
            seg[:total] = iq
            spec = np.fft.fftshift(np.fft.fft(seg * self._fft_window))
            pwr = (np.abs(spec).astype(np.float64) ** 2) / max(self._fft_win_pow, 1.0)
        else:
            max_segs = 2
            avail = total // n
            n_segs = min(max_segs, max(1, avail))
            stride = (total - n) // max(1, n_segs - 1) if n_segs > 1 else n
            acc = np.zeros(n, dtype=np.float64)
            # Batched FFT across all Welch segments in one call
            starts = [s * stride for s in range(n_segs)]
            segs = np.stack([iq[st : st + n] for st in starts]) * self._fft_window
            spec = np.fft.fft(segs, axis=1)
            mag2 = spec.real * spec.real + spec.imag * spec.imag
            acc = np.fft.fftshift(mag2.sum(axis=0)).astype(np.float64)
            pwr = acc / float(n_segs * max(self._fft_win_pow, 1.0))

        psd_db = (10.0 * np.log10(pwr + 1e-18)).astype(np.float32)

        if self._psd_smooth is None or len(self._psd_smooth) != n:
            self._psd_smooth = psd_db.copy()
            self._peak_hold = psd_db.copy()
        else:
            self._psd_smooth = 0.60 * self._psd_smooth + 0.40 * psd_db
            self._peak_hold = np.maximum(self._peak_hold - 0.12, psd_db)

        # Robust noise floor from inner 76% of spectrum excluding +/-15 kHz around 0 Hz DC
        margin = int(n * 0.12)
        dc_half = max(2, int(round(15_000.0 / (self.sample_rate_hz / float(n)))))
        mid = n // 2
        inner_parts = [psd_db[margin : mid - dc_half], psd_db[mid + dc_half : n - margin]]
        inner = np.concatenate([p for p in inner_parts if len(p) > 0])
        if len(inner) > 0:
            # Estimate noise-floor spread from the lower tail (p40 - p15) so strong neighboring
            # broadcast stations in the upper percentiles never artificially inflate Auto-Squelch.
            p15, p40 = np.percentile(inner, [15, 40])
            noise_floor_db = float(p40)
            spread = max(1.0, min(6.0, float(p40 - p15)))
            self._auto_sq_sigma_db = 0.85 * self._auto_sq_sigma_db + 0.15 * spread
        else:
            noise_floor_db = float(np.median(psd_db))
        return self._psd_smooth.copy(), self._peak_hold.copy(), noise_floor_db

    def _compute_auto_squelch_db(self) -> float:
        sigma = self._auto_sq_sigma_db
        if self.mode == DemodMode.WFM:
            return min(7.5, max(3.5, 2.0 + 1.10 * sigma))
        if self.mode == DemodMode.NFM:
            return min(12.5, max(5.0, 3.0 + 1.45 * sigma))
        if self.mode == DemodMode.AM:
            return min(12.0, max(4.8, 2.8 + 1.35 * sigma))
        return min(10.0, max(3.8, 2.4 + 1.15 * sigma))

    def _apply_agc(self, audio: np.ndarray, target_rms: float = 0.28, max_gain: float = 16.0) -> np.ndarray:
        if len(audio) == 0:
            return audio
        rms = float(np.sqrt(np.mean(audio * audio)) + 1e-7)
        desired = min(max_gain, target_rms / rms)
        if desired < self._agc_gain:
            self._agc_gain = 0.60 * self._agc_gain + 0.40 * desired
        else:
            self._agc_gain = 0.90 * self._agc_gain + 0.10 * desired
        out = audio * self._agc_gain
        return np.tanh(out * 0.95).astype(np.float32)

    def _decimate_fallback_to_48k(self, audio_src: np.ndarray, src_rate: int) -> np.ndarray:
        if len(audio_src) == 0 or src_rate == AUDIO_SAMPLE_RATE:
            return audio_src.astype(np.float32, copy=False)
        g = math.gcd(AUDIO_SAMPLE_RATE, src_rate)
        up = AUDIO_SAMPLE_RATE // g
        down = src_rate // g
        return signal.resample_poly(audio_src, up, down).astype(np.float32)

    def process_block(
        self,
        iq: np.ndarray,
        hw_center_hz: int,
        tune_freq_hz: int,
        sample_rate_hz: Optional[int] = None,
    ) -> tuple[np.ndarray, DspTelemetry]:
        """Process one complex64 IQ block into click-free 48 kHz float32 audio + spectrum telemetry."""
        with self._lock:
            return self._process_block_unlocked(iq, hw_center_hz, tune_freq_hz, sample_rate_hz)

    def _nco_phasor(self, step: float, n: int) -> np.ndarray:
        c_step, c_n, c_vec = self._nco_cache
        if c_vec is None or c_step != step or c_n != n:
            c_vec = np.exp(1j * step * np.arange(n, dtype=np.float64)).astype(np.complex64)
            self._nco_cache = (step, n, c_vec)
        return c_vec

    def _process_block_unlocked(
        self,
        iq: np.ndarray,
        hw_center_hz: int,
        tune_freq_hz: int,
        sample_rate_hz: Optional[int] = None,
    ) -> tuple[np.ndarray, DspTelemetry]:
        if sample_rate_hz is not None and int(sample_rate_hz) != self.sample_rate_hz:
            self._configure_unlocked(sample_rate_hz=sample_rate_hz)

        if hw_center_hz != self._last_hw_center_hz:
            self._last_hw_center_hz = hw_center_hz
            self.reset_spectrum()

        if len(iq) == 0:
            empty = np.zeros(0, dtype=np.float32)
            zeros = np.full(self.fft_size, -90.0, dtype=np.float32)
            return empty, DspTelemetry(
                psd_db=zeros,
                peak_hold_db=zeros,
                noise_floor_db=-90.0,
                channel_db=-90.0,
                snr_db=0.0,
                s_units=0.0,
                s_label="S0",
                squelch_open=False,
                audio_rms=0.0,
                hw_center_hz=hw_center_hz,
                sample_rate_hz=self.sample_rate_hz,
            )

        # 1. Remove RTL2832U ADC DC offset smoothly
        block_mean = complex(np.mean(iq))
        self._dc_est = 0.96 * self._dc_est + 0.04 * block_mean
        iq_clean = iq - np.complex64(self._dc_est)

        # 2. Welch-averaged spectrum PSD & spur-immune channel SNR
        psd_db, peak_hold_db, noise_floor_db = self._compute_psd(iq_clean)

        offset_hz = float(tune_freq_hz - hw_center_hz)
        channel_db, snr_db = measure_channel_snr_db(
            psd_db,
            noise_floor_db,
            offset_hz,
            float(self.bandwidth_hz),
            self.sample_rate_hz,
        )
        s_units, s_label = db_to_s_meter(channel_db)

        # 3. Adaptive Auto-Squelch or manual squelch with 2.2 dB hysteresis + syllable/flutter holdover
        eff_thresh = self._compute_auto_squelch_db() if self.squelch_auto else self.squelch_threshold_db
        if not self.squelch_auto and eff_thresh <= 0.05:
            self._squelch_open = True
            self._squelch_hold_blocks = 0
        elif snr_db >= eff_thresh:
            self._squelch_open = True
            self._squelch_hold_blocks = 12 if self.mode in (DemodMode.USB, DemodMode.LSB, DemodMode.CW) else 5
        elif self._squelch_open:
            if snr_db >= (eff_thresh - 2.2):
                self._squelch_hold_blocks = max(self._squelch_hold_blocks, 2)
            elif self._squelch_hold_blocks > 0:
                self._squelch_hold_blocks -= 1
            else:
                self._squelch_open = False

        # 4. Continuous-phase NCO shift to 0 Hz baseband
        n = len(iq_clean)
        if abs(offset_hz) > 0.5:
            step = -2.0 * math.pi * offset_hz / float(self.sample_rate_hz)
            # Cached unit phasor table rotated by the running phase (no per-block exp())
            rot = np.complex64(complex(math.cos(self._nco_phase), math.sin(self._nco_phase)))
            mixed = iq_clean * (self._nco_phasor(step, n) * rot)
            self._nco_phase = float((self._nco_phase + step * n) % (2.0 * math.pi))
        else:
            mixed = iq_clean

        # 5. Stage 1 stateful decimation -> stage1_rate (240 kHz or 288 kHz)
        if self._decim1 > 1:
            s1 = self._stage1_flt.process(mixed)
        else:
            s1 = mixed

        # 6. Demodulate according to mode -> exact 48 kHz audio (stereo for WFM) + digital decoders
        new_msgs: list[DecodedMessage] = []
        rds_info: Optional[RdsInfo] = None
        ctcss_hz: Optional[float] = None

        if len(s1) == 0:
            audio_48k = np.zeros(0, dtype=np.float32)
        elif self.mode == DemodMode.WFM:
            x_wfm = self._wfm_ch_flt.filter(s1)
            prev_arr = np.empty(len(x_wfm), dtype=np.complex64)
            prev_arr[0] = np.complex64(self._prev_iq_wfm)
            prev_arr[1:] = x_wfm[:-1]
            self._prev_iq_wfm = complex(x_wfm[-1])

            prod = x_wfm * np.conj(prev_arr)
            mpx = np.angle(prod).astype(np.float64) * (self._stage1_rate / (2.0 * math.pi * 75_000.0))

            if self._exact_48k:
                self.stereo_rds.configure(stereo_enabled=self.stereo_fm)
                audio_48k = self.stereo_rds.process_mpx(mpx)
                rds_info = self.stereo_rds.get_info()
            else:
                deemph, self._deemph_zi = signal.lfilter(self._deemph_b, self._deemph_a, mpx, zi=self._deemph_zi)
                aud_s1 = self._wfm_aud_flt.filter(deemph)
                mono = self._decimate_fallback_to_48k(aud_s1, self._stage1_rate)
                mono = (np.tanh(mono * 0.90) * 0.85).astype(np.float32)
                audio_48k = np.column_stack((mono, mono))
        else:
            # Narrowband stage 2 stateful decimation -> 48 kHz complex IF (or 32 kHz fallback)
            flt2 = self._narrow_ch_flt.filter(s1)
            n_s1 = len(flt2)
            decim2_nb = self._decim2 if self._exact_48k else max(1, self._stage1_rate // self._if_rate)
            x_if = flt2[self._decim2_offset :: decim2_nb]
            self._decim2_offset = (decim2_nb - ((n_s1 - self._decim2_offset) % decim2_nb)) % decim2_nb

            if self.noise_reduction and len(x_if) > 0:
                x_if = impulse_noise_blanker(x_if)

            if len(x_if) == 0:
                audio_48k = np.zeros(0, dtype=np.float32)
            elif self.mode == DemodMode.NFM:
                prev_arr = np.empty(len(x_if), dtype=np.complex64)
                prev_arr[0] = np.complex64(self._prev_iq_nfm)
                prev_arr[1:] = x_if[:-1]
                self._prev_iq_nfm = complex(x_if[-1])

                prod = x_if * np.conj(prev_arr)
                demod = np.angle(prod).astype(np.float32) * (self._if_rate / (2.0 * math.pi * 4_000.0))

                # Sub-audible CTCSS tone detection on raw NFM discriminator before voice HPF
                if self._exact_48k and self._squelch_open:
                    ctcss_hz = self.ctcss.process(demod)

                aud_if = self._nfm_aud_flt.filter(demod)
                aud_if = self._apply_agc(aud_if, target_rms=0.28, max_gain=6.0)
                audio_48k = aud_if if self._exact_48k else self._decimate_fallback_to_48k(aud_if, self._if_rate)

                # Built-in zero-setup digital decoders (only on active/open channels)
                if self.enable_digital_decoders and self._squelch_open and len(audio_48k) > 0:
                    if 144_000_000 <= tune_freq_hz <= 146_000_000:
                        new_msgs.extend(self.aprs.process(audio_48k))
                    if 162_350_000 <= tune_freq_hz <= 162_600_000:
                        new_msgs.extend(self.same.process(audio_48k))
                    if 137_000_000 <= tune_freq_hz <= 138_100_000:
                        self.apt.process(audio_48k)
            elif self.mode == DemodMode.AM:
                env = np.abs(x_if).astype(np.float32)
                aud_if = self._am_aud_flt.filter(env)
                aud_if = self._apply_agc(aud_if, target_rms=0.28, max_gain=18.0)
                audio_48k = aud_if if self._exact_48k else self._decimate_fallback_to_48k(aud_if, self._if_rate)
            elif self.mode in (DemodMode.USB, DemodMode.LSB):
                m_if = len(x_if)
                shift_hz = 1525.0 if self.mode == DemodMode.USB else -1525.0
                step_ssb = 2.0 * math.pi * shift_hz / float(self._if_rate)
                ph = self._ssb_phase + step_ssb * np.arange(m_if, dtype=np.float64)
                self._ssb_phase = float((self._ssb_phase + step_ssb * m_if) % (2.0 * math.pi))
                shifted = x_if * np.exp(-1j * ph).astype(np.complex64)
                filtered = self._ssb_lpf.filter(shifted)
                aud_if = (filtered * np.exp(1j * ph).astype(np.complex64)).real.astype(np.float32)
                aud_if = self._apply_agc(aud_if, target_rms=0.26, max_gain=20.0)
                audio_48k = aud_if if self._exact_48k else self._decimate_fallback_to_48k(aud_if, self._if_rate)
            else:  # CW
                m_if = len(x_if)
                filtered = self._cw_lpf.filter(x_if)
                step_cw = 2.0 * math.pi * 700.0 / float(self._if_rate)
                ph = self._cw_phase + step_cw * np.arange(m_if, dtype=np.float64)
                self._cw_phase = float((self._cw_phase + step_cw * m_if) % (2.0 * math.pi))
                aud_if = (filtered * np.exp(1j * ph).astype(np.complex64)).real.astype(np.float32)
                aud_if = self._apply_agc(aud_if, target_rms=0.24, max_gain=22.0)
                audio_48k = aud_if if self._exact_48k else self._decimate_fallback_to_48k(aud_if, self._if_rate)

            if self.noise_reduction and len(audio_48k) > 0:
                audio_48k = self.denoiser.process(audio_48k)

        # Optional CTCSS tone squelch gating on NFM
        tone_ok = True
        if self.mode == DemodMode.NFM and self.ctcss_squelch_hz > 1.0:
            tone_ok = ctcss_hz is not None and abs(ctcss_hz - self.ctcss_squelch_hz) <= 1.8

        # 7. Clickless volume + squelch gain ramp (handles both 1D mono and 2D stereo)
        target_gain = 0.0 if (self.muted or not self._squelch_open or not tone_ok) else self.volume
        if len(audio_48k) > 0:
            if abs(target_gain - self._current_audio_gain) > 1e-4:
                ramp_len = min(len(audio_48k), 576)
                ramp = np.linspace(self._current_audio_gain, target_gain, ramp_len, dtype=np.float32)
                if audio_48k.ndim == 2:
                    audio_48k[:ramp_len] *= ramp[:, None]
                    if ramp_len < len(audio_48k):
                        audio_48k[ramp_len:] *= target_gain
                else:
                    audio_48k[:ramp_len] *= ramp
                    if ramp_len < len(audio_48k):
                        audio_48k[ramp_len:] *= target_gain
                self._current_audio_gain = target_gain
            else:
                audio_48k *= target_gain

            audio_48k = np.clip(audio_48k, -0.98, 0.98)
            audio_rms = float(np.sqrt(np.mean(audio_48k * audio_48k)))
        else:
            audio_rms = 0.0

        telemetry = DspTelemetry(
            psd_db=psd_db,
            peak_hold_db=peak_hold_db,
            noise_floor_db=noise_floor_db,
            channel_db=channel_db,
            snr_db=snr_db,
            s_units=s_units,
            s_label=s_label,
            squelch_open=self._squelch_open and tone_ok,
            audio_rms=audio_rms,
            hw_center_hz=hw_center_hz,
            sample_rate_hz=self.sample_rate_hz,
            rds=rds_info,
            ctcss_hz=ctcss_hz,
            new_messages=tuple(new_msgs),
            apt_lines=self.apt.line_count,
            squelch_auto=self.squelch_auto,
            effective_squelch_db=eff_thresh,
        )
        return audio_48k, telemetry

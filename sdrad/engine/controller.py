"""Central thread-safe RadioController orchestrating hardware, DSP, audio, recorder & scanner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import queue
import threading
import time
from typing import Callable, Optional

import numpy as np

from sdrad.logging_util import get_logger

from sdrad.bands import (
    DEFAULT_BANDWIDTH_HZ,
    DemodMode,
    TuneTarget,
    find_band_for_freq,
    find_channel_for_freq,
    get_band,
    infer_mode_for_freq,
    parse_quick_tune,
)
from sdrad.chirp_io import export_presets_chirp_csv, export_presets_json, import_presets_file
from sdrad.engine.adsb import ADSB_FREQ_HZ, ADSB_SAMPLE_RATE_HZ, AdsbDecoder, AdsbSbsServer
from sdrad.engine.audio import AudioSink
from sdrad.engine.decoders import DecodedMessage
from sdrad.engine.dsp import AUDIO_SAMPLE_RATE, DspPipeline, DspTelemetry
from sdrad.engine.hardware import (
    BaseRFSource,
    DeviceInfo,
    RtlSdrDevice,
    SimulatedRFSource,
    create_rf_source,
    discover_all_sdr_devices,
)
from sdrad.international import REGIONS_BY_ID, get_region, get_starter_presets_for_region
from sdrad.engine.recorder import WavRecorder
from sdrad.engine.timeshift import TimeshiftBuffer
from sdrad.engine.scanner import (
    ChatterEvent,
    ChatterScanner,
    ScanSourceMode,
    ScanState,
    build_band_candidates,
    build_custom_candidates,
    build_preset_candidates,
)
from sdrad.presets import Preset, RadioSettings, UserConfigStore


DEFAULT_LO_OFFSET_HZ = 250_000


@dataclass
class RadioSnapshot:
    freq_hz: int
    hw_center_hz: int
    sample_rate_hz: int
    band_id: str
    region_id: str
    sdr_uri: str
    mode: DemodMode
    bandwidth_hz: int
    channel_code: str
    channel_name: str
    auto_mode: bool
    volume: float
    muted: bool
    squelch_auto: bool
    squelch_snr_db: float
    effective_squelch_db: float
    is_recording: bool
    recording_sec: float
    is_replaying: bool
    replay_remaining_sec: float
    stereo_fm: bool
    noise_reduction: bool
    ctcss_squelch_hz: float
    scanner_state: ScanState
    scanner_status: str
    device_label: str
    is_simulator: bool
    audio_backend: str
    telemetry: Optional[DspTelemetry]


class RadioController:
    """Thread-safe controller bridging the real-time SDR engine and the PyQt6 UI."""

    def __init__(
        self,
        config_store: Optional[UserConfigStore] = None,
        force_demo: bool = False,
        device_index: int = 0,
        sdr_uri: Optional[str] = None,
        region_id: Optional[str] = None,
        host_audio_enabled: bool = True,
    ) -> None:
        self.config_store = config_store or UserConfigStore()
        self.settings: RadioSettings = self.config_store.load()
        self._force_demo = force_demo
        self._device_index = device_index
        self._host_audio_enabled = bool(host_audio_enabled)
        self.sdr_uri: str = "sim:demo" if force_demo else (sdr_uri or self.settings.sdr_uri or "auto")
        self.region_id: str = (
            region_id if (region_id and region_id in REGIONS_BY_ID) else self.settings.region_id
        )
        if self.region_id not in REGIONS_BY_ID:
            self.region_id = "americas"

        self._lock = threading.RLock()
        self._devices_lock = threading.Lock()
        self._device_cache: Optional[list[DeviceInfo]] = None
        self._started = False

        # Active tuning state
        self.freq_hz: int = self.settings.freq_hz
        self.band_id: str = self.settings.band_id
        try:
            self.mode: DemodMode = DemodMode(self.settings.mode)
        except ValueError:
            self.mode = DemodMode.WFM
        self.bandwidth_hz: int = DEFAULT_BANDWIDTH_HZ[self.mode]
        self.auto_mode: bool = self.settings.auto_mode
        self.muted: bool = False
        self._scanner_mute_override: bool = False

        # Subsystems
        self.source: Optional[BaseRFSource] = None
        self.device_label: str = "Not Connected"
        self.dsp = DspPipeline(
            sample_rate_hz=self.settings.sample_rate_hz,
            fft_size=2048,
            deemphasis_us=self.settings.deemphasis_us,
        )
        self.dsp.configure(
            mode=self.mode,
            bandwidth_hz=self.bandwidth_hz,
            squelch_auto=self.settings.squelch_auto,
            squelch_threshold_db=self.settings.squelch_snr_db,
            volume=self.settings.volume,
            stereo_fm=self.settings.stereo_fm,
            noise_reduction=self.settings.noise_reduction,
            ctcss_squelch_hz=self.settings.ctcss_squelch_hz,
        )
        self.audio = AudioSink(sample_rate=AUDIO_SAMPLE_RATE, channels=2)
        self._audio_listeners_lock = threading.Lock()
        self._audio_listeners: list[queue.Queue[bytes]] = []
        self.retune_seq: int = 0
        self.recorder = WavRecorder(sample_rate=AUDIO_SAMPLE_RATE)
        self.timeshift = TimeshiftBuffer(sample_rate=AUDIO_SAMPLE_RATE, max_seconds=30.0)
        self.adsb = AdsbDecoder(expiry_sec=90.0)
        if self.settings.home_lat is not None and self.settings.home_lon is not None:
            self.adsb.set_home_location(self.settings.home_lat, self.settings.home_lon)
        self.adsb_sbs: Optional[AdsbSbsServer] = None
        self.app_mode: str = "radio"  # "radio" or "adsb"
        self._switching_mode: bool = False
        self._saved_radio_state: Optional[tuple[int, DemodMode, str, int]] = None
        self._saved_radio_gain: Optional[tuple[bool, int]] = None
        self.decoded_messages: list[DecodedMessage] = []
        self.scanner = ChatterScanner(
            threshold_db=max(2.0, self.settings.squelch_snr_db),
            hang_time_sec=self.settings.hang_time_sec,
        )
        self.scanner.lockout_freqs_hz = list(self.settings.lockout_freqs_hz)

        self._latest_telemetry: Optional[DspTelemetry] = None
        self._on_chatter_event: Optional[Callable[[ChatterEvent], None]] = None
        self._manual_recording: bool = False
        self._log = get_logger("sdrad.controller")
        self._last_overrun_log_ts: float = 0.0

    def set_chatter_event_callback(self, cb: Optional[Callable[[ChatterEvent], None]]) -> None:
        self._on_chatter_event = cb

    def list_available_devices(self, refresh: bool = False) -> list[DeviceInfo]:
        """Return connected SDRs. Cached after the first probe; pass `refresh=True` to rescan USB."""
        with self._devices_lock:
            if refresh or self._device_cache is None:
                self._device_cache = discover_all_sdr_devices(
                    saved_rtltcp=self.settings.rtltcp_address,
                    custom_soapy=self.settings.custom_soapy_args,
                )
            return list(self._device_cache)

    def _freq_bounds(self) -> tuple[int, int]:
        if self.source is not None:
            return int(self.source.min_freq_hz), int(self.source.max_freq_hz)
        return 100_000, 6_000_000_000

    def select_region(self, region_id: str) -> None:
        """Switch active international region (updates FM band, regional channels & de-emphasis)."""
        if region_id not in REGIONS_BY_ID:
            return
        with self._lock:
            reg = get_region(region_id)
            self.region_id = reg.id
            self.settings.region_id = reg.id
            self.settings.deemphasis_us = reg.deemphasis_us
            self.dsp.configure(deemphasis_us=reg.deemphasis_us)
            self.save_settings()

    def load_region_starter_presets(self, region_id: str, replace: bool = False) -> int:
        """Import a region's curated starter presets into My Presets."""
        starters = get_starter_presets_for_region(region_id)
        with self._lock:
            if replace:
                self.settings.presets = []
            added = 0
            for wp in starters:
                if any(abs(p.freq_hz - wp.freq_hz) <= 1_000 for p in self.settings.presets):
                    continue
                self.settings.presets.append(
                    Preset(
                        name=wp.name,
                        freq_hz=wp.freq_hz,
                        mode=wp.mode,
                        bandwidth_hz=wp.bandwidth_hz,
                        band_id=wp.band_id,
                    )
                )
                added += 1
            self.save_settings()
            return added

    def select_sdr_device(self, uri: str) -> tuple[bool, str]:
        """Hot-swap the live RF source to any RTL-SDR, SoapySDR, rtl_tcp://, or simulator URI."""
        with self._lock:
            was_started = self._started
            prev_uri = self.sdr_uri
            if self.source is not None:
                self.source.close()
                self.source = None

            ok, msg = self._try_open_uri(uri)
            if ok:
                self.sdr_uri = uri
                if not uri.startswith("sim"):
                    self.settings.sdr_uri = uri
                    self._force_demo = False
                else:
                    self._force_demo = True
                self.save_settings()
            else:
                # Gracefully fall back to previous working source or simulator
                fb_ok, _ = self._try_open_uri(prev_uri if prev_uri != uri else "sim:demo")
                if not fb_ok:
                    self._try_open_uri("sim:demo")

            self._tune_internal(self.freq_hz, force_hw_retune=True)
            if was_started and self.source is not None:
                self.source.start_stream(self._on_iq_block)
            return ok, msg

    def start(self, use_demo: Optional[bool] = None, device_index: Optional[int] = None) -> None:
        with self._lock:
            if self._started:
                return
            if use_demo is not None:
                self._force_demo = use_demo
            if device_index is not None:
                self._device_index = device_index

            self._open_source()
            if self._host_audio_enabled:
                self.audio.start()
            self._tune_internal(self.freq_hz, force_hw_retune=True)
            assert self.source is not None
            self.source.start_stream(self._on_iq_block)
            if self.settings.adsb_sbs_enabled:
                self.set_sbs_enabled(True)
            self._started = True

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
            self.save_settings()
            if self.adsb_sbs is not None:
                self.adsb.set_sbs_server(None)
                self.adsb_sbs.stop()
                self.adsb_sbs = None
            if self.recorder.is_recording:
                self.recorder.stop()
            if self.source is not None:
                self.source.close()
                self.source = None
            self.audio.stop()

    def switch_source(self, use_demo: bool, device_index: int = 0) -> str:
        target_uri = "sim:demo" if use_demo else f"rtlsdr:{max(0, device_index)}"
        self.select_sdr_device(target_uri)
        return self.device_label

    def _try_open_uri(self, uri: str) -> tuple[bool, str]:
        src = create_rf_source(uri, sample_rate_hz=self.settings.sample_rate_hz)
        try:
            src.gain_auto = self.settings.gain_auto
            src.gain_tenth_db = self.settings.gain_tenth_db
            src.ppm = self.settings.ppm
            src.bias_tee = self.settings.bias_tee
            src.direct_sampling = self.settings.direct_sampling
            src.upconverter_offset_hz = self.settings.upconverter_offset_hz
            # Tune to the final LO during open() so startup never issues a second retune
            src.center_freq_hz = self._compute_lo_for_target(self.freq_hz, src.sample_rate_hz)
            src.open()
            self.source = src
            self.dsp.configure(sample_rate_hz=src.sample_rate_hz)
            if src.is_simulator:
                self.device_label = "Demo RF Signal Generator"
            elif isinstance(src, RtlSdrDevice):
                self.device_label = f"RTL-SDR / Nooelec {src.tuner_name} • Live"
            else:
                self.device_label = f"{src.tuner_name} • Live"
            self._log.info(
                "Opened SDR source uri=%s label=%s sr=%d gain_auto=%s gain=%.1fdB",
                uri,
                self.device_label,
                src.sample_rate_hz,
                src.gain_auto,
                src.gain_tenth_db / 10.0,
            )
            return True, self.device_label
        except Exception as exc:
            self._log.warning("Failed to open SDR source uri=%s: %s", uri, exc)
            try:
                src.close()
            except Exception:
                pass
            return False, str(exc)

    def _open_source(self) -> None:
        target_uri = "sim:demo" if self._force_demo else (
            self.sdr_uri if self.sdr_uri != "auto" else f"rtlsdr:{self._device_index}"
        )
        if not self._force_demo and self.sdr_uri == "auto":
            ok, _ = self._try_open_uri("auto")
            if ok:
                return
        else:
            ok, _ = self._try_open_uri(target_uri)
            if ok:
                return
            if target_uri != "auto" and not self._force_demo:
                ok_auto, _ = self._try_open_uri("auto")
                if ok_auto:
                    return

        # Final safe fallback to Demo RF Simulator
        self._try_open_uri("sim:demo")

    def _compute_lo_for_target(self, target_freq_hz: int, sample_rate_hz: int) -> int:
        # Place LO +250 kHz above target (or -250 kHz near hardware ceiling) so target avoids 0 Hz DC spike
        _, max_f = self._freq_bounds()
        offset = DEFAULT_LO_OFFSET_HZ if sample_rate_hz >= 1_000_000 else 100_000
        if target_freq_hz + offset > max_f - 500_000:
            return target_freq_hz - offset
        return target_freq_hz + offset

    def _tune_internal(self, freq_hz: int, force_hw_retune: bool = False) -> None:
        min_f, max_f = self._freq_bounds()
        freq_hz = max(min_f, min(max_f, int(freq_hz)))
        self.freq_hz = freq_hz
        self.settings.freq_hz = freq_hz
        if self.source is None:
            return
        fs = self.source.sample_rate_hz
        cur_lo = self.source.center_freq_hz
        offset = freq_hz - cur_lo
        # Keep digital NCO tuning instant when safely inside passband and away from 0 Hz DC spike
        if (
            not force_hw_retune
            and abs(offset) <= int(fs * 0.36)
            and abs(offset) >= 20_000
        ):
            return
        new_lo = self._compute_lo_for_target(freq_hz, fs)
        self.source.set_center_freq(new_lo)

    def tune(
        self,
        freq_hz: int,
        *,
        mode: Optional[DemodMode] = None,
        bandwidth_hz: Optional[int] = None,
        band_id: Optional[str] = None,
        stop_scanner: bool = True,
    ) -> None:
        with self._lock:
            if stop_scanner and self.scanner.is_active:
                self.scanner.stop()
                self._scanner_mute_override = False
                self._sync_dsp_mute()

            min_f, max_f = self._freq_bounds()
            freq_hz = max(min_f, min(max_f, int(freq_hz)))
            if band_id is not None:
                self.band_id = band_id
                self.settings.band_id = band_id

            if mode is not None:
                self.mode = mode
            elif self.auto_mode:
                self.mode = infer_mode_for_freq(freq_hz)

            self.bandwidth_hz = bandwidth_hz if bandwidth_hz is not None else DEFAULT_BANDWIDTH_HZ[self.mode]
            self.settings.mode = self.mode.value
            self.dsp.configure(mode=self.mode, bandwidth_hz=self.bandwidth_hz)
            self.dsp.notify_retune()
            self.audio.flush()
            self._flush_audio_listeners()
            self._tune_internal(freq_hz)

    def quick_tune(self, query: str) -> Optional[TuneTarget]:
        target = parse_quick_tune(query, active_band_id=self.band_id, region_id=self.region_id)
        if target is None:
            return None
        self.tune(
            target.freq_hz,
            mode=target.mode if (self.auto_mode or target.channel is not None) else None,
            bandwidth_hz=target.bandwidth_hz,
            band_id=target.band_id,
            stop_scanner=True,
        )
        return target

    def select_band(self, band_id: str) -> None:
        band = get_band(band_id, region_id=self.region_id)
        with self._lock:
            self.band_id = band.id
            self.settings.band_id = band.id
            # Pick a natural starting channel in the band if current freq is outside it
            if not (band.start_hz <= self.freq_hz <= band.end_hz):
                if band.id == "fm":
                    start_f = 99_500_000
                elif band.id == "marine":
                    start_f = 156_800_000
                elif band.id == "cb":
                    start_f = 27_185_000
                elif band.id == "ham2m":
                    start_f = 146_520_000
                elif band.id == "ham70cm":
                    start_f = 446_000_000
                elif band.id == "air":
                    start_f = 123_450_000
                elif band.channels:
                    start_f = band.channels[0].freq_hz
                else:
                    start_f = band.start_hz
            else:
                start_f = self.freq_hz
            self.tune(
                start_f,
                mode=band.default_mode,
                bandwidth_hz=band.bandwidth_hz,
                band_id=band.id,
                stop_scanner=True,
            )

    def step_frequency(self, steps: int, custom_step_hz: Optional[int] = None) -> None:
        with self._lock:
            band = get_band(self.band_id, region_id=self.region_id)
            step = custom_step_hz if custom_step_hz is not None else band.step_hz
            new_freq = self.freq_hz + steps * step
            self.tune(new_freq, stop_scanner=True)

    def step_channel(self, delta: int) -> None:
        """Step to previous (-1) or next (+1) named channel in the current band."""
        with self._lock:
            band = get_band(self.band_id, region_id=self.region_id)
            if not band.channels:
                self.step_frequency(delta)
                return
            channels = sorted(band.channels, key=lambda c: c.freq_hz)
            # Find nearest index
            idx = min(range(len(channels)), key=lambda i: abs(channels[i].freq_hz - self.freq_hz))
            new_idx = (idx + delta) % len(channels)
            ch = channels[new_idx]
            self.tune(ch.freq_hz, mode=ch.mode, bandwidth_hz=ch.bandwidth_hz, band_id=band.id, stop_scanner=True)

    def set_mode(self, mode: DemodMode, auto_mode: Optional[bool] = None) -> None:
        with self._lock:
            if auto_mode is not None:
                self.auto_mode = auto_mode
                self.settings.auto_mode = auto_mode
            self.mode = mode
            self.bandwidth_hz = DEFAULT_BANDWIDTH_HZ[mode]
            self.settings.mode = mode.value
            self.dsp.configure(mode=mode, bandwidth_hz=self.bandwidth_hz)

    def set_volume(self, volume: float) -> None:
        with self._lock:
            volume = max(0.0, min(1.5, float(volume)))
            self.settings.volume = volume
            self.dsp.configure(volume=volume)

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self.muted = bool(muted)
            self._sync_dsp_mute()

    def set_squelch_snr(self, snr_db: float, auto: bool = False) -> None:
        with self._lock:
            snr_db = max(0.0, min(35.0, float(snr_db)))
            self.settings.squelch_auto = bool(auto)
            self.settings.squelch_snr_db = snr_db
            self.dsp.configure(squelch_auto=self.settings.squelch_auto, squelch_threshold_db=snr_db)
            if not self.settings.squelch_auto:
                self.scanner.threshold_db = max(2.0, snr_db)

    def set_squelch(self, auto: bool, snr_db: Optional[float] = None) -> None:
        with self._lock:
            self.settings.squelch_auto = bool(auto)
            if snr_db is not None:
                self.settings.squelch_snr_db = max(0.0, min(35.0, float(snr_db)))
            self.dsp.configure(
                squelch_auto=self.settings.squelch_auto,
                squelch_threshold_db=self.settings.squelch_snr_db,
            )
            if not self.settings.squelch_auto:
                self.scanner.threshold_db = max(2.0, self.settings.squelch_snr_db)

    def add_audio_listener(self, q: queue.Queue[bytes]) -> None:
        with self._audio_listeners_lock:
            self._audio_listeners.append(q)

    def remove_audio_listener(self, q: queue.Queue[bytes]) -> None:
        with self._audio_listeners_lock:
            if q in self._audio_listeners:
                self._audio_listeners.remove(q)

    def _flush_audio_listeners(self) -> None:
        self.retune_seq += 1
        with self._audio_listeners_lock:
            for q in self._audio_listeners:
                while True:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break

    def _broadcast_pcm(self, audio_48k: np.ndarray) -> None:
        with self._audio_listeners_lock:
            if not self._audio_listeners:
                return
            listeners = list(self._audio_listeners)
        arr = np.asarray(audio_48k, dtype=np.float32)
        if arr.ndim == 1:
            st = np.column_stack((arr, arr))
        elif arr.ndim == 2 and arr.shape[1] == 1:
            st = np.repeat(arr, 2, axis=1)
        else:
            st = arr[:, :2]
        pcm = (np.clip(st, -0.99, 0.99) * 32767.0).astype("<i2").tobytes()
        for q in listeners:
            try:
                q.put_nowait(pcm)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(pcm)
                except (queue.Empty, queue.Full):
                    pass

    def set_hang_time(self, sec: float) -> None:
        with self._lock:
            sec = max(0.5, min(10.0, float(sec)))
            self.settings.hang_time_sec = sec
            self.scanner.hang_time_sec = sec

    def set_auto_record_chatter(self, enabled: bool) -> None:
        with self._lock:
            self.settings.auto_record_chatter = bool(enabled)

    def set_stereo_fm(self, enabled: bool) -> None:
        with self._lock:
            self.settings.stereo_fm = bool(enabled)
            self.dsp.configure(stereo_fm=self.settings.stereo_fm)

    def set_noise_reduction(self, enabled: bool) -> None:
        with self._lock:
            self.settings.noise_reduction = bool(enabled)
            self.dsp.configure(noise_reduction=self.settings.noise_reduction)

    def set_ctcss_squelch(self, tone_hz: float) -> None:
        with self._lock:
            self.settings.ctcss_squelch_hz = max(0.0, float(tone_hz))
            self.dsp.configure(ctcss_squelch_hz=self.settings.ctcss_squelch_hz)

    def replay_last_10s(self) -> bool:
        with self._lock:
            ok = self.timeshift.start_replay(10.0)
            if ok:
                self.audio.flush()
            return ok

    def stop_replay(self) -> None:
        with self._lock:
            self.timeshift.stop_replay()
            self.audio.flush()

    def save_recent_clip(self, seconds: float = 15.0) -> Optional[Path]:
        with self._lock:
            from datetime import datetime
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            freq_str = f"{self.freq_hz / 1e6:.4f}".replace(".", "p")
            out_path = self.recorder.output_dir / f"SDRad_Clip_{stamp}_{freq_str}MHz.wav"
            return self.timeshift.export_recent_wav(out_path, seconds=seconds)

    def import_presets(self, path: Path) -> int:
        imported = import_presets_file(path)
        if not imported:
            return 0
        with self._lock:
            added = 0
            for p in imported:
                if any(abs(ex.freq_hz - p.freq_hz) <= 1_000 for ex in self.settings.presets):
                    continue
                self.settings.presets.append(p)
                added += 1
            self.save_settings()
            return added

    def export_presets(self, path: Path) -> None:
        with self._lock:
            if path.suffix.lower() == ".json":
                export_presets_json(self.settings.presets, path)
            else:
                export_presets_chirp_csv(self.settings.presets, path)

    def set_app_mode(self, mode: str) -> str:
        """Switch seamlessly between normal 'radio' listening and 1090 MHz 'adsb' aircraft tracking."""
        target = "adsb" if str(mode).strip().lower() == "adsb" else "radio"
        with self._lock:
            if target == self.app_mode:
                return self.app_mode
            self._switching_mode = True
            try:
                if target == "adsb":
                    if self.scanner.is_active:
                        self.scanner.stop()
                    self._saved_radio_state = (self.freq_hz, self.mode, self.band_id, self.settings.sample_rate_hz)
                    self._saved_radio_gain = (self.settings.gain_auto, self.settings.gain_tenth_db)
                    self.audio.flush()
                    self._flush_audio_listeners()
                    if self.source is not None:
                        if self.source.direct_sampling != 0:
                            self.source.set_direct_sampling(0)
                        if self.source.upconverter_offset_hz != 0:
                            self.source.set_upconverter_offset(0)
                        self.source.reconfigure(sample_rate_hz=ADSB_SAMPLE_RATE_HZ, center_freq_hz=ADSB_FREQ_HZ)
                        self.source.set_gain(False, self.settings.adsb_gain_tenth_db)
                    self.app_mode = "adsb"
                    self._log.info(
                        "Switched to ADS-B 1090 MHz Aircraft Radar mode (2.0 MSps, gain=%.1fdB)",
                        self.settings.adsb_gain_tenth_db / 10.0,
                    )
                else:
                    saved = self._saved_radio_state
                    self._saved_radio_state = None
                    saved_gain = self._saved_radio_gain
                    self._saved_radio_gain = None
                    sr = saved[3] if saved else self.settings.sample_rate_hz
                    target_freq = saved[0] if saved else self.freq_hz
                    target_mode = saved[1] if saved else self.mode
                    target_band = saved[2] if saved else self.band_id
                    restore_gain_auto = saved_gain[0] if saved_gain is not None else self.settings.gain_auto
                    restore_gain_tenth_db = saved_gain[1] if saved_gain is not None else self.settings.gain_tenth_db
                    target_lo = self._compute_lo_for_target(target_freq, sr)

                    self.freq_hz = target_freq
                    self.mode = target_mode
                    self.band_id = target_band
                    self.bandwidth_hz = DEFAULT_BANDWIDTH_HZ[target_mode]
                    self.settings.gain_auto = restore_gain_auto
                    self.settings.gain_tenth_db = restore_gain_tenth_db
                    self.dsp.configure(sample_rate_hz=sr, mode=target_mode, bandwidth_hz=self.bandwidth_hz)
                    self.dsp.notify_retune()
                    self.audio.flush()
                    self._flush_audio_listeners()
                    if self.source is not None:
                        if self.settings.direct_sampling != 0:
                            self.source.set_direct_sampling(self.settings.direct_sampling)
                        if self.settings.upconverter_offset_hz != 0:
                            self.source.set_upconverter_offset(self.settings.upconverter_offset_hz)
                        self.source.reconfigure(sample_rate_hz=sr, center_freq_hz=target_lo)
                        self.source.set_gain(restore_gain_auto, restore_gain_tenth_db)
                    self.app_mode = "radio"
                    self._log.info("Switched back to Radio mode (%.3f MHz %s, %d Hz)", self.freq_hz / 1e6, self.mode.value, sr)
            finally:
                self._switching_mode = False
            return self.app_mode

    def clear_adsb(self) -> None:
        self.adsb.clear()

    def set_home_location(self, lat: Optional[float], lon: Optional[float]) -> None:
        """Persist Home QTH coordinates and configure Local CPR / distance / polar coverage."""
        with self._lock:
            if lat is None or lon is None:
                self.settings.home_lat = None
                self.settings.home_lon = None
                self.adsb.set_home_location(None, None)
            else:
                lat_f = max(-90.0, min(90.0, float(lat)))
                lon_f = max(-180.0, min(180.0, float(lon)))
                self.settings.home_lat = lat_f
                self.settings.home_lon = lon_f
                self.adsb.set_home_location(lat_f, lon_f)
            self.save_settings()

    def set_adsb_gain(self, gain_tenth_db: int) -> None:
        """Persist 1090 MHz ADS-B manual RF gain and apply immediately if in ADS-B mode."""
        with self._lock:
            g = max(0, min(496, int(gain_tenth_db)))
            self.settings.adsb_gain_tenth_db = g
            if self.app_mode == "adsb" and self.source is not None:
                self.source.set_gain(False, g)
            self.save_settings()

    def export_adsb(self, fmt: str = "csv") -> str:
        """Export currently tracked ADS-B aircraft as CSV or GeoJSON."""
        if str(fmt).strip().lower() == "geojson":
            return self.adsb.export_geojson()
        return self.adsb.export_csv()

    def set_sbs_enabled(self, enabled: bool) -> bool:
        """Start or stop the optional localhost TCP 30003 SBS-1 BaseStation output server."""
        with self._lock:
            want = bool(enabled)
            if want:
                if self.adsb_sbs is not None and self.adsb_sbs.is_running:
                    self.settings.adsb_sbs_enabled = True
                    self.save_settings()
                    return True
                srv = AdsbSbsServer(host="127.0.0.1", port=30003)
                try:
                    srv.start()
                    self.adsb_sbs = srv
                    self.adsb.set_sbs_server(srv)
                    self.settings.adsb_sbs_enabled = True
                    self.save_settings()
                    self._log.info("Started ADS-B SBS-1 BaseStation server on 127.0.0.1:%d", srv.port)
                    return True
                except OSError as exc:
                    self._log.warning("Failed to start ADS-B SBS-1 server: %s", exc)
                    self.adsb.set_sbs_server(None)
                    self.adsb_sbs = None
                    self.settings.adsb_sbs_enabled = False
                    self.save_settings()
                    return False
            else:
                self.adsb.set_sbs_server(None)
                if self.adsb_sbs is not None:
                    self.adsb_sbs.stop()
                    self.adsb_sbs = None
                self.settings.adsb_sbs_enabled = False
                self.save_settings()
                return False

    def tune_airband_quick(self, freq_hz: int) -> None:
        """Switch cleanly from ADS-B to Radio mode and tune AM airband on freq_hz in a single retune."""
        with self._lock:
            min_f, max_f = self._freq_bounds()
            target_freq = max(min_f, min(max_f, int(freq_hz)))
            if self.app_mode != "radio":
                sr = self._saved_radio_state[3] if self._saved_radio_state else self.settings.sample_rate_hz
                self._saved_radio_state = (target_freq, DemodMode.AM, "air", sr)
                self.settings.freq_hz = target_freq
                self.settings.band_id = "air"
                self.settings.mode = DemodMode.AM.value
                self.set_app_mode("radio")
            else:
                self.tune(
                    target_freq,
                    mode=DemodMode.AM,
                    bandwidth_hz=DEFAULT_BANDWIDTH_HZ[DemodMode.AM],
                    band_id="air",
                    stop_scanner=True,
                )

    def clear_decoded_messages(self) -> None:
        with self._lock:
            self.decoded_messages.clear()
            self.dsp.aprs.messages.clear()
            self.dsp.same.messages.clear()
            self.dsp.apt.reset()

    def toggle_recording(self) -> Optional[Path]:
        with self._lock:
            if self.recorder.is_recording:
                self._manual_recording = False
                return self.recorder.stop()
            self._manual_recording = True
            return self.recorder.start(self.freq_hz, self.mode.value)

    # --- Scanner & Seek Controls ---

    def start_chatter_scan(
        self,
        source_mode: ScanSourceMode = ScanSourceMode.BAND,
        custom_start_hz: int = 118_000_000,
        custom_end_hz: int = 136_975_000,
        custom_step_hz: int = 25_000,
        custom_mode: DemodMode = DemodMode.AM,
    ) -> None:
        with self._lock:
            fs = self.source.sample_rate_hz if self.source else 1_920_000
            if source_mode == ScanSourceMode.PRESETS:
                candidates = build_preset_candidates(self.settings.presets)
            elif source_mode == ScanSourceMode.CUSTOM:
                candidates = build_custom_candidates(custom_start_hz, custom_end_hz, custom_step_hz, custom_mode)
            else:
                band = get_band(self.band_id, region_id=self.region_id)
                candidates = build_band_candidates(band)

            action = self.scanner.start_scan(candidates, fs, source_mode=source_mode)
            if action is not None:
                self._apply_scanner_action(action)

    def stop_scanner(self) -> None:
        with self._lock:
            action = self.scanner.stop()
            self._apply_scanner_action(action)
            if not self._manual_recording and self.recorder.is_recording:
                self.recorder.stop()

    def toggle_scanner_hold(self) -> None:
        with self._lock:
            action = self.scanner.toggle_hold()
            if action is not None:
                self._apply_scanner_action(action)

    def skip_and_lockout_current(self) -> None:
        with self._lock:
            if self.scanner.is_active:
                action = self.scanner.skip_and_lockout()
                if action is not None:
                    self._apply_scanner_action(action)
            else:
                self.scanner.add_lockout(self.freq_hz)
            self.settings.lockout_freqs_hz = list(self.scanner.lockout_freqs_hz)
            self.save_settings()

    def scanner_next(self) -> None:
        with self._lock:
            if self.scanner.is_active:
                action = self.scanner.next_station()
                if action is not None:
                    self._apply_scanner_action(action)
            else:
                self.seek("up")

    def set_rf_gain(self, auto: bool, gain_tenth_db: int) -> None:
        with self._lock:
            self.settings.gain_auto = bool(auto)
            self.settings.gain_tenth_db = int(gain_tenth_db)
            if self.source is not None:
                self.source.set_gain(self.settings.gain_auto, self.settings.gain_tenth_db)

    def clear_lockouts(self) -> None:
        with self._lock:
            self.scanner.clear_lockouts()
            self.settings.lockout_freqs_hz = []
            self.save_settings()

    def seek(self, direction: str) -> None:
        with self._lock:
            fs = self.source.sample_rate_hz if self.source else 1_920_000
            band = get_band(self.band_id, region_id=self.region_id)
            candidates = build_band_candidates(band)
            action = self.scanner.start_seek(candidates, self.freq_hz, direction, fs)
            if action is not None:
                self._apply_scanner_action(action)

    # --- Presets Management ---

    def save_current_as_preset(self, custom_name: Optional[str] = None) -> Preset:
        with self._lock:
            ch = find_channel_for_freq(self.freq_hz, preferred_band_id=self.band_id)
            name = custom_name or (ch.code if ch else f"{self.freq_hz / 1e6:.3f} MHz")
            preset = Preset(
                name=name,
                freq_hz=self.freq_hz,
                mode=self.mode.value,
                bandwidth_hz=self.bandwidth_hz,
                band_id=self.band_id,
            )
            # Replace existing preset at same frequency if present
            self.settings.presets = [
                p for p in self.settings.presets if abs(p.freq_hz - preset.freq_hz) > 1_000
            ]
            self.settings.presets.append(preset)
            self.save_settings()
            return preset

    def delete_preset(self, index: int) -> None:
        with self._lock:
            if 0 <= index < len(self.settings.presets):
                self.settings.presets.pop(index)
                self.save_settings()

    def tune_preset(self, index: int) -> None:
        with self._lock:
            if 0 <= index < len(self.settings.presets):
                p = self.settings.presets[index]
                try:
                    mode = DemodMode(p.mode)
                except ValueError:
                    mode = infer_mode_for_freq(p.freq_hz)
                self.tune(p.freq_hz, mode=mode, bandwidth_hz=p.bandwidth_hz, band_id=p.band_id, stop_scanner=True)

    # --- Hardware Settings ---

    def reset_to_device_defaults(self) -> dict[str, int | bool]:
        """Auto-detect connected SDR hardware and apply optimal plug-and-play settings."""
        with self._lock:
            sr = 1_440_000
            gain_auto = False
            gain_tenth_db = 328
            if self.source is not None and not isinstance(self.source, RtlSdrDevice) and not self.source.is_simulator:
                # Wideband SoapySDR (HackRF / Airspy / SDRplay / LimeSDR)
                label_l = f"{self.device_label} {self.sdr_uri}".lower()
                if "hackrf" in label_l:
                    sr = 2_000_000
                    gain_auto = False  # HackRF has no hardware AGC (manual LNA + VGA)
                    gain_tenth_db = 320
                else:
                    sr = 1_920_000
                    gain_auto = True
                    gain_tenth_db = 320

            self.apply_hardware_settings(
                gain_auto=gain_auto,
                gain_tenth_db=gain_tenth_db,
                sample_rate_hz=sr,
                ppm=0,
                bias_tee=False,
                direct_sampling=0,
                upconverter_offset_hz=0,
                deemphasis_us=get_region(self.region_id).deemphasis_us,
            )
            self.set_squelch(auto=True)
            self.set_stereo_fm(True)
            self._log.info(
                "Applied auto-detected optimal defaults for %s (sr=%d, gain=%.1fdB, direct_sampling=0, upconv=0)",
                self.device_label,
                sr,
                gain_tenth_db / 10.0,
            )
            return {"sample_rate_hz": sr, "gain_auto": gain_auto, "gain_tenth_db": gain_tenth_db}

    def apply_hardware_settings(
        self,
        *,
        gain_auto: bool,
        gain_tenth_db: int,
        sample_rate_hz: int,
        ppm: int,
        bias_tee: bool,
        direct_sampling: int,
        upconverter_offset_hz: int,
        deemphasis_us: int,
    ) -> None:
        with self._lock:
            self.settings.gain_auto = gain_auto
            self.settings.gain_tenth_db = gain_tenth_db
            self.settings.sample_rate_hz = sample_rate_hz
            self.settings.ppm = ppm
            self.settings.bias_tee = bias_tee
            self.settings.direct_sampling = direct_sampling
            self.settings.upconverter_offset_hz = upconverter_offset_hz
            self.settings.deemphasis_us = deemphasis_us

            self.dsp.configure(sample_rate_hz=sample_rate_hz, deemphasis_us=deemphasis_us)
            if self.source is not None:
                self.source.set_direct_sampling(direct_sampling)
                self.source.set_upconverter_offset(upconverter_offset_hz)
                self.source.set_sample_rate(sample_rate_hz)
                self.source.set_gain(gain_auto, gain_tenth_db)
                self.source.set_ppm(ppm)
                self.source.set_bias_tee(bias_tee)
                if self.app_mode == "radio":
                    self._tune_internal(self.freq_hz, force_hw_retune=True)
            self.save_settings()

    def save_settings(self) -> None:
        self.settings.lockout_freqs_hz = list(self.scanner.lockout_freqs_hz)
        self.config_store.save(self.settings)

    def _sync_dsp_mute(self) -> None:
        self.dsp.configure(muted=(self.muted or self._scanner_mute_override))

    def _apply_scanner_action(self, action) -> None:
        if action.tune_hw_center_hz is not None and self.source is not None:
            self.source.set_center_freq(action.tune_hw_center_hz)
        if action.tune_target is not None:
            cand = action.tune_target
            self.freq_hz = cand.freq_hz
            self.mode = cand.mode
            self.bandwidth_hz = cand.bandwidth_hz
            self.band_id = cand.band_id
            self.dsp.configure(mode=cand.mode, bandwidth_hz=cand.bandwidth_hz)
            self.dsp.notify_retune()
            self.audio.flush()
            self._flush_audio_listeners()
            self._tune_internal(cand.freq_hz, force_hw_retune=False)
        if action.unmute_audio is not None:
            self._scanner_mute_override = not action.unmute_audio
            self._sync_dsp_mute()
            if not action.unmute_audio and not self._manual_recording and self.recorder.is_recording:
                self.recorder.stop()
        if action.event_created is not None:
            if self.settings.auto_record_chatter and not self.recorder.is_recording:
                self.recorder.start(action.event_created.freq_hz, action.event_created.mode)
            if self._on_chatter_event is not None:
                try:
                    self._on_chatter_event(action.event_created)
                except Exception:
                    pass

    def _on_iq_block(self, iq: np.ndarray, hw_center_hz: int, sample_rate_hz: int) -> None:
        if self._switching_mode:
            return
        if self.app_mode == "adsb":
            self.adsb.process_iq(iq)
            return

        # DSP runs WITHOUT the controller lock so the GUI (snapshot/tune/sliders) never waits
        # on a block; DspPipeline has its own short lock guarding configure() vs process_block().
        tune_hz = self.freq_hz
        t_dsp0 = time.perf_counter()
        audio_48k, telemetry = self.dsp.process_block(
            iq,
            hw_center_hz=hw_center_hz,
            tune_freq_hz=tune_hz,
            sample_rate_hz=sample_rate_hz,
        )
        dsp_ms = (time.perf_counter() - t_dsp0) * 1000.0
        budget_ms = (len(iq) / max(1.0, float(sample_rate_hz))) * 1000.0
        if dsp_ms > budget_ms * 0.90:
            now_ts = time.monotonic()
            if now_ts - self._last_overrun_log_ts >= 5.0:
                self._last_overrun_log_ts = now_ts
                self._log.warning(
                    "DSP block took %.1f ms (budget %.1f ms) at %.3f MHz %s",
                    dsp_ms,
                    budget_ms,
                    tune_hz / 1e6,
                    self.mode.value,
                )
        with self._lock:
            self._latest_telemetry = telemetry

            # Record decoded digital messages (APRS / NOAA SAME)
            if telemetry.new_messages:
                for m in telemetry.new_messages:
                    self.decoded_messages.insert(0, m)
                if len(self.decoded_messages) > 80:
                    del self.decoded_messages[80:]

            # Push live audio to 30s timeshift ring buffer, playback replay if active
            if len(audio_48k) > 0:
                if not self.timeshift.is_replaying:
                    if telemetry.squelch_open or self.mode == DemodMode.WFM:
                        self.timeshift.push_live(audio_48k)
                    out_audio = audio_48k
                else:
                    rep = self.timeshift.pop_replay(len(audio_48k))
                    out_audio = rep if (rep is not None and len(rep) > 0) else audio_48k
                if self._host_audio_enabled:
                    self.audio.write(out_audio)
                self._broadcast_pcm(out_audio)
                if self.recorder.is_recording:
                    self.recorder.write(audio_48k)

            # Keep Chatter Scanner threshold synced with Auto-Squelch when enabled
            if self.settings.squelch_auto:
                self.scanner.threshold_db = max(3.8, telemetry.effective_squelch_db)

            # Advance chatter scanner state machine
            if self.scanner.is_active:
                action = self.scanner.on_frame(
                    psd_db=telemetry.psd_db,
                    hw_center_hz=hw_center_hz,
                    sample_rate_hz=sample_rate_hz,
                    current_snr_db=telemetry.snr_db,
                )
                if action is not None:
                    self._apply_scanner_action(action)

    def snapshot(self) -> RadioSnapshot:
        with self._lock:
            ch = find_channel_for_freq(self.freq_hz, preferred_band_id=self.band_id)
            band = get_band(self.band_id, region_id=self.region_id)
            if ch is None and self.region_id != "americas":
                for c in band.channels:
                    if abs(c.freq_hz - self.freq_hz) <= 2_500:
                        ch = c
                        break
            if ch is not None:
                ch_code = ch.code
                ch_name = ch.name
            else:
                ch_code = band.short_label.upper()
                ch_name = band.name

            hw_center = self.source.center_freq_hz if self.source else self.freq_hz
            fs = self.source.sample_rate_hz if self.source else self.settings.sample_rate_hz
            is_sim = self.source.is_simulator if self.source else True

            return RadioSnapshot(
                freq_hz=self.freq_hz,
                hw_center_hz=hw_center,
                sample_rate_hz=fs,
                band_id=self.band_id,
                region_id=self.region_id,
                sdr_uri=self.sdr_uri,
                mode=self.mode,
                bandwidth_hz=self.bandwidth_hz,
                channel_code=ch_code,
                channel_name=ch_name,
                auto_mode=self.auto_mode,
                volume=self.settings.volume,
                muted=self.muted,
                squelch_auto=self.settings.squelch_auto,
                squelch_snr_db=self.settings.squelch_snr_db,
                effective_squelch_db=(
                    self._latest_telemetry.effective_squelch_db
                    if self._latest_telemetry is not None
                    else self.settings.squelch_snr_db
                ),
                is_recording=self.recorder.is_recording,
                recording_sec=self.recorder.duration_sec,
                is_replaying=self.timeshift.is_replaying,
                replay_remaining_sec=self.timeshift.replay_remaining_sec,
                stereo_fm=self.settings.stereo_fm,
                noise_reduction=self.settings.noise_reduction,
                ctcss_squelch_hz=self.settings.ctcss_squelch_hz,
                scanner_state=self.scanner.state,
                scanner_status=self.scanner.status_text,
                device_label=self.device_label,
                is_simulator=is_sim,
                audio_backend=self.audio.backend_name,
                telemetry=self._latest_telemetry,
            )

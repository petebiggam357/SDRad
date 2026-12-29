"""Fast wideband FFT Chatter Scanner & car-radio Seek engine with hang-time, hold & lockout."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import time
from typing import Optional

import numpy as np

from sdrad.bands import Band, DEFAULT_BANDWIDTH_HZ, DemodMode, find_channel_for_freq
from sdrad.engine.dsp import measure_channel_snr_db
from sdrad.presets import Preset


class ScanState(str, Enum):
    IDLE = "IDLE"
    SCANNING = "SCANNING"
    LISTENING = "LISTENING"
    HANG_WAIT = "HANG_WAIT"
    HELD = "HELD"


class ScanSourceMode(str, Enum):
    BAND = "band"
    PRESETS = "presets"
    CUSTOM = "custom"


@dataclass(frozen=True)
class ScanCandidate:
    freq_hz: int
    mode: DemodMode
    bandwidth_hz: int
    label: str
    band_id: str


@dataclass
class ScanWindow:
    hw_center_hz: int
    candidates: list[ScanCandidate]


@dataclass
class ChatterEvent:
    timestamp: str
    freq_hz: int
    label: str
    mode: str
    band_id: str
    peak_snr_db: float
    duration_sec: float = 0.0


@dataclass
class ScannerAction:
    """Command returned by `ChatterScanner.on_frame(...)` to the RadioController."""

    tune_hw_center_hz: Optional[int] = None
    tune_target: Optional[ScanCandidate] = None
    unmute_audio: Optional[bool] = None
    event_created: Optional[ChatterEvent] = None
    seek_finished: bool = False


def build_band_candidates(band: Band) -> list[ScanCandidate]:
    """Build scan candidates for a Band (uses named channels if discrete, else frequency grid)."""
    if band.id in ("wx", "walkie", "marine", "rail", "cb") and band.channels:
        return [
            ScanCandidate(
                freq_hz=ch.freq_hz,
                mode=ch.mode,
                bandwidth_hz=ch.bandwidth_hz,
                label=ch.name,
                band_id=band.id,
            )
            for ch in band.channels
        ]
    # Swept grid bands (FM, Airband, Ham 2m, Ham 70cm, etc.)
    step = max(5_000, band.step_hz)
    # For very wide bands (like free tune), cap range cleanly around 20 MHz if called directly
    start = band.start_hz
    end = min(band.end_hz, start + 30_000_000) if band.id == "free" else band.end_hz
    out: list[ScanCandidate] = []
    f = start
    while f <= end:
        ch = find_channel_for_freq(f, preferred_band_id=band.id, tolerance_hz=step // 2)
        label = ch.name if ch else f"{band.short_label} {f / 1e6:.3f} MHz"
        out.append(
            ScanCandidate(
                freq_hz=f,
                mode=ch.mode if ch else band.default_mode,
                bandwidth_hz=ch.bandwidth_hz if ch else band.bandwidth_hz,
                label=label,
                band_id=band.id,
            )
        )
        f += step
    return out


def build_preset_candidates(presets: list[Preset]) -> list[ScanCandidate]:
    out: list[ScanCandidate] = []
    for p in presets:
        try:
            mode = DemodMode(p.mode)
        except ValueError:
            mode = DemodMode.NFM
        out.append(
            ScanCandidate(
                freq_hz=p.freq_hz,
                mode=mode,
                bandwidth_hz=p.bandwidth_hz or DEFAULT_BANDWIDTH_HZ[mode],
                label=p.name,
                band_id=p.band_id,
            )
        )
    return out


def build_custom_candidates(
    start_hz: int,
    end_hz: int,
    step_hz: int,
    mode: DemodMode,
) -> list[ScanCandidate]:
    lo = min(start_hz, end_hz)
    hi = max(start_hz, end_hz)
    step = max(1_000, int(step_hz))
    bw = DEFAULT_BANDWIDTH_HZ[mode]
    out: list[ScanCandidate] = []
    f = lo
    # Cap at 4000 channels to keep custom scans snappy
    count = 0
    while f <= hi and count < 4000:
        out.append(
            ScanCandidate(
                freq_hz=f,
                mode=mode,
                bandwidth_hz=bw,
                label=f"{f / 1e6:.4f} MHz",
                band_id="free",
            )
        )
        f += step
        count += 1
    return out


def group_candidates_into_windows(
    candidates: list[ScanCandidate],
    sample_rate_hz: int,
) -> list[ScanWindow]:
    """Group sorted candidates into wideband capture windows (~70% usable sample rate)."""
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda c: c.freq_hz)
    usable_span = max(200_000, int(sample_rate_hz * 0.70))
    windows: list[ScanWindow] = []

    i = 0
    n = len(ordered)
    while i < n:
        start_f = ordered[i].freq_hz
        group = [ordered[i]]
        j = i + 1
        while j < n and (ordered[j].freq_hz - start_f) <= usable_span:
            group.append(ordered[j])
            j += 1
        mid = (group[0].freq_hz + group[-1].freq_hz) // 2
        # Avoid placing hw_center_hz within +/-12 kHz of any candidate (DC spike avoidance)
        if any(abs(c.freq_hz - mid) < 15_000 for c in group):
            for nudge in (37_500, -37_500, 62_500, -62_500, 112_500):
                cand_mid = mid + nudge
                if all(abs(c.freq_hz - cand_mid) >= 15_000 for c in group) and all(
                    abs(c.freq_hz - cand_mid) <= int(sample_rate_hz * 0.42) for c in group
                ):
                    mid = cand_mid
                    break
        windows.append(ScanWindow(hw_center_hz=int(mid), candidates=group))
        i = j

    return windows


class ChatterScanner:
    """Wideband FFT chatter scanner with noise-floor SNR thresholding, hang-time, hold & lockout."""

    def __init__(
        self,
        threshold_db: float = 8.0,
        hang_time_sec: float = 2.5,
        settle_frames: int = 2,
        avg_frames: int = 2,
    ) -> None:
        self.threshold_db = max(1.0, float(threshold_db))
        self.hang_time_sec = max(0.2, float(hang_time_sec))
        self.settle_frames = max(0, int(settle_frames))
        self.avg_frames = max(1, int(avg_frames))

        self.state: ScanState = ScanState.IDLE
        self.source_mode: ScanSourceMode = ScanSourceMode.BAND
        self.status_text: str = "Ready to scan"

        self._windows: list[ScanWindow] = []
        self._window_idx: int = 0
        self._frames_on_window: int = 0
        self._psd_accum: Optional[np.ndarray] = None
        self._psd_count: int = 0

        self._active_candidate: Optional[ScanCandidate] = None
        self._active_event: Optional[ChatterEvent] = None
        self._listen_start_ts: float = 0.0
        self._hang_start_ts: float = 0.0

        # One-shot Seek mode ("up" or "down" or None)
        self._seek_direction: Optional[str] = None
        self._seek_origin_freq_hz: int = 0
        self._seek_windows_checked: int = 0

        # Round-robin cursor so repeated hits / Next >> visit every active station in a band
        self._cursor_freq_hz: int = 0
        self._windows_scanned_since_hit: int = 0

        self.lockout_freqs_hz: list[int] = []
        self.history: list[ChatterEvent] = []
        self._max_history = 100

    @property
    def is_active(self) -> bool:
        return self.state != ScanState.IDLE

    @property
    def active_candidate(self) -> Optional[ScanCandidate]:
        return self._active_candidate

    def is_locked_out(self, freq_hz: int, bandwidth_hz: int = 12_500) -> bool:
        tol = max(10_000, int(bandwidth_hz * 0.75))
        return any(abs(freq_hz - lf) <= tol for lf in self.lockout_freqs_hz)

    def add_lockout(self, freq_hz: int) -> None:
        if not self.is_locked_out(freq_hz, 10_000):
            self.lockout_freqs_hz.append(int(freq_hz))

    def clear_lockouts(self) -> None:
        self.lockout_freqs_hz.clear()

    def start_scan(
        self,
        candidates: list[ScanCandidate],
        sample_rate_hz: int,
        source_mode: ScanSourceMode = ScanSourceMode.BAND,
    ) -> Optional[ScannerAction]:
        self._seek_direction = None
        self.source_mode = source_mode
        self._windows = group_candidates_into_windows(candidates, sample_rate_hz)
        if not self._windows:
            self.state = ScanState.IDLE
            self.status_text = "No channels to scan"
            return None
        self._window_idx = 0
        self._cursor_freq_hz = 0
        self._windows_scanned_since_hit = 0
        self._reset_window_accum()
        self._active_candidate = None
        self._active_event = None
        self.state = ScanState.SCANNING
        first = self._windows[0]
        self.status_text = f"Scanning {len(candidates)} channels ({len(self._windows)} hops)..."
        return ScannerAction(tune_hw_center_hz=first.hw_center_hz, unmute_audio=False)

    def start_seek(
        self,
        candidates: list[ScanCandidate],
        current_freq_hz: int,
        direction: str,
        sample_rate_hz: int,
    ) -> Optional[ScannerAction]:
        """One-shot car-radio Seek forward ('up') or backward ('down') for next active station."""
        windows = group_candidates_into_windows(candidates, sample_rate_hz)
        if not windows:
            return None
        if direction == "down":
            windows = list(reversed(windows))
            for w in windows:
                w.candidates = list(reversed(w.candidates))

        # Start at window containing or immediately following current_freq_hz
        start_idx = 0
        for idx, w in enumerate(windows):
            lo = min(c.freq_hz for c in w.candidates)
            hi = max(c.freq_hz for c in w.candidates)
            if direction == "up" and hi > current_freq_hz:
                start_idx = idx
                break
            if direction == "down" and lo < current_freq_hz:
                start_idx = idx
                break

        self._windows = windows
        self._window_idx = start_idx
        self._seek_direction = direction
        self._seek_origin_freq_hz = int(current_freq_hz)
        self._seek_windows_checked = 0
        self._reset_window_accum()
        self._active_candidate = None
        self._active_event = None
        self.state = ScanState.SCANNING
        arrow = ">>" if direction == "up" else "<<"
        self.status_text = f"Seeking {arrow} for next active station..."
        return ScannerAction(
            tune_hw_center_hz=self._windows[self._window_idx].hw_center_hz,
            unmute_audio=False,
        )

    def stop(self) -> ScannerAction:
        self.state = ScanState.IDLE
        self._seek_direction = None
        self._active_candidate = None
        self._active_event = None
        self.status_text = "Scanner idle"
        return ScannerAction(unmute_audio=True)

    def toggle_hold(self) -> Optional[ScannerAction]:
        if self.state == ScanState.HELD:
            self.state = ScanState.SCANNING
            self._advance_window()
            w = self._windows[self._window_idx] if self._windows else None
            self.status_text = "Resuming chatter scan..."
            return ScannerAction(
                tune_hw_center_hz=w.hw_center_hz if w else None,
                unmute_audio=False,
            )
        if self.state in (ScanState.LISTENING, ScanState.HANG_WAIT, ScanState.SCANNING):
            self.state = ScanState.HELD
            lbl = self._active_candidate.label if self._active_candidate else "current frequency"
            self.status_text = f"HOLD on {lbl}"
            return ScannerAction(unmute_audio=True)
        return None

    def skip_and_lockout(self) -> Optional[ScannerAction]:
        """Lock out the active frequency (birdie/continuous carrier) and immediately resume scan."""
        if self._active_candidate is not None:
            self.add_lockout(self._active_candidate.freq_hz)
            self._cursor_freq_hz = self._active_candidate.freq_hz
            skipped = self._active_candidate.label
        else:
            skipped = "frequency"
        self._active_candidate = None
        self._active_event = None
        if not self._windows:
            self.state = ScanState.IDLE
            return ScannerAction(unmute_audio=True)
        self.state = ScanState.SCANNING
        self._reset_window_accum()
        self._windows_scanned_since_hit = 0
        w = self._windows[self._window_idx]
        self.status_text = f"Locked out {skipped} — scanning..."
        return ScannerAction(tune_hw_center_hz=w.hw_center_hz, unmute_audio=False)

    def next_station(self) -> Optional[ScannerAction]:
        """Advance round-robin to the next active station/chatter without adding a lockout."""
        if not self._windows:
            return None
        if self._active_candidate is not None:
            self._cursor_freq_hz = self._active_candidate.freq_hz
        self._active_candidate = None
        self._active_event = None
        self.state = ScanState.SCANNING
        self._reset_window_accum()
        self._windows_scanned_since_hit = 0
        w = self._windows[self._window_idx]
        self.status_text = "Searching for next active station..."
        return ScannerAction(tune_hw_center_hz=w.hw_center_hz, unmute_audio=False)

    def _reset_window_accum(self) -> None:
        self._frames_on_window = 0
        self._psd_accum = None
        self._psd_count = 0

    def _advance_window(self) -> None:
        if not self._windows:
            return
        self._window_idx = (self._window_idx + 1) % len(self._windows)
        self._reset_window_accum()

    def _evaluate_window_hits(
        self,
        window: ScanWindow,
        avg_psd_db: np.ndarray,
        hw_center_hz: int,
        sample_rate_hz: int,
    ) -> list[tuple[ScanCandidate, float]]:
        n = len(avg_psd_db)
        margin = int(n * 0.12)
        dc_half = max(2, int(round(15_000.0 / (sample_rate_hz / float(n)))))
        mid = n // 2
        inner_parts = [avg_psd_db[margin : mid - dc_half], avg_psd_db[mid + dc_half : n - margin]]
        inner = np.concatenate([p for p in inner_parts if len(p) > 0])
        noise_floor_db = float(np.percentile(inner, 40)) if len(inner) > 0 else float(np.median(avg_psd_db))

        scored: list[tuple[ScanCandidate, float, float]] = []
        for cand in window.candidates:
            if self.is_locked_out(cand.freq_hz, cand.bandwidth_hz):
                continue
            if self._seek_direction == "up" and self._seek_windows_checked == 0:
                if cand.freq_hz <= self._seek_origin_freq_hz:
                    continue
            if self._seek_direction == "down" and self._seek_windows_checked == 0:
                if cand.freq_hz >= self._seek_origin_freq_hz:
                    continue

            offset = float(cand.freq_hz - hw_center_hz)
            # Ignore DC spike region
            if abs(offset) < 12_000.0:
                continue
            if abs(offset) > sample_rate_hz * 0.44:
                continue

            ch_db, snr_db = measure_channel_snr_db(
                avg_psd_db,
                noise_floor_db,
                offset,
                float(cand.bandwidth_hz),
                sample_rate_hz,
            )
            scored.append((cand, snr_db, ch_db))

        # Local spectral peak filter: reject off-frequency sideband skirts (e.g. 88.7 next to real 88.9)
        hits: list[tuple[ScanCandidate, float]] = []
        for i, (cand, snr_db, ch_db) in enumerate(scored):
            if snr_db < self.threshold_db:
                continue
            adj_tol = max(cand.bandwidth_hz * 1.5, 250_000 if cand.bandwidth_hz >= 80_000 else 30_000)
            is_local_peak = True
            for j, (other, other_snr, _) in enumerate(scored):
                if i == j:
                    continue
                if abs(other.freq_hz - cand.freq_hz) <= adj_tol and other_snr > (snr_db + 1.0):
                    is_local_peak = False
                    break
            if not is_local_peak:
                continue

            # Outer shoulder prominence check for wideband FM stations
            if cand.bandwidth_hz >= 80_000:
                offset = float(cand.freq_hz - hw_center_hz)
                shoulder_off = float(cand.bandwidth_hz) * 0.85
                left_db, _ = measure_channel_snr_db(
                    avg_psd_db, noise_floor_db, offset - shoulder_off, 25_000.0, sample_rate_hz
                )
                right_db, _ = measure_channel_snr_db(
                    avg_psd_db, noise_floor_db, offset + shoulder_off, 25_000.0, sample_rate_hz
                )
                shoulder_avg = 0.5 * (left_db + right_db)
                if ch_db < (shoulder_avg + 1.5) and snr_db < (self.threshold_db + 6.0):
                    continue

            hits.append((cand, snr_db))

        return hits

    def on_frame(
        self,
        psd_db: np.ndarray,
        hw_center_hz: int,
        sample_rate_hz: int,
        current_snr_db: float,
        now: Optional[float] = None,
    ) -> Optional[ScannerAction]:
        """Advance scanner state machine on each incoming FFT frame."""
        if self.state in (ScanState.IDLE, ScanState.HELD) or not self._windows:
            return None

        ts = time.monotonic() if now is None else float(now)

        # 1. LISTENING / HANG_WAIT on an active transmission
        if self.state == ScanState.LISTENING:
            if self._active_event is not None:
                self._active_event.peak_snr_db = max(self._active_event.peak_snr_db, current_snr_db)
                self._active_event.duration_sec = max(0.0, ts - self._listen_start_ts)
            if current_snr_db < (self.threshold_db - 2.0):
                self.state = ScanState.HANG_WAIT
                self._hang_start_ts = ts
                lbl = self._active_candidate.label if self._active_candidate else "Signal"
                self.status_text = f"Waiting for reply on {lbl}..."
            return None

        if self.state == ScanState.HANG_WAIT:
            if current_snr_db >= (self.threshold_db - 1.5):
                self.state = ScanState.LISTENING
                lbl = self._active_candidate.label if self._active_candidate else "Signal"
                self.status_text = f"Chatter active: {lbl} (+{current_snr_db:.0f} dB)"
                return None
            if (ts - self._hang_start_ts) >= self.hang_time_sec:
                # Reply window expired -> advance round-robin past current station
                if self._active_candidate is not None:
                    self._cursor_freq_hz = self._active_candidate.freq_hz
                self._active_candidate = None
                self._active_event = None
                self.state = ScanState.SCANNING
                self._windows_scanned_since_hit = 0
                w = self._windows[self._window_idx]
                self.status_text = f"Scanning {w.hw_center_hz / 1e6:.3f} MHz..."
                return ScannerAction(tune_hw_center_hz=w.hw_center_hz, unmute_audio=False)
            return None

        # 2. SCANNING state
        window = self._windows[self._window_idx]
        # Wait until hardware LO is actually on this window
        if abs(hw_center_hz - window.hw_center_hz) > 50_000:
            return ScannerAction(tune_hw_center_hz=window.hw_center_hz, unmute_audio=False)

        self._frames_on_window += 1
        if self._frames_on_window <= self.settle_frames:
            return None

        if self._psd_accum is None or len(self._psd_accum) != len(psd_db):
            self._psd_accum = psd_db.astype(np.float64).copy()
            self._psd_count = 1
        else:
            self._psd_accum += psd_db
            self._psd_count += 1

        if self._psd_count < self.avg_frames:
            return None

        avg_psd = (self._psd_accum / float(self._psd_count)).astype(np.float32)
        hits = self._evaluate_window_hits(window, avg_psd, hw_center_hz, sample_rate_hz)

        if hits:
            if self._seek_direction is not None:
                # Pick first hit in seek direction
                chosen_cand, chosen_snr = hits[0]
                self.state = ScanState.IDLE
                self._seek_direction = None
                self._active_candidate = chosen_cand
                self.status_text = f"Found {chosen_cand.label} (+{chosen_snr:.0f} dB)"
                return ScannerAction(
                    tune_target=chosen_cand,
                    unmute_audio=True,
                    seek_finished=True,
                )

            # Chatter scan: pick first active hit strictly above round-robin cursor
            hits_sorted = sorted(hits, key=lambda h: h[0].freq_hz)
            above = [h for h in hits_sorted if h[0].freq_hz > self._cursor_freq_hz]
            if above:
                chosen_cand, chosen_snr = above[0]
            elif self._windows_scanned_since_hit >= len(self._windows):
                # Completed a full wrap around the band -> loop back to first active hit
                self._cursor_freq_hz = 0
                chosen_cand, chosen_snr = hits_sorted[0]
            else:
                # No hits past cursor in this window -> advance to next window
                self._windows_scanned_since_hit += 1
                self._advance_window()
                if self._window_idx == 0:
                    self._cursor_freq_hz = 0
                next_w = self._windows[self._window_idx]
                self.status_text = f"Scanning {next_w.hw_center_hz / 1e6:.3f} MHz..."
                return ScannerAction(tune_hw_center_hz=next_w.hw_center_hz, unmute_audio=False)

            self._cursor_freq_hz = chosen_cand.freq_hz
            self._windows_scanned_since_hit = 0
            self._active_candidate = chosen_cand
            self._listen_start_ts = ts
            ev = ChatterEvent(
                timestamp=datetime.now().strftime("%H:%M:%S"),
                freq_hz=chosen_cand.freq_hz,
                label=chosen_cand.label,
                mode=chosen_cand.mode.value,
                band_id=chosen_cand.band_id,
                peak_snr_db=round(chosen_snr, 1),
                duration_sec=0.0,
            )
            self._active_event = ev
            self.history.insert(0, ev)
            if len(self.history) > self._max_history:
                self.history.pop()
            self.state = ScanState.LISTENING
            self.status_text = f"LOCKED: {chosen_cand.label} (+{chosen_snr:.0f} dB SNR)"
            return ScannerAction(
                tune_target=chosen_cand,
                unmute_audio=True,
                event_created=ev,
            )

        # No hit in this window -> move to next window
        if self._seek_direction is not None:
            self._seek_windows_checked += 1
            if self._seek_windows_checked >= len(self._windows):
                self.state = ScanState.IDLE
                self._seek_direction = None
                self.status_text = "No active station found in band"
                return ScannerAction(unmute_audio=True, seek_finished=True)

        self._windows_scanned_since_hit += 1
        self._advance_window()
        if self._window_idx == 0 and self._seek_direction is None:
            self._cursor_freq_hz = 0
        next_w = self._windows[self._window_idx]
        self.status_text = f"Scanning {next_w.hw_center_hz / 1e6:.3f} MHz..."
        return ScannerAction(tune_hw_center_hz=next_w.hw_center_hz, unmute_audio=False)

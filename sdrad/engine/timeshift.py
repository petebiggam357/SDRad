"""30-second rolling audio timeshift/replay buffer + impulse noise blanker + spectral voice denoiser."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional
import wave

import numpy as np


class TimeshiftBuffer:
    """Thread-safe 30-second stereo ring buffer for instant 'Replay 10s' & 'Save Last 15s'."""

    def __init__(self, sample_rate: int = 48_000, max_seconds: float = 30.0) -> None:
        self.sample_rate = int(sample_rate)
        self.max_frames = max(1, int(round(self.sample_rate * max_seconds)))
        self._buf = np.zeros((self.max_frames, 2), dtype=np.float32)
        self._write_pos: int = 0
        self._filled: int = 0
        self._lock = threading.Lock()

        # Replay playback state
        self._replaying: bool = False
        self._replay_remaining: int = 0
        self._replay_pos: int = 0

    @property
    def is_replaying(self) -> bool:
        with self._lock:
            return self._replaying

    @property
    def replay_remaining_sec(self) -> float:
        with self._lock:
            return self._replay_remaining / float(self.sample_rate) if self._replaying else 0.0

    @property
    def available_seconds(self) -> float:
        with self._lock:
            return self._filled / float(self.sample_rate)

    def _to_stereo(self, frames: np.ndarray) -> np.ndarray:
        arr = np.asarray(frames, dtype=np.float32)
        if arr.ndim == 1:
            return np.column_stack((arr, arr))
        if arr.ndim == 2 and arr.shape[1] == 1:
            return np.repeat(arr, 2, axis=1)
        return arr[:, :2]

    def push_live(self, frames: np.ndarray) -> None:
        if len(frames) == 0:
            return
        st = self._to_stereo(frames)
        n = len(st)
        with self._lock:
            if n >= self.max_frames:
                self._buf[:] = st[-self.max_frames :]
                self._write_pos = 0
                self._filled = self.max_frames
                return
            end = self._write_pos + n
            if end <= self.max_frames:
                self._buf[self._write_pos : end] = st
            else:
                first = self.max_frames - self._write_pos
                self._buf[self._write_pos :] = st[:first]
                self._buf[: n - first] = st[first:]
            self._write_pos = end % self.max_frames
            self._filled = min(self.max_frames, self._filled + n)

    def start_replay(self, seconds_back: float = 10.0) -> bool:
        with self._lock:
            if self._filled < int(self.sample_rate * 0.25):
                return False
            add_frames = int(round(seconds_back * self.sample_rate))
            if self._replaying:
                target_rem = min(self._filled, self._replay_remaining + add_frames)
            else:
                target_rem = min(self._filled, add_frames)
            self._replay_remaining = target_rem
            self._replay_pos = (self._write_pos - target_rem) % self.max_frames
            self._replaying = True
            return True

    def stop_replay(self) -> None:
        with self._lock:
            self._replaying = False
            self._replay_remaining = 0

    def pop_replay(self, n_frames: int) -> Optional[np.ndarray]:
        if n_frames <= 0:
            return None
        with self._lock:
            if not self._replaying or self._replay_remaining <= 0:
                self._replaying = False
                return None
            take = min(n_frames, self._replay_remaining)
            end = self._replay_pos + take
            if end <= self.max_frames:
                out = self._buf[self._replay_pos : end].copy()
            else:
                first = self.max_frames - self._replay_pos
                out = np.vstack((self._buf[self._replay_pos :], self._buf[: take - first]))
            self._replay_pos = end % self.max_frames
            self._replay_remaining -= take
            if self._replay_remaining <= 0:
                self._replaying = False
            return out

    def export_recent_wav(self, path: Path, seconds: float = 15.0) -> Optional[Path]:
        with self._lock:
            if self._filled == 0:
                return None
            take = min(self._filled, max(1, int(round(seconds * self.sample_rate))))
            start = (self._write_pos - take) % self.max_frames
            end = start + take
            if end <= self.max_frames:
                data = self._buf[start:end].copy()
            else:
                first = self.max_frames - start
                data = np.vstack((self._buf[start:], self._buf[: take - first]))

        path.parent.mkdir(parents=True, exist_ok=True)
        pcm = np.clip(data * 32767.0, -32768.0, 32767.0).astype("<i2")
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm.tobytes())
        return path


def impulse_noise_blanker(iq: np.ndarray, threshold_mult: float = 4.5) -> np.ndarray:
    """Clamp sharp ignition/powerline RF impulse spikes without distorting speech or carriers."""
    if len(iq) == 0:
        return iq
    mag = np.abs(iq)
    med = float(np.median(mag)) + 1e-6
    limit = med * threshold_mult
    mask = mag > limit
    if not np.any(mask):
        return iq
    out = iq.copy()
    out[mask] = (iq[mask] / (mag[mask] + 1e-9)) * limit
    return out


class SpectralVoiceDenoiser:
    """Stateful overlap-add Wiener spectral noise reducer for Voice Clarity on AM/NFM/SSB/HF."""

    def __init__(self, sample_rate: int = 48_000, n_fft: int = 512) -> None:
        self.sample_rate = int(sample_rate)
        self.n_fft = int(n_fft)
        self.hop = self.n_fft // 2
        self._win = np.hanning(self.n_fft).astype(np.float32)
        self._in_buf = np.zeros(0, dtype=np.float32)
        self._prev_tail = np.zeros(self.hop, dtype=np.float32)
        self._noise_psd: Optional[np.ndarray] = None
        self._min_gain = 0.22

    def reset(self) -> None:
        self._in_buf = np.zeros(0, dtype=np.float32)
        self._prev_tail.fill(0.0)
        self._noise_psd = None

    def process(self, audio_mono: np.ndarray) -> np.ndarray:
        """Reduce stationary background hiss smoothly while preserving speech clarity."""
        if len(audio_mono) == 0:
            return audio_mono
        x = np.concatenate((self._in_buf, audio_mono.astype(np.float32, copy=False)))
        out_chunks: list[np.ndarray] = []
        pos = 0
        while pos + self.n_fft <= len(x):
            frame = x[pos : pos + self.n_fft] * self._win
            spec = np.fft.rfft(frame)
            pwr = (np.abs(spec) ** 2).astype(np.float32)

            if self._noise_psd is None:
                self._noise_psd = pwr.copy()
            else:
                # Track noise floor smoothly (fast downward, slow upward)
                down = pwr < self._noise_psd
                self._noise_psd = np.where(
                    down,
                    0.82 * self._noise_psd + 0.18 * pwr,
                    0.992 * self._noise_psd + 0.008 * pwr,
                )

            snr = np.maximum(0.0, (pwr / (self._noise_psd + 1e-10)) - 1.0)
            gain = snr / (snr + 1.4)
            gain = np.clip(gain, self._min_gain, 1.0).astype(np.float32)

            cleaned = np.fft.irfft(spec * gain, n=self.n_fft).astype(np.float32) * self._win
            hop_out = cleaned[: self.hop] + self._prev_tail
            self._prev_tail = cleaned[self.hop :].copy()
            out_chunks.append(hop_out)
            pos += self.hop

        self._in_buf = x[pos:]
        if not out_chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(out_chunks)

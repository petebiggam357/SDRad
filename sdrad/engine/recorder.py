"""Thread-safe 48 kHz 16-bit PCM WAV recorder for manual and auto-chatter recording."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import threading
from typing import Optional
import wave

import numpy as np


def _default_recordings_dir() -> Path:
    tmp_root = Path(tempfile.gettempdir())
    candidates = [
        Path.home() / "Music" / "SDRad",
        Path.home() / ".local" / "share" / "sdrad" / "recordings",
        tmp_root / "sdrad-recordings",
    ]
    for p in candidates:
        try:
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            continue
    return tmp_root


class WavRecorder:
    """Writes demodulated 48 kHz mono float32 audio cleanly into 16-bit WAV files."""

    def __init__(self, sample_rate: int = 48_000, output_dir: Optional[Path] = None) -> None:
        self.sample_rate = int(sample_rate)
        self.output_dir = output_dir or _default_recordings_dir()
        self._lock = threading.Lock()
        self._wf: Optional[wave.Wave_write] = None
        self.current_path: Optional[Path] = None
        self.samples_written: int = 0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._wf is not None

    @property
    def duration_sec(self) -> float:
        with self._lock:
            return self.samples_written / float(self.sample_rate)

    def start(self, freq_hz: int, mode_str: str) -> Path:
        with self._lock:
            if self._wf is not None:
                return self.current_path  # type: ignore[return-value]
            self.output_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            freq_str = f"{freq_hz / 1e6:.4f}".replace(".", "p")
            path = self.output_dir / f"SDRad_{stamp}_{freq_str}MHz_{mode_str}.wav"
            wf = wave.open(str(path), "wb")
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            self._wf = wf
            self.current_path = path
            self.samples_written = 0
            return path

    def write(self, audio_f32: np.ndarray) -> None:
        if len(audio_f32) == 0:
            return
        with self._lock:
            if self._wf is None:
                return
            arr = np.asarray(audio_f32, dtype=np.float32)
            if arr.ndim == 1:
                arr = np.column_stack((arr, arr))
            elif arr.ndim == 2 and arr.shape[1] == 1:
                arr = np.repeat(arr, 2, axis=1)
            else:
                arr = arr[:, :2]
            pcm = np.clip(arr * 32767.0, -32768.0, 32767.0).astype("<i2")
            self._wf.writeframes(pcm.tobytes())
            self.samples_written += len(pcm)

    def stop(self) -> Optional[Path]:
        with self._lock:
            if self._wf is None:
                return None
            try:
                self._wf.close()
            except Exception:
                pass
            finished = self.current_path
            self._wf = None
            return finished

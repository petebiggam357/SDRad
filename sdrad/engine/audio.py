"""Low-latency Linux audio output: direct ctypes libpulse-simple.so.0 with safe fallbacks."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
from typing import Optional

import numpy as np


PA_STREAM_PLAYBACK = 1
PA_SAMPLE_FLOAT32LE = 5


class _PaSampleSpec(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_int),
        ("rate", ctypes.c_uint32),
        ("channels", ctypes.c_uint8),
    ]


class _PaBufferAttr(ctypes.Structure):
    _fields_ = [
        ("maxlength", ctypes.c_uint32),
        ("tlength", ctypes.c_uint32),
        ("prebuf", ctypes.c_uint32),
        ("minreq", ctypes.c_uint32),
        ("fragsize", ctypes.c_uint32),
    ]


class AudioSink:
    """Thread-safe 48 kHz mono float32 audio sink (PulseAudio/PipeWire -> pw-play -> Null)."""

    def __init__(self, sample_rate: int = 48_000) -> None:
        self.sample_rate = int(sample_rate)
        self.backend_name: str = "Null (Silent)"
        self._queue: queue.Queue[Optional[np.ndarray]] = queue.Queue(maxsize=24)
        self._running = False
        self._thread: Optional[threading.Thread] = None

        self._pa_lib: Optional[ctypes.CDLL] = None
        self._pa_handle: Optional[ctypes.c_void_p] = None
        self._proc: Optional[subprocess.Popen] = None

    def start(self) -> None:
        if self._running:
            return
        self._open_backend()
        self._running = True
        self._thread = threading.Thread(target=self._playback_loop, name="sdrad-audio", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._thread = None
        self._close_backend()

    def flush(self) -> None:
        """Drop queued stale audio frames on retune so new station audio starts instantly."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def write(self, samples: np.ndarray) -> None:
        if not self._running or len(samples) == 0:
            return
        if self.backend_name.startswith("Null"):
            return
        buf = np.ascontiguousarray(samples, dtype=np.float32)
        try:
            self._queue.put_nowait(buf)
        except queue.Full:
            # Drop oldest audio frame to maintain low latency
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(buf)
            except (queue.Empty, queue.Full):
                pass

    def _has_desktop_audio_socket(self) -> bool:
        rt = os.environ.get("XDG_RUNTIME_DIR")
        if rt:
            p = Path(rt)
            if (p / "pulse" / "native").exists() or (p / "pipewire-0").exists():
                return True
        if os.environ.get("PULSE_SERVER"):
            return True
        return False

    def _open_backend(self) -> None:
        # 1. Try direct libpulse-simple.so.0 (works natively with PipeWire & PulseAudio)
        if self._has_desktop_audio_socket():
            if self._try_open_pulse_simple():
                return
            if self._try_open_pw_play():
                return
        self.backend_name = "Null (Headless/No Audio Socket)"

    def _try_open_pulse_simple(self) -> bool:
        try:
            lib = ctypes.CDLL("libpulse-simple.so.0")
        except OSError:
            return False

        lib.pa_simple_new.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.POINTER(_PaSampleSpec),
            ctypes.c_void_p,
            ctypes.POINTER(_PaBufferAttr),
            ctypes.POINTER(ctypes.c_int),
        ]
        lib.pa_simple_new.restype = ctypes.c_void_p

        lib.pa_simple_write.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_int),
        ]
        lib.pa_simple_write.restype = ctypes.c_int

        lib.pa_simple_free.argtypes = [ctypes.c_void_p]
        lib.pa_simple_free.restype = None

        ss = _PaSampleSpec(PA_SAMPLE_FLOAT32LE, self.sample_rate, 1)
        # ~60 ms target buffer with 15 ms prebuf prevents PipeWire/PulseAudio underrun stutter
        bytes_60ms = int(self.sample_rate * 0.060) * 4
        bytes_15ms = int(self.sample_rate * 0.015) * 4
        bytes_10ms = int(self.sample_rate * 0.010) * 4
        attr = _PaBufferAttr(
            maxlength=bytes_60ms * 4,
            tlength=bytes_60ms,
            prebuf=bytes_15ms,
            minreq=bytes_10ms,
            fragsize=0xFFFFFFFF,
        )
        err = ctypes.c_int(0)
        handle = lib.pa_simple_new(
            None,
            b"SDRad",
            PA_STREAM_PLAYBACK,
            None,
            b"Radio Audio",
            ctypes.byref(ss),
            None,
            ctypes.byref(attr),
            ctypes.byref(err),
        )
        if not handle:
            return False
        self._pa_lib = lib
        self._pa_handle = ctypes.c_void_p(handle)
        self.backend_name = "PipeWire / PulseAudio"
        return True

    def _try_open_pw_play(self) -> bool:
        pw_bin = shutil.which("pw-play")
        if not pw_bin:
            return False
        try:
            self._proc = subprocess.Popen(
                [
                    pw_bin,
                    "--raw",
                    "--format", "f32",
                    "--rate", str(self.sample_rate),
                    "--channels", "1",
                    "-",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.backend_name = "pw-play"
            return True
        except OSError:
            self._proc = None
            return False

    def _close_backend(self) -> None:
        if self._pa_lib is not None and self._pa_handle is not None and self._pa_handle.value:
            try:
                self._pa_lib.pa_simple_free(self._pa_handle)
            except Exception:
                pass
            self._pa_handle = None
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except Exception:
                pass
            self._proc = None

    def _playback_loop(self) -> None:
        err = ctypes.c_int(0)
        while self._running:
            try:
                buf = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if buf is None:
                break
            if self._pa_lib is not None and self._pa_handle is not None and self._pa_handle.value:
                rc = self._pa_lib.pa_simple_write(
                    self._pa_handle,
                    buf.ctypes.data,
                    buf.nbytes,
                    ctypes.byref(err),
                )
                if rc < 0:
                    # Audio server restarted; switch cleanly to null without crashing
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"
            elif self._proc is not None and self._proc.stdin is not None:
                try:
                    self._proc.stdin.write(buf.tobytes())
                except OSError:
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"

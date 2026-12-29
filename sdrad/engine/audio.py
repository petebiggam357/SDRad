"""Cross-platform stereo 48 kHz audio output: PipeWire/PulseAudio -> PortAudio -> sounddevice -> pw-play -> Null."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
from typing import Optional

import numpy as np


PA_STREAM_PLAYBACK = 1
PA_SAMPLE_FLOAT32LE = 5
PORTAUDIO_FLOAT32 = 0x00000001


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


def _load_portaudio() -> Optional[ctypes.CDLL]:
    candidates = [
        "libportaudio.so.2",
        "libportaudio.so",
        "libportaudio.dylib",
        "/opt/homebrew/lib/libportaudio.dylib",
        "/usr/local/lib/libportaudio.dylib",
        "portaudio.dll",
        "libportaudio-2.dll",
    ]
    found = ctypes.util.find_library("portaudio")
    if found:
        candidates.insert(0, found)
    for name in candidates:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


class AudioSink:
    """Thread-safe 48 kHz stereo float32 audio sink (auto-expands mono input)."""

    def __init__(self, sample_rate: int = 48_000, channels: int = 2) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = 2 if channels >= 2 else 1
        self.backend_name: str = "Null (Silent)"
        self._queue: queue.Queue[Optional[np.ndarray]] = queue.Queue(maxsize=32)
        self._running = False
        self._thread: Optional[threading.Thread] = None

        self._pa_lib: Optional[ctypes.CDLL] = None
        self._pa_handle: Optional[ctypes.c_void_p] = None
        self._portaudio_lib: Optional[ctypes.CDLL] = None
        self._portaudio_stream: Optional[ctypes.c_void_p] = None
        self._sd_stream = None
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
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def _normalize_stereo(self, samples: np.ndarray) -> np.ndarray:
        arr = np.asarray(samples, dtype=np.float32)
        if arr.ndim == 1:
            return np.ascontiguousarray(np.column_stack((arr, arr)), dtype=np.float32)
        if arr.ndim == 2 and arr.shape[1] == 1:
            return np.ascontiguousarray(np.repeat(arr, 2, axis=1), dtype=np.float32)
        return np.ascontiguousarray(arr[:, :2], dtype=np.float32)

    def write(self, samples: np.ndarray) -> None:
        if not self._running or len(samples) == 0:
            return
        if self.backend_name.startswith("Null"):
            return
        buf = self._normalize_stereo(samples)
        try:
            self._queue.put_nowait(buf)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(buf)
            except (queue.Empty, queue.Full):
                pass

    def _has_desktop_audio_socket(self) -> bool:
        if os.name == "nt":
            return True
        rt = os.environ.get("XDG_RUNTIME_DIR")
        if rt:
            p = Path(rt)
            if (p / "pulse" / "native").exists() or (p / "pipewire-0").exists():
                return True
        if os.environ.get("PULSE_SERVER"):
            return True
        # macOS CoreAudio is available without XDG_RUNTIME_DIR
        if sys.platform == "darwin":
            return True
        return False

    def _open_backend(self) -> None:
        if not self._has_desktop_audio_socket():
            self.backend_name = "Null (Headless/No Audio Socket)"
            return
        if os.name != "nt" and self._try_open_pulse_simple():
            return
        if self._try_open_portaudio():
            return
        if self._try_open_sounddevice():
            return
        if self._try_open_pw_play():
            return
        self.backend_name = "Null (No Audio Backend)"

    def _try_open_pulse_simple(self) -> bool:
        try:
            lib = ctypes.CDLL("libpulse-simple.so.0")
        except OSError:
            return False

        lib.pa_simple_new.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
            ctypes.POINTER(_PaSampleSpec), ctypes.c_void_p, ctypes.POINTER(_PaBufferAttr),
            ctypes.POINTER(ctypes.c_int),
        ]
        lib.pa_simple_new.restype = ctypes.c_void_p
        lib.pa_simple_write.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]
        lib.pa_simple_write.restype = ctypes.c_int
        lib.pa_simple_free.argtypes = [ctypes.c_void_p]
        lib.pa_simple_free.restype = None

        ss = _PaSampleSpec(PA_SAMPLE_FLOAT32LE, self.sample_rate, 2)
        bytes_per_frame = 2 * 4
        bytes_140ms = int(self.sample_rate * 0.140) * bytes_per_frame
        bytes_70ms = int(self.sample_rate * 0.070) * bytes_per_frame
        bytes_25ms = int(self.sample_rate * 0.025) * bytes_per_frame
        attr = _PaBufferAttr(bytes_140ms * 4, bytes_140ms, bytes_70ms, bytes_25ms, 0xFFFFFFFF)
        err = ctypes.c_int(0)
        handle = lib.pa_simple_new(
            None, b"SDRad", PA_STREAM_PLAYBACK, None, b"Radio Audio",
            ctypes.byref(ss), None, ctypes.byref(attr), ctypes.byref(err),
        )
        if not handle:
            return False
        self._pa_lib = lib
        self._pa_handle = ctypes.c_void_p(handle)
        self.backend_name = "PipeWire / PulseAudio (Stereo)"
        return True

    def _try_open_portaudio(self) -> bool:
        pa = _load_portaudio()
        if pa is None:
            return False
        try:
            pa.Pa_Initialize.restype = ctypes.c_int
            pa.Pa_Terminate.restype = ctypes.c_int
            pa.Pa_OpenDefaultStream.argtypes = [
                ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int,
                ctypes.c_ulong, ctypes.c_double, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
            ]
            pa.Pa_OpenDefaultStream.restype = ctypes.c_int
            pa.Pa_StartStream.argtypes = [ctypes.c_void_p]
            pa.Pa_StartStream.restype = ctypes.c_int
            pa.Pa_StopStream.argtypes = [ctypes.c_void_p]
            pa.Pa_CloseStream.argtypes = [ctypes.c_void_p]
            pa.Pa_WriteStream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            pa.Pa_WriteStream.restype = ctypes.c_int

            if pa.Pa_Initialize() != 0:
                return False
            stream = ctypes.c_void_p(None)
            rc = pa.Pa_OpenDefaultStream(
                ctypes.byref(stream), 0, 2, PORTAUDIO_FLOAT32, float(self.sample_rate), 1024, None, None
            )
            if rc != 0 or not stream.value:
                pa.Pa_Terminate()
                return False
            if pa.Pa_StartStream(stream) != 0:
                pa.Pa_CloseStream(stream)
                pa.Pa_Terminate()
                return False
            self._portaudio_lib = pa
            self._portaudio_stream = stream
            self.backend_name = "PortAudio (Stereo)"
            return True
        except Exception:
            return False

    def _try_open_sounddevice(self) -> bool:
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
            st = sd.OutputStream(samplerate=self.sample_rate, channels=2, dtype="float32")
            st.start()
            self._sd_stream = st
            self.backend_name = "sounddevice (Stereo)"
            return True
        except Exception:
            return False

    def _try_open_pw_play(self) -> bool:
        pw_bin = shutil.which("pw-play")
        if not pw_bin:
            return False
        try:
            self._proc = subprocess.Popen(
                [pw_bin, "--raw", "--format", "f32", "--rate", str(self.sample_rate), "--channels", "2", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self.backend_name = "pw-play (Stereo)"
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
        if self._portaudio_lib is not None and self._portaudio_stream is not None and self._portaudio_stream.value:
            try:
                self._portaudio_lib.Pa_StopStream(self._portaudio_stream)
                self._portaudio_lib.Pa_CloseStream(self._portaudio_stream)
                self._portaudio_lib.Pa_Terminate()
            except Exception:
                pass
            self._portaudio_stream = None
        if self._sd_stream is not None:
            try:
                self._sd_stream.stop()
                self._sd_stream.close()
            except Exception:
                pass
            self._sd_stream = None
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
            # Coalesce up to 2 additional already-queued chunks to cut IPC syscall overhead
            chunks = [buf]
            stop_after = False
            for _ in range(2):
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    stop_after = True
                    break
                chunks.append(nxt)
            if len(chunks) > 1:
                buf = np.ascontiguousarray(np.vstack(chunks), dtype=np.float32)
            if self._pa_lib is not None and self._pa_handle is not None and self._pa_handle.value:
                rc = self._pa_lib.pa_simple_write(self._pa_handle, buf.ctypes.data, buf.nbytes, ctypes.byref(err))
                if rc < 0:
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"
            elif self._portaudio_lib is not None and self._portaudio_stream is not None and self._portaudio_stream.value:
                rc = self._portaudio_lib.Pa_WriteStream(self._portaudio_stream, buf.ctypes.data, len(buf))
                if rc < 0:
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"
            elif self._sd_stream is not None:
                try:
                    self._sd_stream.write(buf)
                except Exception:
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"
            elif self._proc is not None and self._proc.stdin is not None:
                try:
                    self._proc.stdin.write(buf.tobytes())
                except OSError:
                    self._close_backend()
                    self.backend_name = "Null (Audio Disconnected)"
            if stop_after:
                break

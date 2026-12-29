"""Direct ctypes driver for Nooelec / RTL-SDR (librtlsdr.so.2) + Simulated RF Source."""

from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import dataclass
import math
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Callable, Optional

import numpy as np


_TUNER_NAMES = {
    0: "Unknown",
    1: "Elonics E4000",
    2: "Fitipower FC0012",
    3: "Fitipower FC0013",
    4: "FCI FC2580",
    5: "Rafael Micro R820T",
    6: "Rafael Micro R828D",
}


@dataclass(frozen=True)
class DeviceInfo:
    index: int
    name: str
    manufacturer: str
    product: str
    serial: str
    is_simulator: bool = False
    uri: str = ""
    backend: str = "rtlsdr"  # "rtlsdr", "soapysdr", "rtltcp", "sim"
    soapy_args: str = ""

    @property
    def display_label(self) -> str:
        if self.is_simulator or self.backend == "sim":
            return "Demo RF Signal Generator"
        if self.backend == "rtltcp":
            return self.name
        if self.backend == "soapysdr":
            return f"{self.name} (SoapySDR)"
        prod = self.product or self.name
        mfg_low = self.manufacturer.lower()
        prod_low = prod.lower()
        if "nooelec" in mfg_low or "nesdr" in prod_low:
            return f"Nooelec {prod} (#{self.index})"
        if "rtl-sdr blog" in mfg_low or "blog" in prod_low:
            return f"RTL-SDR Blog {prod} (#{self.index})"
        return f"RTL-SDR / Nooelec {prod} (#{self.index})"


_ASYNC_CB_TYPE = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(ctypes.c_ubyte),
    ctypes.c_uint32,
    ctypes.c_void_p,
)


class _RtlSdrLib:
    """Lazy-loaded singleton ctypes wrapper for librtlsdr with explicit 64-bit pointer types."""

    _instance: Optional["_RtlSdrLib"] = None

    def __init__(self) -> None:
        self.lib: Optional[ctypes.CDLL] = None
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            for dll_dir in (
                Path(__file__).resolve().parents[2],
                Path(sys.executable).parent,
                Path.home() / "radioconda" / "Library" / "bin",
                Path("C:/Radioconda/Library/bin"),
                Path("C:/Program Files/PothosSDR/bin"),
                Path("C:/Program Files/RTL-SDR"),
            ):
                if dll_dir.is_dir():
                    try:
                        os.add_dll_directory(str(dll_dir))
                    except OSError:
                        pass
        candidates = [
            "librtlsdr.so.2",
            "librtlsdr.so.0",
            "librtlsdr.so",
            "librtlsdr.dylib",
            "/opt/homebrew/lib/librtlsdr.dylib",
            "/usr/local/lib/librtlsdr.dylib",
            "rtlsdr.dll",
            "librtlsdr.dll",
        ]
        found = ctypes.util.find_library("rtlsdr")
        if found:
            candidates.insert(0, found)
        for name in candidates:
            try:
                self.lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if self.lib is not None:
            self._configure_signatures(self.lib)

    @classmethod
    def get(cls) -> Optional[ctypes.CDLL]:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance.lib

    @staticmethod
    def _configure_signatures(lib: ctypes.CDLL) -> None:
        c_vp = ctypes.c_void_p
        c_int = ctypes.c_int
        c_uint32 = ctypes.c_uint32
        c_char_p = ctypes.c_char_p

        lib.rtlsdr_get_device_count.argtypes = []
        lib.rtlsdr_get_device_count.restype = c_uint32

        lib.rtlsdr_get_device_name.argtypes = [c_uint32]
        lib.rtlsdr_get_device_name.restype = c_char_p

        lib.rtlsdr_get_device_usb_strings.argtypes = [c_uint32, c_char_p, c_char_p, c_char_p]
        lib.rtlsdr_get_device_usb_strings.restype = c_int

        lib.rtlsdr_open.argtypes = [ctypes.POINTER(c_vp), c_uint32]
        lib.rtlsdr_open.restype = c_int

        lib.rtlsdr_close.argtypes = [c_vp]
        lib.rtlsdr_close.restype = c_int

        lib.rtlsdr_set_center_freq.argtypes = [c_vp, c_uint32]
        lib.rtlsdr_set_center_freq.restype = c_int

        lib.rtlsdr_get_center_freq.argtypes = [c_vp]
        lib.rtlsdr_get_center_freq.restype = c_uint32

        lib.rtlsdr_set_freq_correction.argtypes = [c_vp, c_int]
        lib.rtlsdr_set_freq_correction.restype = c_int

        lib.rtlsdr_get_tuner_type.argtypes = [c_vp]
        lib.rtlsdr_get_tuner_type.restype = c_int

        lib.rtlsdr_get_tuner_gains.argtypes = [c_vp, ctypes.POINTER(c_int)]
        lib.rtlsdr_get_tuner_gains.restype = c_int

        lib.rtlsdr_set_tuner_gain.argtypes = [c_vp, c_int]
        lib.rtlsdr_set_tuner_gain.restype = c_int

        lib.rtlsdr_set_tuner_gain_mode.argtypes = [c_vp, c_int]
        lib.rtlsdr_set_tuner_gain_mode.restype = c_int

        lib.rtlsdr_set_sample_rate.argtypes = [c_vp, c_uint32]
        lib.rtlsdr_set_sample_rate.restype = c_int

        lib.rtlsdr_get_sample_rate.argtypes = [c_vp]
        lib.rtlsdr_get_sample_rate.restype = c_uint32

        lib.rtlsdr_set_agc_mode.argtypes = [c_vp, c_int]
        lib.rtlsdr_set_agc_mode.restype = c_int

        lib.rtlsdr_set_direct_sampling.argtypes = [c_vp, c_int]
        lib.rtlsdr_set_direct_sampling.restype = c_int

        lib.rtlsdr_reset_buffer.argtypes = [c_vp]
        lib.rtlsdr_reset_buffer.restype = c_int

        lib.rtlsdr_read_sync.argtypes = [c_vp, c_vp, c_int, ctypes.POINTER(c_int)]
        lib.rtlsdr_read_sync.restype = c_int

        lib.rtlsdr_read_async.argtypes = [c_vp, _ASYNC_CB_TYPE, c_vp, c_uint32, c_uint32]
        lib.rtlsdr_read_async.restype = c_int

        lib.rtlsdr_cancel_async.argtypes = [c_vp]
        lib.rtlsdr_cancel_async.restype = c_int

        if hasattr(lib, "rtlsdr_set_bias_tee"):
            lib.rtlsdr_set_bias_tee.argtypes = [c_vp, c_int]
            lib.rtlsdr_set_bias_tee.restype = c_int


_OPEN_RTLSDR_INDICES: set[int] = set()


def _read_linux_sysfs_rtlsdr_strings() -> list[tuple[str, str, str]]:
    """Read kernel-cached RTL-SDR USB strings from sysfs (<1 ms, zero USB Endpoint-0 traffic)."""
    usb_root = Path("/sys/bus/usb/devices")
    if not usb_root.is_dir():
        return []
    matches: list[tuple[int, int, str, str, str]] = []
    try:
        for dev_dir in usb_root.iterdir():
            vid_p = dev_dir / "idVendor"
            pid_p = dev_dir / "idProduct"
            if not (vid_p.is_file() and pid_p.is_file()):
                continue
            try:
                vid = vid_p.read_text(encoding="ascii", errors="ignore").strip().lower()
                pid = pid_p.read_text(encoding="ascii", errors="ignore").strip().lower()
            except OSError:
                continue
            if vid != "0bda" or pid not in ("2838", "2832"):
                continue

            def _read_str(fname: str) -> str:
                p = dev_dir / fname
                try:
                    return p.read_text(encoding="utf-8", errors="replace").strip() if p.is_file() else ""
                except OSError:
                    return ""

            try:
                busnum = int(_read_str("busnum") or "0")
                devnum = int(_read_str("devnum") or "0")
            except ValueError:
                busnum, devnum = 0, 0
            matches.append((busnum, devnum, _read_str("manufacturer"), _read_str("product"), _read_str("serial")))
    except OSError:
        return []
    matches.sort(key=lambda item: (item[0], item[1]))
    return [(m[2], m[3], m[4]) for m in matches]


def list_rtlsdr_devices() -> list[DeviceInfo]:
    """Enumerate connected RTL-SDR / Nooelec USB devices without stalling active streams."""
    lib = _RtlSdrLib.get()
    if lib is None:
        return []
    count = int(lib.rtlsdr_get_device_count())
    sysfs_strings = _read_linux_sysfs_rtlsdr_strings() if count > 0 else []
    devices: list[DeviceInfo] = []
    for idx in range(count):
        raw_name = lib.rtlsdr_get_device_name(idx)
        name = raw_name.decode("utf-8", errors="replace") if raw_name else f"RTL-SDR #{idx}"
        if len(sysfs_strings) == count:
            mfg_s, prod_s, ser_s = sysfs_strings[idx]
            if not prod_s:
                prod_s = name
        elif idx in _OPEN_RTLSDR_INDICES:
            mfg_s, prod_s, ser_s = "", name, ""
        else:
            mfg = ctypes.create_string_buffer(256)
            prod = ctypes.create_string_buffer(256)
            ser = ctypes.create_string_buffer(256)
            rc = lib.rtlsdr_get_device_usb_strings(idx, mfg, prod, ser)
            if rc == 0:
                mfg_s = mfg.value.decode("utf-8", errors="replace").strip()
                prod_s = prod.value.decode("utf-8", errors="replace").strip()
                ser_s = ser.value.decode("utf-8", errors="replace").strip()
            else:
                mfg_s, prod_s, ser_s = "", name, ""
        devices.append(
            DeviceInfo(
                index=idx,
                name=name,
                manufacturer=mfg_s,
                product=prod_s,
                serial=ser_s,
                is_simulator=False,
                uri=f"rtlsdr:{idx}",
                backend="rtlsdr",
            )
        )
    return devices


def discover_all_sdr_devices(
    saved_rtltcp: str = "127.0.0.1:1234",
    custom_soapy: str = "",
) -> list[DeviceInfo]:
    """Enumerate all connected RTL-SDR, SoapySDR, rtl_tcp network, and Demo simulator sources."""
    from sdrad.engine.soapy_driver import list_soapy_devices

    devices: list[DeviceInfo] = list_rtlsdr_devices()
    dedup_serials: set[str] = set()
    if devices:
        for d in devices:
            if d.serial:
                dedup_serials.add(d.serial)
        # Avoid duplicate generic RTL-SDR entries when native librtlsdr already found them
        dedup_serials.add("*")

    for sd in list_soapy_devices(dedup_rtlsdr_serials=dedup_serials):
        devices.append(sd)

    if custom_soapy.strip():
        devices.append(
            DeviceInfo(
                index=-2,
                name=f"Custom: {custom_soapy.strip()}",
                manufacturer="SoapySDR",
                product=custom_soapy.strip(),
                serial="",
                is_simulator=False,
                uri=f"soapy:{custom_soapy.strip()}",
                backend="soapysdr",
                soapy_args=custom_soapy.strip(),
            )
        )

    devices.append(
        DeviceInfo(
            index=-3,
            name=f"Network rtl_tcp ({saved_rtltcp})",
            manufacturer="Network",
            product="rtl_tcp",
            serial="",
            is_simulator=False,
            uri=f"rtltcp://{saved_rtltcp}",
            backend="rtltcp",
        )
    )
    devices.append(
        DeviceInfo(
            index=-1,
            name="Demo RF Signal Generator",
            manufacturer="SDRad",
            product="Simulator",
            serial="DEMO",
            is_simulator=True,
            uri="sim:demo",
            backend="sim",
        )
    )
    return devices


class BaseRFSource:
    """Common interface for live RTL-SDR hardware and the Demo RF Simulator."""

    def __init__(self, sample_rate_hz: int = 1_920_000, block_samples: int = 65_536) -> None:
        self.sample_rate_hz = int(sample_rate_hz)
        self.block_samples = int(block_samples)
        self.center_freq_hz: int = 99_750_000
        self.upconverter_offset_hz: int = 0
        self.direct_sampling: int = 0
        self.ppm: int = 0
        self.gain_auto: bool = True
        self.gain_tenth_db: int = 297
        self.bias_tee: bool = False
        self.available_gains_tenth_db: list[int] = [0, 90, 197, 297, 386, 496]
        self.tuner_name: str = "Simulated"
        self.is_simulator: bool = True
        self.min_freq_hz: int = 100_000
        self.max_freq_hz: int = 6_000_000_000

        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._callback: Optional[Callable[[np.ndarray, int, int], None]] = None

    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.stop_stream()

    def start_stream(self, callback: Callable[[np.ndarray, int, int], None]) -> None:
        if self._running:
            return
        self._callback = callback
        self._running = True
        self._thread = threading.Thread(target=self._reader_loop, name="sdrad-rf-reader", daemon=True)
        self._thread.start()

    def stop_stream(self) -> None:
        self._running = False
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        self._thread = None

    def read_block(self) -> np.ndarray:
        raise NotImplementedError

    def reconfigure(self, *, sample_rate_hz: Optional[int] = None, center_freq_hz: Optional[int] = None) -> None:
        """Atomically reconfigure sample rate and/or center freq while pausing bulk URBs (zero I2C collisions)."""
        if sample_rate_hz is not None:
            self.set_sample_rate(sample_rate_hz)
        if center_freq_hz is not None:
            self.set_center_freq(center_freq_hz)

    def set_center_freq(self, freq_hz: int) -> int:
        with self._lock:
            self.center_freq_hz = int(freq_hz)
            return self.center_freq_hz

    def set_sample_rate(self, rate_hz: int) -> int:
        with self._lock:
            self.sample_rate_hz = int(rate_hz)
            return self.sample_rate_hz

    def set_gain(self, auto: bool, gain_tenth_db: int = 297) -> None:
        with self._lock:
            self.gain_auto = bool(auto)
            self.gain_tenth_db = int(gain_tenth_db)

    def set_ppm(self, ppm: int) -> None:
        with self._lock:
            self.ppm = int(ppm)

    def set_bias_tee(self, enabled: bool) -> None:
        with self._lock:
            self.bias_tee = bool(enabled)

    def set_direct_sampling(self, mode: int) -> None:
        with self._lock:
            self.direct_sampling = int(mode)

    def set_upconverter_offset(self, offset_hz: int) -> None:
        with self._lock:
            self.upconverter_offset_hz = int(offset_hz)
            self.set_center_freq(self.center_freq_hz)

    def _reader_loop(self) -> None:
        while self._running:
            try:
                iq = self.read_block()
                if iq is not None and len(iq) > 0 and self._callback is not None:
                    self._callback(iq, self.center_freq_hz, self.sample_rate_hz)
            except Exception:
                time.sleep(0.05)


class RtlSdrDevice(BaseRFSource):
    """Direct `librtlsdr.so.2` hardware driver using gapless `rtlsdr_read_async` streaming.

    Two daemon threads keep USB bulk URBs continuously queued with zero dropped samples:
      1. `sdrad-usb-async`: runs `rtlsdr_read_async(..., 8, 65536)` and copies raw bytes
         non-blocking into a bounded queue (discarding stale pre-retune URBs).
      2. `sdrad-dsp-worker`: converts bytes -> `complex64` IQ and invokes the DSP callback.

    Runtime control calls (`set_center_freq`, `set_gain`, etc.) are serialized under
    `_ctrl_lock` outside the async callback so Endpoint 0 never stalls with `-9` errors.
    RTL2832U DVB-T digital AGC is kept OFF (`0`) to avoid distorting analog radio signals.
    """

    # 8 x 128 KB URBs (~273 ms USB cushion) avoids saturating Linux xHCI Endpoint-0 I2C writes
    NUM_URBS = 8
    # Minimum spacing between USB Endpoint-0 I2C tuner writes (R820T PLL settle + RTL2832U I2C bridge)
    CTRL_MIN_INTERVAL_S = 0.055
    # uint16 (I | Q<<8) -> complex64 lookup table: one gather instead of 4 float passes per block
    _IQ_LUT: Optional[np.ndarray] = None

    @classmethod
    def _iq_lut(cls) -> np.ndarray:
        if cls._IQ_LUT is None:
            v = np.arange(65536, dtype=np.uint32)
            i_part = ((v & 0xFF).astype(np.float32) - 127.4) * (1.0 / 128.0)
            q_part = ((v >> 8).astype(np.float32) - 127.4) * (1.0 / 128.0)
            cls._IQ_LUT = (i_part + 1j * q_part).astype(np.complex64)
        return cls._IQ_LUT

    def __init__(
        self,
        device_index: int = 0,
        sample_rate_hz: int = 1_920_000,
        block_samples: int = 65_536,
    ) -> None:
        super().__init__(sample_rate_hz=sample_rate_hz, block_samples=block_samples)
        self.device_index = int(device_index)
        self.is_simulator = False
        self.min_freq_hz = 100_000
        self.max_freq_hz = 1_764_000_000
        self._lib = _RtlSdrLib.get()
        self._dev = ctypes.c_void_p(None)

        self._ctrl_lock = threading.RLock()
        self._hw_open: bool = False
        self._closing: bool = False
        self._streaming: bool = False
        self._applied_hw_freq: int = 0
        self._applied_sample_rate: int = int(sample_rate_hz)
        self._applied_gain_auto: Optional[bool] = None
        self._applied_gain_tenth_db: Optional[int] = None
        self._settle_discards: int = 0

        self._iq_queue: queue.Queue[Optional[tuple[bytes, int, int]]] = queue.Queue(maxsize=32)
        self._single_read_wanted: bool = False
        self._single_read_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=2)
        self._last_retune_ts: float = 0.0

        # Coalescing USB control worker: latest requested freq/gain wins, applied off the GUI thread
        self._pending_lock = threading.Lock()
        self._pending_freq: Optional[int] = None
        self._pending_gain: Optional[tuple[bool, int]] = None
        self._ctrl_event = threading.Event()
        self._ctrl_idle = threading.Event()
        self._ctrl_idle.set()
        self._ctrl_thread: Optional[threading.Thread] = None
        self._async_ready = threading.Event()
        self.i2c_error_count: int = 0

        self._usb_thread: Optional[threading.Thread] = None
        self._dsp_thread: Optional[threading.Thread] = None
        # Hold strong reference so ctypes callback is never garbage-collected
        self._c_cb = _ASYNC_CB_TYPE(self._on_usb_bytes)

    @property
    def is_open(self) -> bool:
        return self._hw_open

    def _compute_actual_hw_freq(self, center_hz: int, upconv_hz: int, direct_samp: int) -> int:
        actual = int(center_hz) + int(upconv_hz)
        if direct_samp in (1, 2):
            return max(100_000, min(28_800_000, actual))
        return max(24_000_000, min(1_764_000_000, actual))

    def _drain_iq_queue(self) -> None:
        while True:
            try:
                self._iq_queue.get_nowait()
            except queue.Empty:
                break

    def _normalize_sample_rate(self, rate_hz: int) -> int:
        # RTL2832U supports 225 kSps..300 kSps and 900 kSps..3.2 MSps natively
        r = int(rate_hz)
        if 225_000 <= r <= 300_000:
            return r
        return max(900_000, min(3_200_000, r))

    def open(self) -> None:
        if self._lib is None:
            raise RuntimeError("librtlsdr.so.2 is not installed on this system.")
        with self._ctrl_lock:
            if self._hw_open:
                return
            dev = ctypes.c_void_p(None)
            rc = self._lib.rtlsdr_open(ctypes.byref(dev), self.device_index)
            if rc != 0 or not dev.value:
                raise RuntimeError(
                    f"Failed to open RTL-SDR device #{self.device_index} (code {rc}). "
                    "Check USB connection, udev permissions, or close other SDR apps."
                )
            self._dev = dev

            tuner_id = int(self._lib.rtlsdr_get_tuner_type(self._dev))
            self.tuner_name = _TUNER_NAMES.get(tuner_id, f"Tuner #{tuner_id}")

            n_gains = int(self._lib.rtlsdr_get_tuner_gains(self._dev, None))
            if n_gains > 0:
                gains_arr = (ctypes.c_int * n_gains)()
                self._lib.rtlsdr_get_tuner_gains(self._dev, gains_arr)
                self.available_gains_tenth_db = list(gains_arr)

            # Keep RTL2832U DVB-T digital AGC OFF so analog FM/AM/SSB audio stays clean
            self._lib.rtlsdr_set_agc_mode(self._dev, 0)

            target_sr = self._normalize_sample_rate(self.sample_rate_hz)
            if self._lib.rtlsdr_set_sample_rate(self._dev, target_sr) != 0:
                target_sr = 1_152_000
                self._lib.rtlsdr_set_sample_rate(self._dev, target_sr)
            self.sample_rate_hz = target_sr
            self._applied_sample_rate = target_sr

            if self.direct_sampling in (1, 2):
                self._lib.rtlsdr_set_direct_sampling(self._dev, self.direct_sampling)

            self._apply_gain_unlocked(self.gain_auto, self.gain_tenth_db)

            if self.ppm != 0:
                self._lib.rtlsdr_set_freq_correction(self._dev, self.ppm)

            if self.bias_tee and hasattr(self._lib, "rtlsdr_set_bias_tee"):
                self._lib.rtlsdr_set_bias_tee(self._dev, 1)

            actual_hz = self._compute_actual_hw_freq(
                self.center_freq_hz, self.upconverter_offset_hz, self.direct_sampling
            )
            self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
            self._applied_hw_freq = actual_hz

            self._lib.rtlsdr_reset_buffer(self._dev)
            self._closing = False
            self._settle_discards = 1
            self._drain_iq_queue()
            self._hw_open = True
            _OPEN_RTLSDR_INDICES.add(self.device_index)

            self._dsp_thread = threading.Thread(
                target=self._dsp_worker,
                name="sdrad-dsp-worker",
                daemon=True,
            )
            self._dsp_thread.start()
            self._ctrl_thread = threading.Thread(
                target=self._ctrl_worker,
                name="sdrad-usb-control",
                daemon=True,
            )
            self._ctrl_thread.start()
            self._start_usb_thread_unlocked()
            # Wait for rtlsdr_read_async to finish allocating URBs before any runtime I2C write
            self._async_ready.wait(timeout=0.40)
            self._last_retune_ts = time.monotonic()

    def _ctrl_worker(self) -> None:
        """Apply coalesced tuner writes with guaranteed spacing so the I2C bridge never saturates."""
        while not self._closing:
            self._ctrl_event.wait(0.25)
            if self._closing:
                break
            self._async_ready.wait(timeout=0.40)
            if self._closing:
                break
            with self._pending_lock:
                self._ctrl_event.clear()
                freq = self._pending_freq
                gain = self._pending_gain
                self._pending_freq = None
                self._pending_gain = None
                if freq is None and gain is None:
                    self._ctrl_idle.set()
                    continue
            elapsed = time.monotonic() - self._last_retune_ts
            if elapsed < self.CTRL_MIN_INTERVAL_S:
                time.sleep(self.CTRL_MIN_INTERVAL_S - elapsed)
            with self._ctrl_lock:
                if self._closing or not self._hw_open or self._lib is None:
                    break
                if gain is not None:
                    self._apply_gain_unlocked(*gain)
                    if freq is not None:
                        time.sleep(self.CTRL_MIN_INTERVAL_S)
                if freq is not None:
                    self._apply_freq_unlocked(freq)
                self._last_retune_ts = time.monotonic()
            with self._pending_lock:
                if self._pending_freq is None and self._pending_gain is None:
                    self._ctrl_idle.set()
        self._ctrl_idle.set()

    def wait_control_idle(self, timeout: float = 2.0) -> bool:
        """Block until every queued tuner/gain write has reached the hardware (tests & shutdown)."""
        return self._ctrl_idle.wait(timeout)

    def _apply_freq_unlocked(self, center_hz: int) -> None:
        assert self._lib is not None
        actual_hz = self._compute_actual_hw_freq(center_hz, self.upconverter_offset_hz, self.direct_sampling)
        if actual_hz == self._applied_hw_freq:
            return
        rc = self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
        if rc != 0:
            self.i2c_error_count += 1
            time.sleep(0.030)
            rc = self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
        if rc == 0:
            self._applied_hw_freq = actual_hz
            self._settle_discards = 2
            self._drain_iq_queue()
        else:
            self.i2c_error_count += 1

    def _start_usb_thread_unlocked(self) -> None:
        if self._usb_thread is not None and self._usb_thread.is_alive():
            return
        self._async_ready.clear()
        self._usb_thread = threading.Thread(
            target=self._usb_async_loop,
            name="sdrad-usb-async",
            daemon=True,
        )
        self._usb_thread.start()

    def _stop_usb_thread_unlocked(self) -> None:
        if self._lib is not None and self._dev and self._dev.value:
            if self._usb_thread is not None and self._usb_thread.is_alive():
                try:
                    self._lib.rtlsdr_cancel_async(self._dev)
                except Exception:
                    pass
        t = self._usb_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.5)
        self._usb_thread = None

    def _usb_async_loop(self) -> None:
        assert self._lib is not None
        buf_bytes = self.block_samples * 2
        try:
            self._lib.rtlsdr_read_async(self._dev, self._c_cb, None, self.NUM_URBS, buf_bytes)
        except Exception:
            pass

    def _on_usb_bytes(self, buf_ptr, length: int, ctx) -> None:  # noqa: ARG002
        if not self._async_ready.is_set():
            self._async_ready.set()
        if self._closing or length <= 0:
            return
        if self._settle_discards > 0:
            self._settle_discards -= 1
            return
        raw = ctypes.string_at(buf_ptr, length)
        item = (raw, self._applied_hw_freq, self._applied_sample_rate)
        try:
            self._iq_queue.put_nowait(item)
        except queue.Full:
            try:
                self._iq_queue.get_nowait()
                self._iq_queue.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass

    def _dsp_worker(self) -> None:
        while not self._closing:
            try:
                item = self._iq_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None or self._closing:
                break
            raw, hw_freq_hz, sr_hz = item
            if len(raw) < 2:
                continue
            iq = self._iq_lut()[np.frombuffer(raw, dtype="<u2", count=len(raw) // 2)]

            if self._single_read_wanted:
                self._single_read_wanted = False
                try:
                    self._single_read_queue.put_nowait(iq.copy())
                except queue.Full:
                    pass

            if self._streaming and self._callback is not None and not self._closing:
                try:
                    self._callback(iq, hw_freq_hz - self.upconverter_offset_hz, sr_hz)
                except Exception:
                    pass

    def start_stream(self, callback: Callable[[np.ndarray, int, int], None]) -> None:
        self._callback = callback
        self._streaming = True

    def stop_stream(self) -> None:
        self._streaming = False
        self._callback = None

    def close(self) -> None:
        self._streaming = False
        self._closing = True
        self._single_read_wanted = False
        self._callback = None
        self._ctrl_event.set()
        try:
            self._iq_queue.put_nowait(None)
        except queue.Full:
            pass
        ctrl_t = self._ctrl_thread
        if ctrl_t is not None and ctrl_t.is_alive() and ctrl_t is not threading.current_thread():
            ctrl_t.join(timeout=2.0)
        self._ctrl_thread = None
        with self._ctrl_lock:
            self._stop_usb_thread_unlocked()
            dsp_t = self._dsp_thread
            if dsp_t is not None and dsp_t.is_alive() and dsp_t is not threading.current_thread():
                dsp_t.join(timeout=2.0)
            self._dsp_thread = None
            self._hw_open = False
            self._applied_gain_auto = None
            self._applied_gain_tenth_db = None
            _OPEN_RTLSDR_INDICES.discard(self.device_index)
            if self._lib is not None and self._dev and self._dev.value:
                try:
                    if self.bias_tee and hasattr(self._lib, "rtlsdr_set_bias_tee"):
                        self._lib.rtlsdr_set_bias_tee(self._dev, 0)
                except Exception:
                    pass
                try:
                    self._lib.rtlsdr_close(self._dev)
                except Exception:
                    pass
                self._dev = ctypes.c_void_p(None)

    def _apply_gain_unlocked(self, auto: bool, gain_tenth_db: int) -> None:
        assert self._lib is not None
        want_auto = bool(auto)
        if self.available_gains_tenth_db:
            snapped = min(self.available_gains_tenth_db, key=lambda g: abs(g - int(gain_tenth_db)))
        else:
            snapped = int(gain_tenth_db)
        self.gain_auto = want_auto
        self.gain_tenth_db = snapped

        if self._applied_gain_auto != want_auto:
            rc = self._lib.rtlsdr_set_tuner_gain_mode(self._dev, 0 if want_auto else 1)
            if rc != 0:
                self.i2c_error_count += 1
                time.sleep(0.025)
                rc = self._lib.rtlsdr_set_tuner_gain_mode(self._dev, 0 if want_auto else 1)
            if rc == 0:
                self._applied_gain_auto = want_auto
                if want_auto:
                    self._applied_gain_tenth_db = None
                else:
                    time.sleep(0.020)
            else:
                self.i2c_error_count += 1

        if not want_auto and self._applied_gain_tenth_db != snapped:
            rc = self._lib.rtlsdr_set_tuner_gain(self._dev, snapped)
            if rc != 0:
                self.i2c_error_count += 1
                time.sleep(0.025)
                rc = self._lib.rtlsdr_set_tuner_gain(self._dev, snapped)
            if rc == 0:
                self._applied_gain_tenth_db = snapped
            else:
                self.i2c_error_count += 1

    def reconfigure(self, *, sample_rate_hz: Optional[int] = None, center_freq_hz: Optional[int] = None) -> None:
        """Atomically reconfigure sample rate and/or center freq while pausing bulk URBs (zero I2C collisions)."""
        if sample_rate_hz is not None:
            self.set_sample_rate(sample_rate_hz)
        if center_freq_hz is not None:
            self.set_center_freq(center_freq_hz)

    def set_center_freq(self, freq_hz: int) -> int:
        """Queue a retune (non-blocking). Rapid dial/scanner calls coalesce to the latest value."""
        self.center_freq_hz = int(freq_hz)
        if not self._hw_open or self._lib is None:
            return self.center_freq_hz
        actual_hz = self._compute_actual_hw_freq(
            self.center_freq_hz, self.upconverter_offset_hz, self.direct_sampling
        )
        with self._pending_lock:
            if self._pending_freq is None and actual_hz == self._applied_hw_freq:
                return self.center_freq_hz
            if self._pending_freq == self.center_freq_hz:
                return self.center_freq_hz
            self._pending_freq = self.center_freq_hz
            self._ctrl_idle.clear()
            self._ctrl_event.set()
        return self.center_freq_hz

    def reconfigure(self, *, sample_rate_hz: Optional[int] = None, center_freq_hz: Optional[int] = None) -> None:
        """Pause async USB streaming, apply sample rate + center freq with zero bulk contention, then resume."""
        with self._ctrl_lock:
            target_sr = self._normalize_sample_rate(sample_rate_hz) if sample_rate_hz is not None else self._applied_sample_rate
            if sample_rate_hz is not None:
                self.sample_rate_hz = target_sr
            if center_freq_hz is not None:
                self.center_freq_hz = int(center_freq_hz)
            if not self._hw_open or self._lib is None:
                return

            actual_hz = self._compute_actual_hw_freq(
                self.center_freq_hz, self.upconverter_offset_hz, self.direct_sampling
            )
            sr_changed = target_sr != self._applied_sample_rate
            freq_changed = center_freq_hz is not None and actual_hz != self._applied_hw_freq
            if not sr_changed and not freq_changed:
                return

            # Clear any queued async retune so _ctrl_worker does not race our atomic update
            with self._pending_lock:
                self._pending_freq = None
                if self._pending_gain is None:
                    self._ctrl_idle.set()

            was_running = self._usb_thread is not None and self._usb_thread.is_alive()
            if was_running:
                self._stop_usb_thread_unlocked()

            if sr_changed:
                rc_sr = self._lib.rtlsdr_set_sample_rate(self._dev, target_sr)
                if rc_sr != 0:
                    time.sleep(0.030)
                    rc_sr = self._lib.rtlsdr_set_sample_rate(self._dev, target_sr)
                if rc_sr == 0:
                    self._applied_sample_rate = target_sr

            if freq_changed:
                rc_f = self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
                if rc_f != 0:
                    time.sleep(0.030)
                    rc_f = self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
                if rc_f == 0:
                    self._applied_hw_freq = actual_hz

            self._lib.rtlsdr_reset_buffer(self._dev)
            self._drain_iq_queue()
            self._settle_discards = 2
            if was_running and not self._closing:
                self._start_usb_thread_unlocked()
                self._async_ready.wait(timeout=0.50)
            self._last_retune_ts = time.monotonic()

    def set_sample_rate(self, rate_hz: int) -> int:
        self.reconfigure(sample_rate_hz=rate_hz)
        return self.sample_rate_hz

    def set_gain(self, auto: bool, gain_tenth_db: int = 297) -> None:
        """Queue a gain change (non-blocking). Slider drags coalesce to the final position."""
        if not self._hw_open or self._lib is None:
            self.gain_auto = bool(auto)
            self.gain_tenth_db = int(gain_tenth_db)
            return
        if (
            bool(auto) == self.gain_auto
            and (auto or int(gain_tenth_db) == self.gain_tenth_db)
            and self._pending_gain is None
        ):
            return
        with self._pending_lock:
            self._pending_gain = (bool(auto), int(gain_tenth_db))
            self._ctrl_idle.clear()
            self._ctrl_event.set()

    def set_ppm(self, ppm: int) -> None:
        with self._ctrl_lock:
            ppm = max(-150, min(150, int(ppm)))
            self.ppm = ppm
            if self._hw_open and self._lib is not None:
                self._lib.rtlsdr_set_freq_correction(self._dev, ppm)

    def set_bias_tee(self, enabled: bool) -> None:
        with self._ctrl_lock:
            self.bias_tee = bool(enabled)
            if self._hw_open and self._lib is not None and hasattr(self._lib, "rtlsdr_set_bias_tee"):
                self._lib.rtlsdr_set_bias_tee(self._dev, 1 if self.bias_tee else 0)

    def set_direct_sampling(self, mode: int) -> None:
        with self._ctrl_lock:
            mode = int(mode) if int(mode) in (0, 1, 2) else 0
            self.direct_sampling = mode
            if self._hw_open and self._lib is not None:
                self._lib.rtlsdr_set_direct_sampling(self._dev, mode)
                self._applied_hw_freq = 0
                actual_hz = self._compute_actual_hw_freq(
                    self.center_freq_hz, self.upconverter_offset_hz, self.direct_sampling
                )
                self._lib.rtlsdr_set_center_freq(self._dev, actual_hz)
                self._applied_hw_freq = actual_hz

    def set_upconverter_offset(self, offset_hz: int) -> None:
        with self._ctrl_lock:
            self.upconverter_offset_hz = int(offset_hz)
            if self._hw_open and self._lib is not None:
                self._applied_hw_freq = 0
                self._apply_freq_unlocked(self.center_freq_hz)

    def read_block(self) -> np.ndarray:
        if not self._hw_open:
            return np.zeros(self.block_samples, dtype=np.complex64)
        while not self._single_read_queue.empty():
            try:
                self._single_read_queue.get_nowait()
            except queue.Empty:
                break
        self._single_read_wanted = True
        try:
            return self._single_read_queue.get(timeout=2.0)
        except queue.Empty:
            return np.zeros(self.block_samples, dtype=np.complex64)


@dataclass(frozen=True)
class _SimStation:
    freq_hz: int
    mode: str  # "WFM", "NFM", "AM"
    amplitude: float
    tone_hz: float
    burst_on_sec: float = 0.0   # 0 = always on
    burst_period_sec: float = 0.0
    burst_phase_sec: float = 0.0


class SimulatedRFSource(BaseRFSource):
    """Realistic multi-band RF signal generator for unplugged demo mode and deterministic tests."""

    DEFAULT_STATIONS: tuple[_SimStation, ...] = (
        # FM Broadcast stations (continuous warm chord tones)
        _SimStation(88_100_000, "WFM", 0.36, 440.0),
        _SimStation(99_500_000, "WFM", 0.35, 440.0),
        _SimStation(101_500_000, "WFM", 0.28, 523.25),
        _SimStation(104_300_000, "WFM", 0.22, 659.25),
        # NOAA Weather continuous broadcast
        _SimStation(162_550_000, "NFM", 0.24, 1050.0),
        # Marine VHF Ch 16 intermittent chatter
        _SimStation(156_800_000, "NFM", 0.26, 880.0, burst_on_sec=3.5, burst_period_sec=7.0, burst_phase_sec=0.0),
        _SimStation(156_450_000, "NFM", 0.18, 720.0, burst_on_sec=2.5, burst_period_sec=6.0, burst_phase_sec=3.0),
        # Airband ATC intermittent AM chatter
        _SimStation(123_450_000, "AM", 0.25, 950.0, burst_on_sec=3.0, burst_period_sec=6.0, burst_phase_sec=0.5),
        _SimStation(122_800_000, "AM", 0.20, 680.0, burst_on_sec=2.5, burst_period_sec=5.5, burst_phase_sec=2.5),
        # Walkie-Talkie FRS Ch 1 & Ch 5 chatter
        _SimStation(462_562_500, "NFM", 0.25, 780.0, burst_on_sec=3.5, burst_period_sec=6.5, burst_phase_sec=0.0),
        _SimStation(462_662_500, "NFM", 0.20, 620.0, burst_on_sec=2.5, burst_period_sec=5.5, burst_phase_sec=2.8),
        # Ham 2m calling
        _SimStation(146_520_000, "NFM", 0.24, 820.0, burst_on_sec=4.0, burst_period_sec=7.0, burst_phase_sec=0.0),
        # Railroad AAR 42
        _SimStation(160_740_000, "NFM", 0.20, 900.0, burst_on_sec=3.0, burst_period_sec=6.0, burst_phase_sec=1.0),
        # CB Ch 19 AM
        _SimStation(27_185_000, "AM", 0.25, 760.0, burst_on_sec=3.5, burst_period_sec=6.5, burst_phase_sec=0.0),
    )

    def __init__(
        self,
        sample_rate_hz: int = 1_920_000,
        block_samples: int = 65_536,
        pace_realtime: bool = True,
        stations: Optional[tuple[_SimStation, ...]] = None,
    ) -> None:
        super().__init__(sample_rate_hz=sample_rate_hz, block_samples=block_samples)
        self.tuner_name = "Demo RF Simulator"
        self.is_simulator = True
        self.pace_realtime = pace_realtime
        self.stations = stations if stations is not None else self.DEFAULT_STATIONS
        self._sample_cursor = 0
        self._rng = np.random.default_rng(42)
        self._t0 = time.monotonic()
        self._demo_adsb = None

    def open(self) -> None:
        self._t0 = time.monotonic()

    def read_block(self) -> np.ndarray:
        t_start = time.monotonic()
        with self._lock:
            fs = float(self.sample_rate_hz)
            fc = self.center_freq_hz
            n = self.block_samples
            if 1_089_000_000 <= fc <= 1_091_000_000:
                if self._demo_adsb is None:
                    from sdrad.engine.adsb import DemoAdsbTraffic

                    self._demo_adsb = DemoAdsbTraffic()
                iq = self._demo_adsb.generate_iq_block(n_samples=n)
                if self.pace_realtime:
                    rem = (n / max(fs, 1.0)) - (time.monotonic() - t_start)
                    if rem > 0.001:
                        time.sleep(rem)
                return iq
            idx = self._sample_cursor + np.arange(n, dtype=np.float64)
            self._sample_cursor += n

        t = idx / fs
        now = time.monotonic() - self._t0

        # Realistic ~ -65 dBFS thermal noise floor
        noise_sigma = 0.0018
        iq = (
            self._rng.normal(0.0, noise_sigma, n)
            + 1j * self._rng.normal(0.0, noise_sigma, n)
        ).astype(np.complex64)

        half_bw = fs * 0.45
        for st in self.stations:
            offset = st.freq_hz - fc
            if abs(offset) > half_bw:
                continue
            if st.burst_period_sec > 0.0:
                cyc = (now + st.burst_phase_sec) % st.burst_period_sec
                if cyc > st.burst_on_sec:
                    continue

            carrier_phase = 2.0 * math.pi * offset * t
            if st.mode == "WFM":
                # Dual-tone FM broadcast modulation (deviation 45 kHz)
                fm_dev = 45_000.0
                mod_int = (
                    (fm_dev / (2.0 * math.pi * st.tone_hz)) * np.sin(2.0 * math.pi * st.tone_hz * t)
                    + (fm_dev * 0.35 / (2.0 * math.pi * (st.tone_hz * 1.25)))
                    * np.sin(2.0 * math.pi * (st.tone_hz * 1.25) * t)
                )
                sig = st.amplitude * np.exp(1j * (carrier_phase + 2.0 * math.pi * mod_int))
            elif st.mode == "NFM":
                # Narrowband FM voice-like tone (deviation 3 kHz)
                fm_dev = 3_000.0
                mod_int = (fm_dev / st.tone_hz) * np.sin(2.0 * math.pi * st.tone_hz * t)
                sig = st.amplitude * np.exp(1j * (carrier_phase + mod_int))
            else:
                # AM carrier with 70% modulation depth
                env = 1.0 + 0.7 * np.sin(2.0 * math.pi * st.tone_hz * t)
                sig = st.amplitude * env * np.exp(1j * carrier_phase)

            iq += sig.astype(np.complex64)

        if self.pace_realtime:
            block_dur = n / fs
            elapsed = time.monotonic() - t_start
            rem = block_dur - elapsed
            if rem > 0.001:
                time.sleep(rem)

        return iq


def create_rf_source(uri: str, sample_rate_hz: int = 1_920_000) -> BaseRFSource:
    """Instantiate an RF source backend from a unified SDR URI.

    Supported URIs:
      - `"auto"`: first native RTL-SDR, else first SoapySDR hardware, else Demo simulator
      - `"rtlsdr:0"`: native `librtlsdr` device index
      - `"soapy:driver=hackrf,..."`: any SoapySDR device args
      - `"rtltcp://host:port"`: network `rtl_tcp` server
      - `"sim:demo"`: built-in multi-band Demo RF Signal Generator
    """
    u = (uri or "auto").strip()
    if u in ("sim:demo", "demo", "sim"):
        return SimulatedRFSource(sample_rate_hz=sample_rate_hz, pace_realtime=True)

    if u == "auto":
        hw = list_rtlsdr_devices()
        if hw:
            return RtlSdrDevice(device_index=hw[0].index, sample_rate_hz=sample_rate_hz)
        from sdrad.engine.soapy_driver import SoapySdrDevice, list_soapy_devices

        soapy_hw = list_soapy_devices()
        if soapy_hw:
            return SoapySdrDevice(soapy_args=soapy_hw[0].soapy_args, sample_rate_hz=sample_rate_hz)
        return SimulatedRFSource(sample_rate_hz=sample_rate_hz, pace_realtime=True)

    if u.startswith("rtlsdr:"):
        try:
            idx = int(u.split(":", 1)[1])
        except ValueError:
            idx = 0
        return RtlSdrDevice(device_index=idx, sample_rate_hz=sample_rate_hz)

    if u.startswith("soapy:"):
        from sdrad.engine.soapy_driver import SoapySdrDevice

        args = u.split(":", 1)[1].strip()
        return SoapySdrDevice(soapy_args=args, sample_rate_hz=sample_rate_hz)

    if u.startswith("rtltcp://") or u.startswith("rtl_tcp://"):
        from sdrad.engine.rtltcp_driver import RtlTcpDevice

        addr = u.split("://", 1)[1]
        return RtlTcpDevice(address=addr, sample_rate_hz=sample_rate_hz)

    return SimulatedRFSource(sample_rate_hz=sample_rate_hz, pace_realtime=True)

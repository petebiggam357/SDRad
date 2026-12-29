"""Zero-pip ctypes driver for SoapySDR (HackRF, Airspy, SDRplay, LimeSDR, bladeRF, PlutoSDR, USRP, etc.)."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Callable, Optional

import numpy as np

from sdrad.engine.hardware import BaseRFSource, DeviceInfo


SOAPY_SDR_RX = 1
_SOAPY_LIB_CANDIDATES = (
    "libSoapySDR.so.0.8",
    "libSoapySDR.so.0.7",
    "libSoapySDR.so",
    "libSoapySDR.dylib",
    "/opt/homebrew/lib/libSoapySDR.dylib",
    "/usr/local/lib/libSoapySDR.dylib",
    "SoapySDR.dll",
    "libSoapySDR.dll",
)

_FRIENDLY_DRIVER_NAMES = {
    "hackrf": "HackRF",
    "airspy": "Airspy",
    "airspyhf": "Airspy HF+",
    "sdrplay": "SDRplay",
    "lime": "LimeSDR",
    "bladerf": "bladeRF",
    "plutosdr": "PlutoSDR",
    "uhd": "USRP (UHD)",
    "miri": "Mirics SDR",
    "rfspace": "RFSpace",
    "redpitaya": "RedPitaya",
    "remote": "SoapyRemote",
    "rtlsdr": "RTL-SDR (Soapy)",
}


class _SoapySDRKwargs(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_size_t),
        ("keys", ctypes.POINTER(ctypes.c_char_p)),
        ("vals", ctypes.POINTER(ctypes.c_char_p)),
    ]


class _SoapySDRRange(ctypes.Structure):
    _fields_ = [
        ("minimum", ctypes.c_double),
        ("maximum", ctypes.c_double),
        ("step", ctypes.c_double),
    ]


class _SoapyLib:
    _instance: Optional["_SoapyLib"] = None

    def __init__(self) -> None:
        # Keep UHD's startup banner ("[INFO] [UHD] linux; GNU C++ ...") out of the terminal
        os.environ.setdefault("UHD_LOG_CONSOLE_LEVEL", "warning")
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            for dll_dir in (
                Path(__file__).resolve().parents[2],
                Path(sys.executable).parent,
                Path.home() / "radioconda" / "Library" / "bin",
                Path("C:/Radioconda/Library/bin"),
                Path("C:/Program Files/PothosSDR/bin"),
            ):
                if dll_dir.is_dir():
                    try:
                        os.add_dll_directory(str(dll_dir))
                    except OSError:
                        pass
        self.lib: Optional[ctypes.CDLL] = None
        candidates = list(_SOAPY_LIB_CANDIDATES)
        found = ctypes.util.find_library("SoapySDR")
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
        c_cp = ctypes.c_char_p
        c_int = ctypes.c_int
        c_sz = ctypes.c_size_t
        c_dbl = ctypes.c_double

        lib.SoapySDRDevice_enumerateStrArgs.argtypes = [c_cp, ctypes.POINTER(c_sz)]
        lib.SoapySDRDevice_enumerateStrArgs.restype = ctypes.POINTER(_SoapySDRKwargs)
        lib.SoapySDRKwargsList_clear.argtypes = [ctypes.POINTER(_SoapySDRKwargs), c_sz]
        lib.SoapySDRKwargsList_clear.restype = None

        lib.SoapySDRDevice_makeStrArgs.argtypes = [c_cp]
        lib.SoapySDRDevice_makeStrArgs.restype = c_vp
        lib.SoapySDRDevice_unmake.argtypes = [c_vp]
        lib.SoapySDRDevice_unmake.restype = c_int

        lib.SoapySDRDevice_getDriverKey.argtypes = [c_vp]
        lib.SoapySDRDevice_getDriverKey.restype = c_cp
        lib.SoapySDRDevice_getHardwareKey.argtypes = [c_vp]
        lib.SoapySDRDevice_getHardwareKey.restype = c_cp

        lib.SoapySDRDevice_setSampleRate.argtypes = [c_vp, c_int, c_sz, c_dbl]
        lib.SoapySDRDevice_setSampleRate.restype = c_int
        lib.SoapySDRDevice_getSampleRate.argtypes = [c_vp, c_int, c_sz]
        lib.SoapySDRDevice_getSampleRate.restype = c_dbl

        if hasattr(lib, "SoapySDRDevice_listSampleRates"):
            lib.SoapySDRDevice_listSampleRates.argtypes = [c_vp, c_int, c_sz, ctypes.POINTER(c_sz)]
            lib.SoapySDRDevice_listSampleRates.restype = ctypes.POINTER(c_dbl)

        lib.SoapySDRDevice_setFrequency.argtypes = [c_vp, c_int, c_sz, c_dbl, c_vp]
        lib.SoapySDRDevice_setFrequency.restype = c_int
        lib.SoapySDRDevice_getFrequencyRange.argtypes = [c_vp, c_int, c_sz, ctypes.POINTER(c_sz)]
        lib.SoapySDRDevice_getFrequencyRange.restype = ctypes.POINTER(_SoapySDRRange)

        lib.SoapySDRDevice_hasGainMode.argtypes = [c_vp, c_int, c_sz]
        lib.SoapySDRDevice_hasGainMode.restype = ctypes.c_bool
        lib.SoapySDRDevice_setGainMode.argtypes = [c_vp, c_int, c_sz, ctypes.c_bool]
        lib.SoapySDRDevice_setGainMode.restype = c_int
        lib.SoapySDRDevice_setGain.argtypes = [c_vp, c_int, c_sz, c_dbl]
        lib.SoapySDRDevice_setGain.restype = c_int
        lib.SoapySDRDevice_getGainRange.argtypes = [c_vp, c_int, c_sz]
        lib.SoapySDRDevice_getGainRange.restype = _SoapySDRRange

        if hasattr(lib, "SoapySDRDevice_writeSetting"):
            lib.SoapySDRDevice_writeSetting.argtypes = [c_vp, c_cp, c_cp]
            lib.SoapySDRDevice_writeSetting.restype = c_int

        if hasattr(lib, "SoapySDRDevice_listAntennas"):
            lib.SoapySDRDevice_listAntennas.argtypes = [c_vp, c_int, c_sz, ctypes.POINTER(c_sz)]
            lib.SoapySDRDevice_listAntennas.restype = ctypes.POINTER(c_cp)
            lib.SoapySDRDevice_setAntenna.argtypes = [c_vp, c_int, c_sz, c_cp]
            lib.SoapySDRDevice_setAntenna.restype = c_int

        lib.SoapySDRDevice_setupStream.argtypes = [c_vp, c_int, c_cp, ctypes.POINTER(c_sz), c_sz, c_vp]
        lib.SoapySDRDevice_setupStream.restype = c_vp
        lib.SoapySDRDevice_activateStream.argtypes = [c_vp, c_vp, c_int, ctypes.c_longlong, c_sz]
        lib.SoapySDRDevice_activateStream.restype = c_int
        lib.SoapySDRDevice_deactivateStream.argtypes = [c_vp, c_vp, c_int, ctypes.c_longlong]
        lib.SoapySDRDevice_deactivateStream.restype = c_int
        lib.SoapySDRDevice_closeStream.argtypes = [c_vp, c_vp]
        lib.SoapySDRDevice_closeStream.restype = c_int
        lib.SoapySDRDevice_readStream.argtypes = [
            c_vp,
            c_vp,
            ctypes.POINTER(c_vp),
            c_sz,
            ctypes.POINTER(c_int),
            ctypes.POINTER(ctypes.c_longlong),
            ctypes.c_long,
        ]
        lib.SoapySDRDevice_readStream.restype = c_int


# Real RF receiver drivers probed one-by-one. Never the wildcard "" filter: that also runs
# SoapyAudio (RtAudio/JACK probing -> "RtApiJack ... error" spam) and SoapyRTLSDR, which tries to
# claim the dongle our native driver already streams from ("usb_claim_interface error -6") and
# disturbs its USB control endpoint (cascading "rtlsdr_demod_write_reg failed with -9").
# "remote" is skipped too (multi-second mDNS network discovery); use Custom SoapySDR args for it.
_SOAPY_PROBE_DRIVERS = (
    "hackrf",
    "airspy",
    "airspyhf",
    "sdrplay",
    "lime",
    "bladerf",
    "plutosdr",
    "miri",
    "rfspace",
)

# Known USB vendor IDs per SoapySDR hardware family so Linux sysfs pre-filtering avoids
# loading/probing absent USB modules (drops discovery from ~2.2s to <5 ms).
_DRIVER_USB_VIDS: dict[str, frozenset[str]] = {
    "hackrf": frozenset({"1d50"}),
    "airspy": frozenset({"1d50"}),
    "airspyhf": frozenset({"03eb"}),
    "sdrplay": frozenset({"1df7"}),
    "lime": frozenset({"1d50", "0403", "04b4"}),
    "bladerf": frozenset({"2cf0", "1d50"}),
    "plutosdr": frozenset({"0456"}),
    "uhd": frozenset({"2500"}),
    "miri": frozenset({"1df7", "04b4", "10c4"}),
    "rfspace": frozenset({"0403"}),
}


def _connected_usb_vids() -> Optional[set[str]]:
    """Return lowercase USB idVendor hex strings from Linux sysfs (<1 ms), or None on non-Linux."""
    usb_root = Path("/sys/bus/usb/devices")
    if not usb_root.is_dir():
        return None
    vids: set[str] = set()
    try:
        for vid_file in usb_root.glob("*/idVendor"):
            try:
                vid = vid_file.read_text(encoding="ascii", errors="ignore").strip().lower()
                if vid:
                    vids.add(vid)
            except OSError:
                continue
    except OSError:
        return None
    return vids


def soapy_probe_driver_list(include_rtlsdr: bool, filter_by_usb: bool = False) -> tuple[str, ...]:
    """Drivers to enumerate; SoapyRTLSDR only when native librtlsdr is unavailable."""
    drivers = list(_SOAPY_PROBE_DRIVERS)
    vids = _connected_usb_vids() if filter_by_usb else None
    if vids is not None:
        drivers = [d for d in drivers if _DRIVER_USB_VIDS.get(d, frozenset()) & vids]
        if "2500" in vids:
            drivers.append("uhd")
    if include_rtlsdr:
        drivers.append("rtlsdr")
    return tuple(drivers)


def _enumerate_driver(lib: ctypes.CDLL, driver: str) -> list[dict[str, str]]:
    length = ctypes.c_size_t(0)
    try:
        res = lib.SoapySDRDevice_enumerateStrArgs(f"driver={driver}".encode(), ctypes.byref(length))
    except Exception:
        return []
    found: list[dict[str, str]] = []
    try:
        for i in range(int(length.value)):
            kw = res[i]
            props: dict[str, str] = {}
            for j in range(int(kw.size)):
                k = kw.keys[j].decode("utf-8", errors="replace") if kw.keys[j] else ""
                v = kw.vals[j].decode("utf-8", errors="replace") if kw.vals[j] else ""
                props[k] = v
            props.setdefault("driver", driver)
            found.append(props)
    finally:
        if res and length.value > 0:
            try:
                lib.SoapySDRKwargsList_clear(res, length.value)
            except Exception:
                pass
    return found


def list_soapy_devices(dedup_rtlsdr_serials: Optional[set[str]] = None) -> list[DeviceInfo]:
    """Enumerate connected SoapySDR receivers (HackRF, Airspy, SDRplay, Lime, ...).

    Audio soundcards are never probed, and RTL-SDR dongles are left to the native driver.
    """
    lib = _SoapyLib.get()
    if lib is None:
        return []
    from sdrad.engine.hardware import _RtlSdrLib

    skip_serials = dedup_rtlsdr_serials or set()
    include_rtl = _RtlSdrLib.get() is None and "*" not in skip_serials

    devices: list[DeviceInfo] = []
    for drv in soapy_probe_driver_list(include_rtl, filter_by_usb=True):
        for props in _enumerate_driver(lib, drv):
            driver = props.get("driver", drv).strip().lower()
            if not driver or driver == "audio":
                continue
            serial = props.get("serial", "").strip()
            if driver == "rtlsdr" and (serial in skip_serials or "*" in skip_serials):
                continue

            args_parts = [f"driver={driver}"]
            if serial:
                args_parts.append(f"serial={serial}")
            args_str = ",".join(args_parts)

            friendly = _FRIENDLY_DRIVER_NAMES.get(driver, driver.upper())
            label = props.get("label") or props.get("product") or friendly
            name = label if friendly.lower() in label.lower() else f"{friendly} — {label}"

            devices.append(
                DeviceInfo(
                    index=len(devices),
                    name=name,
                    manufacturer=props.get("manufacturer", friendly),
                    product=props.get("product", friendly),
                    serial=serial,
                    is_simulator=False,
                    uri=f"soapy:{args_str}",
                    backend="soapysdr",
                    soapy_args=args_str,
                )
            )
    return devices


def _pick_best_sample_rate(requested_hz: int, available_rates: list[float]) -> int:
    if not available_rates:
        return 1_920_000 if requested_hz >= 1_500_000 else 1_152_000
    # Prefer exact 48 kHz multiples closest to requested rate (and <= 6 MSps for CPU headroom)
    capped = [int(round(r)) for r in available_rates if 200_000 <= r <= 6_500_000]
    if not capped:
        capped = [int(round(r)) for r in available_rates if r > 0]
    mult_48k = [r for r in capped if r % 48_000 == 0]
    pool = mult_48k if mult_48k else capped
    return min(pool, key=lambda r: abs(r - requested_hz))


class SoapySdrDevice(BaseRFSource):
    """Universal SoapySDR CF32 receiver supporting HackRF, Airspy, SDRplay, LimeSDR, bladeRF, PlutoSDR, USRP."""

    def __init__(
        self,
        soapy_args: str,
        sample_rate_hz: int = 1_920_000,
        block_samples: int = 32_768,
    ) -> None:
        super().__init__(sample_rate_hz=sample_rate_hz, block_samples=block_samples)
        self.soapy_args = soapy_args
        self.is_simulator = False
        self._lib = _SoapyLib.get()
        self._dev = ctypes.c_void_p(None)
        self._stream = ctypes.c_void_p(None)
        self._ctrl_lock = threading.RLock()
        self._hw_open: bool = False
        self._closing: bool = False
        self._streaming: bool = False
        self._applied_hw_freq: int = 0
        self._applied_sample_rate: int = int(sample_rate_hz)
        self._settle_discards: int = 0
        self._has_gain_mode: bool = False

        self._iq_queue: queue.Queue[Optional[tuple[np.ndarray, int, int]]] = queue.Queue(maxsize=16)
        self._single_read_wanted: bool = False
        self._single_read_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=2)
        self._rx_thread: Optional[threading.Thread] = None
        self._dsp_thread: Optional[threading.Thread] = None

    @property
    def is_open(self) -> bool:
        return self._hw_open

    def open(self) -> None:
        if self._lib is None:
            raise RuntimeError("libSoapySDR is not installed on this system.")
        with self._ctrl_lock:
            if self._hw_open:
                return
            dev = self._lib.SoapySDRDevice_makeStrArgs(self.soapy_args.encode("utf-8"))
            if not dev:
                raise RuntimeError(f"Failed to open SoapySDR device '{self.soapy_args}'.")
            self._dev = ctypes.c_void_p(dev)

            drv_raw = self._lib.SoapySDRDevice_getDriverKey(self._dev)
            hw_raw = self._lib.SoapySDRDevice_getHardwareKey(self._dev)
            drv_k = drv_raw.decode("utf-8", errors="replace") if drv_raw else "SoapySDR"
            hw_k = hw_raw.decode("utf-8", errors="replace") if hw_raw else drv_k
            self.tuner_name = f"{drv_k} {hw_k}".strip()

            # Frequency bounds
            n_fr = ctypes.c_size_t(0)
            frs = self._lib.SoapySDRDevice_getFrequencyRange(self._dev, SOAPY_SDR_RX, 0, ctypes.byref(n_fr))
            if frs and n_fr.value > 0:
                self.min_freq_hz = int(min(frs[i].minimum for i in range(int(n_fr.value))))
                self.max_freq_hz = int(max(frs[i].maximum for i in range(int(n_fr.value))))

            # Gain range
            gr = self._lib.SoapySDRDevice_getGainRange(self._dev, SOAPY_SDR_RX, 0)
            if gr.maximum > gr.minimum:
                step = gr.step if gr.step >= 0.5 else max(1.0, (gr.maximum - gr.minimum) / 25.0)
                vals: list[int] = []
                g = gr.minimum
                while g <= gr.maximum + 1e-6:
                    vals.append(int(round(g * 10)))
                    g += step
                self.available_gains_tenth_db = vals or [0, int(round(gr.maximum * 10))]
            self._has_gain_mode = bool(self._lib.SoapySDRDevice_hasGainMode(self._dev, SOAPY_SDR_RX, 0))

            # Sample rate selection
            avail_rates: list[float] = []
            if hasattr(self._lib, "SoapySDRDevice_listSampleRates"):
                n_sr = ctypes.c_size_t(0)
                sr_ptr = self._lib.SoapySDRDevice_listSampleRates(self._dev, SOAPY_SDR_RX, 0, ctypes.byref(n_sr))
                if sr_ptr and n_sr.value > 0:
                    avail_rates = [float(sr_ptr[i]) for i in range(int(n_sr.value))]
            chosen_sr = _pick_best_sample_rate(self.sample_rate_hz, avail_rates)
            self._lib.SoapySDRDevice_setSampleRate(self._dev, SOAPY_SDR_RX, 0, float(chosen_sr))
            actual_sr = int(round(self._lib.SoapySDRDevice_getSampleRate(self._dev, SOAPY_SDR_RX, 0)))
            self.sample_rate_hz = actual_sr if actual_sr > 0 else chosen_sr
            self._applied_sample_rate = self.sample_rate_hz

            # Gain & initial center frequency
            self._apply_gain_unlocked(self.gain_auto, self.gain_tenth_db)
            actual_hz = max(self.min_freq_hz, min(self.max_freq_hz, self.center_freq_hz + self.upconverter_offset_hz))
            self._lib.SoapySDRDevice_setFrequency(self._dev, SOAPY_SDR_RX, 0, float(actual_hz), None)
            self._applied_hw_freq = actual_hz

            # Stream setup
            ch = ctypes.c_size_t(0)
            st = self._lib.SoapySDRDevice_setupStream(self._dev, SOAPY_SDR_RX, b"CF32", ctypes.byref(ch), 1, None)
            if not st:
                self._lib.SoapySDRDevice_unmake(self._dev)
                self._dev = ctypes.c_void_p(None)
                raise RuntimeError(f"SoapySDR setupStream('CF32') failed for {self.soapy_args}.")
            self._stream = ctypes.c_void_p(st)
            self._lib.SoapySDRDevice_activateStream(self._dev, self._stream, 0, 0, 0)

            self._closing = False
            self._settle_discards = 1
            self._hw_open = True
            self._dsp_thread = threading.Thread(target=self._dsp_worker, name="sdrad-soapy-dsp", daemon=True)
            self._dsp_thread.start()
            self._rx_thread = threading.Thread(target=self._rx_loop, name="sdrad-soapy-rx", daemon=True)
            self._rx_thread.start()

    def _rx_loop(self) -> None:
        assert self._lib is not None
        buf = np.zeros(self.block_samples, dtype=np.complex64)
        buffs = (ctypes.c_void_p * 1)(buf.ctypes.data)
        flags = ctypes.c_int(0)
        time_ns = ctypes.c_longlong(0)
        while not self._closing:
            ret = int(
                self._lib.SoapySDRDevice_readStream(
                    self._dev,
                    self._stream,
                    buffs,
                    self.block_samples,
                    ctypes.byref(flags),
                    ctypes.byref(time_ns),
                    200_000,
                )
            )
            if ret <= 0:
                continue
            if self._settle_discards > 0:
                self._settle_discards -= 1
                continue
            item = (buf[:ret].copy(), self._applied_hw_freq, self._applied_sample_rate)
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
            iq, hw_freq_hz, sr_hz = item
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
        try:
            self._iq_queue.put_nowait(None)
        except queue.Full:
            pass
        with self._ctrl_lock:
            for th in (self._rx_thread, self._dsp_thread):
                if th is not None and th.is_alive() and th is not threading.current_thread():
                    th.join(timeout=2.0)
            self._rx_thread = None
            self._dsp_thread = None
            self._hw_open = False
            if self._lib is not None and self._dev and self._dev.value:
                if self._stream and self._stream.value:
                    try:
                        self._lib.SoapySDRDevice_deactivateStream(self._dev, self._stream, 0, 0)
                        self._lib.SoapySDRDevice_closeStream(self._dev, self._stream)
                    except Exception:
                        pass
                    self._stream = ctypes.c_void_p(None)
                try:
                    self._lib.SoapySDRDevice_unmake(self._dev)
                except Exception:
                    pass
                self._dev = ctypes.c_void_p(None)

    def _apply_gain_unlocked(self, auto: bool, gain_tenth_db: int) -> None:
        assert self._lib is not None
        self.gain_auto = bool(auto)
        if self._has_gain_mode:
            self._lib.SoapySDRDevice_setGainMode(self._dev, SOAPY_SDR_RX, 0, self.gain_auto)
        if not self.gain_auto:
            if self.available_gains_tenth_db:
                snapped = min(self.available_gains_tenth_db, key=lambda g: abs(g - int(gain_tenth_db)))
            else:
                snapped = int(gain_tenth_db)
            self.gain_tenth_db = snapped
            self._lib.SoapySDRDevice_setGain(self._dev, SOAPY_SDR_RX, 0, snapped / 10.0)

    def set_center_freq(self, freq_hz: int) -> int:
        with self._ctrl_lock:
            self.center_freq_hz = int(freq_hz)
            if not self._hw_open or self._lib is None:
                return self.center_freq_hz
            actual = max(self.min_freq_hz, min(self.max_freq_hz, self.center_freq_hz + self.upconverter_offset_hz))
            if actual != self._applied_hw_freq:
                self._settle_discards = 2
                while not self._iq_queue.empty():
                    try:
                        self._iq_queue.get_nowait()
                    except queue.Empty:
                        break
                self._lib.SoapySDRDevice_setFrequency(self._dev, SOAPY_SDR_RX, 0, float(actual), None)
                self._applied_hw_freq = actual
            return self.center_freq_hz

    def set_sample_rate(self, rate_hz: int) -> int:
        with self._ctrl_lock:
            self.sample_rate_hz = int(rate_hz)
            if self._hw_open and self._lib is not None:
                self._lib.SoapySDRDevice_setSampleRate(self._dev, SOAPY_SDR_RX, 0, float(rate_hz))
                actual = int(round(self._lib.SoapySDRDevice_getSampleRate(self._dev, SOAPY_SDR_RX, 0)))
                self.sample_rate_hz = actual if actual > 0 else int(rate_hz)
                self._applied_sample_rate = self.sample_rate_hz
            return self.sample_rate_hz

    def set_gain(self, auto: bool, gain_tenth_db: int = 297) -> None:
        with self._ctrl_lock:
            if not self._hw_open or self._lib is None:
                self.gain_auto = bool(auto)
                self.gain_tenth_db = int(gain_tenth_db)
                return
            self._apply_gain_unlocked(auto, gain_tenth_db)

    def set_bias_tee(self, enabled: bool) -> None:
        with self._ctrl_lock:
            self.bias_tee = bool(enabled)
            if self._hw_open and self._lib is not None and hasattr(self._lib, "SoapySDRDevice_writeSetting"):
                val = b"true" if enabled else b"false"
                for key in (b"biastee", b"bias_tx"):
                    try:
                        self._lib.SoapySDRDevice_writeSetting(self._dev, key, val)
                    except Exception:
                        pass

    def read_block(self) -> np.ndarray:
        if not self._hw_open:
            return np.zeros(self.block_samples, dtype=np.complex64)
        self._single_read_wanted = True
        try:
            return self._single_read_queue.get(timeout=2.0)
        except queue.Empty:
            return np.zeros(self.block_samples, dtype=np.complex64)

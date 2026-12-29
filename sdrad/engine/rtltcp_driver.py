"""Pure-Python network `rtl_tcp://host:port` client driver (zero extra dependencies)."""

from __future__ import annotations

import queue
import socket
import struct
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlparse

import numpy as np

from sdrad.engine.hardware import BaseRFSource, _TUNER_NAMES


def parse_rtltcp_address(addr: str) -> tuple[str, int]:
    """Parse `'127.0.0.1:1234'` or `'rtltcp://host:port'` into `(host, port)`."""
    raw = addr.strip()
    if "://" not in raw:
        raw = f"rtltcp://{raw}"
    parsed = urlparse(raw)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 1234
    return host, int(port)


class RtlTcpDevice(BaseRFSource):
    """Stream IQ samples over TCP from any remote `rtl_tcp` server (Raspberry Pi, LAN, Soapy, etc.)."""

    def __init__(
        self,
        address: str = "127.0.0.1:1234",
        sample_rate_hz: int = 1_920_000,
        block_samples: int = 32_768,
        connect_timeout: float = 3.0,
    ) -> None:
        super().__init__(sample_rate_hz=sample_rate_hz, block_samples=block_samples)
        self.host, self.port = parse_rtltcp_address(address)
        self.connect_timeout = float(connect_timeout)
        self.is_simulator = False
        self._sock: Optional[socket.socket] = None
        self._tx_lock = threading.Lock()
        self._hw_open: bool = False
        self._closing: bool = False
        self._streaming: bool = False
        self._applied_hw_freq: int = 0
        self._settle_discards: int = 0

        self._iq_queue: queue.Queue[Optional[tuple[bytes, int, int]]] = queue.Queue(maxsize=16)
        self._single_read_wanted: bool = False
        self._single_read_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=2)
        self._rx_thread: Optional[threading.Thread] = None
        self._dsp_thread: Optional[threading.Thread] = None

    @property
    def is_open(self) -> bool:
        return self._hw_open

    def _send_cmd(self, cmd: int, param: int) -> None:
        pkt = struct.pack(">BI", int(cmd) & 0xFF, int(param) & 0xFFFFFFFF)
        with self._tx_lock:
            if self._sock is not None:
                try:
                    self._sock.sendall(pkt)
                except OSError:
                    pass

    def open(self) -> None:
        if self._hw_open:
            return
        sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        sock.settimeout(1.5)
        self._sock = sock

        # Parse standard 12-byte RTL0 header
        hdr = self._recv_exact(12)
        if len(hdr) == 12 and hdr[:4] == b"RTL0":
            _, tuner_id, _gain_count = struct.unpack(">4sII", hdr)
            tuner_str = _TUNER_NAMES.get(tuner_id, f"Tuner #{tuner_id}")
            self.tuner_name = f"rtl_tcp {self.host}:{self.port} ({tuner_str})"
        else:
            self.tuner_name = f"rtl_tcp {self.host}:{self.port}"

        # Initial commands
        sr = 1_920_000 if self.sample_rate_hz >= 1_500_000 else 1_152_000
        self.sample_rate_hz = sr
        self._send_cmd(0x02, sr)
        self._send_cmd(0x03, 0 if self.gain_auto else 1)
        if not self.gain_auto:
            self._send_cmd(0x04, self.gain_tenth_db)
        if self.ppm != 0:
            self._send_cmd(0x05, self.ppm)
        self._applied_hw_freq = max(24_000_000, min(1_764_000_000, self.center_freq_hz + self.upconverter_offset_hz))
        self._send_cmd(0x01, self._applied_hw_freq)

        self._closing = False
        self._hw_open = True
        self._dsp_thread = threading.Thread(target=self._dsp_worker, name="sdrad-rtltcp-dsp", daemon=True)
        self._dsp_thread.start()
        self._rx_thread = threading.Thread(target=self._rx_loop, name="sdrad-rtltcp-rx", daemon=True)
        self._rx_thread.start()

    def _recv_exact(self, n_bytes: int) -> bytes:
        chunks: list[bytes] = []
        got = 0
        while got < n_bytes and not self._closing and self._sock is not None:
            try:
                data = self._sock.recv(n_bytes - got)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
            got += len(data)
        return b"".join(chunks)

    def _rx_loop(self) -> None:
        n_bytes = self.block_samples * 2
        while not self._closing and self._sock is not None:
            raw = self._recv_exact(n_bytes)
            if len(raw) < 2:
                time.sleep(0.02)
                continue
            if self._settle_discards > 0:
                self._settle_discards -= 1
                continue
            item = (raw, self._applied_hw_freq, self.sample_rate_hz)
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
            u8 = np.frombuffer(raw, dtype=np.uint8)
            even = (len(u8) // 2) * 2
            if even < 2:
                continue
            f = (u8[:even].astype(np.float32) - 127.4) * (1.0 / 128.0)
            iq = (f[0::2] + 1j * f[1::2]).astype(np.complex64, copy=False)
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
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        for th in (self._rx_thread, self._dsp_thread):
            if th is not None and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=2.0)
        self._rx_thread = None
        self._dsp_thread = None
        self._sock = None
        self._hw_open = False

    def set_center_freq(self, freq_hz: int) -> int:
        self.center_freq_hz = int(freq_hz)
        if not self._hw_open:
            return self.center_freq_hz
        actual = max(24_000_000, min(1_764_000_000, self.center_freq_hz + self.upconverter_offset_hz))
        if actual != self._applied_hw_freq:
            self._settle_discards = 1
            self._applied_hw_freq = actual
            self._send_cmd(0x01, actual)
        return self.center_freq_hz

    def set_sample_rate(self, rate_hz: int) -> int:
        sr = 1_920_000 if int(rate_hz) >= 1_500_000 else 1_152_000
        self.sample_rate_hz = sr
        if self._hw_open:
            self._send_cmd(0x02, sr)
        return sr

    def set_gain(self, auto: bool, gain_tenth_db: int = 297) -> None:
        self.gain_auto = bool(auto)
        self.gain_tenth_db = int(gain_tenth_db)
        if self._hw_open:
            self._send_cmd(0x03, 0 if self.gain_auto else 1)
            if not self.gain_auto:
                self._send_cmd(0x04, self.gain_tenth_db)

    def set_ppm(self, ppm: int) -> None:
        self.ppm = max(-150, min(150, int(ppm)))
        if self._hw_open:
            self._send_cmd(0x05, self.ppm)

    def set_bias_tee(self, enabled: bool) -> None:
        self.bias_tee = bool(enabled)
        if self._hw_open:
            self._send_cmd(0x0E, 1 if self.bias_tee else 0)

    def set_direct_sampling(self, mode: int) -> None:
        self.direct_sampling = int(mode) if int(mode) in (0, 1, 2) else 0
        if self._hw_open:
            self._send_cmd(0x09, self.direct_sampling)

    def read_block(self) -> np.ndarray:
        if not self._hw_open:
            return np.zeros(self.block_samples, dtype=np.complex64)
        self._single_read_wanted = True
        try:
            return self._single_read_queue.get(timeout=2.0)
        except queue.Empty:
            return np.zeros(self.block_samples, dtype=np.complex64)

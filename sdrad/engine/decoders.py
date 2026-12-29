"""Built-in digital radio decoders: CTCSS tones, AFSK1200 APRS, NOAA SAME alerts & 137 MHz APT images."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
from typing import Optional

import numpy as np
from scipy import signal


# Standard 50 EIA CTCSS sub-audible tones (Hz)
CTCSS_TONES: tuple[float, ...] = (
    67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5,
    94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
    131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9,
    171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5,
    203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1,
)

SAME_EVENT_NAMES: dict[str, str] = {
    "TOR": "Tornado Warning",
    "TOA": "Tornado Watch",
    "SVR": "Severe Thunderstorm Warning",
    "SVA": "Severe Thunderstorm Watch",
    "FFW": "Flash Flood Warning",
    "FFA": "Flash Flood Watch",
    "EVI": "Evacuation Immediate",
    "CEM": "Civil Emergency Message",
    "WSW": "Winter Storm Warning",
    "SPS": "Special Weather Statement",
    "RWT": "Required Weekly Test",
    "RMT": "Required Monthly Test",
    "NPT": "National Periodic Test",
}


@dataclass(frozen=True)
class DecodedMessage:
    kind: str        # "APRS", "SAME", "CTCSS", "APT"
    timestamp: str
    summary: str
    detail: str


class CtcssDetector:
    """Sub-audible CTCSS tone detector operating on raw 48 kHz NFM discriminator output."""

    def __init__(self, sample_rate: int = 48_000) -> None:
        self.sample_rate = int(sample_rate)
        self._decim = 16  # 48 kHz -> 3000 Hz
        self._fs_sub = self.sample_rate / float(self._decim)
        self._win_n = 1500  # 0.5 s window -> 2.0 Hz bin spacing
        self._hann = np.hanning(self._win_n).astype(np.float32)
        self._buf = np.zeros(0, dtype=np.float32)
        self._last_candidate: Optional[float] = None
        self.detected_tone_hz: Optional[float] = None

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)
        self._last_candidate = None
        self.detected_tone_hz = None

    def process(self, raw_disc_48k: np.ndarray) -> Optional[float]:
        if len(raw_disc_48k) < self._decim:
            return self.detected_tone_hz
        # Boxcar average + decimate by 16 (fast lowpass for < 300 Hz sub-audible band)
        usable = (len(raw_disc_48k) // self._decim) * self._decim
        sub = raw_disc_48k[:usable].reshape(-1, self._decim).mean(axis=1).astype(np.float32)
        self._buf = np.concatenate((self._buf, sub))

        while len(self._buf) >= self._win_n:
            seg = self._buf[: self._win_n]
            self._buf = self._buf[self._win_n // 2 :]  # 50% overlap

            seg = seg - float(np.mean(seg))
            spec = np.abs(np.fft.rfft(seg * self._hann)) ** 2
            freqs = np.fft.rfftfreq(self._win_n, d=1.0 / self._fs_sub)
            mask = (freqs >= 60.0) & (freqs <= 262.0)
            band_spec = spec[mask]
            band_freqs = freqs[mask]
            if len(band_spec) < 5:
                continue

            peak_idx = int(np.argmax(band_spec))
            peak_val = float(band_spec[peak_idx])
            floor_val = float(np.mean(band_spec)) + 1e-12
            if peak_val < floor_val * 6.5:
                self._last_candidate = None
                self.detected_tone_hz = None
                continue

            # Parabolic 3-bin peak interpolation for sub-0.3 Hz tone accuracy
            freq_est = float(band_freqs[peak_idx])
            if 0 < peak_idx < len(band_spec) - 1:
                y0, y1, y2 = float(band_spec[peak_idx - 1]), peak_val, float(band_spec[peak_idx + 1])
                denom = y0 - 2.0 * y1 + y2
                if abs(denom) > 1e-12:
                    delta = 0.5 * (y0 - y2) / denom
                    delta = max(-0.5, min(0.5, delta))
                    df = float(band_freqs[1] - band_freqs[0])
                    freq_est += delta * df

            nearest = min(CTCSS_TONES, key=lambda t: abs(t - freq_est))
            if abs(nearest - freq_est) <= 1.4:
                if self._last_candidate == nearest:
                    self.detected_tone_hz = nearest
                else:
                    self._last_candidate = nearest
            else:
                self._last_candidate = None
                self.detected_tone_hz = None

        return self.detected_tone_hz


# --- AX.25 / Bell 202 AFSK1200 APRS ---

def _ax25_crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return (~crc) & 0xFFFF


def _encode_callsign(call_ssid: str, last: bool) -> bytes:
    if "-" in call_ssid:
        call, ssid_s = call_ssid.split("-", 1)
        ssid = int(ssid_s) & 0x0F
    else:
        call, ssid = call_ssid, 0
    padded = call.upper().ljust(6)[:6]
    out = bytes((ord(ch) << 1) & 0xFE for ch in padded)
    last_bit = 1 if last else 0
    return out + bytes([0x60 | ((ssid & 0x0F) << 1) | last_bit])


def _decode_callsign(chunk: bytes) -> tuple[str, bool]:
    call = "".join(chr((b >> 1) & 0x7F) for b in chunk[:6]).strip()
    ssid = (chunk[6] >> 1) & 0x0F
    is_last = bool(chunk[6] & 1)
    return (f"{call}-{ssid}" if ssid > 0 else call), is_last


def encode_ax25_afsk1200(src_call: str, dst_call: str, info: str, fs: int = 48_000) -> np.ndarray:
    """Synthesize a genuine Bell 202 1200-baud AX.25 APRS audio frame (for tests/demo)."""
    hdr = _encode_callsign(dst_call, False) + _encode_callsign(src_call, True)
    body = hdr + bytes([0x03, 0xF0]) + info.encode("ascii", errors="replace")
    fcs = _ax25_crc16(body)
    frame = body + bytes([fcs & 0xFF, (fcs >> 8) & 0xFF])

    # Build bit stream with HDLC flags + 5-ones bit stuffing
    bits: list[int] = []
    for _ in range(18):
        for k in range(8):
            bits.append((0x7E >> k) & 1)
    ones = 0
    for byte in frame:
        for k in range(8):
            b = (byte >> k) & 1
            bits.append(b)
            if b == 1:
                ones += 1
                if ones == 5:
                    bits.append(0)
                    ones = 0
            else:
                ones = 0
    for _ in range(4):
        for k in range(8):
            bits.append((0x7E >> k) & 1)

    # NRZI encode (0 -> toggle, 1 -> hold)
    level = 1
    nrzi: list[int] = []
    for b in bits:
        if b == 0:
            level ^= 1
        nrzi.append(level)

    # Continuous-phase AFSK (1200 Hz Mark = 1, 2200 Hz Space = 0)
    spb = fs / 1200.0
    n_samples = int(round(len(nrzi) * spb))
    phase = 0.0
    out = np.zeros(n_samples, dtype=np.float32)
    for i in range(n_samples):
        bit_idx = min(len(nrzi) - 1, int(i / spb))
        freq = 1200.0 if nrzi[bit_idx] == 1 else 2200.0
        phase += 2.0 * math.pi * freq / float(fs)
        out[i] = 0.65 * math.sin(phase)
    return out


class AprsDecoder:
    """Zero-dependency Bell 202 AFSK1200 AX.25 APRS / ISS packet decoder at 48 kHz."""

    def __init__(self, sample_rate: int = 48_000) -> None:
        self.sample_rate = int(sample_rate)
        self._spb = self.sample_rate / 1200.0
        win_len = int(round(self._spb))
        t = np.arange(win_len, dtype=np.float32) / float(self.sample_rate)
        self._m_cos = np.cos(2.0 * math.pi * 1200.0 * t)
        self._m_sin = np.sin(2.0 * math.pi * 1200.0 * t)
        self._s_cos = np.cos(2.0 * math.pi * 2200.0 * t)
        self._s_sin = np.sin(2.0 * math.pi * 2200.0 * t)
        self._tail = np.zeros(win_len - 1, dtype=np.float32)

        # Bit clock / HDLC state
        self._prev_sym: float = 0.0
        self._clk_phase: float = 0.0
        self._prev_nrzi: int = 1
        self._ones_run: int = 0
        self._in_frame: bool = False
        self._cur_byte: int = 0
        self._bit_idx: int = 0
        self._frame_bytes: bytearray = bytearray()
        self.messages: list[DecodedMessage] = []

    def reset(self) -> None:
        self._tail.fill(0.0)
        self._prev_sym = 0.0
        self._clk_phase = 0.0
        self._prev_nrzi = 1
        self._ones_run = 0
        self._in_frame = False
        self._cur_byte = 0
        self._bit_idx = 0
        self._frame_bytes.clear()

    def _parse_ax25_frame(self, raw: bytes) -> Optional[DecodedMessage]:
        if len(raw) < 18:
            return None
        payload, fcs_bytes = raw[:-2], raw[-2:]
        rx_fcs = fcs_bytes[0] | (fcs_bytes[1] << 8)
        if _ax25_crc16(payload) != rx_fcs:
            return None
        dst, last = _decode_callsign(payload[0:7])
        if last or len(payload) < 14:
            return None
        src, last = _decode_callsign(payload[7:14])
        pos = 14
        digis: list[str] = []
        while not last and pos + 7 <= len(payload):
            dg, last = _decode_callsign(payload[pos : pos + 7])
            digis.append(dg)
            pos += 7
        # Skip control (0x03) and PID (0xF0) if present
        if pos + 2 <= len(payload) and payload[pos] == 0x03:
            pos += 2
        info = payload[pos:].decode("utf-8", errors="replace").strip()
        path_str = f" via {','.join(digis)}" if digis else ""
        msg = DecodedMessage(
            kind="APRS",
            timestamp=datetime.now().strftime("%H:%M:%S"),
            summary=f"{src} > {dst}{path_str}",
            detail=info,
        )
        self.messages.insert(0, msg)
        if len(self.messages) > 60:
            self.messages.pop()
        return msg

    def _push_nrzi_bit(self, nrzi_bit: int) -> Optional[DecodedMessage]:
        data_bit = 1 if nrzi_bit == self._prev_nrzi else 0
        self._prev_nrzi = nrzi_bit
        found: Optional[DecodedMessage] = None

        if data_bit == 1:
            self._ones_run += 1
            if self._ones_run >= 7:
                self._in_frame = False
                self._frame_bytes.clear()
                self._bit_idx = 0
                return None
        else:
            if self._ones_run == 6:
                # HDLC flag 0x7E
                if self._in_frame and len(self._frame_bytes) >= 18:
                    found = self._parse_ax25_frame(bytes(self._frame_bytes))
                self._in_frame = True
                self._frame_bytes.clear()
                self._bit_idx = 0
                self._cur_byte = 0
                self._ones_run = 0
                return found
            if self._ones_run == 5:
                # Stuffed 0 bit -> skip
                self._ones_run = 0
                return None
            self._ones_run = 0

        if self._in_frame:
            self._cur_byte |= data_bit << self._bit_idx
            self._bit_idx += 1
            if self._bit_idx == 8:
                self._frame_bytes.append(self._cur_byte)
                if len(self._frame_bytes) > 340:
                    self._in_frame = False
                    self._frame_bytes.clear()
                self._cur_byte = 0
                self._bit_idx = 0
        return found

    def process(self, audio_48k: np.ndarray) -> list[DecodedMessage]:
        if len(audio_48k) == 0:
            return []
        x = np.concatenate((self._tail, audio_48k.astype(np.float32, copy=False)))
        w = len(self._m_cos)
        if len(x) < w:
            self._tail = x
            return []

        mc = np.correlate(x, self._m_cos, mode="valid")
        ms = np.correlate(x, self._m_sin, mode="valid")
        sc = np.correlate(x, self._s_cos, mode="valid")
        ss = np.correlate(x, self._s_sin, mode="valid")
        diff = np.sqrt(mc * mc + ms * ms) - np.sqrt(sc * sc + ss * ss)
        self._tail = x[-(w - 1) :]

        out: list[DecodedMessage] = []
        spb = self._spb
        for d in diff:
            val = float(d)
            # Soft-PLL sync on tone transitions
            if (val >= 0.0) != (self._prev_sym >= 0.0):
                self._clk_phase = 0.35 * self._clk_phase + 0.65 * (spb * 0.5)
            self._prev_sym = val

            self._clk_phase -= 1.0
            if self._clk_phase <= 0.0:
                self._clk_phase += spb
                msg = self._push_nrzi_bit(1 if val >= 0.0 else 0)
                if msg is not None:
                    out.append(msg)
        return out


# --- NOAA SAME Weather Alert Decoder (520.833 baud AFSK) ---

def encode_noaa_same_afsk(header: str, fs: int = 48_000) -> np.ndarray:
    """Synthesize a NOAA SAME alert header burst (for deterministic testing)."""
    data = bytes([0xAB] * 16) + header.encode("ascii", errors="replace")
    bits: list[int] = []
    for byte in data:
        for k in range(8):
            bits.append((byte >> k) & 1)
    spb = fs / (1.0 / 0.00192)  # 520.8333 baud = 92.16 samples/bit
    n = int(round(len(bits) * spb))
    phase = 0.0
    out = np.zeros(n, dtype=np.float32)
    for i in range(n):
        idx = min(len(bits) - 1, int(i / spb))
        freq = 2083.3333 if bits[idx] == 1 else 1562.5
        phase += 2.0 * math.pi * freq / float(fs)
        out[i] = 0.65 * math.sin(phase)
    return out


class NoaaSameDecoder:
    """Decodes NOAA Weather Radio SAME alert headers (`ZCZC-...`) at 48 kHz."""

    def __init__(self, sample_rate: int = 48_000) -> None:
        self.sample_rate = int(sample_rate)
        self._spb = self.sample_rate / 520.833333
        win_len = int(round(self._spb))
        t = np.arange(win_len, dtype=np.float32) / float(self.sample_rate)
        self._m_cos = np.cos(2.0 * math.pi * 2083.3333 * t)
        self._m_sin = np.sin(2.0 * math.pi * 2083.3333 * t)
        self._s_cos = np.cos(2.0 * math.pi * 1562.5 * t)
        self._s_sin = np.sin(2.0 * math.pi * 1562.5 * t)
        self._tail = np.zeros(win_len - 1, dtype=np.float32)

        self._prev_sym: float = 0.0
        self._clk_phase: float = 0.0
        self._byte_reg: int = 0
        self._synced: bool = False
        self._bit_idx: int = 0
        self._cur_byte: int = 0
        self._text: str = ""
        self.messages: list[DecodedMessage] = []

    def reset(self) -> None:
        self._tail.fill(0.0)
        self._synced = False
        self._byte_reg = 0
        self._text = ""

    def _emit_header(self, hdr: str) -> DecodedMessage:
        parts = hdr.split("-")
        ev_code = parts[2] if len(parts) > 2 else "ALT"
        ev_name = SAME_EVENT_NAMES.get(ev_code, f"Alert ({ev_code})")
        msg = DecodedMessage(
            kind="SAME",
            timestamp=datetime.now().strftime("%H:%M:%S"),
            summary=f"NOAA SAME: {ev_name}",
            detail=hdr,
        )
        self.messages.insert(0, msg)
        if len(self.messages) > 30:
            self.messages.pop()
        return msg

    def process(self, audio_48k: np.ndarray) -> list[DecodedMessage]:
        if len(audio_48k) == 0:
            return []
        x = np.concatenate((self._tail, audio_48k.astype(np.float32, copy=False)))
        w = len(self._m_cos)
        if len(x) < w:
            self._tail = x
            return []

        mc = np.correlate(x, self._m_cos, mode="valid")
        ms = np.correlate(x, self._m_sin, mode="valid")
        sc = np.correlate(x, self._s_cos, mode="valid")
        ss = np.correlate(x, self._s_sin, mode="valid")
        diff = np.sqrt(mc * mc + ms * ms) - np.sqrt(sc * sc + ss * ss)
        self._tail = x[-(w - 1) :]

        out: list[DecodedMessage] = []
        spb = self._spb
        for d in diff:
            val = float(d)
            if (val >= 0.0) != (self._prev_sym >= 0.0):
                self._clk_phase = 0.35 * self._clk_phase + 0.65 * (spb * 0.5)
            self._prev_sym = val

            self._clk_phase -= 1.0
            if self._clk_phase > 0.0:
                continue
            self._clk_phase += spb
            bit = 1 if val >= 0.0 else 0

            if not self._synced:
                self._byte_reg = ((self._byte_reg >> 1) | (bit << 7)) & 0xFF
                if self._byte_reg == 0xAB:
                    self._synced = True
                    self._bit_idx = 0
                    self._cur_byte = 0
                    self._text = ""
                continue

            self._cur_byte |= bit << self._bit_idx
            self._bit_idx += 1
            if self._bit_idx == 8:
                b = self._cur_byte
                self._cur_byte = 0
                self._bit_idx = 0
                if b == 0xAB:
                    continue
                if 32 <= b <= 126:
                    self._text += chr(b)
                    if self._text.startswith("ZCZC-") and self._text.endswith("-") and len(self._text) >= 32:
                        if self._text.count("-") >= 6:
                            out.append(self._emit_header(self._text))
                            self._synced = False
                            self._text = ""
                    if len(self._text) > 180:
                        self._synced = False
                        self._text = ""
                else:
                    if self._text.startswith("ZCZC-") and len(self._text) >= 24:
                        out.append(self._emit_header(self._text))
                    self._synced = False
                    self._text = ""
        return out


# --- NOAA 137 MHz APT Weather Satellite Line Decoder ---

class AptImageDecoder:
    """Real-time NOAA 137 MHz APT scan-line image decoder (2080 px/line at 4160 Hz)."""

    LINE_WIDTH = 1040  # Display width (2:1 horizontal downsample of 2080 samples)

    def __init__(self, sample_rate: int = 48_000, max_lines: int = 320) -> None:
        self.sample_rate = int(sample_rate)
        self.max_lines = int(max_lines)
        self._phase: float = 0.0
        self._sos_lpf = signal.butter(4, 1400.0 / (sample_rate / 2.0), btype="low", output="sos")
        self._zi = np.zeros((self._sos_lpf.shape[0], 2), dtype=np.float64)
        self._env_buf = np.zeros(0, dtype=np.float32)
        self._lines: list[np.ndarray] = []

        # Sync-A template: 7 cycles of 1040 Hz square wave at 2080 Hz display sampling (~28 px)
        self._sync_a = np.array(
            [0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1],
            dtype=np.float32,
        ) - 0.5

    def reset(self) -> None:
        self._phase = 0.0
        self._zi.fill(0.0)
        self._env_buf = np.zeros(0, dtype=np.float32)
        self._lines.clear()

    @property
    def line_count(self) -> int:
        return len(self._lines)

    def process(self, audio_48k: np.ndarray) -> int:
        """Feed 48 kHz NFM demodulated NOAA APT audio; returns total decoded lines."""
        if len(audio_48k) == 0:
            return len(self._lines)
        n = len(audio_48k)
        # Demodulate 2400 Hz AM subcarrier envelope via analytic shift + lowpass
        step = -2.0 * math.pi * 2400.0 / float(self.sample_rate)
        ph = self._phase + step * np.arange(n, dtype=np.float64)
        self._phase = float((self._phase + step * n) % (2.0 * math.pi))
        env_raw = np.abs(audio_48k.astype(np.float64) * np.exp(1j * ph)) * 2.0
        env_flt, self._zi = signal.sosfilt(self._sos_lpf, env_raw, zi=self._zi)

        # Resample 48 kHz -> 2080 Hz (1040 px per 0.5s line)
        target_n = max(1, int(round(len(env_flt) * 2080.0 / float(self.sample_rate))))
        x_old = np.linspace(0.0, 1.0, len(env_flt), dtype=np.float32)
        x_new = np.linspace(0.0, 1.0, target_n, dtype=np.float32)
        env_sub = np.interp(x_new, x_old, env_flt.astype(np.float32))
        self._env_buf = np.concatenate((self._env_buf, env_sub))

        while len(self._env_buf) >= self.LINE_WIDTH + len(self._sync_a):
            # Search first 120 samples for Sync-A alignment peak
            search_len = min(len(self._env_buf), 120)
            corr = np.correlate(self._env_buf[:search_len] - float(np.mean(self._env_buf[:search_len])), self._sync_a, mode="valid")
            offset = int(np.argmax(corr)) if len(corr) > 0 else 0
            if len(self._env_buf) < offset + self.LINE_WIDTH:
                break
            line = self._env_buf[offset : offset + self.LINE_WIDTH]
            self._env_buf = self._env_buf[offset + self.LINE_WIDTH :]

            lo = float(np.percentile(line, 2))
            hi = float(np.percentile(line, 98))
            norm = np.clip((line - lo) / max(1e-4, hi - lo), 0.0, 1.0)
            self._lines.append((norm * 255.0).astype(np.uint8))
            if len(self._lines) > self.max_lines:
                self._lines.pop(0)

        return len(self._lines)

    def get_image_array(self) -> np.ndarray:
        if not self._lines:
            return np.zeros((16, self.LINE_WIDTH), dtype=np.uint8)
        return np.vstack(self._lines)

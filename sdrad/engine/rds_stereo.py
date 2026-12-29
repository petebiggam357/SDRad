"""19 kHz pilot-locked FM Stereo (38 kHz L-R) + 57 kHz RDS / RBDS (PI/PS/RT/PTY) decoder."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Optional

import numpy as np
from scipy import signal


# ISO 62106 / NRSC-4B RDS CRC-10 generator polynomial & block offset words
_RDS_POLY = 0x5B9  # x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1
OFFSET_A = 0x0FC
OFFSET_B = 0x198
OFFSET_C = 0x168
OFFSET_CP = 0x350
OFFSET_D = 0x1B4

_RDS_BITRATE = 1187.5

# Standard RBDS (North America) PTY genre names
RBDS_PTY_NAMES: tuple[str, ...] = (
    "", "News", "Information", "Sports", "Talk", "Rock", "Classic Rock", "Adult Hits",
    "Soft Rock", "Top 40", "Country", "Oldies", "Soft", "Nostalgia", "Jazz", "Classical",
    "Rhythm & Blues", "Soft R&B", "Language", "Religious Music", "Religious Talk",
    "Personality", "Public", "College", "Spanish Talk", "Spanish Music", "Hip Hop",
    "", "", "Weather", "Emergency Test", "Emergency",
)


def rds_crc10(data16: int) -> int:
    """Compute exact 10-bit RDS checkword for a 16-bit data word (MSB-first)."""
    reg = (int(data16) & 0xFFFF) << 10
    for shift in range(15, -1, -1):
        if reg & (1 << (shift + 10)):
            reg ^= _RDS_POLY << shift
    return reg & 0x3FF


def encode_rds_block(data16: int, offset_word: int) -> int:
    """Encode a 16-bit word into a 26-bit RDS block with CRC-10 and offset XOR."""
    crc = rds_crc10(data16) ^ (offset_word & 0x3FF)
    return ((int(data16) & 0xFFFF) << 10) | crc


def pi_to_us_callsign(pi: int) -> str:
    """Decode North American RBDS PI code (0x1000–0x99A9) to K/W 4-letter callsign."""
    if not (0x1000 <= pi <= 0x99A9):
        return ""
    if 0x1000 <= pi <= 0x54A7:
        prefix = "K"
        idx = pi - 0x1000
    elif 0x54A8 <= pi <= 0x994F:
        prefix = "W"
        idx = pi - 0x54A8
    else:
        return ""
    c1 = idx // 676
    rem = idx % 676
    c2 = rem // 26
    c3 = rem % 26
    if not (0 <= c1 < 26 and 0 <= c2 < 26 and 0 <= c3 < 26):
        return ""
    return f"{prefix}{chr(65 + c1)}{chr(65 + c2)}{chr(65 + c3)}"


@dataclass
class RdsInfo:
    pilot_locked: bool = False
    stereo_blend: float = 0.0
    pi_code: int = 0
    callsign: str = ""
    station_name: str = ""      # 8-char PS
    radio_text: str = ""        # 64-char RT
    pty_name: str = ""          # Genre label
    group_count: int = 0


class _ComplexSos:
    def __init__(self, sos: np.ndarray) -> None:
        self.sos = np.asarray(sos, dtype=np.float64)
        self.zi_re = np.zeros((self.sos.shape[0], 2), dtype=np.float64)
        self.zi_im = np.zeros((self.sos.shape[0], 2), dtype=np.float64)

    def reset(self) -> None:
        self.zi_re.fill(0.0)
        self.zi_im.fill(0.0)

    def filter(self, x: np.ndarray) -> np.ndarray:
        zi = self.zi_re + 1j * self.zi_im
        y, zo = signal.sosfilt(self.sos, x.astype(np.complex128, copy=False), zi=zi)
        self.zi_re = zo.real.copy()
        self.zi_im = zo.imag.copy()
        return y.astype(np.complex64)


class _RealSos:
    def __init__(self, sos: np.ndarray) -> None:
        self.sos = np.asarray(sos, dtype=np.float64)
        self.zi = np.zeros((self.sos.shape[0], 2), dtype=np.float64)

    def reset(self) -> None:
        self.zi.fill(0.0)

    def filter(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = signal.sosfilt(self.sos, x.astype(np.float64, copy=False), zi=self.zi)
        return y.astype(np.float64)


class FmStereoRdsProcessor:
    """Decodes MPX FM discriminator output into 48 kHz Stereo audio + live RDS/RBDS metadata."""

    def __init__(
        self,
        stage1_rate: int = 240_000,
        decim2: int = 5,
        deemphasis_us: int = 75,
    ) -> None:
        self.stage1_rate = int(stage1_rate)
        self.decim2 = max(1, int(decim2))
        self.deemphasis_us = int(deemphasis_us)
        self.stereo_enabled: bool = True

        self._pilot_phase: float = 0.0
        self._pilot_cache: tuple[float, int, Optional[np.ndarray]] = (0.0, 0, None)
        self._decim2_offset: int = 0
        self._rds_decim: int = 8
        self._rds_decim_offset: int = 0
        self._rds_angle2: complex = 1.0 + 0j

        # RDS bit clock state (runs at stage1_rate / _rds_decim = 30 kHz, >12x oversampled)
        self._spb: float = (self.stage1_rate / float(self._rds_decim)) / _RDS_BITRATE
        self._bit_acc: float = 0.0
        self._first_half_sum: float = 0.0
        self._second_half_sum: float = 0.0
        self._first_half_n: int = 0
        self._second_half_n: int = 0
        self._prev_raw_bit: int = 0
        self._prev_diff_sample: float = 0.0

        # RDS group sync state
        self._bit_reg: int = 0
        self._bits_seen: int = 0
        self._synced: bool = False
        self._expected_block: int = 0  # 0=A, 1=B, 2=C/C', 3=D
        self._block_bit_cnt: int = 0
        self._bad_blocks: int = 0
        self._blocks: list[int] = [0, 0, 0, 0]

        # RDS text assembly
        self._pi: int = 0
        self._pty: int = 0
        self._ps_buf: list[str] = [" "] * 8
        self._ps_seen_mask: int = 0
        self._ps_candidate: str = ""
        self._station_name: str = ""
        self._rt_ab_flag: int = -1
        self._rt_buf: list[str] = [" "] * 64
        self._radio_text: str = ""
        self._group_count: int = 0
        self._pilot_locked: bool = False
        self._stereo_blend: float = 0.0

        self._build_filters()

    def _build_filters(self) -> None:
        nyq = self.stage1_rate / 2.0
        # 19 kHz analytic pilot LPF (narrow 200 Hz around 0 Hz after mix)
        self._pilot_lpf = _ComplexSos(signal.butter(4, min(0.95, 220.0 / nyq), btype="low", output="sos"))
        # 57 kHz RDS baseband LPF (2200 Hz bandwidth covers 1187.5 bps biphase spectrum)
        self._rds_lpf = _ComplexSos(signal.butter(4, min(0.95, 2200.0 / nyq), btype="low", output="sos"))
        # Audio 15 kHz LPFs (reject 19 kHz pilot + 38 kHz residue)
        self._lm_lpf = _RealSos(signal.butter(6, min(0.95, 15_000.0 / nyq), btype="low", output="sos"))
        self._lr_lpf = _RealSos(signal.butter(6, min(0.95, 15_000.0 / nyq), btype="low", output="sos"))
        # De-emphasis IIR at stage1_rate
        tau = max(1e-6, self.deemphasis_us * 1e-6)
        alpha = 1.0 / (1.0 + self.stage1_rate * tau)
        self._de_b = np.array([alpha], dtype=np.float64)
        self._de_a = np.array([1.0, -(1.0 - alpha)], dtype=np.float64)
        self._de_zi_lm = np.zeros(1, dtype=np.float64)
        self._de_zi_lr = np.zeros(1, dtype=np.float64)

    def configure(
        self,
        *,
        stage1_rate: Optional[int] = None,
        decim2: Optional[int] = None,
        deemphasis_us: Optional[int] = None,
        stereo_enabled: Optional[bool] = None,
    ) -> None:
        rebuild = False
        if stage1_rate is not None and int(stage1_rate) != self.stage1_rate:
            self.stage1_rate = int(stage1_rate)
            self._spb = (self.stage1_rate / float(self._rds_decim)) / _RDS_BITRATE
            self._pilot_cache = (0.0, 0, None)
            rebuild = True
        if decim2 is not None and int(decim2) != self.decim2:
            self.decim2 = max(1, int(decim2))
            self._decim2_offset = 0
        if deemphasis_us is not None and int(deemphasis_us) != self.deemphasis_us:
            self.deemphasis_us = int(deemphasis_us)
            rebuild = True
        if stereo_enabled is not None:
            self.stereo_enabled = bool(stereo_enabled)
        if rebuild:
            self._build_filters()

    def reset(self) -> None:
        self._pilot_lpf.reset()
        self._rds_lpf.reset()
        self._lm_lpf.reset()
        self._lr_lpf.reset()
        self._de_zi_lm.fill(0.0)
        self._de_zi_lr.fill(0.0)
        self._decim2_offset = 0
        self._rds_decim_offset = 0
        self._rds_angle2 = 1.0 + 0j
        self._bit_acc = 0.0
        self._first_half_sum = 0.0
        self._second_half_sum = 0.0
        self._first_half_n = 0
        self._second_half_n = 0
        self._prev_raw_bit = 0
        self._bit_reg = 0
        self._bits_seen = 0
        self._synced = False
        self._expected_block = 0
        self._block_bit_cnt = 0
        self._bad_blocks = 0
        self._pi = 0
        self._pty = 0
        self._ps_buf = [" "] * 8
        self._ps_seen_mask = 0
        self._ps_candidate = ""
        self._station_name = ""
        self._rt_ab_flag = -1
        self._rt_buf = [" "] * 64
        self._radio_text = ""
        self._group_count = 0
        self._pilot_locked = False
        self._stereo_blend = 0.0

    def get_info(self) -> RdsInfo:
        pty_str = RBDS_PTY_NAMES[self._pty] if 0 <= self._pty < len(RBDS_PTY_NAMES) else ""
        return RdsInfo(
            pilot_locked=self._pilot_locked,
            stereo_blend=self._stereo_blend,
            pi_code=self._pi,
            callsign=pi_to_us_callsign(self._pi),
            station_name=self._station_name.strip(),
            radio_text=self._radio_text.strip(),
            pty_name=pty_str,
            group_count=self._group_count,
        )

    def _clean_char(self, val: int) -> str:
        if 32 <= val <= 126:
            return chr(val)
        return " "

    def _parse_group(self) -> None:
        a, b, c, d = self._blocks
        self._pi = a & 0xFFFF
        gtype = (b >> 12) & 0x0F
        version = (b >> 11) & 0x01  # 0=A, 1=B
        self._pty = (b >> 5) & 0x1F
        self._group_count += 1

        # Group 0A / 0B: 8-char Station Name (PS)
        if gtype == 0:
            seg = b & 0x03
            self._ps_buf[seg * 2] = self._clean_char((d >> 8) & 0xFF)
            self._ps_buf[seg * 2 + 1] = self._clean_char(d & 0xFF)
            self._ps_seen_mask |= 1 << seg
            if self._ps_seen_mask == 0x0F:
                cand = "".join(self._ps_buf).strip()
                if cand:
                    if cand == self._ps_candidate or not self._station_name:
                        self._station_name = cand
                    self._ps_candidate = cand

        # Group 2A: 64-char RadioText (RT)
        elif gtype == 2 and version == 0:
            ab = (b >> 4) & 0x01
            if self._rt_ab_flag != -1 and ab != self._rt_ab_flag:
                self._rt_buf = [" "] * 64
            self._rt_ab_flag = ab
            seg = b & 0x0F
            chars = [
                (c >> 8) & 0xFF,
                c & 0xFF,
                (d >> 8) & 0xFF,
                d & 0xFF,
            ]
            terminated = False
            for k, code in enumerate(chars):
                if code == 0x0D:  # CR terminator
                    for rem in range(seg * 4 + k, 64):
                        self._rt_buf[rem] = " "
                    terminated = True
                    break
                self._rt_buf[seg * 4 + k] = self._clean_char(code)
            rt_str = "".join(self._rt_buf).strip()
            if rt_str and (terminated or seg >= 2 or len(rt_str) >= 8):
                self._radio_text = rt_str

    def push_rds_bit(self, data_bit: int) -> None:
        """Feed one differentially decoded RDS bit into the 26-bit block sync & group parser."""
        self._bit_reg = ((self._bit_reg << 1) | (data_bit & 1)) & 0x3FFFFFF
        self._bits_seen += 1

        if not self._synced:
            if self._bits_seen < 26:
                return
            synd = rds_crc10(self._bit_reg >> 10) ^ (self._bit_reg & 0x3FF)
            if synd == OFFSET_A:
                self._synced = True
                self._blocks[0] = (self._bit_reg >> 10) & 0xFFFF
                self._expected_block = 1
                self._block_bit_cnt = 0
                self._bad_blocks = 0
            return

        self._block_bit_cnt += 1
        if self._block_bit_cnt < 26:
            return
        self._block_bit_cnt = 0

        data16 = (self._bit_reg >> 10) & 0xFFFF
        synd = rds_crc10(data16) ^ (self._bit_reg & 0x3FF)

        ok = False
        if self._expected_block == 0 and synd == OFFSET_A:
            ok = True
        elif self._expected_block == 1 and synd == OFFSET_B:
            ok = True
        elif self._expected_block == 2 and synd in (OFFSET_C, OFFSET_CP):
            ok = True
        elif self._expected_block == 3 and synd == OFFSET_D:
            ok = True

        if ok:
            self._bad_blocks = 0
            self._blocks[self._expected_block] = data16
            if self._expected_block == 3:
                self._parse_group()
            self._expected_block = (self._expected_block + 1) % 4
        else:
            self._bad_blocks += 1
            if self._bad_blocks >= 6:
                self._synced = False
                self._expected_block = 0
                self._bad_blocks = 0
            else:
                self._expected_block = (self._expected_block + 1) % 4

    def _decode_rds_baseband(self, rds_bb: np.ndarray) -> None:
        spb = self._spb
        half = spb * 0.5
        for sample in rds_bb:
            val = float(sample)
            if self._bit_acc < half:
                self._first_half_sum += val
                self._first_half_n += 1
            else:
                self._second_half_sum += val
                self._second_half_n += 1

            self._bit_acc += 1.0
            if self._bit_acc >= spb:
                self._bit_acc -= spb
                fh = self._first_half_sum / max(1, self._first_half_n)
                sh = self._second_half_sum / max(1, self._second_half_n)
                biphase = fh - sh
                raw_bit = 1 if biphase >= 0.0 else 0
                data_bit = raw_bit ^ self._prev_raw_bit
                self._prev_raw_bit = raw_bit
                self.push_rds_bit(data_bit)
                self._first_half_sum = 0.0
                self._second_half_sum = 0.0
                self._first_half_n = 0
                self._second_half_n = 0

    def _pilot_phasor(self, step: float, n: int) -> np.ndarray:
        c_step, c_n, c_vec = self._pilot_cache
        if c_vec is None or c_step != step or c_n != n:
            c_vec = np.exp(1j * step * np.arange(n, dtype=np.float64)).astype(np.complex64)
            self._pilot_cache = (step, n, c_vec)
        return c_vec

    def process_mpx(self, mpx: np.ndarray) -> np.ndarray:
        """Process FM MPX signal at `stage1_rate` into `(N_out, 2)` float32 stereo audio."""
        n = len(mpx)
        if n == 0:
            return np.zeros((0, 2), dtype=np.float32)

        mpx64 = np.asarray(mpx, dtype=np.float64)
        mpx32 = mpx64.astype(np.float32, copy=False)

        # 1. Extract 19 kHz pilot tone via cached complex mixer + narrow LPF
        step = 2.0 * math.pi * 19_000.0 / float(self.stage1_rate)
        rot19 = np.complex64(complex(math.cos(self._pilot_phase), math.sin(self._pilot_phase)))
        exp_pos = self._pilot_phasor(step, n) * rot19
        self._pilot_phase = float((self._pilot_phase + step * n) % (2.0 * math.pi))

        z19 = self._pilot_lpf.filter(mpx32 * np.conj(exp_pos))
        mag19 = np.abs(z19)
        pilot_rms = float(np.mean(mag19))
        self._pilot_locked = pilot_rms > 0.015

        if self.stereo_enabled and self._pilot_locked:
            # Smooth weak-signal stereo blend so noisy stations stay quiet
            self._stereo_blend = float(np.clip((pilot_rms - 0.012) / 0.030, 0.0, 1.0))
        else:
            self._stereo_blend = 0.0

        # Unit-phase locked 19 kHz complex carrier (complex64)
        e19 = (z19 / (mag19 + np.float32(1e-8))) * exp_pos

        # 2. Decode 57 kHz RDS subcarrier whenever pilot is locked (decimated ÷8 -> 30 kHz)
        if self._pilot_locked:
            e38 = e19 * e19
            c57 = np.conj(e38 * e19)
            z57 = self._rds_lpf.filter(mpx32 * c57)
            z57_sub = z57[self._rds_decim_offset :: self._rds_decim]
            self._rds_decim_offset = (self._rds_decim - ((n - self._rds_decim_offset) % self._rds_decim)) % self._rds_decim
            if len(z57_sub) > 0:
                sq_mean = complex(np.mean(z57_sub.astype(np.complex128) ** 2))
                if abs(sq_mean) > 1e-10:
                    self._rds_angle2 = 0.80 * self._rds_angle2 + 0.20 * (sq_mean / abs(sq_mean))
                rot = np.complex64(np.exp(-0.5j * np.angle(self._rds_angle2)))
                rds_bb = (z57_sub * rot).real
                self._decode_rds_baseband(rds_bb)
        else:
            e38 = None

        # 3. Stereo Matrix: L+R (mono) and 38 kHz coherent demodulated L-R
        lm_de, self._de_zi_lm = signal.lfilter(self._de_b, self._de_a, mpx64, zi=self._de_zi_lm)
        lm_flt = self._lm_lpf.filter(lm_de)

        if self._stereo_blend > 0.005:
            c38 = (e38 if e38 is not None else (e19 * e19)).real.astype(np.float64, copy=False)
            lr_raw = 2.0 * mpx64 * c38
            lr_de, self._de_zi_lr = signal.lfilter(self._de_b, self._de_a, lr_raw, zi=self._de_zi_lr)
            lr_flt = self._lr_lpf.filter(lr_de) * self._stereo_blend
        else:
            lr_flt = np.zeros_like(lm_flt)

        # 4. Stateful integer decimation -> 48 kHz stereo
        lm_48 = lm_flt[self._decim2_offset :: self.decim2]
        lr_48 = lr_flt[self._decim2_offset :: self.decim2]
        self._decim2_offset = (self.decim2 - ((n - self._decim2_offset) % self.decim2)) % self.decim2

        left = (np.tanh((lm_48 + lr_48) * 0.90) * 0.85).astype(np.float32)
        right = (np.tanh((lm_48 - lr_48) * 0.90) * 0.85).astype(np.float32)
        return np.column_stack((left, right))

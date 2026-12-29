"""Real-time 1090 MHz Mode-S (DF17/DF18) ADS-B aircraft decoder & 2.0 MSps RF synthesizer."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Any, Optional

import numpy as np


ADSB_FREQ_HZ = 1_090_000_000
ADSB_SAMPLE_RATE_HZ = 2_000_000

_CRC_POLY = 0xFFF409
_CALLSIGN_CHARSET = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"

# Precomputed 112-bit single-bit CRC error syndromes for 1-bit FEC on DF17/DF18 frames
def _build_crc_syndrome_table() -> dict[int, int]:
    table: dict[int, int] = {}
    for bit_idx in range(112):
        # Compute CRC of a 112-bit message with a single 1 at bit_idx
        rem = 0
        for i in range(112):
            bit = 1 if i == bit_idx else 0
            rem = ((rem << 1) | bit) & 0x1FFFFFF
            if rem & 0x1000000:
                rem ^= _CRC_POLY | 0x1000000
        table[rem & 0xFFFFFF] = bit_idx
    return table


def modes_crc24(frame: bytes) -> int:
    """Compute the 24-bit Mode-S CRC remainder (0 means valid frame)."""
    rem = 0
    for byte in frame:
        for shift in range(7, -1, -1):
            bit = (byte >> shift) & 1
            rem = ((rem << 1) | bit) & 0x1FFFFFF
            if rem & 0x1000000:
                rem ^= _CRC_POLY | 0x1000000
    return rem & 0xFFFFFF


_SINGLE_BIT_SYNDROMES = _build_crc_syndrome_table()


def _cpr_nl(lat: float) -> int:
    """Number of longitude zones NL(lat) per ICAO Doc 9871 / RTCA DO-260B."""
    if abs(lat) >= 87.0:
        return 1
    if abs(lat) < 1e-6:
        return 59
    nz = 15.0
    a = 1.0 - math.cos(math.pi / (2.0 * nz))
    b = math.cos(math.radians(abs(lat))) ** 2
    val = 1.0 - a / max(b, 1e-12)
    if val <= -1.0:
        return 1
    if val >= 1.0:
        return 59
    return max(1, int(math.floor(2.0 * math.pi / math.acos(val))))


def decode_cpr_global(
    lat_even: int,
    lon_even: int,
    t_even: float,
    lat_odd: int,
    lon_odd: int,
    t_odd: float,
) -> Optional[tuple[float, float]]:
    """Decode global airborne WGS-84 (lat, lon) from an Even/Odd CPR pair."""
    d_lat_e = 360.0 / 60.0
    d_lat_o = 360.0 / 59.0
    yz_e = lat_even / 131072.0
    xz_e = lon_even / 131072.0
    yz_o = lat_odd / 131072.0
    xz_o = lon_odd / 131072.0

    j = math.floor(59.0 * yz_e - 60.0 * yz_o + 0.5)
    rlat_e = d_lat_e * ((j % 60) + yz_e)
    rlat_o = d_lat_o * ((j % 59) + yz_o)
    if rlat_e >= 270.0:
        rlat_e -= 360.0
    if rlat_o >= 270.0:
        rlat_o -= 360.0

    nl_e = _cpr_nl(rlat_e)
    nl_o = _cpr_nl(rlat_o)
    if nl_e != nl_o:
        return None

    if t_even >= t_odd:
        lat = rlat_e
        ni = max(nl_e, 1)
        d_lon = 360.0 / ni
        m = math.floor(xz_e * (nl_e - 1) - xz_o * nl_e + 0.5)
        lon = d_lon * ((m % ni) + xz_e)
    else:
        lat = rlat_o
        ni = max(nl_o - 1, 1)
        d_lon = 360.0 / ni
        m = math.floor(xz_e * (nl_o - 1) - xz_o * nl_o + 0.5)
        lon = d_lon * ((m % ni) + xz_o)

    if lon >= 180.0:
        lon -= 360.0
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


def encode_cpr_airborne(lat: float, lon: float, odd: bool) -> tuple[int, int]:
    """Encode WGS-84 (lat, lon) into 17-bit airborne CPR (even or odd) for synthetic/demo tests."""
    d_lat = 360.0 / (59.0 if odd else 60.0)
    yz = int(math.floor(131072.0 * ((lat % d_lat) / d_lat) + 0.5)) & 0x1FFFF
    rlat = d_lat * ((yz / 131072.0) + math.floor(lat / d_lat))
    nl = _cpr_nl(rlat)
    ni = max(1, nl - (1 if odd else 0))
    d_lon = 360.0 / ni
    xz = int(math.floor(131072.0 * ((lon % d_lon) / d_lon) + 0.5)) & 0x1FFFF
    return yz, xz


def _finalize_df17_frame(icao_int: int, me_bytes: bytes) -> bytes:
    """Assemble a 14-byte CRC-valid DF17 Mode-S frame from 24-bit ICAO and 7-byte ME payload."""
    assert len(me_bytes) == 7
    header = bytes([0x8D, (icao_int >> 16) & 0xFF, (icao_int >> 8) & 0xFF, icao_int & 0xFF])
    body = header + me_bytes + b"\x00\x00\x00"
    crc = modes_crc24(body)
    return header + me_bytes + bytes([(crc >> 16) & 0xFF, (crc >> 8) & 0xFF, crc & 0xFF])


def encode_df17_ident(icao_hex: str, callsign: str, tc: int = 4) -> bytes:
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    cs = callsign.upper().ljust(8)[:8]
    val = ((tc & 0x1F) << 51) | (3 << 48)
    for idx, ch in enumerate(cs):
        code = _CALLSIGN_CHARSET.find(ch)
        if code < 0:
            code = 32  # space
        val |= (code & 0x3F) << (42 - idx * 6)
    return _finalize_df17_frame(icao_int, val.to_bytes(7, "big"))


def encode_df17_position(icao_hex: str, lat: float, lon: float, alt_ft: int, odd: bool) -> bytes:
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    n_alt = max(0, min(0x7FF, int(round((alt_ft + 1000) / 25.0))))
    # Insert Q-bit = 1 at bit 4 (12-bit altitude field)
    alt12 = ((n_alt & 0x7F0) << 1) | 0x10 | (n_alt & 0x0F)
    lat_cpr, lon_cpr = encode_cpr_airborne(lat, lon, odd=odd)
    me = (
        (11 << 51)  # TC=11 Airborne Position (baro)
        | ((alt12 & 0xFFF) << 36)
        | ((1 if odd else 0) << 34)
        | ((lat_cpr & 0x1FFFF) << 17)
        | (lon_cpr & 0x1FFFF)
    )
    return _finalize_df17_frame(icao_int, me.to_bytes(7, "big"))


def encode_df17_velocity(icao_hex: str, speed_kt: float, heading_deg: float, vrate_fpm: int = 0) -> bytes:
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    rad = math.radians(heading_deg)
    vew = speed_kt * math.sin(rad)
    vns = speed_kt * math.cos(rad)
    dew = 1 if vew < 0 else 0
    dns = 1 if vns < 0 else 0
    ew_mag = min(1022, int(round(abs(vew)))) + 1
    ns_mag = min(1022, int(round(abs(vns)))) + 1
    vr_sign = 1 if vrate_fpm < 0 else 0
    vr_mag = min(510, int(round(abs(vrate_fpm) / 64.0))) + 1
    me = (
        (19 << 51)  # TC=19 Airborne Velocity
        | (1 << 48)  # Subtype 1: ground speed
        | (dew << 42)
        | ((ew_mag & 0x3FF) << 32)
        | (dns << 31)
        | ((ns_mag & 0x3FF) << 21)
        | (vr_sign << 19)
        | ((vr_mag & 0x1FF) << 10)
    )
    return _finalize_df17_frame(icao_int, me.to_bytes(7, "big"))


def synthesize_adsb_iq(frames: list[bytes], n_samples: int = 65_536, amp: float = 0.55, noise_std: float = 0.015) -> np.ndarray:
    """Render genuine 2.0 MSps Mode-S PPM IQ pulses for one or more 14-byte DF17 frames."""
    rng = np.random.default_rng(int(time.monotonic() * 1000) & 0xFFFFFFFF)
    iq = (rng.normal(0.0, noise_std, n_samples) + 1j * rng.normal(0.0, noise_std, n_samples)).astype(np.complex64)
    if not frames:
        return iq
    stride = max(320, (n_samples - 300) // max(1, len(frames)))
    for idx, frame in enumerate(frames):
        pos = 64 + idx * stride
        if pos + 250 >= n_samples:
            break
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        pulse = np.complex64(amp * complex(math.cos(phase), math.sin(phase)))
        # 8 µs Mode-S preamble pulses at chips 0, 2, 7, 9
        for chip in (0, 2, 7, 9):
            iq[pos + chip] += pulse
        # 112 PPM bits (224 chips)
        bit_pos = pos + 16
        for byte in frame:
            for shift in range(7, -1, -1):
                bit = (byte >> shift) & 1
                iq[bit_pos + (0 if bit else 1)] += pulse
                bit_pos += 2
    return iq


@dataclass
class AircraftState:
    icao: str
    callsign: str = ""
    altitude_ft: Optional[int] = None
    speed_kt: Optional[float] = None
    heading_deg: Optional[float] = None
    vrate_fpm: Optional[int] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    rssi_db: float = -40.0
    msg_count: int = 0
    last_seen: float = field(default_factory=time.monotonic)
    # CPR even/odd buffers
    _cpr_even: Optional[tuple[int, int, float]] = None
    _cpr_odd: Optional[tuple[int, int, float]] = None
    trail: list[tuple[float, float]] = field(default_factory=list)

    def to_dict(self, now: float) -> dict[str, Any]:
        return {
            "icao": self.icao,
            "callsign": self.callsign,
            "altitude_ft": self.altitude_ft,
            "speed_kt": round(self.speed_kt, 1) if self.speed_kt is not None else None,
            "heading_deg": round(self.heading_deg, 1) if self.heading_deg is not None else None,
            "vrate_fpm": self.vrate_fpm,
            "lat": round(self.lat, 5) if self.lat is not None else None,
            "lon": round(self.lon, 5) if self.lon is not None else None,
            "rssi_db": round(self.rssi_db, 1),
            "msg_count": self.msg_count,
            "age_sec": round(max(0.0, now - self.last_seen), 1),
            "trail": [[round(p[0], 5), round(p[1], 5)] for p in self.trail[-40:]],
        }


class AdsbDecoder:
    """Fast vectorized 2.0 MSps 1090 MHz Mode-S DF17/DF18 decoder & aircraft state tracker."""

    def __init__(self, expiry_sec: float = 90.0) -> None:
        self.expiry_sec = float(expiry_sec)
        self._lock = threading.Lock()
        self._aircraft: dict[str, AircraftState] = {}
        self.total_frames: int = 0
        self._recent_frame_ts: list[float] = []
        self._tail_mag = np.zeros(0, dtype=np.float32)

    def clear(self) -> None:
        with self._lock:
            self._aircraft.clear()
            self.total_frames = 0
            self._recent_frame_ts.clear()
            self._tail_mag = np.zeros(0, dtype=np.float32)

    def decode_frame(self, frame: bytes, rssi_db: float = -30.0, now: Optional[float] = None) -> Optional[AircraftState]:
        """Validate CRC-24 (with 1-bit FEC) and update aircraft table from one 14-byte DF17/18 frame."""
        if len(frame) != 14:
            return None
        df = (frame[0] >> 3) & 0x1F
        if df not in (17, 18):
            return None

        rem = modes_crc24(frame)
        if rem != 0:
            bit_idx = _SINGLE_BIT_SYNDROMES.get(rem)
            if bit_idx is None:
                return None
            ba = bytearray(frame)
            ba[bit_idx >> 3] ^= 1 << (7 - (bit_idx & 7))
            frame = bytes(ba)
            df = (frame[0] >> 3) & 0x1F
            if df not in (17, 18):
                return None

        ts = time.monotonic() if now is None else float(now)
        icao = f"{frame[1]:02X}{frame[2]:02X}{frame[3]:02X}"
        me = frame[4:11]
        tc = (me[0] >> 3) & 0x1F

        with self._lock:
            ac = self._aircraft.get(icao)
            if ac is None:
                ac = AircraftState(icao=icao, last_seen=ts)
                self._aircraft[icao] = ac
            ac.msg_count += 1
            ac.last_seen = ts
            ac.rssi_db = 0.7 * ac.rssi_db + 0.3 * rssi_db if ac.msg_count > 1 else rssi_db
            self.total_frames += 1
            self._recent_frame_ts.append(ts)

            # TC 1-4: Aircraft Identification (Callsign)
            if 1 <= tc <= 4:
                me_int = int.from_bytes(me, "big")
                chars = []
                for idx in range(8):
                    code = (me_int >> (42 - idx * 6)) & 0x3F
                    ch = _CALLSIGN_CHARSET[code]
                    if ch != "#":
                        chars.append(ch)
                cs = "".join(chars).strip()
                if cs:
                    ac.callsign = cs

            # TC 9-18: Airborne Position (Barometric Altitude + Even/Odd CPR Lat/Lon)
            elif 9 <= tc <= 18:
                me_int = int.from_bytes(me, "big")
                alt12 = (me_int >> 36) & 0xFFF
                if alt12 != 0:
                    q_bit = (alt12 >> 4) & 1
                    if q_bit:
                        n_alt = ((alt12 & 0xFE0) >> 1) | (alt12 & 0x0F)
                        ac.altitude_ft = n_alt * 25 - 1000
                odd = bool((me_int >> 34) & 1)
                lat_cpr = (me_int >> 17) & 0x1FFFF
                lon_cpr = me_int & 0x1FFFF
                if odd:
                    ac._cpr_odd = (lat_cpr, lon_cpr, ts)
                else:
                    ac._cpr_even = (lat_cpr, lon_cpr, ts)
                if ac._cpr_even is not None and ac._cpr_odd is not None:
                    if abs(ac._cpr_even[2] - ac._cpr_odd[2]) <= 12.0:
                        pos = decode_cpr_global(
                            ac._cpr_even[0],
                            ac._cpr_even[1],
                            ac._cpr_even[2],
                            ac._cpr_odd[0],
                            ac._cpr_odd[1],
                            ac._cpr_odd[2],
                        )
                        if pos is not None:
                            ac.lat, ac.lon = pos
                            if not ac.trail or (
                                abs(ac.trail[-1][0] - pos[0]) > 0.001 or abs(ac.trail[-1][1] - pos[1]) > 0.001
                            ):
                                ac.trail.append(pos)
                                if len(ac.trail) > 60:
                                    del ac.trail[:-60]

            # TC 19: Airborne Velocity (Ground Speed, Heading, Vertical Rate)
            elif tc == 19:
                subtype = me[0] & 0x07
                me_int = int.from_bytes(me, "big")
                if subtype in (1, 2):
                    mult = 4.0 if subtype == 2 else 1.0
                    dew = (me_int >> 42) & 1
                    ew_raw = (me_int >> 32) & 0x3FF
                    dns = (me_int >> 31) & 1
                    ns_raw = (me_int >> 21) & 0x3FF
                    if ew_raw > 0 and ns_raw > 0:
                        vew = (-1.0 if dew else 1.0) * (ew_raw - 1) * mult
                        vns = (-1.0 if dns else 1.0) * (ns_raw - 1) * mult
                        ac.speed_kt = math.hypot(vew, vns)
                        ac.heading_deg = (math.degrees(math.atan2(vew, vns)) + 360.0) % 360.0
                vr_sign = (me_int >> 19) & 1
                vr_raw = (me_int >> 10) & 0x1FF
                if vr_raw > 0:
                    ac.vrate_fpm = (-1 if vr_sign else 1) * (vr_raw - 1) * 64

            return ac

    def process_iq(self, iq: np.ndarray, now: Optional[float] = None) -> int:
        """Scan a 2.0 MSps complex64 IQ block for Mode-S preambles and decode valid ADS-B frames."""
        if len(iq) < 256:
            return 0
        # Fast magnitude at 2.0 MSps (1 sample = 0.5 µs chip)
        iq_dc = iq - np.complex64(np.mean(iq))
        mag = np.sqrt(iq_dc.real * iq_dc.real + iq_dc.imag * iq_dc.imag).astype(np.float32, copy=False)
        if len(self._tail_mag) > 0:
            mag = np.concatenate((self._tail_mag, mag))

        n = len(mag)
        if n < 245:
            self._tail_mag = mag.copy()
            return 0

        # Reserve last 244 samples for cross-block preamble overlap
        limit = n - 244
        self._tail_mag = mag[limit:].copy()

        # Vectorized Mode-S 8 µs preamble detector (pulses at 0, 2, 7, 9; quiet at 1,3,4,5,6,8,11..14)
        noise_med = float(np.median(mag[::16])) + 1e-5
        p0 = mag[0:limit]
        p1 = mag[1 : limit + 1]
        p2 = mag[2 : limit + 2]
        p3 = mag[3 : limit + 3]
        p4 = mag[4 : limit + 4]
        p5 = mag[5 : limit + 5]
        p6 = mag[6 : limit + 6]
        p7 = mag[7 : limit + 7]
        p8 = mag[8 : limit + 8]
        p9 = mag[9 : limit + 9]
        p11 = mag[11 : limit + 11]
        p12 = mag[12 : limit + 12]
        p13 = mag[13 : limit + 13]
        p14 = mag[14 : limit + 14]

        pulse_avg = 0.25 * (p0 + p2 + p7 + p9)
        quiet_max = np.maximum(
            np.maximum(np.maximum(p1, p3), np.maximum(p4, p5)),
            np.maximum(np.maximum(p6, p8), np.maximum(np.maximum(p11, p12), np.maximum(p13, p14))),
        )
        mask = (
            (p0 > p1)
            & (p2 > p3)
            & (p7 > p6)
            & (p9 > p8)
            & (pulse_avg > quiet_max * 1.45)
            & (pulse_avg > noise_med * 2.2)
        )
        candidates = np.flatnonzero(mask)
        if len(candidates) == 0:
            return 0

        ts = time.monotonic() if now is None else float(now)
        decoded = 0
        skip_until = -1
        for pos in candidates:
            p = int(pos)
            if p < skip_until:
                continue
            chips = mag[p + 16 : p + 240]
            bits = (chips[0::2] > chips[1::2]).astype(np.uint8)
            frame = np.packbits(bits).tobytes()
            rssi_db = 20.0 * math.log10(float(pulse_avg[p]) + 1e-6)
            if self.decode_frame(frame, rssi_db=rssi_db, now=ts) is not None:
                decoded += 1
                skip_until = p + 240
        return decoded

    def snapshot(self, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            # Prune expired aircraft & >5s frame timestamps
            expired = [k for k, ac in self._aircraft.items() if (ts - ac.last_seen) > self.expiry_sec]
            for k in expired:
                del self._aircraft[k]
            cutoff = ts - 5.0
            if self._recent_frame_ts and self._recent_frame_ts[0] < cutoff:
                self._recent_frame_ts = [t for t in self._recent_frame_ts if t >= cutoff]
            fps = len(self._recent_frame_ts) / 5.0

            ac_list = sorted(
                (ac.to_dict(ts) for ac in self._aircraft.values()),
                key=lambda d: (d["lat"] is None, d["age_sec"]),
            )
            with_pos = sum(1 for a in ac_list if a["lat"] is not None)
            return {
                "aircraft": ac_list,
                "tracked_count": len(ac_list),
                "with_position": with_pos,
                "total_frames": self.total_frames,
                "frames_per_sec": round(fps, 1),
            }


# --- Demo Mode Moving Aircraft Synthesizer (used by SimulatedRFSource at 1090 MHz) ---

@dataclass
class _DemoFlight:
    icao: str
    callsign: str
    lat: float
    lon: float
    alt_ft: int
    speed_kt: float
    heading_deg: float
    vrate_fpm: int


class DemoAdsbTraffic:
    """Generates live moving CRC-valid 1090 MHz Mode-S DF17 RF bursts for unplugged --demo mode."""

    def __init__(self, center_lat: float = 36.85, center_lon: float = -121.75) -> None:
        self._t_last = time.monotonic()
        self._tick = 0
        self._flights = [
            _DemoFlight("A5F1C2", "UAL482", center_lat + 0.22, center_lon - 0.35, 34000, 462.0, 138.0, 0),
            _DemoFlight("A19B44", "SWA1904", center_lat - 0.18, center_lon + 0.28, 28500, 438.0, 315.0, -1200),
            _DemoFlight("A84E10", "DAL88", center_lat + 0.40, center_lon + 0.15, 37000, 485.0, 210.0, 0),
            _DemoFlight("A12345", "N172SP", center_lat - 0.08, center_lon - 0.12, 4500, 112.0, 62.0, 500),
            _DemoFlight("AC9012", "FDX310", center_lat - 0.36, center_lon - 0.22, 22000, 395.0, 42.0, 1400),
        ]

    def generate_iq_block(self, n_samples: int = 65_536) -> np.ndarray:
        now = time.monotonic()
        dt = max(0.0, min(1.0, now - self._t_last))
        self._t_last = now
        self._tick += 1

        frames: list[bytes] = []
        for idx, fl in enumerate(self._flights):
            # Advance aircraft position smoothly along heading
            dist_nm = (fl.speed_kt * dt) / 3600.0
            dlat = (dist_nm * math.cos(math.radians(fl.heading_deg))) / 60.0
            dlon = (dist_nm * math.sin(math.radians(fl.heading_deg))) / max(
                10.0, 60.0 * math.cos(math.radians(fl.lat))
            )
            fl.lat += dlat
            fl.lon += dlon
            fl.alt_ft = max(2500, min(41000, fl.alt_ft + int(fl.vrate_fpm * dt / 60.0)))
            fl.heading_deg = (fl.heading_deg + 0.12 * dt) % 360.0

            # Emit ident, even/odd CPR position, and velocity frames round-robin
            phase = (self._tick + idx) % 4
            if phase == 0:
                frames.append(encode_df17_ident(fl.icao, fl.callsign))
            elif phase == 1:
                frames.append(encode_df17_position(fl.icao, fl.lat, fl.lon, fl.alt_ft, odd=False))
            elif phase == 2:
                frames.append(encode_df17_position(fl.icao, fl.lat, fl.lon, fl.alt_ft, odd=True))
            else:
                frames.append(encode_df17_velocity(fl.icao, fl.speed_kt, fl.heading_deg, fl.vrate_fpm))

        return synthesize_adsb_iq(frames, n_samples=n_samples)

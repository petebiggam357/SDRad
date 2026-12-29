"""Real-time 1090 MHz Mode-S (DF4/5/11/17/18/20/21) ADS-B aircraft decoder, tracker, and SBS-1 server."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import json
import math
import socket
import threading
import time
from typing import Any, Optional

import numpy as np

from sdrad.engine.adsb_meta import (
    decode_emitter_category,
    decode_us_n_number,
    is_military_icao,
    lookup_airline,
    lookup_country,
)


ADSB_FREQ_HZ = 1_090_000_000
ADSB_SAMPLE_RATE_HZ = 2_000_000

_CRC_POLY = 0xFFF409
_CALLSIGN_CHARSET = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"
_EARTH_RADIUS_NM = 3440.065

EMERGENCY_SQUAWKS: dict[str, str] = {
    "7700": "EMERGENCY",
    "7600": "RADIO_FAIL",
    "7500": "HIJACK",
}


# Precomputed 112-bit single-bit CRC error syndromes for 1-bit FEC on DF17/DF18 frames
def _build_crc_syndrome_table() -> dict[int, int]:
    table: dict[int, int] = {}
    for bit_idx in range(112):
        rem = 0
        for i in range(112):
            bit = 1 if i == bit_idx else 0
            rem = ((rem << 1) | bit) & 0x1FFFFFF
            if rem & 0x1000000:
                rem ^= _CRC_POLY | 0x1000000
        table[rem & 0xFFFFFF] = bit_idx
    return table


def modes_crc24(frame: bytes) -> int:
    """Compute the 24-bit Mode-S CRC remainder (0 means valid DF17/DF18/DF11 frame)."""
    rem = 0
    for byte in frame:
        for shift in range(7, -1, -1):
            bit = (byte >> shift) & 1
            rem = ((rem << 1) | bit) & 0x1FFFFFF
            if rem & 0x1000000:
                rem ^= _CRC_POLY | 0x1000000
    return rem & 0xFFFFFF


_SINGLE_BIT_SYNDROMES = _build_crc_syndrome_table()


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS-84 points in nautical miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi * 0.5) ** 2 + math.cos(phi1) * math.cos(phi2) * (math.sin(dlam * 0.5) ** 2)
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return _EARTH_RADIUS_NM * c


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial true bearing in degrees [0, 360) from (lat1, lon1) to (lat2, lon2)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlam = math.radians(lon2 - lon1)
    y = math.sin(dlam) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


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


def decode_cpr_local(
    lat_cpr: int,
    lon_cpr: int,
    odd: bool,
    ref_lat: float,
    ref_lon: float,
) -> Optional[tuple[float, float]]:
    """Decode airborne WGS-84 (lat, lon) from a single CPR frame using RTCA DO-260B local CPR.

    Valid when the aircraft is within ~180 NM of (ref_lat, ref_lon).
    """
    if not (-90.0 <= ref_lat <= 90.0 and -180.0 <= ref_lon <= 180.0):
        return None

    d_lat = 360.0 / (59.0 if odd else 60.0)
    yz = (lat_cpr & 0x1FFFF) / 131072.0
    j = math.floor(ref_lat / d_lat) + math.floor(0.5 + ((ref_lat % d_lat) / d_lat) - yz)
    rlat = d_lat * (j + yz)
    if not (-90.0 <= rlat <= 90.0):
        return None

    nl = _cpr_nl(rlat)
    ni = max(1, nl - (1 if odd else 0))
    d_lon = 360.0 / ni
    xz = (lon_cpr & 0x1FFFF) / 131072.0
    m = math.floor(ref_lon / d_lon) + math.floor(0.5 + ((ref_lon % d_lon) / d_lon) - xz)
    rlon = d_lon * (m + xz)
    if rlon > 180.0:
        rlon -= 360.0
    elif rlon < -180.0:
        rlon += 360.0
    if not (-180.0 <= rlon <= 180.0):
        return None
    return rlat, rlon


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


# --- Mode-S Squawk (ID13) & Altitude (AC13) Codecs ---

def decode_squawk_id13(id13: int) -> str:
    """Decode 13-bit Mode-S ID (Gillham/Mode-A) field into a 4-digit octal squawk string."""
    a = ((id13 & 0x0080) >> 5) | ((id13 & 0x0200) >> 8) | ((id13 & 0x0800) >> 11)
    b = ((id13 & 0x0002) << 1) | ((id13 & 0x0008) >> 2) | ((id13 & 0x0020) >> 5)
    c = ((id13 & 0x0100) >> 6) | ((id13 & 0x0400) >> 9) | ((id13 & 0x1000) >> 12)
    d = ((id13 & 0x0001) << 2) | ((id13 & 0x0004) >> 1) | ((id13 & 0x0010) >> 4)
    return f"{a}{b}{c}{d}"


def encode_squawk_id13(squawk: str) -> int:
    """Encode a 4-digit octal squawk string (e.g. '7700') into a 13-bit Mode-S ID field."""
    sq = squawk.strip().zfill(4)[:4]
    a, b, c, d = (int(ch, 8) for ch in sq)
    id13 = 0
    if c & 1:
        id13 |= 1 << 12
    if a & 1:
        id13 |= 1 << 11
    if c & 2:
        id13 |= 1 << 10
    if a & 2:
        id13 |= 1 << 9
    if c & 4:
        id13 |= 1 << 8
    if a & 4:
        id13 |= 1 << 7
    if b & 1:
        id13 |= 1 << 5
    if d & 1:
        id13 |= 1 << 4
    if b & 2:
        id13 |= 1 << 3
    if d & 2:
        id13 |= 1 << 2
    if b & 4:
        id13 |= 1 << 1
    if d & 4:
        id13 |= 1 << 0
    return id13


def decode_ac13_altitude(ac13: int) -> Optional[int]:
    """Decode 13-bit Mode-S AC altitude field (Q-bit=1, M-bit=0 -> 25 ft increments)."""
    if ac13 == 0:
        return None
    m_bit = (ac13 >> 6) & 1
    q_bit = (ac13 >> 4) & 1
    if m_bit == 0 and q_bit == 1:
        n_alt = ((ac13 & 0x1F80) >> 2) | ((ac13 & 0x0020) >> 1) | (ac13 & 0x000F)
        return n_alt * 25 - 1000
    return None


def encode_ac13_altitude(alt_ft: int) -> int:
    """Encode altitude in feet into a 13-bit Mode-S AC field (M=0, Q=1)."""
    n_alt = max(0, min(0x7FF, int(round((alt_ft + 1000) / 25.0))))
    return ((n_alt & 0x7E0) << 2) | ((n_alt & 0x10) << 1) | 0x10 | (n_alt & 0x0F)


# --- Mode-S Frame Encoders (DF4, DF5, DF11, DF17, DF20, DF21) ---

def _finalize_df17_frame(icao_int: int, me_bytes: bytes) -> bytes:
    """Assemble a 14-byte CRC-valid DF17 Mode-S frame from 24-bit ICAO and 7-byte ME payload."""
    assert len(me_bytes) == 7
    header = bytes([0x8D, (icao_int >> 16) & 0xFF, (icao_int >> 8) & 0xFF, icao_int & 0xFF])
    body = header + me_bytes + b"\x00\x00\x00"
    crc = modes_crc24(body)
    return header + me_bytes + bytes([(crc >> 16) & 0xFF, (crc >> 8) & 0xFF, crc & 0xFF])


def encode_df17_ident(icao_hex: str, callsign: str, tc: int = 4, category: int = 3) -> bytes:
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    cs = callsign.upper().ljust(8)[:8]
    val = ((tc & 0x1F) << 51) | ((category & 0x07) << 48)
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


def encode_df4_altitude(icao_hex: str, alt_ft: int) -> bytes:
    """Encode a 7-byte (56-bit) Mode-S DF4 Surveillance Altitude Reply with AP = CRC ^ ICAO."""
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    ac13 = encode_ac13_altitude(alt_ft)
    body4 = bytes([4 << 3, 0, (ac13 >> 8) & 0x1F, ac13 & 0xFF])
    ap = modes_crc24(body4 + b"\x00\x00\x00") ^ icao_int
    return body4 + ap.to_bytes(3, "big")


def encode_df5_squawk(icao_hex: str, squawk: str) -> bytes:
    """Encode a 7-byte (56-bit) Mode-S DF5 Surveillance Identity Reply with AP = CRC ^ ICAO."""
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    id13 = encode_squawk_id13(squawk)
    body4 = bytes([5 << 3, 0, (id13 >> 8) & 0x1F, id13 & 0xFF])
    ap = modes_crc24(body4 + b"\x00\x00\x00") ^ icao_int
    return body4 + ap.to_bytes(3, "big")


def encode_df11_allcall(icao_hex: str) -> bytes:
    """Encode a 7-byte (56-bit) Mode-S DF11 All-Call Reply (II=0)."""
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    header = bytes([(11 << 3) | 5, (icao_int >> 16) & 0xFF, (icao_int >> 8) & 0xFF, icao_int & 0xFF])
    crc = modes_crc24(header + b"\x00\x00\x00")
    return header + crc.to_bytes(3, "big")


def encode_df20_altitude(icao_hex: str, alt_ft: int) -> bytes:
    """Encode a 14-byte (112-bit) Mode-S DF20 Comm-B Altitude Reply with AP = CRC ^ ICAO."""
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    ac13 = encode_ac13_altitude(alt_ft)
    body11 = bytes([20 << 3, 0, (ac13 >> 8) & 0x1F, ac13 & 0xFF]) + (b"\x00" * 7)
    ap = modes_crc24(body11 + b"\x00\x00\x00") ^ icao_int
    return body11 + ap.to_bytes(3, "big")


def encode_df21_squawk(icao_hex: str, squawk: str) -> bytes:
    """Encode a 14-byte (112-bit) Mode-S DF21 Comm-B Identity Reply with AP = CRC ^ ICAO."""
    icao_int = int(icao_hex, 16) & 0xFFFFFF
    id13 = encode_squawk_id13(squawk)
    body11 = bytes([21 << 3, 0, (id13 >> 8) & 0x1F, id13 & 0xFF]) + (b"\x00" * 7)
    ap = modes_crc24(body11 + b"\x00\x00\x00") ^ icao_int
    return body11 + ap.to_bytes(3, "big")


def synthesize_adsb_iq(frames: list[bytes], n_samples: int = 65_536, amp: float = 0.55, noise_std: float = 0.015) -> np.ndarray:
    """Render genuine 2.0 MSps Mode-S PPM IQ pulses for 7-byte (56-bit) or 14-byte (112-bit) frames."""
    rng = np.random.default_rng(int(time.monotonic() * 1000) & 0xFFFFFFFF)
    iq = (rng.normal(0.0, noise_std, n_samples) + 1j * rng.normal(0.0, noise_std, n_samples)).astype(np.complex64)
    if not frames:
        return iq
    stride = max(320, (n_samples - 300) // max(1, len(frames)))
    for idx, frame in enumerate(frames):
        pos = 64 + idx * stride
        frame_chips = 16 + len(frame) * 16
        if pos + frame_chips + 8 >= n_samples:
            break
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        pulse = np.complex64(amp * complex(math.cos(phase), math.sin(phase)))
        # 8 µs Mode-S preamble pulses at chips 0, 2, 7, 9
        for chip in (0, 2, 7, 9):
            iq[pos + chip] += pulse
        # 56 or 112 PPM bits (112 or 224 chips)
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
    registration: str = ""
    country: str = "Unknown"
    iso: str = ""
    flag: str = ""
    airline: str = ""
    category: str = "unknown"
    squawk: str = ""
    emergency: str = ""
    altitude_ft: Optional[int] = None
    speed_kt: Optional[float] = None
    heading_deg: Optional[float] = None
    vrate_fpm: Optional[int] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    distance_nm: Optional[float] = None
    bearing_deg: Optional[float] = None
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
            "registration": self.registration,
            "country": self.country,
            "iso": self.iso,
            "flag": self.flag,
            "airline": self.airline,
            "category": self.category,
            "squawk": self.squawk,
            "emergency": self.emergency,
            "altitude_ft": self.altitude_ft,
            "speed_kt": round(self.speed_kt, 1) if self.speed_kt is not None else None,
            "heading_deg": round(self.heading_deg, 1) % 360.0 if self.heading_deg is not None else None,
            "vrate_fpm": self.vrate_fpm,
            "lat": round(self.lat, 5) if self.lat is not None else None,
            "lon": round(self.lon, 5) if self.lon is not None else None,
            "distance_nm": round(self.distance_nm, 1) if self.distance_nm is not None else None,
            "bearing_deg": round(self.bearing_deg, 1) % 360.0 if self.bearing_deg is not None else None,
            "rssi_db": round(self.rssi_db, 1),
            "msg_count": self.msg_count,
            "age_sec": round(max(0.0, now - self.last_seen), 1),
            "trail": [[round(p[0], 5), round(p[1], 5)] for p in self.trail[-40:]],
        }


class AdsbSbsServer:
    """Lightweight optional BaseStation SBS-1 TCP broadcaster (default 127.0.0.1:30003, off by default)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 30003) -> None:
        self.host = host
        self._requested_port = int(port)
        self._bound_port: int = int(port)
        self._sock: Optional[socket.socket] = None
        self._clients: list[socket.socket] = []
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def port(self) -> int:
        return self._bound_port

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def start(self) -> int:
        """Bind TCP socket and start background accept loop. Returns actual bound port."""
        with self._lock:
            if self._running:
                return self._bound_port
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((self.host, self._requested_port))
            srv.listen(8)
            srv.settimeout(0.25)
            self._bound_port = int(srv.getsockname()[1])
            self._sock = srv
            self._running = True
            self._thread = threading.Thread(target=self._accept_loop, name="adsb-sbs1", daemon=True)
            self._thread.start()
            return self._bound_port

    def stop(self) -> None:
        """Stop accept loop and cleanly disconnect all clients."""
        with self._lock:
            self._running = False
            srv = self._sock
            self._sock = None
            clients = list(self._clients)
            self._clients.clear()
            thread = self._thread
            self._thread = None

        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _accept_loop(self) -> None:
        while self._running:
            srv = self._sock
            if srv is None:
                break
            try:
                conn, _addr = srv.accept()
                conn.setblocking(False)
                with self._lock:
                    if self._running:
                        self._clients.append(conn)
                    else:
                        conn.close()
            except socket.timeout:
                continue
            except OSError:
                break

    @staticmethod
    def format_sbs_messages(
        ac: AircraftState,
        msg_types: tuple[int, ...] = (1, 3, 4),
        utc_now: Optional[datetime] = None,
    ) -> list[str]:
        """Format BaseStation SBS-1 CSV lines (MSG,1 / MSG,3 / MSG,4 / MSG,6) for an aircraft."""
        dt = utc_now if utc_now is not None else datetime.now(timezone.utc)
        d_str = dt.strftime("%Y/%m/%d")
        t_str = dt.strftime("%H:%M:%S.%f")[:-3]
        alert = "1" if ac.emergency else "0"
        emer = "1" if ac.emergency else "0"
        lines: list[str] = []

        if 1 in msg_types and ac.callsign:
            lines.append(f"MSG,1,1,1,{ac.icao},1,{d_str},{t_str},{d_str},{t_str},{ac.callsign},,,,,,,,,,,")

        if 3 in msg_types and (ac.lat is not None and ac.lon is not None or ac.altitude_ft is not None):
            alt_s = "" if ac.altitude_ft is None else str(ac.altitude_ft)
            lat_s = "" if ac.lat is None else f"{ac.lat:.5f}"
            lon_s = "" if ac.lon is None else f"{ac.lon:.5f}"
            lines.append(
                f"MSG,3,1,1,{ac.icao},1,{d_str},{t_str},{d_str},{t_str},,{alt_s},,,{lat_s},{lon_s},,,{alert},{emer},0,0"
            )

        if 4 in msg_types and (ac.speed_kt is not None or ac.heading_deg is not None or ac.vrate_fpm is not None):
            spd_s = "" if ac.speed_kt is None else f"{ac.speed_kt:.1f}"
            hdg_s = "" if ac.heading_deg is None else f"{ac.heading_deg:.1f}"
            vr_s = "" if ac.vrate_fpm is None else str(ac.vrate_fpm)
            lines.append(
                f"MSG,4,1,1,{ac.icao},1,{d_str},{t_str},{d_str},{t_str},,,{spd_s},{hdg_s},,,{vr_s},,,,,"
            )

        if 6 in msg_types and ac.squawk:
            lines.append(
                f"MSG,6,1,1,{ac.icao},1,{d_str},{t_str},{d_str},{t_str},,,,,,,,{ac.squawk},{alert},{emer},0,0"
            )

        return lines

    def broadcast_aircraft(self, ac: AircraftState, msg_types: tuple[int, ...] = (1, 3, 4)) -> None:
        """Broadcast formatted SBS-1 lines to all connected TCP clients."""
        if not self._running:
            return
        lines = self.format_sbs_messages(ac, msg_types=msg_types)
        if not lines:
            return
        payload = ("\r\n".join(lines) + "\r\n").encode("ascii", errors="ignore")
        dead: list[socket.socket] = []
        with self._lock:
            for conn in self._clients:
                try:
                    conn.sendall(payload)
                except OSError:
                    dead.append(conn)
            for conn in dead:
                if conn in self._clients:
                    self._clients.remove(conn)
                try:
                    conn.close()
                except OSError:
                    pass


class AdsbDecoder:
    """Fast vectorized 2.0 MSps 1090 MHz Mode-S decoder & aircraft state tracker."""

    def __init__(self, expiry_sec: float = 90.0) -> None:
        self.expiry_sec = float(expiry_sec)
        self._lock = threading.Lock()
        self._aircraft: dict[str, AircraftState] = {}
        self.total_frames: int = 0
        self._recent_frame_ts: list[float] = []
        self._tail_mag = np.zeros(0, dtype=np.float32)
        self.home_lat: Optional[float] = None
        self.home_lon: Optional[float] = None
        self._polar_max_nm: list[float] = [0.0] * 36
        self._sbs_server: Optional[AdsbSbsServer] = None

    def set_home_location(self, lat: Optional[float], lon: Optional[float]) -> None:
        """Set or clear receiver Home QTH (lat, lon) for single-frame Local CPR & range/bearing."""
        with self._lock:
            if lat is None or lon is None:
                self.home_lat = None
                self.home_lon = None
                self._polar_max_nm = [0.0] * 36
                for ac in self._aircraft.values():
                    ac.distance_nm = None
                    ac.bearing_deg = None
                return

            f_lat = float(lat)
            f_lon = float(lon)
            if not (-90.0 <= f_lat <= 90.0 and -180.0 <= f_lon <= 180.0):
                raise ValueError(f"Invalid home coordinates: lat={lat}, lon={lon}")

            changed = self.home_lat != f_lat or self.home_lon != f_lon
            self.home_lat = f_lat
            self.home_lon = f_lon
            if changed:
                self._polar_max_nm = [0.0] * 36
            for ac in self._aircraft.values():
                if ac.lat is not None and ac.lon is not None:
                    self._update_home_metrics_locked(ac)

    def set_sbs_server(self, server: Optional[AdsbSbsServer]) -> None:
        """Attach or detach an optional AdsbSbsServer for live BaseStation TCP 30003 streaming."""
        with self._lock:
            self._sbs_server = server

    def clear(self) -> None:
        with self._lock:
            self._aircraft.clear()
            self.total_frames = 0
            self._recent_frame_ts.clear()
            self._tail_mag = np.zeros(0, dtype=np.float32)
            self._polar_max_nm = [0.0] * 36

    def _get_or_create_aircraft_locked(self, icao: str, ts: float) -> AircraftState:
        ac = self._aircraft.get(icao)
        if ac is None:
            country, iso, flag = lookup_country(icao)
            mil = is_military_icao(icao)
            ac = AircraftState(
                icao=icao,
                registration=decode_us_n_number(icao),
                country=country,
                iso=iso,
                flag=flag,
                category="military" if mil else "unknown",
                last_seen=ts,
            )
            self._aircraft[icao] = ac
        return ac

    def _update_home_metrics_locked(self, ac: AircraftState) -> None:
        if self.home_lat is None or self.home_lon is None or ac.lat is None or ac.lon is None:
            return
        dist = haversine_nm(self.home_lat, self.home_lon, ac.lat, ac.lon)
        brg = initial_bearing_deg(self.home_lat, self.home_lon, ac.lat, ac.lon)
        ac.distance_nm = dist
        ac.bearing_deg = brg
        if dist <= 450.0:
            sector = int((round(brg, 1) % 360.0) // 10.0) % 36
            if dist > self._polar_max_nm[sector]:
                self._polar_max_nm[sector] = dist

    def _record_position_locked(self, ac: AircraftState, pos: tuple[float, float]) -> None:
        ac.lat, ac.lon = pos
        if not ac.trail or (abs(ac.trail[-1][0] - pos[0]) > 0.001 or abs(ac.trail[-1][1] - pos[1]) > 0.001):
            ac.trail.append(pos)
            if len(ac.trail) > 60:
                del ac.trail[:-60]
        self._update_home_metrics_locked(ac)

    def decode_frame(
        self,
        frame: bytes,
        rssi_db: float = -30.0,
        now: Optional[float] = None,
        require_known_icao: bool = False,
    ) -> Optional[AircraftState]:
        """Validate Mode-S CRC/AP and update aircraft table from a 7-byte or 14-byte Mode-S frame.

        Supports DF4/DF5/DF11 (56-bit), DF17/DF18 (112-bit ADS-B with 1-bit FEC), and DF20/DF21 (112-bit).
        """
        n_bytes = len(frame)
        if n_bytes not in (7, 14):
            return None

        df = (frame[0] >> 3) & 0x1F
        ts = time.monotonic() if now is None else float(now)

        # --- 56-bit short frames: DF4 (altitude), DF5 (squawk), DF11 (all-call) ---
        if n_bytes == 7:
            if df == 11:
                rem = modes_crc24(frame)
                if rem >= 80:
                    return None
                icao = f"{frame[1]:02X}{frame[2]:02X}{frame[3]:02X}"
                with self._lock:
                    ac = self._get_or_create_aircraft_locked(icao, ts)
                    ac.msg_count += 1
                    ac.last_seen = ts
                    ac.rssi_db = 0.7 * ac.rssi_db + 0.3 * rssi_db if ac.msg_count > 1 else rssi_db
                    self.total_frames += 1
                    self._recent_frame_ts.append(ts)
                    return ac

            if df in (4, 5):
                icao_int = modes_crc24(frame)
                if icao_int == 0:
                    return None
                icao = f"{icao_int:06X}"
                field13 = ((frame[2] & 0x1F) << 8) | frame[3]
                sbs_types: tuple[int, ...] = ()
                with self._lock:
                    if require_known_icao and icao not in self._aircraft:
                        return None
                    ac = self._get_or_create_aircraft_locked(icao, ts)
                    ac.msg_count += 1
                    ac.last_seen = ts
                    ac.rssi_db = 0.7 * ac.rssi_db + 0.3 * rssi_db if ac.msg_count > 1 else rssi_db
                    self.total_frames += 1
                    self._recent_frame_ts.append(ts)
                    if df == 4:
                        alt = decode_ac13_altitude(field13)
                        if alt is not None:
                            ac.altitude_ft = alt
                            sbs_types = (3,)
                    else:  # df == 5
                        sq = decode_squawk_id13(field13)
                        ac.squawk = sq
                        ac.emergency = EMERGENCY_SQUAWKS.get(sq, "")
                        sbs_types = (6,)
                    srv = self._sbs_server
                if srv is not None and sbs_types:
                    srv.broadcast_aircraft(ac, msg_types=sbs_types)
                return ac
            return None

        # --- 112-bit long frames: DF20 (Comm-B altitude), DF21 (Comm-B squawk) ---
        if df in (20, 21):
            icao_int = modes_crc24(frame)
            if icao_int == 0:
                return None
            icao = f"{icao_int:06X}"
            field13 = ((frame[2] & 0x1F) << 8) | frame[3]
            sbs_types = ()
            with self._lock:
                if require_known_icao and icao not in self._aircraft:
                    return None
                ac = self._get_or_create_aircraft_locked(icao, ts)
                ac.msg_count += 1
                ac.last_seen = ts
                ac.rssi_db = 0.7 * ac.rssi_db + 0.3 * rssi_db if ac.msg_count > 1 else rssi_db
                self.total_frames += 1
                self._recent_frame_ts.append(ts)
                if df == 20:
                    alt = decode_ac13_altitude(field13)
                    if alt is not None:
                        ac.altitude_ft = alt
                        sbs_types = (3,)
                else:  # df == 21
                    sq = decode_squawk_id13(field13)
                    ac.squawk = sq
                    ac.emergency = EMERGENCY_SQUAWKS.get(sq, "")
                    sbs_types = (6,)
                srv = self._sbs_server
            if srv is not None and sbs_types:
                srv.broadcast_aircraft(ac, msg_types=sbs_types)
            return ac

        # --- 112-bit ADS-B Extended Squitter: DF17 / DF18 (with 1-bit FEC) ---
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

        icao = f"{frame[1]:02X}{frame[2]:02X}{frame[3]:02X}"
        me = frame[4:11]
        tc = (me[0] >> 3) & 0x1F
        sbs_types = ()

        with self._lock:
            ac = self._get_or_create_aircraft_locked(icao, ts)
            ac.msg_count += 1
            ac.last_seen = ts
            ac.rssi_db = 0.7 * ac.rssi_db + 0.3 * rssi_db if ac.msg_count > 1 else rssi_db
            self.total_frames += 1
            self._recent_frame_ts.append(ts)

            # TC 1-4: Aircraft Identification (Callsign + Emitter Category)
            if 1 <= tc <= 4:
                ca = me[0] & 0x07
                ac.category = decode_emitter_category(tc, ca, is_military=is_military_icao(icao))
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
                    ac.airline = lookup_airline(cs)
                    sbs_types = (1,)

            # TC 9-18: Airborne Position (Barometric Altitude + Global or Local CPR Lat/Lon)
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

                pos: Optional[tuple[float, float]] = None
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
                if pos is None and self.home_lat is not None and self.home_lon is not None:
                    pos = decode_cpr_local(lat_cpr, lon_cpr, odd, self.home_lat, self.home_lon)

                if pos is not None:
                    self._record_position_locked(ac, pos)
                sbs_types = (3,)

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
                sbs_types = (4,)

            srv = self._sbs_server

        if srv is not None and sbs_types:
            srv.broadcast_aircraft(ac, msg_types=sbs_types)
        return ac

    def process_iq(self, iq: np.ndarray, now: Optional[float] = None) -> int:
        """Scan a 2.0 MSps complex64 IQ block for Mode-S preambles and decode valid frames."""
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
            frame14 = np.packbits(bits).tobytes()
            rssi_db = 20.0 * math.log10(float(pulse_avg[p]) + 1e-6)
            df = (frame14[0] >> 3) & 0x1F
            if df in (4, 5, 11):
                if self.decode_frame(
                    frame14[:7],
                    rssi_db=rssi_db,
                    now=ts,
                    require_known_icao=(df in (4, 5)),
                ) is not None:
                    decoded += 1
                    skip_until = p + 128
            elif self.decode_frame(
                frame14,
                rssi_db=rssi_db,
                now=ts,
                require_known_icao=(df in (20, 21)),
            ) is not None:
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
                key=lambda d: (not bool(d["emergency"]), d["lat"] is None, d["age_sec"]),
            )
            with_pos = sum(1 for a in ac_list if a["lat"] is not None)
            emergency_count = sum(1 for a in ac_list if a["emergency"])
            return {
                "aircraft": ac_list,
                "tracked_count": len(ac_list),
                "with_position": with_pos,
                "emergency_count": emergency_count,
                "total_frames": self.total_frames,
                "frames_per_sec": round(fps, 1),
                "home_lat": self.home_lat,
                "home_lon": self.home_lon,
                "polar_max_nm": [round(v, 1) for v in self._polar_max_nm],
            }

    def export_csv(self, now: Optional[float] = None) -> str:
        """Export currently tracked aircraft as a CSV string."""
        snap = self.snapshot(now=now)
        buf = io.StringIO()
        columns = [
            "icao",
            "callsign",
            "registration",
            "airline",
            "country",
            "iso",
            "category",
            "squawk",
            "emergency",
            "altitude_ft",
            "speed_kt",
            "heading_deg",
            "vrate_fpm",
            "lat",
            "lon",
            "distance_nm",
            "bearing_deg",
            "rssi_db",
            "msg_count",
            "age_sec",
        ]
        writer = csv.writer(buf)
        writer.writerow(columns)
        for ac in snap["aircraft"]:
            writer.writerow(["" if ac.get(col) is None else ac.get(col) for col in columns])
        return buf.getvalue()

    def export_geojson(self, now: Optional[float] = None) -> str:
        """Export currently tracked aircraft with positions (and trails) as a GeoJSON FeatureCollection."""
        snap = self.snapshot(now=now)
        features: list[dict[str, Any]] = []
        for ac in snap["aircraft"]:
            if ac["lat"] is not None and ac["lon"] is not None:
                props = {k: v for k, v in ac.items() if k != "trail"}
                props["feature_type"] = "aircraft"
                coords: list[float] = [ac["lon"], ac["lat"]]
                if ac["altitude_ft"] is not None:
                    coords.append(round(ac["altitude_ft"] * 0.3048, 1))
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": coords},
                        "properties": props,
                    }
                )
            trail = ac.get("trail") or []
            if len(trail) >= 2:
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[p[1], p[0]] for p in trail],
                        },
                        "properties": {
                            "feature_type": "trail",
                            "icao": ac["icao"],
                            "callsign": ac["callsign"],
                        },
                    }
                )
        fc = {
            "type": "FeatureCollection",
            "metadata": {
                "tracked_count": snap["tracked_count"],
                "with_position": snap["with_position"],
                "home_lat": snap["home_lat"],
                "home_lon": snap["home_lon"],
            },
            "features": features,
        }
        return json.dumps(fc, indent=2)


# Alias for callers importing AdsbTracker
AdsbTracker = AdsbDecoder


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
    squawk: str = "1200"
    tc: int = 4
    category: int = 3


class DemoAdsbTraffic:
    """Generates live moving CRC-valid 1090 MHz Mode-S DF17/DF5 RF bursts for unplugged --demo mode."""

    def __init__(self, center_lat: float = 36.85, center_lon: float = -121.75) -> None:
        self._t_last = time.monotonic()
        self._tick = 0
        self._flights = [
            _DemoFlight("A5F1C2", "UAL482", center_lat + 0.22, center_lon - 0.35, 34000, 462.0, 138.0, 0, "2341", 4, 3),
            _DemoFlight("A19B44", "SWA1904", center_lat - 0.18, center_lon + 0.28, 28500, 438.0, 315.0, -1200, "4215", 4, 3),
            _DemoFlight("A84E10", "DAL88", center_lat + 0.40, center_lon + 0.15, 37000, 485.0, 210.0, 0, "1522", 4, 5),
            _DemoFlight("A12345", "N172SP", center_lat - 0.08, center_lon - 0.12, 4500, 112.0, 62.0, 500, "1200", 4, 1),
            _DemoFlight("AC9012", "FDX310", center_lat - 0.36, center_lon - 0.22, 22000, 395.0, 42.0, 1400, "3104", 4, 5),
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

            # Emit ident, even/odd CPR position, velocity, and DF5 squawk round-robin
            phase = (self._tick + idx) % 5
            if phase == 0:
                frames.append(encode_df17_ident(fl.icao, fl.callsign, tc=fl.tc, category=fl.category))
            elif phase == 1:
                frames.append(encode_df17_position(fl.icao, fl.lat, fl.lon, fl.alt_ft, odd=False))
            elif phase == 2:
                frames.append(encode_df17_position(fl.icao, fl.lat, fl.lon, fl.alt_ft, odd=True))
            elif phase == 3:
                frames.append(encode_df17_velocity(fl.icao, fl.speed_kt, fl.heading_deg, fl.vrate_fpm))
            else:
                frames.append(encode_df5_squawk(fl.icao, fl.squawk))

        return synthesize_adsb_iq(frames, n_samples=n_samples)

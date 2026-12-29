"""Built-in radio bands, named channel directories, and Quick-Tune input parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Optional


class DemodMode(str, Enum):
    WFM = "WFM"
    NFM = "NFM"
    AM = "AM"
    USB = "USB"
    LSB = "LSB"
    CW = "CW"


DEFAULT_BANDWIDTH_HZ: dict[DemodMode, int] = {
    DemodMode.WFM: 200_000,
    DemodMode.NFM: 12_500,
    DemodMode.AM: 10_000,
    DemodMode.USB: 2_800,
    DemodMode.LSB: 2_800,
    DemodMode.CW: 800,
}


@dataclass(frozen=True)
class Channel:
    code: str
    name: str
    freq_hz: int
    mode: DemodMode
    bandwidth_hz: int
    band_id: str
    number: Optional[str] = None  # normalized channel number e.g. "16", "22A", "1"


@dataclass(frozen=True)
class Band:
    id: str
    name: str
    short_label: str
    start_hz: int
    end_hz: int
    default_mode: DemodMode
    step_hz: int
    bandwidth_hz: int
    channels: tuple[Channel, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class TuneTarget:
    freq_hz: int
    mode: Optional[DemodMode] = None
    bandwidth_hz: Optional[int] = None
    band_id: Optional[str] = None
    channel: Optional[Channel] = None
    label: str = ""


from sdrad.international import (
    REGIONS_BY_ID,
    au_uhf_cb_channels,
    cn409_channels,
    freenet_channels,
    get_region,
    korea_frs_channels,
    pmr446_channels,
    tokushou_channels,
    uk_cb_channels,
)


def _build_fm_channels(start_hz: int = 87_900_000, end_hz: int = 107_900_000, step_hz: int = 200_000) -> tuple[Channel, ...]:
    channels: list[Channel] = []
    freq = start_hz
    while freq <= end_hz:
        mhz_str = f"{freq / 1e6:.1f}"
        channels.append(
            Channel(
                code=f"FM {mhz_str}",
                name=f"FM {mhz_str} MHz Broadcast",
                freq_hz=freq,
                mode=DemodMode.WFM,
                bandwidth_hz=200_000,
                band_id="fm",
                number=mhz_str,
            )
        )
        freq += step_hz
    return tuple(channels)


def _build_sat_channels() -> tuple[Channel, ...]:
    defs = [
        ("ISS", 145_800_000, "ISS Voice & SSTV Downlink", DemodMode.NFM, 15_000),
        ("ISS-APRS", 145_825_000, "ISS APRS Packet (1200 baud)", DemodMode.NFM, 15_000),
        ("ISS-UHF", 437_800_000, "ISS Cross-Band Repeater", DemodMode.NFM, 15_000),
        ("APT-1", 137_100_000, "NOAA Weather Sat APT", DemodMode.NFM, 34_000),
        ("APT-2", 137_620_000, "NOAA Weather Sat APT-2", DemodMode.NFM, 34_000),
        ("METEOR", 137_912_500, "METEOR LRPT Weather Sat", DemodMode.NFM, 34_000),
        ("SONDE", 403_000_000, "Radiosonde Weather Balloon", DemodMode.NFM, 15_000),
    ]
    return tuple(
        Channel(code=c, name=n, freq_hz=f, mode=m, bandwidth_hz=bw, band_id="sat", number=c.lower())
        for c, f, n, m, bw in defs
    )


def _build_hf_channels() -> tuple[Channel, ...]:
    defs = [
        ("10m CALL", 28_400_000, "10m Worldwide Ham Calling (USB)", DemodMode.USB, 2_800),
        ("10m FT8", 28_074_000, "10m Worldwide FT8 Digital", DemodMode.USB, 2_800),
        ("11m DX", 27_555_000, "11m Intl Freeband DX Calling", DemodMode.USB, 2_800),
        ("WWV 2.5", 2_500_000, "WWV / WWVH / BPM Time Signal", DemodMode.AM, 8_000),
        ("WWV 5", 5_000_000, "WWV / WWVH / BPM Time Signal", DemodMode.AM, 8_000),
        ("WWV 10", 10_000_000, "WWV / WWVH / BPM Time Signal", DemodMode.AM, 8_000),
        ("WWV 15", 15_000_000, "WWV / WWVH / BPM Time Signal", DemodMode.AM, 8_000),
        ("WWV 20", 20_000_000, "WWV / WWVH / BPM Time Signal", DemodMode.AM, 8_000),
        ("CHU 3.33", 3_330_000, "CHU Canada Time Signal", DemodMode.AM, 8_000),
        ("CHU 7.85", 7_850_000, "CHU Canada Time Signal", DemodMode.AM, 8_000),
        ("CHU 14.67", 14_670_000, "CHU Canada Time Signal", DemodMode.AM, 8_000),
        ("MAR 2182", 2_182_000, "HF Marine Distress (2182 kHz)", DemodMode.USB, 2_800),
        ("VOL 5.5", 5_505_000, "Shannon VOLMET (North Atlantic)", DemodMode.USB, 2_800),
        ("VOL 6.6", 6_604_000, "New York VOLMET (Atlantic)", DemodMode.USB, 2_800),
        ("VOL 8.9", 8_957_000, "Shannon VOLMET (North Atlantic)", DemodMode.USB, 2_800),
        ("HFGCS", 11_175_000, "HFGCS Global Aero Voice", DemodMode.USB, 2_800),
        ("40m FT8", 7_074_000, "40m Worldwide Ham FT8", DemodMode.USB, 2_800),
        ("40m SSB", 7_185_000, "40m Ham Voice (LSB)", DemodMode.LSB, 2_800),
        ("20m FT8", 14_074_000, "20m Worldwide Ham FT8", DemodMode.USB, 2_800),
        ("20m CALL", 14_200_000, "20m Worldwide DX Calling", DemodMode.USB, 2_800),
        ("20m MM", 14_300_000, "20m Maritime Mobile Net", DemodMode.USB, 2_800),
    ]
    return tuple(
        Channel(code=c, name=n, freq_hz=f, mode=m, bandwidth_hz=bw, band_id="hf", number=c.lower().replace(" ", ""))
        for c, f, n, m, bw in defs
    )


def _build_wx_channels() -> tuple[Channel, ...]:
    wx_defs = [
        ("1", 162_550_000, "NOAA Weather 1"),
        ("2", 162_400_000, "NOAA Weather 2"),
        ("3", 162_475_000, "NOAA Weather 3"),
        ("4", 162_425_000, "NOAA Weather 4"),
        ("5", 162_450_000, "NOAA Weather 5"),
        ("6", 162_500_000, "NOAA Weather 6"),
        ("7", 162_525_000, "NOAA Weather 7"),
    ]
    return tuple(
        Channel(
            code=f"WX {num}",
            name=desc,
            freq_hz=freq,
            mode=DemodMode.NFM,
            bandwidth_hz=15_000,
            band_id="wx",
            number=num,
        )
        for num, freq, desc in wx_defs
    )


def _build_air_channels() -> tuple[Channel, ...]:
    air_defs = [
        ("GUARD", 121_500_000, "Aviation Emergency / Guard"),
        ("A2A-1", 122_750_000, "Air-to-Air Fixed Wing"),
        ("UNICOM", 122_800_000, "Unicom / CTAF Common"),
        ("MULTICOM", 122_900_000, "Multicom / Air-to-Air"),
        ("HELI", 123_025_000, "Helicopter Air-to-Air"),
        ("A2A-2", 123_450_000, "Air-to-Air Chatter"),
        ("ATIS-LO", 118_000_000, "Airband Tower Start"),
        ("APPR", 124_000_000, "Approach / Departure"),
    ]
    return tuple(
        Channel(
            code=code,
            name=desc,
            freq_hz=freq,
            mode=DemodMode.AM,
            bandwidth_hz=10_000,
            band_id="air",
            number=code.lower(),
        )
        for code, freq, desc in air_defs
    )


def _build_walkie_channels() -> tuple[Channel, ...]:
    frs_freqs = [
        # FRS / GMRS 1-7
        (1, 462_562_500, "FRS/GMRS Ch 1"),
        (2, 462_587_500, "FRS/GMRS Ch 2"),
        (3, 462_612_500, "FRS/GMRS Ch 3"),
        (4, 462_637_500, "FRS/GMRS Ch 4"),
        (5, 462_662_500, "FRS/GMRS Ch 5"),
        (6, 462_687_500, "FRS/GMRS Ch 6"),
        (7, 462_712_500, "FRS/GMRS Ch 7"),
        # FRS 8-14 (low-power simplex)
        (8, 467_562_500, "FRS Ch 8"),
        (9, 467_587_500, "FRS Ch 9"),
        (10, 467_612_500, "FRS Ch 10"),
        (11, 467_637_500, "FRS Ch 11"),
        (12, 467_662_500, "FRS Ch 12"),
        (13, 467_687_500, "FRS Ch 13"),
        (14, 467_712_500, "FRS Ch 14"),
        # FRS / GMRS 15-22
        (15, 462_550_000, "FRS/GMRS Ch 15"),
        (16, 462_575_000, "FRS/GMRS Ch 16"),
        (17, 462_600_000, "FRS/GMRS Ch 17"),
        (18, 462_625_000, "FRS/GMRS Ch 18"),
        (19, 462_650_000, "FRS/GMRS Ch 19"),
        (20, 462_675_000, "FRS/GMRS Ch 20 (Calling)"),
        (21, 462_700_000, "FRS/GMRS Ch 21"),
        (22, 462_725_000, "FRS/GMRS Ch 22"),
    ]
    murs_freqs = [
        (1, 151_820_000, "MURS Ch 1 (VHF Walkie)"),
        (2, 151_880_000, "MURS Ch 2 (VHF Walkie)"),
        (3, 151_940_000, "MURS Ch 3 (VHF Walkie)"),
        (4, 154_570_000, "MURS Ch 4 (Blue Dot)"),
        (5, 154_600_000, "MURS Ch 5 (Green Dot)"),
    ]
    channels: list[Channel] = [
        Channel(
            code=f"Ch {num}",
            name=desc,
            freq_hz=freq,
            mode=DemodMode.NFM,
            bandwidth_hz=12_500,
            band_id="walkie",
            number=str(num),
        )
        for num, freq, desc in frs_freqs
    ]
    for num, freq, desc in murs_freqs:
        channels.append(
            Channel(
                code=f"MURS {num}",
                name=desc,
                freq_hz=freq,
                mode=DemodMode.NFM,
                bandwidth_hz=12_500,
                band_id="walkie",
                number=f"murs{num}",
            )
        )
    return tuple(channels)


def _build_marine_channels() -> tuple[Channel, ...]:
    marine_defs = [
        ("06", 156_300_000, "Intership Safety"),
        ("08", 156_400_000, "Commercial Intership"),
        ("09", 156_450_000, "Boater Calling"),
        ("10", 156_500_000, "Commercial Working"),
        ("11", 156_550_000, "Vessel Traffic"),
        ("12", 156_600_000, "Port Operations"),
        ("13", 156_650_000, "Bridge-to-Bridge Navigation"),
        ("14", 156_700_000, "Port Operations"),
        ("16", 156_800_000, "Distress, Safety & Calling"),
        ("17", 156_850_000, "State Control"),
        ("22A", 157_100_000, "USCG Coast Guard Liaison"),
        ("68", 156_425_000, "Non-Commercial Working"),
        ("69", 156_475_000, "Non-Commercial Working"),
        ("71", 156_575_000, "Non-Commercial Working"),
        ("72", 156_625_000, "Non-Commercial Intership"),
        ("73", 156_675_000, "Port Operations"),
        ("77", 156_875_000, "Port Operations Intership"),
        ("78A", 156_925_000, "Non-Commercial Working"),
    ]
    return tuple(
        Channel(
            code=f"Ch {num}",
            name=f"Marine Ch {num} — {desc}",
            freq_hz=freq,
            mode=DemodMode.NFM,
            bandwidth_hz=15_000,
            band_id="marine",
            number=num.lstrip("0") or "0",
        )
        for num, freq, desc in marine_defs
    )


def _build_ham2m_channels() -> tuple[Channel, ...]:
    defs = [
        ("CALL", 146_520_000, "2m National Simplex Calling", DemodMode.NFM, 12_500),
        ("SIMP-1", 146_550_000, "2m Simplex", DemodMode.NFM, 12_500),
        ("SIMP-2", 146_580_000, "2m Simplex", DemodMode.NFM, 12_500),
        ("ISS", 145_800_000, "ISS Voice Downlink", DemodMode.NFM, 15_000),
        ("SSB", 144_200_000, "2m SSB Calling", DemodMode.USB, 2_800),
        ("APRS", 144_390_000, "APRS Packet (North America)", DemodMode.NFM, 12_500),
    ]
    return tuple(
        Channel(
            code=code,
            name=desc,
            freq_hz=freq,
            mode=mode,
            bandwidth_hz=bw,
            band_id="ham2m",
            number=code.lower(),
        )
        for code, freq, desc, mode, bw in defs
    )


def _build_ham70cm_channels() -> tuple[Channel, ...]:
    defs = [
        ("CALL", 446_000_000, "70cm National Simplex Calling", DemodMode.NFM, 12_500),
        ("SIMP-1", 445_925_000, "70cm Simplex", DemodMode.NFM, 12_500),
        ("SIMP-2", 446_050_000, "70cm Simplex", DemodMode.NFM, 12_500),
        ("SSB", 432_100_000, "70cm SSB Calling", DemodMode.USB, 2_800),
    ]
    return tuple(
        Channel(
            code=code,
            name=desc,
            freq_hz=freq,
            mode=mode,
            bandwidth_hz=bw,
            band_id="ham70cm",
            number=code.lower(),
        )
        for code, freq, desc, mode, bw in defs
    )


def _build_rail_channels() -> tuple[Channel, ...]:
    channels: list[Channel] = []
    for ch in range(7, 98):
        freq = 160_110_000 + ch * 15_000
        channels.append(
            Channel(
                code=f"AAR {ch:02d}",
                name=f"Railroad AAR Channel {ch:02d}",
                freq_hz=freq,
                mode=DemodMode.NFM,
                bandwidth_hz=12_500,
                band_id="rail",
                number=str(ch),
            )
        )
    return tuple(channels)


def _build_cb_channels() -> tuple[Channel, ...]:
    # Exact FCC 40-channel Citizens Band frequency table (26.965 - 27.405 MHz)
    cb_freqs_khz = [
        26965, 26975, 26985, 27005, 27015, 27025, 27035, 27055, 27065, 27075,
        27085, 27105, 27115, 27125, 27135, 27155, 27165, 27175, 27185, 27205,
        27215, 27225, 27255, 27235, 27245, 27265, 27275, 27285, 27295, 27305,
        27315, 27325, 27335, 27345, 27355, 27365, 27375, 27385, 27395, 27405,
    ]
    special = {
        9: "Emergency & Traveler Assistance",
        19: "Highway / Trucker Chatter",
    }
    channels: list[Channel] = []
    for idx, khz in enumerate(cb_freqs_khz, start=1):
        suffix = f" — {special[idx]}" if idx in special else ""
        channels.append(
            Channel(
                code=f"CB {idx}",
                name=f"CB Channel {idx}{suffix}",
                freq_hz=khz * 1_000,
                mode=DemodMode.AM,
                bandwidth_hz=8_000,
                band_id="cb",
                number=str(idx),
            )
        )
    return tuple(channels)


def _build_regional_walkie_channels(region_id: str) -> tuple[Channel, ...]:
    if region_id == "europe":
        ch_list = [
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in pmr446_channels()
        ]
        ch_list.extend(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in freenet_channels()
        )
        return tuple(ch_list)
    if region_id == "japan":
        return tuple(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in tokushou_channels()
        )
    if region_id == "au_nz":
        return tuple(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in au_uhf_cb_channels()
        )
    if region_id == "asia":
        ch_list = [
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in cn409_channels()
        ]
        ch_list.extend(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=num)
            for c, n, f, num in korea_frs_channels()
        )
        ch_list.extend(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=f"pmr{num}")
            for c, n, f, num in pmr446_channels()[:8]
        )
        return tuple(ch_list)
    if region_id == "global":
        ch_list = list(_build_walkie_channels())
        ch_list.extend(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=f"pmr{num}")
            for c, n, f, num in pmr446_channels()
        )
        ch_list.extend(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="walkie", number=f"uhf{num}")
            for c, n, f, num in au_uhf_cb_channels()
        )
        return tuple(ch_list)
    return _build_walkie_channels()


def _build_regional_wx_channels(region_id: str) -> tuple[Channel, ...]:
    if region_id == "americas":
        return _build_wx_channels()
    if region_id == "europe":
        defs = [
            ("LON-N", "London VOLMET North", 126_600_000, DemodMode.AM, 10_000),
            ("LON-S", "London VOLMET South", 128_600_000, DemodMode.AM, 10_000),
            ("PAR", "Paris VOLMET", 125_725_000, DemodMode.AM, 10_000),
            ("FRA", "Frankfurt VOLMET", 127_600_000, DemodMode.AM, 10_000),
            ("AMS", "Amsterdam VOLMET", 126_200_000, DemodMode.AM, 10_000),
            ("MAR-67", "Marine Ch 67 UK Safety WX", 156_375_000, DemodMode.NFM, 15_000),
        ]
        return tuple(Channel(c, n, f, m, bw, "wx", c.lower()) for c, n, f, m, bw in defs)
    if region_id == "japan":
        defs = [
            ("HND", "Tokyo Haneda ATIS", 128_800_000, DemodMode.AM, 10_000),
            ("NRT", "Tokyo Narita ATIS", 128_250_000, DemodMode.AM, 10_000),
            ("MARTIS", "Tokyo MARTIS Marine WX", 166_550_000, DemodMode.NFM, 15_000),
        ]
        return tuple(Channel(c, n, f, m, bw, "wx", c.lower()) for c, n, f, m, bw in defs)
    if region_id == "au_nz":
        defs = [
            ("MAR-67", "AU/NZ Marine Ch 67 Weather/Safety", 156_375_000, DemodMode.NFM, 15_000),
            ("MAR-73", "AU VMR / Coast Guard Ch 73", 156_675_000, DemodMode.NFM, 15_000),
            ("SYD-ATIS", "Sydney Airport ATIS", 126_250_000, DemodMode.AM, 10_000),
        ]
        return tuple(Channel(c, n, f, m, bw, "wx", c.lower()) for c, n, f, m, bw in defs)
    # global / latam / asia combine NOAA + key VOLMET
    return _build_wx_channels() + (
        Channel("LON-N", "London VOLMET North", 126_600_000, DemodMode.AM, 10_000, "wx", "lon-n"),
        Channel("PAR", "Paris VOLMET", 125_725_000, DemodMode.AM, 10_000, "wx", "par"),
        Channel("FRA", "Frankfurt VOLMET", 127_600_000, DemodMode.AM, 10_000, "wx", "fra"),
    )


def _build_regional_cb_channels(region_id: str) -> tuple[Channel, ...]:
    if region_id == "europe":
        uk = [
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="cb", number=num)
            for c, n, f, num in uk_cb_channels()
        ]
        return tuple(uk) + _build_cb_channels()
    if region_id == "au_nz":
        return tuple(
            Channel(code=c, name=n, freq_hz=f, mode=DemodMode.NFM, bandwidth_hz=12_500, band_id="cb", number=num)
            for c, n, f, num in au_uhf_cb_channels()
        )
    return _build_cb_channels()


def get_bands_for_region(region_id: str = "americas") -> tuple[Band, ...]:
    """Build the region-adapted band strip while keeping IDs consistent."""
    rid = region_id if region_id in REGIONS_BY_ID else "americas"
    reg = get_region(rid)

    fm_ch = _build_fm_channels(reg.fm_start_hz, reg.fm_end_hz, reg.fm_step_hz)
    wx_ch = _build_regional_wx_channels(rid)
    wx_start = min(c.freq_hz for c in wx_ch)
    wx_end = max(c.freq_hz for c in wx_ch)
    walkie_ch = _build_regional_walkie_channels(rid)
    w_start = min(c.freq_hz for c in walkie_ch)
    w_end = max(c.freq_hz for c in walkie_ch)
    cb_ch = _build_regional_cb_channels(rid)
    cb_start = min(c.freq_hz for c in cb_ch)
    cb_end = max(c.freq_hz for c in cb_ch)

    if rid == "europe":
        ham2m_ch = (
            Channel("CALL", "EU 2m FM Calling (R1)", 145_500_000, DemodMode.NFM, 12_500, "ham2m", "call"),
            Channel("APRS", "EU 2m APRS", 144_800_000, DemodMode.NFM, 12_500, "ham2m", "aprs"),
            Channel("SSB", "EU 2m SSB Calling", 144_300_000, DemodMode.USB, 2_800, "ham2m", "ssb"),
            Channel("ISS", "ISS Voice Downlink", 145_800_000, DemodMode.NFM, 15_000, "ham2m", "iss"),
        )
        ham70_ch = (
            Channel("CALL", "EU 70cm FM Calling (R1)", 433_500_000, DemodMode.NFM, 12_500, "ham70cm", "call"),
            Channel("SSB", "EU 70cm SSB Calling", 432_200_000, DemodMode.USB, 2_800, "ham70cm", "ssb"),
            Channel("ISS", "ISS Cross-Band Repeater", 437_800_000, DemodMode.NFM, 15_000, "ham70cm", "iss"),
        )
    elif rid == "japan":
        ham2m_ch = (
            Channel("CALL", "JARL 2m FM Calling", 145_000_000, DemodMode.NFM, 12_500, "ham2m", "call"),
            Channel("APRS", "Japan 2m APRS", 144_660_000, DemodMode.NFM, 12_500, "ham2m", "aprs"),
            Channel("ISS", "ISS Voice Downlink", 145_800_000, DemodMode.NFM, 15_000, "ham2m", "iss"),
        )
        ham70_ch = (
            Channel("CALL", "JARL 70cm FM Calling", 433_000_000, DemodMode.NFM, 12_500, "ham70cm", "call"),
            Channel("ISS", "ISS Cross-Band Repeater", 437_800_000, DemodMode.NFM, 15_000, "ham70cm", "iss"),
        )
    elif rid == "au_nz":
        ham2m_ch = (
            Channel("CALL", "VK/ZL 2m FM Calling", 146_500_000, DemodMode.NFM, 12_500, "ham2m", "call"),
            Channel("APRS", "Australia 2m APRS", 145_175_000, DemodMode.NFM, 12_500, "ham2m", "aprs"),
            Channel("ISS", "ISS Voice Downlink", 145_800_000, DemodMode.NFM, 15_000, "ham2m", "iss"),
        )
        ham70_ch = (
            Channel("CALL", "VK 70cm FM Calling", 439_000_000, DemodMode.NFM, 12_500, "ham70cm", "call"),
            Channel("ISS", "ISS Cross-Band Repeater", 437_800_000, DemodMode.NFM, 15_000, "ham70cm", "iss"),
        )
    elif rid == "asia":
        ham2m_ch = (
            Channel("CALL", "Region 3 2m FM Calling", 145_000_000, DemodMode.NFM, 12_500, "ham2m", "call"),
            Channel("SIMP", "Region 3 2m Simplex", 145_500_000, DemodMode.NFM, 12_500, "ham2m", "simp"),
            Channel("ISS", "ISS Voice Downlink", 145_800_000, DemodMode.NFM, 15_000, "ham2m", "iss"),
        )
        ham70_ch = (
            Channel("CALL", "Region 3 70cm FM Calling", 433_000_000, DemodMode.NFM, 12_500, "ham70cm", "call"),
            Channel("SG/MY", "Singapore / MY 70cm", 438_500_000, DemodMode.NFM, 12_500, "ham70cm", "sg"),
        )
    else:
        ham2m_ch = _build_ham2m_channels()
        ham70_ch = _build_ham70cm_channels()

    return (
        Band("fm", f"FM Radio ({reg.short_label})", "FM Radio", reg.fm_start_hz, reg.fm_end_hz, DemodMode.WFM, reg.fm_step_hz, 200_000, fm_ch),
        Band("wx", reg.wx_label, "Weather", wx_start, wx_end, wx_ch[0].mode, 25_000, wx_ch[0].bandwidth_hz, wx_ch),
        Band("air", "Airband ATC", "Airband", 118_000_000, 136_975_000, DemodMode.AM, 25_000, 10_000, _build_air_channels()),
        Band("walkie", f"Walkie-Talkie ({reg.walkie_label})", "Walkie-Talkie", w_start, w_end, DemodMode.NFM, 12_500, 12_500, walkie_ch),
        Band("marine", "Marine VHF", "Marine", 156_050_000, 157_425_000, DemodMode.NFM, 25_000, 15_000, _build_marine_channels()),
        Band("ham2m", "Ham 2m", "Ham 2m", 144_000_000, 148_000_000, DemodMode.NFM, 15_000, 12_500, ham2m_ch),
        Band("ham70cm", "Ham 70cm", "Ham 70cm", 420_000_000, 450_000_000, DemodMode.NFM, 25_000, 12_500, ham70_ch),
        Band("rail", "Railroad AAR", "Rail", 160_215_000, 161_565_000, DemodMode.NFM, 15_000, 12_500, _build_rail_channels()),
        Band("cb", reg.cb_label, "CB", cb_start, cb_end, cb_ch[0].mode, 10_000, cb_ch[0].bandwidth_hz, cb_ch),
        Band("sat", "Space & Satellites", "Space/Sat", 137_000_000, 440_000_000, DemodMode.NFM, 15_000, 15_000, _build_sat_channels()),
        Band("hf", "HF / Shortwave & Time", "HF/SW", 100_000, 30_000_000, DemodMode.USB, 5_000, 2_800, _build_hf_channels()),
        Band("free", "All / Free Tune", "Free Tune", 100_000, 6_000_000_000, DemodMode.NFM, 25_000, 12_500, ()),
    )


BANDS: tuple[Band, ...] = get_bands_for_region("americas")

BANDS_BY_ID: dict[str, Band] = {b.id: b for b in BANDS}

_BAND_ALIASES: dict[str, str] = {
    "fm": "fm",
    "wx": "wx",
    "noaa": "wx",
    "weather": "wx",
    "air": "air",
    "atc": "air",
    "walkie": "walkie",
    "frs": "walkie",
    "gmrs": "walkie",
    "murs": "walkie",
    "marine": "marine",
    "mar": "marine",
    "vhf": "marine",
    "ham2m": "ham2m",
    "2m": "ham2m",
    "ham70cm": "ham70cm",
    "70cm": "ham70cm",
    "rail": "rail",
    "aar": "rail",
    "train": "rail",
    "cb": "cb",
    "sat": "sat",
    "hf": "hf",
    "sw": "hf",
    "free": "free",
}


def get_band(band_id: str, region_id: str = "americas") -> Band:
    if region_id == "americas":
        return BANDS_BY_ID.get(band_id, BANDS_BY_ID["fm"])
    bands = {b.id: b for b in get_bands_for_region(region_id)}
    return bands.get(band_id, bands["fm"])


def infer_mode_for_freq(freq_hz: int) -> DemodMode:
    """Return the natural demodulation mode for a given RF frequency."""
    if 87_500_000 <= freq_hz <= 108_000_000:
        return DemodMode.WFM
    if 108_000_000 < freq_hz <= 137_000_000:
        return DemodMode.AM
    if 26_900_000 <= freq_hz <= 27_500_000:
        return DemodMode.AM
    if 144_000_000 <= freq_hz <= 144_300_000:
        return DemodMode.USB
    return DemodMode.NFM


def find_channel_for_freq(
    freq_hz: int,
    preferred_band_id: Optional[str] = None,
    tolerance_hz: int = 2_500,
) -> Optional[Channel]:
    """Find a named channel matching `freq_hz` within `tolerance_hz`."""
    search_order: list[Band] = []
    if preferred_band_id and preferred_band_id in BANDS_BY_ID:
        search_order.append(BANDS_BY_ID[preferred_band_id])
    for band in BANDS:
        if band not in search_order:
            search_order.append(band)

    best: Optional[Channel] = None
    best_diff = tolerance_hz + 1
    for band in search_order:
        for ch in band.channels:
            diff = abs(ch.freq_hz - freq_hz)
            if diff <= tolerance_hz and diff < best_diff:
                best = ch
                best_diff = diff
        if best is not None and band.id == preferred_band_id:
            return best
    return best


def find_band_for_freq(freq_hz: int) -> Band:
    """Return the most specific Band containing `freq_hz`, or `free`."""
    for band in BANDS:
        if band.id == "free":
            continue
        if band.start_hz <= freq_hz <= band.end_hz:
            return band
    # Check MURS channels stored under walkie
    for ch in BANDS_BY_ID["walkie"].channels:
        if abs(ch.freq_hz - freq_hz) <= 5_000:
            return BANDS_BY_ID["walkie"]
    return BANDS_BY_ID["free"]


def _match_channel_in_band(band: Band, token: str, is_murs: bool = False) -> Optional[Channel]:
    norm = token.strip().lower().lstrip("0") or "0"
    if is_murs:
        murs_key = f"murs{norm}"
        for ch in band.channels:
            if ch.number == murs_key:
                return ch
        return None
    for ch in band.channels:
        if ch.number is not None:
            ch_num = ch.number.lower().lstrip("0") or "0"
            if ch_num == norm:
                return ch
        if ch.code.lower() == token.strip().lower():
            return ch
    return None


def parse_quick_tune(query: str, active_band_id: str = "fm", region_id: str = "americas") -> Optional[TuneTarget]:
    """Parse a user-entered frequency or channel string into a TuneTarget.

    Supported examples (US & International):
      - "99.5" / "101.5 mhz" / "162.550" -> MHz
      - "146520 khz" / "7200" -> kHz
      - "1.09 ghz" -> GHz
      - "ch 16" / "channel 16" / "#16" -> resolves in active_band_id first, then all bands
      - "wx 1" / "noaa 1" / "marine 16" / "frs 7" / "murs 3" / "cb 19" / "aar 42"
      - "pmr 8" (EU PMR446) / "freenet 1" (DE) / "ukcb 19" (UK FM CB)
      - "uhfcb 40" / "uhf 11" (AU/NZ UHF CB 80ch) / "tokushou l1" (JP) / "cn409 1" (Asia)
      - "wwv 10" / "iss" / "10m"
    """
    text = query.strip()
    if not text:
        return None

    low = text.lower()

    # 0. International direct shortcuts
    if low == "iss":
        return TuneTarget(145_800_000, DemodMode.NFM, 15_000, "sat", None, "ISS Voice & SSTV Downlink")
    if low in ("10m", "10mcall"):
        return TuneTarget(28_400_000, DemodMode.USB, 2_800, "hf", None, "10m Worldwide Ham Calling")
    if low in ("11m", "27555"):
        return TuneTarget(27_555_000, DemodMode.USB, 2_800, "hf", None, "11m Intl DX Calling")

    m_intl = re.match(r"^(pmr|pmr446|freenet|fn|ukcb|uhfcb|uhf|tokushou|toku|cn409|kfrs|wwv)\s*(?:ch(?:annel)?\.?\s*|#)?([a-z0-9.]+)$", low)
    if m_intl:
        ipref, iarg = m_intl.group(1), m_intl.group(2)
        if ipref in ("pmr", "pmr446"):
            for c, n, f, num in pmr446_channels():
                if num == iarg.lstrip("0"):
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref in ("freenet", "fn"):
            for c, n, f, num in freenet_channels():
                if num == f"fn{iarg.lstrip('0')}":
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref == "ukcb":
            for c, n, f, num in uk_cb_channels():
                if num == f"ukcb{iarg.lstrip('0')}":
                    return TuneTarget(f, DemodMode.NFM, 12_500, "cb", Channel(c, n, f, DemodMode.NFM, 12_500, "cb", num), n)
        elif ipref in ("uhfcb", "uhf"):
            for c, n, f, num in au_uhf_cb_channels():
                if num == iarg.lstrip("0"):
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref in ("tokushou", "toku"):
            for c, n, f, num in tokushou_channels():
                if num == iarg or c.lower() == iarg:
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref == "cn409":
            for c, n, f, num in cn409_channels():
                if num == f"cn{iarg.lstrip('0')}":
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref == "kfrs":
            for c, n, f, num in korea_frs_channels():
                if num == f"kfrs{iarg.lstrip('0')}":
                    return TuneTarget(f, DemodMode.NFM, 12_500, "walkie", Channel(c, n, f, DemodMode.NFM, 12_500, "walkie", num), n)
        elif ipref == "wwv":
            wwv_map = {"2.5": 2_500_000, "5": 5_000_000, "10": 10_000_000, "15": 15_000_000, "20": 20_000_000}
            if iarg in wwv_map:
                f = wwv_map[iarg]
                return TuneTarget(f, DemodMode.AM, 8_000, "hf", None, f"WWV / WWVH / BPM {iarg} MHz")

    # 1. Explicit band + channel prefix, e.g., "wx 1", "marine 16", "frs 5", "murs 3", "cb 19", "aar 42", "fm 101.5"
    m_pref = re.match(
        r"^(wx|noaa|weather|marine|mar|frs|gmrs|walkie|murs|cb|aar|rail|train|fm|air|atc|ham2m|2m|ham70cm|70cm)\s*(?:ch(?:annel)?\.?\s*|#)?([a-z0-9.]+)$",
        low,
    )
    if m_pref:
        prefix, arg = m_pref.group(1), m_pref.group(2)
        band_id = _BAND_ALIASES[prefix]
        band = BANDS_BY_ID[band_id]
        if prefix == "fm":
            try:
                freq_hz = int(round(float(arg) * 1_000_000))
                ch = find_channel_for_freq(freq_hz, preferred_band_id="fm")
                return TuneTarget(
                    freq_hz=freq_hz,
                    mode=DemodMode.WFM,
                    bandwidth_hz=200_000,
                    band_id="fm",
                    channel=ch,
                    label=ch.name if ch else f"FM {freq_hz / 1e6:.1f} MHz",
                )
            except ValueError:
                pass
        ch = _match_channel_in_band(band, arg, is_murs=(prefix == "murs"))
        if ch is not None:
            return TuneTarget(
                freq_hz=ch.freq_hz,
                mode=ch.mode,
                bandwidth_hz=ch.bandwidth_hz,
                band_id=ch.band_id,
                channel=ch,
                label=ch.name,
            )

    # 2. Generic channel query: "ch 16", "channel 16", "#16", "ch 22a"
    m_ch = re.match(r"^(?:ch(?:annel)?\.?\s*|#)\s*([0-9]+[a-z]?)$", low)
    if m_ch:
        ch_tok = m_ch.group(1)
        active_band = get_band(active_band_id, region_id=region_id)
        ch = _match_channel_in_band(active_band, ch_tok)
        if ch is not None:
            return TuneTarget(
                freq_hz=ch.freq_hz,
                mode=ch.mode,
                bandwidth_hz=ch.bandwidth_hz,
                band_id=ch.band_id,
                channel=ch,
                label=ch.name,
            )
        # Fallback search across numbered bands
        for fallback_id in ("marine", "walkie", "cb", "wx", "rail"):
            ch = _match_channel_in_band(BANDS_BY_ID[fallback_id], ch_tok)
            if ch is not None:
                return TuneTarget(
                    freq_hz=ch.freq_hz,
                    mode=ch.mode,
                    bandwidth_hz=ch.bandwidth_hz,
                    band_id=ch.band_id,
                    channel=ch,
                    label=ch.name,
                )
        return None

    # 3. Numeric frequency with optional unit
    m_freq = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(hz|khz|k|mhz|m|ghz|g)?$", low)
    if m_freq:
        val = float(m_freq.group(1))
        unit = m_freq.group(2)
        if unit in ("ghz", "g"):
            freq_hz = int(round(val * 1_000_000_000))
        elif unit in ("mhz", "m"):
            freq_hz = int(round(val * 1_000_000))
        elif unit in ("khz", "k"):
            freq_hz = int(round(val * 1_000))
        elif unit == "hz":
            freq_hz = int(round(val))
        else:
            # Smart unit inference when no unit is given
            if 0.1 <= val <= 1_764.0:
                freq_hz = int(round(val * 1_000_000))
            elif 1_800.0 <= val < 1_800_000.0:
                freq_hz = int(round(val * 1_000))
            else:
                freq_hz = int(round(val))

        if freq_hz < 100_000 or freq_hz > 6_000_000_000:
            return None

        ch = find_channel_for_freq(freq_hz, preferred_band_id=active_band_id)
        band = BANDS_BY_ID[ch.band_id] if ch else find_band_for_freq(freq_hz)
        mode = ch.mode if ch else infer_mode_for_freq(freq_hz)
        bw = ch.bandwidth_hz if ch else DEFAULT_BANDWIDTH_HZ[mode]
        label = ch.name if ch else f"{freq_hz / 1e6:.4f} MHz"
        return TuneTarget(
            freq_hz=freq_hz,
            mode=mode,
            bandwidth_hz=bw,
            band_id=band.id,
            channel=ch,
            label=label,
        )

    # 4. Substring search across named channels (e.g. "guard", "iss", "unicom")
    for band in BANDS:
        for ch in band.channels:
            if low in ch.code.lower() or low in ch.name.lower():
                return TuneTarget(
                    freq_hz=ch.freq_hz,
                    mode=ch.mode,
                    bandwidth_hz=ch.bandwidth_hz,
                    band_id=ch.band_id,
                    channel=ch,
                    label=ch.name,
                )

    return None


def format_freq_mhz(freq_hz: int) -> str:
    """Format frequency cleanly like a tabletop radio readout."""
    mhz = freq_hz / 1_000_000.0
    if freq_hz % 1_000 == 0:
        return f"{mhz:8.3f}".strip()
    return f"{mhz:9.4f}".strip()

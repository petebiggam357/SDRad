"""International region profiles, regional channel tables, and global radio preset catalog."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class WorldPreset:
    name: str
    freq_hz: int
    mode: str             # "WFM", "NFM", "AM", "USB", "LSB", "CW"
    bandwidth_hz: int
    band_id: str
    region_id: str        # "americas", "europe", "japan", "au_nz", "latam", "asia", "global"
    category: str         # "FM Broadcast", "Walkie-Talkie", "Aviation", "Marine", "Ham", "CB", "Weather", "Satellites", "HF & Time"
    notes: str = ""


@dataclass(frozen=True)
class RegionProfile:
    id: str
    name: str
    short_label: str
    deemphasis_us: int
    fm_start_hz: int
    fm_end_hz: int
    fm_step_hz: int
    walkie_label: str
    wx_label: str
    cb_label: str
    default_freq_hz: int


REGIONS: tuple[RegionProfile, ...] = (
    RegionProfile(
        id="americas",
        name="Americas (US / CA)",
        short_label="Americas",
        deemphasis_us=75,
        fm_start_hz=87_900_000,
        fm_end_hz=107_900_000,
        fm_step_hz=200_000,
        walkie_label="FRS/GMRS/MURS",
        wx_label="NOAA Weather",
        cb_label="FCC CB 40ch",
        default_freq_hz=99_500_000,
    ),
    RegionProfile(
        id="europe",
        name="Europe & UK",
        short_label="Europe / UK",
        deemphasis_us=50,
        fm_start_hz=87_500_000,
        fm_end_hz=108_000_000,
        fm_step_hz=100_000,
        walkie_label="PMR446 / Freenet",
        wx_label="VOLMET / Marine WX",
        cb_label="UK FM & CEPT CB",
        default_freq_hz=98_800_000,
    ),
    RegionProfile(
        id="japan",
        name="Japan (JP)",
        short_label="Japan",
        deemphasis_us=50,
        fm_start_hz=76_000_000,
        fm_end_hz=95_000_000,
        fm_step_hz=100_000,
        walkie_label="Tokushou 422 MHz",
        wx_label="ATIS / Martis WX",
        cb_label="CEPT / 11m",
        default_freq_hz=80_000_000,
    ),
    RegionProfile(
        id="au_nz",
        name="Australia & NZ",
        short_label="AU / NZ",
        deemphasis_us=50,
        fm_start_hz=87_500_000,
        fm_end_hz=108_000_000,
        fm_step_hz=100_000,
        walkie_label="UHF CB (80ch)",
        wx_label="VMR / Marine WX",
        cb_label="AU/NZ UHF CB 80ch",
        default_freq_hz=105_700_000,
    ),
    RegionProfile(
        id="latam",
        name="Latin America & Brazil",
        short_label="LATAM / BR",
        deemphasis_us=75,
        fm_start_hz=76_100_000,
        fm_end_hz=107_900_000,
        fm_step_hz=100_000,
        walkie_label="FRS / GMRS",
        wx_label="VOLMET / Marine WX",
        cb_label="PX / CB 40ch",
        default_freq_hz=99_500_000,
    ),
    RegionProfile(
        id="asia",
        name="Asia-Pacific",
        short_label="Asia-Pacific",
        deemphasis_us=50,
        fm_start_hz=87_500_000,
        fm_end_hz=108_000_000,
        fm_step_hz=100_000,
        walkie_label="409 / KR FRS / PMR",
        wx_label="VOLMET / Marine WX",
        cb_label="CEPT CB 40ch",
        default_freq_hz=97_500_000,
    ),
    RegionProfile(
        id="global",
        name="Global / All Regions",
        short_label="Global / All",
        deemphasis_us=50,
        fm_start_hz=76_000_000,
        fm_end_hz=108_000_000,
        fm_step_hz=100_000,
        walkie_label="PMR / FRS / UHF CB",
        wx_label="NOAA & VOLMET",
        cb_label="US / UK / AU CB",
        default_freq_hz=145_800_000,
    ),
)

REGIONS_BY_ID: dict[str, RegionProfile] = {r.id: r for r in REGIONS}


def get_region(region_id: str) -> RegionProfile:
    return REGIONS_BY_ID.get(region_id, REGIONS_BY_ID["americas"])


# --- Regional Channel Frequency Generators ---

def pmr446_channels() -> list[tuple[str, str, int, str]]:
    """European PMR446 license-free walkie-talkie channels 1–16 (446.00625–446.19375 MHz)."""
    notes = {
        1: "PMR446 Ch 1 — Calling / General",
        8: "PMR446 Ch 8 — Outdoor / Mountain Calling",
    }
    out: list[tuple[str, str, int, str]] = []
    for ch in range(1, 17):
        freq = 446_006_250 + (ch - 1) * 12_500
        name = notes.get(ch, f"PMR446 Ch {ch}")
        out.append((f"PMR {ch}", name, freq, str(ch)))
    return out


def freenet_channels() -> list[tuple[str, str, int, str]]:
    """German Freenet 149 MHz license-free channels 1–6."""
    freqs = [149_025_000, 149_037_500, 149_050_000, 149_087_500, 149_100_000, 149_112_500]
    return [(f"FN {i}", f"Freenet DE Ch {i}", f, f"fn{i}") for i, f in enumerate(freqs, start=1)]


def uk_cb_channels() -> list[tuple[str, str, int, str]]:
    """UK 40-Channel FM Citizens Band (27.60125–27.99125 MHz)."""
    notes = {9: "UK CB Ch 9 — Emergency", 19: "UK CB Ch 19 — Road / Calling"}
    out: list[tuple[str, str, int, str]] = []
    for ch in range(1, 41):
        freq = 27_601_250 + (ch - 1) * 10_000
        out.append((f"UKCB {ch}", notes.get(ch, f"UK CB Ch {ch} (FM)"), freq, f"ukcb{ch}"))
    return out


def tokushou_channels() -> list[tuple[str, str, int, str]]:
    """Japan Tokushou (特定小電力トランシーバー) 422 MHz simplex L1–L9 & B01–B11."""
    out: list[tuple[str, str, int, str]] = []
    for i in range(1, 10):
        freq = 422_050_000 + (i - 1) * 12_500
        out.append((f"L{i}", f"Japan Tokushou L{i} (422 MHz)", freq, f"l{i}"))
    for i in range(1, 12):
        freq = 422_175_000 + (i - 1) * 12_500
        out.append((f"B{i:02d}", f"Japan Tokushou B{i:02d} (422 MHz)", freq, f"b{i}"))
    return out


def au_uhf_cb_channels() -> list[tuple[str, str, int, str]]:
    """Exact ACMA / RSM Australia & New Zealand 80-channel UHF CB (476.425–477.4125 MHz)."""
    special = {
        5: "Emergency (Ch 5/35 Repeater)",
        10: "4WD Clubs & Convoys",
        11: "General Calling Channel",
        18: "Caravans & Campers",
        29: "Pacific / Bruce Highway",
        40: "Highway Truckies / Road",
    }
    out: list[tuple[str, str, int, str]] = []
    for ch in range(1, 81):
        if ch <= 40:
            freq = 476_425_000 + (ch - 1) * 25_000
        else:
            freq = 476_437_500 + (ch - 41) * 25_000
        label = f"UHF CB {ch} — {special[ch]}" if ch in special else f"AU/NZ UHF CB Ch {ch}"
        out.append((f"UHF {ch}", label, freq, str(ch)))
    return out


def cn409_channels() -> list[tuple[str, str, int, str]]:
    """Asia / China 409 MHz Public Walkie-Talkie channels 1–20."""
    return [
        (f"409-{ch}", f"Public Walkie 409 MHz Ch {ch}", 409_750_000 + (ch - 1) * 12_500, f"cn{ch}")
        for ch in range(1, 21)
    ]


def korea_frs_channels() -> list[tuple[str, str, int, str]]:
    """South Korea FRS 448/449 MHz walkie-talkie channels 1–25."""
    out: list[tuple[str, str, int, str]] = []
    for ch in range(1, 16):
        out.append((f"KFRS {ch}", f"Korea FRS Ch {ch}", 448_750_000 + (ch - 1) * 12_500, f"kfrs{ch}"))
    for i in range(10):
        ch = 16 + i
        out.append((f"KFRS {ch}", f"Korea FRS Ch {ch}", 449_150_000 + i * 12_500, f"kfrs{ch}"))
    return out


def _build_world_presets() -> tuple[WorldPreset, ...]:
    items: list[WorldPreset] = []

    def add(name: str, freq_hz: int, mode: str, bw: int, band_id: str, region_id: str, category: str, notes: str = "") -> None:
        items.append(WorldPreset(name, freq_hz, mode, bw, band_id, region_id, category, notes))

    # --- AMERICAS (US / CA) ---
    add("FM 99.5 Broadcast", 99_500_000, "WFM", 200_000, "fm", "americas", "FM Broadcast", "US/CA odd-tenth FM")
    add("NOAA WX 1 (162.550)", 162_550_000, "NFM", 15_000, "wx", "americas", "Weather", "Primary US/CA Weather")
    add("NOAA WX 2 (162.400)", 162_400_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("NOAA WX 3 (162.475)", 162_475_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("NOAA WX 4 (162.425)", 162_425_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("NOAA WX 5 (162.450)", 162_450_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("NOAA WX 6 (162.500)", 162_500_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("NOAA WX 7 (162.525)", 162_525_000, "NFM", 15_000, "wx", "americas", "Weather", "US/CA Weather")
    add("Airband Emergency Guard", 121_500_000, "AM", 10_000, "air", "americas", "Aviation", "Global VHF Distress")
    add("Air Unicom / CTAF", 122_800_000, "AM", 10_000, "air", "americas", "Aviation", "Non-towered airports")
    add("Air-to-Air Chatter", 123_450_000, "AM", 10_000, "air", "americas", "Aviation", "General pilot chat")
    add("FRS/GMRS Ch 1", 462_562_500, "NFM", 12_500, "walkie", "americas", "Walkie-Talkie", "US/CA Walkie")
    add("FRS/GMRS Ch 20 (Calling)", 462_675_000, "NFM", 12_500, "walkie", "americas", "Walkie-Talkie", "GMRS calling")
    add("MURS Ch 1 (VHF)", 151_820_000, "NFM", 12_500, "walkie", "americas", "Walkie-Talkie", "US license-free VHF")
    add("MURS Ch 4 (Blue Dot)", 154_570_000, "NFM", 12_500, "walkie", "americas", "Walkie-Talkie", "Retail / outdoor")
    add("Marine Ch 16 Distress", 156_800_000, "NFM", 15_000, "marine", "americas", "Marine", "USCG / Calling")
    add("Marine Ch 09 Boater", 156_450_000, "NFM", 15_000, "marine", "americas", "Marine", "US Boater calling")
    add("Marine Ch 22A USCG", 157_100_000, "NFM", 15_000, "marine", "americas", "Marine", "US Coast Guard alerts")
    add("2m US/CA Simplex Calling", 146_520_000, "NFM", 12_500, "ham2m", "americas", "Ham", "National 2m FM")
    add("2m APRS North America", 144_390_000, "NFM", 12_500, "ham2m", "americas", "Ham", "Packet telemetry")
    add("70cm US/CA Simplex Calling", 446_000_000, "NFM", 12_500, "ham70cm", "americas", "Ham", "National 70cm FM")
    add("CB Ch 9 Emergency", 27_065_000, "AM", 8_000, "cb", "americas", "CB", "Traveler emergency")
    add("CB Ch 19 Truckers", 27_185_000, "AM", 8_000, "cb", "americas", "CB", "Highway chatter")
    add("Railroad AAR 07", 160_215_000, "NFM", 12_500, "rail", "americas", "Rail", "North American rail")

    # --- EUROPE & UK ---
    add("BBC Radio 1 (UK Ref)", 98_800_000, "WFM", 200_000, "fm", "europe", "FM Broadcast", "50 µs de-emphasis")
    add("BBC Radio 4 (UK Ref)", 93_500_000, "WFM", 200_000, "fm", "europe", "FM Broadcast", "UK national FM")
    add("France Inter (Paris Ref)", 87_800_000, "WFM", 200_000, "fm", "europe", "FM Broadcast", "EU FM band")
    for code, name, freq, _ in pmr446_channels():
        add(name, freq, "NFM", 12_500, "walkie", "europe", "Walkie-Talkie", f"EU/UK {code}")
    for code, name, freq, _ in freenet_channels():
        add(name, freq, "NFM", 12_500, "walkie", "europe", "Walkie-Talkie", f"Germany {code}")
    add("UK CB Ch 9 Emergency (FM)", 27_681_250, "NFM", 12_500, "cb", "europe", "CB", "UK 27 MHz FM")
    add("UK CB Ch 19 Calling (FM)", 27_781_250, "NFM", 12_500, "cb", "europe", "CB", "UK truck/road calling")
    add("CEPT EU CB Ch 19", 27_185_000, "NFM", 10_000, "cb", "europe", "CB", "EU CEPT band")
    add("EU 2m FM Calling (R1)", 145_500_000, "NFM", 12_500, "ham2m", "europe", "Ham", "IARU Region 1")
    add("EU 2m APRS", 144_800_000, "NFM", 12_500, "ham2m", "europe", "Ham", "European APRS")
    add("EU 2m SSB Calling", 144_300_000, "USB", 2_800, "ham2m", "europe", "Ham", "Weak-signal SSB")
    add("EU 70cm FM Calling (R1)", 433_500_000, "NFM", 12_500, "ham70cm", "europe", "Ham", "IARU Region 1")
    add("EU 70cm SSB Calling", 432_200_000, "USB", 2_800, "ham70cm", "europe", "Ham", "Weak-signal SSB")
    add("London VOLMET North", 126_600_000, "AM", 10_000, "wx", "europe", "Weather", "UK aviation weather")
    add("London VOLMET South", 128_600_000, "AM", 10_000, "wx", "europe", "Weather", "UK aviation weather")
    add("Paris VOLMET", 125_725_000, "AM", 10_000, "wx", "europe", "Weather", "FR aviation weather")
    add("Frankfurt VOLMET", 127_600_000, "AM", 10_000, "wx", "europe", "Weather", "DE aviation weather")
    add("Amsterdam VOLMET", 126_200_000, "AM", 10_000, "wx", "europe", "Weather", "NL aviation weather")
    add("Marine Ch 67 UK Safety", 156_375_000, "NFM", 15_000, "marine", "europe", "Marine", "UK Coastguard small craft")
    add("Marine Ch 10 Inland ATIS", 156_500_000, "NFM", 15_000, "marine", "europe", "Marine", "EU waterways")

    # --- JAPAN ---
    add("TOKYO FM (80.0)", 80_000_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Japan FM band")
    add("J-WAVE Tokyo (81.3)", 81_300_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Tokyo metro")
    add("NHK-FM Tokyo (82.5)", 82_500_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "National public FM")
    add("TBS Radio Wide-FM (90.5)", 90_500_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Japan Wide-FM")
    add("Bunka Hoso Wide-FM (91.6)", 91_600_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Japan Wide-FM")
    add("Nippon Hoso Wide-FM (93.0)", 93_000_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Japan Wide-FM")
    add("FM COCOLO Osaka (76.5)", 76_500_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Low Japan FM")
    add("FM802 Osaka (80.2)", 80_200_000, "WFM", 200_000, "fm", "japan", "FM Broadcast", "Kansai metro")
    for code, name, freq, _ in tokushou_channels():
        add(name, freq, "NFM", 12_500, "walkie", "japan", "Walkie-Talkie", f"JP {code}")
    add("JARL 2m FM Calling", 145_000_000, "NFM", 12_500, "ham2m", "japan", "Ham", "Japan national 2m")
    add("Japan 2m APRS", 144_660_000, "NFM", 12_500, "ham2m", "japan", "Ham", "Japan APRS")
    add("JARL 70cm FM Calling", 433_000_000, "NFM", 12_500, "ham70cm", "japan", "Ham", "Japan national 70cm")
    add("Tokyo Haneda ATIS", 128_800_000, "AM", 10_000, "wx", "japan", "Aviation", "HND airport weather")
    add("JSDF Aviation Guard", 126_200_000, "AM", 10_000, "air", "japan", "Aviation", "Japan military/common")
    add("Tokyo MARTIS Marine WX", 166_550_000, "NFM", 15_000, "wx", "japan", "Marine", "Tokyo Bay marine info")

    # --- AUSTRALIA & NEW ZEALAND ---
    add("triple j Sydney (105.7)", 105_700_000, "WFM", 200_000, "fm", "au_nz", "FM Broadcast", "AU national FM")
    add("RNZ National (101.4)", 101_400_000, "WFM", 200_000, "fm", "au_nz", "FM Broadcast", "NZ national FM")
    for code, name, freq, _ in au_uhf_cb_channels():
        # Highlight key UHF CB channels + include Ch 1-40 cleanly
        if int(code.split()[-1]) <= 40 or int(code.split()[-1]) in (45, 50, 60, 70, 80):
            add(name, freq, "NFM", 12_500, "walkie", "au_nz", "Walkie-Talkie", f"ACMA/RSM {code}")
    add("AU CTAF Common Airband", 126_700_000, "AM", 10_000, "air", "au_nz", "Aviation", "Australia non-controlled")
    add("AU/NZ Marine Ch 67 Safety", 156_375_000, "NFM", 15_000, "marine", "au_nz", "Marine", "Weather & safety")
    add("AU Marine Ch 73 VMR", 156_675_000, "NFM", 15_000, "marine", "au_nz", "Marine", "Volunteer Marine Rescue")
    add("VK/ZL 2m FM Calling", 146_500_000, "NFM", 12_500, "ham2m", "au_nz", "Ham", "AU/NZ simplex")
    add("Australia 2m APRS", 145_175_000, "NFM", 12_500, "ham2m", "au_nz", "Ham", "VK APRS")
    add("VK 70cm FM Calling", 439_000_000, "NFM", 12_500, "ham70cm", "au_nz", "Ham", "AU 70cm simplex")

    # --- LATIN AMERICA & BRAZIL ---
    add("Extended FM Brazil (76.1)", 76_100_000, "WFM", 200_000, "fm", "latam", "FM Broadcast", "BR AM-to-FM migration")
    add("Brazil 2m APRS", 145_570_000, "NFM", 12_500, "ham2m", "latam", "Ham", "South America APRS")
    add("LATAM 2m FM Calling", 146_520_000, "NFM", 12_500, "ham2m", "latam", "Ham", "Region 2 simplex")
    add("LATAM In-Flight Chat", 126_900_000, "AM", 10_000, "air", "latam", "Aviation", "Regional air-to-air")
    add("Brazil PX Ch 19", 27_185_000, "AM", 8_000, "cb", "latam", "CB", "Highway chatter")
    add("11m Intl DX Calling", 27_555_000, "USB", 2_800, "cb", "latam", "CB", "Global freeband USB")

    # --- ASIA-PACIFIC ---
    for code, name, freq, _ in cn409_channels():
        if int(code.split("-")[1]) <= 10 or int(code.split("-")[1]) == 20:
            add(name, freq, "NFM", 12_500, "walkie", "asia", "Walkie-Talkie", f"CN/Asia {code}")
    for code, name, freq, _ in korea_frs_channels()[:8]:
        add(name, freq, "NFM", 12_500, "walkie", "asia", "Walkie-Talkie", f"KR {code}")
    add("Region 3 2m Calling", 145_000_000, "NFM", 12_500, "ham2m", "asia", "Ham", "Asia-Pacific simplex")
    add("Region 3 70cm Calling", 433_000_000, "NFM", 12_500, "ham70cm", "asia", "Ham", "Asia-Pacific simplex")
    add("Singapore / MY 70cm", 438_500_000, "NFM", 12_500, "ham70cm", "asia", "Ham", "Regional calling")

    # --- GLOBAL: SPACE, SATELLITES & WORLDWIDE HF / TIME ---
    add("ISS Voice & SSTV", 145_800_000, "NFM", 15_000, "sat", "global", "Satellites", "Space Station downlink")
    add("ISS APRS Packet", 145_825_000, "NFM", 15_000, "sat", "global", "Satellites", "1200 baud packet")
    add("ISS Cross-Band Repeater", 437_800_000, "NFM", 15_000, "sat", "global", "Satellites", "UHF voice downlink")
    add("NOAA Weather Sat (APT)", 137_100_000, "NFM", 34_000, "sat", "global", "Satellites", "137 MHz LEO imaging")
    add("NOAA Weather Sat (APT-2)", 137_620_000, "NFM", 34_000, "sat", "global", "Satellites", "137 MHz LEO imaging")
    add("METEOR Weather Sat", 137_912_500, "NFM", 34_000, "sat", "global", "Satellites", "LRPT weather sat")
    add("Radiosonde Balloon Band", 403_000_000, "NFM", 15_000, "sat", "global", "Satellites", "Weather balloons")
    add("10m Worldwide Ham Calling", 28_400_000, "USB", 2_800, "hf", "global", "Ham", "Works on ALL 24+ MHz SDRs")
    add("10m Ham FT8 Digital", 28_074_000, "USB", 2_800, "hf", "global", "Ham", "Works on ALL 24+ MHz SDRs")
    add("11m Intl DX Calling (USB)", 27_555_000, "USB", 2_800, "hf", "global", "CB", "Worldwide DX calling")
    add("WWV / WWVH / BPM 2.5 MHz", 2_500_000, "AM", 8_000, "hf", "global", "HF & Time", "Atomic time signal")
    add("WWV / WWVH / BPM 5.0 MHz", 5_000_000, "AM", 8_000, "hf", "global", "HF & Time", "Atomic time signal")
    add("WWV / WWVH / BPM 10.0 MHz", 10_000_000, "AM", 8_000, "hf", "global", "HF & Time", "Atomic time signal")
    add("WWV / WWVH / BPM 15.0 MHz", 15_000_000, "AM", 8_000, "hf", "global", "HF & Time", "Atomic time signal")
    add("WWV / WWVH / BPM 20.0 MHz", 20_000_000, "AM", 8_000, "hf", "global", "HF & Time", "Atomic time signal")
    add("CHU Canada Time (3.330)", 3_330_000, "AM", 8_000, "hf", "global", "HF & Time", "Needs HF / Direct Samp")
    add("CHU Canada Time (7.850)", 7_850_000, "AM", 8_000, "hf", "global", "HF & Time", "Needs HF / Direct Samp")
    add("CHU Canada Time (14.670)", 14_670_000, "AM", 8_000, "hf", "global", "HF & Time", "Needs HF / Direct Samp")
    add("HF Marine Distress (2.182)", 2_182_000, "USB", 2_800, "hf", "global", "HF & Time", "Global maritime distress")
    add("Shannon VOLMET (5.505)", 5_505_000, "USB", 2_800, "hf", "global", "HF & Time", "North Atlantic aviation WX")
    add("Shannon VOLMET (8.957)", 8_957_000, "USB", 2_800, "hf", "global", "HF & Time", "North Atlantic aviation WX")
    add("New York VOLMET (6.604)", 6_604_000, "USB", 2_800, "hf", "global", "HF & Time", "Atlantic aviation WX")
    add("HFGCS Global Aero (11.175)", 11_175_000, "USB", 2_800, "hf", "global", "HF & Time", "Global HF voice")
    add("40m Ham FT8 Global", 7_074_000, "USB", 2_800, "hf", "global", "HF & Time", "Worldwide digital")
    add("40m Ham Voice (LSB)", 7_185_000, "LSB", 2_800, "hf", "global", "HF & Time", "Regional SSB voice")
    add("20m Ham FT8 Global", 14_074_000, "USB", 2_800, "hf", "global", "HF & Time", "Worldwide digital")
    add("20m Ham Voice Calling", 14_200_000, "USB", 2_800, "hf", "global", "HF & Time", "DX SSB calling")
    add("20m Maritime Mobile Net", 14_300_000, "USB", 2_800, "hf", "global", "HF & Time", "Ocean cruisers net")
    add("Global Marine Ch 16", 156_800_000, "NFM", 15_000, "marine", "global", "Marine", "International distress")
    add("Global Air Guard 121.5", 121_500_000, "AM", 10_000, "air", "global", "Aviation", "International emergency")
    add("Global Air-to-Air 123.45", 123_450_000, "AM", 10_000, "air", "global", "Aviation", "International pilot chat")

    return tuple(items)


WORLD_PRESETS: tuple[WorldPreset, ...] = _build_world_presets()


def get_starter_presets_for_region(region_id: str) -> list[WorldPreset]:
    """Return a concise 8-preset car-radio starter pack for the given region."""
    rid = region_id if region_id in REGIONS_BY_ID else "americas"
    picks: dict[str, list[tuple[str, int, str, int, str]]] = {
        "americas": [
            ("FM 99.5", 99_500_000, "WFM", 200_000, "fm"),
            ("NOAA WX 1", 162_550_000, "NFM", 15_000, "wx"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("Air Guard", 121_500_000, "AM", 10_000, "air"),
            ("FRS Ch 1", 462_562_500, "NFM", 12_500, "walkie"),
            ("2m Calling", 146_520_000, "NFM", 12_500, "ham2m"),
            ("CB Ch 19", 27_185_000, "AM", 8_000, "cb"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "europe": [
            ("BBC Radio 1", 98_800_000, "WFM", 200_000, "fm"),
            ("PMR446 Ch 8", 446_093_750, "NFM", 12_500, "walkie"),
            ("EU 2m Call", 145_500_000, "NFM", 12_500, "ham2m"),
            ("EU 70cm Call", 433_500_000, "NFM", 12_500, "ham70cm"),
            ("London VOLMET", 126_600_000, "AM", 10_000, "wx"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("UK CB Ch 19", 27_781_250, "NFM", 12_500, "cb"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "japan": [
            ("TOKYO FM", 80_000_000, "WFM", 200_000, "fm"),
            ("J-WAVE", 81_300_000, "WFM", 200_000, "fm"),
            ("TBS Wide-FM", 90_500_000, "WFM", 200_000, "fm"),
            ("Tokushou L1", 422_050_000, "NFM", 12_500, "walkie"),
            ("JARL 2m Call", 145_000_000, "NFM", 12_500, "ham2m"),
            ("JARL 70cm Call", 433_000_000, "NFM", 12_500, "ham70cm"),
            ("Haneda ATIS", 128_800_000, "AM", 10_000, "wx"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "au_nz": [
            ("triple j 105.7", 105_700_000, "WFM", 200_000, "fm"),
            ("UHF CB 11 Call", 476_675_000, "NFM", 12_500, "walkie"),
            ("UHF CB 40 Hwy", 477_400_000, "NFM", 12_500, "walkie"),
            ("UHF CB 5 Emg", 476_525_000, "NFM", 12_500, "walkie"),
            ("AU CTAF 126.7", 126_700_000, "AM", 10_000, "air"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("VK 2m Call", 146_500_000, "NFM", 12_500, "ham2m"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "latam": [
            ("Ext FM 76.1", 76_100_000, "WFM", 200_000, "fm"),
            ("FRS Ch 1", 462_562_500, "NFM", 12_500, "walkie"),
            ("2m Calling", 146_520_000, "NFM", 12_500, "ham2m"),
            ("Air Chat 126.9", 126_900_000, "AM", 10_000, "air"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("PX Ch 19", 27_185_000, "AM", 8_000, "cb"),
            ("11m Intl DX", 27_555_000, "USB", 2_800, "cb"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "asia": [
            ("FM 97.5", 97_500_000, "WFM", 200_000, "fm"),
            ("Walkie 409-1", 409_750_000, "NFM", 12_500, "walkie"),
            ("KR FRS Ch 1", 448_750_000, "NFM", 12_500, "walkie"),
            ("R3 2m Call", 145_000_000, "NFM", 12_500, "ham2m"),
            ("R3 70cm Call", 433_000_000, "NFM", 12_500, "ham70cm"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("Air Guard", 121_500_000, "AM", 10_000, "air"),
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
        ],
        "global": [
            ("ISS Voice", 145_800_000, "NFM", 15_000, "sat"),
            ("Marine Ch 16", 156_800_000, "NFM", 15_000, "marine"),
            ("Air Guard 121.5", 121_500_000, "AM", 10_000, "air"),
            ("Air Chat 123.45", 123_450_000, "AM", 10_000, "air"),
            ("10m DX 28.400", 28_400_000, "USB", 2_800, "hf"),
            ("11m DX 27.555", 27_555_000, "USB", 2_800, "hf"),
            ("WWV 10 MHz", 10_000_000, "AM", 8_000, "hf"),
            ("NOAA Sat 137.1", 137_100_000, "NFM", 34_000, "sat"),
        ],
    }
    return [
        WorldPreset(name, freq, mode, bw, band_id, rid, "Starter")
        for name, freq, mode, bw, band_id in picks[rid]
    ]


def filter_world_presets(
    region_filter: str = "all",
    query: str = "",
) -> list[WorldPreset]:
    """Filter global preset catalog by region/category key and search string."""
    q = query.strip().lower()
    out: list[WorldPreset] = []
    for p in WORLD_PRESETS:
        if region_filter == "sat":
            if p.category != "Satellites":
                continue
        elif region_filter == "hf":
            if p.category != "HF & Time":
                continue
        elif region_filter not in ("all", "global"):
            if p.region_id not in (region_filter, "global"):
                continue
        if q:
            hay = f"{p.name} {p.category} {p.region_id} {p.notes} {p.freq_hz / 1e6:.4f} {p.mode}".lower()
            if q not in hay:
                continue
        out.append(p)
    return out

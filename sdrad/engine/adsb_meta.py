"""Offline aircraft metadata lookup for 1090 MHz ADS-B (ICAO24, US N-number, airline, category)."""

from __future__ import annotations

from typing import Optional


# FAA N-number suffix alphabet: 24 uppercase letters excluding 'I' and 'O'
_N_LIMITED_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_US_N_START = 0xA00001
_US_N_END = 0xADF7C7


def decode_us_n_number(icao_hex: str) -> str:
    """Deterministically decode a US FAA N-number from a 24-bit ICAO hex address (A00001..ADF7C7).

    Returns empty string if the ICAO address is outside the civil US N-number range.
    """
    try:
        icao_int = int(icao_hex.strip(), 16)
    except (ValueError, AttributeError):
        return ""

    if not (_US_N_START <= icao_int <= _US_N_END):
        return ""

    offset = icao_int - _US_N_START

    d1 = offset // 101711 + 1
    rem = offset % 101711
    if rem < 601:
        return f"N{d1}{_n_letter_suffix(rem)}"
    rem -= 601

    d2 = rem // 10111
    rem %= 10111
    if rem < 601:
        return f"N{d1}{d2}{_n_letter_suffix(rem)}"
    rem -= 601

    d3 = rem // 951
    rem %= 951
    if rem < 601:
        return f"N{d1}{d2}{d3}{_n_letter_suffix(rem)}"
    rem -= 601

    d4 = rem // 35
    rem %= 35
    if rem == 0:
        return f"N{d1}{d2}{d3}{d4}"
    if rem <= 24:
        return f"N{d1}{d2}{d3}{d4}{_N_LIMITED_ALPHABET[rem - 1]}"
    return f"N{d1}{d2}{d3}{d4}{rem - 25}"


def _n_letter_suffix(rem: int) -> str:
    """Decode 0, 1, or 2 letters from a 0..600 remainder in the FAA N-number table."""
    if rem == 0:
        return ""
    rem -= 1
    first = _N_LIMITED_ALPHABET[rem // 25]
    second_idx = rem % 25
    if second_idx == 0:
        return first
    return first + _N_LIMITED_ALPHABET[second_idx - 1]


# ICAO 24-bit address allocation ranges: (start_int, end_int, country_name, iso_code, flag, is_military)
# More specific military/special sub-ranges MUST appear before broader national ranges.
_ICAO_COUNTRY_RANGES: tuple[tuple[int, int, str, str, str, bool], ...] = (
    # Military / Special sub-ranges
    (0xAE0000, 0xAFFFFF, "United States (Military)", "US", "🇺🇸", True),
    (0x43C000, 0x43CFFF, "United Kingdom (Military)", "GB", "🇬🇧", True),
    (0x3E8000, 0x3FFFFF, "Germany (Military)", "DE", "🇩🇪", True),
    (0x3A8000, 0x3BFFFF, "France (Military)", "FR", "🇫🇷", True),
    (0x7CF800, 0x7CFFFF, "Australia (Military)", "AU", "🇦🇺", True),
    (0xC2C000, 0xC3FFFF, "Canada (Military)", "CA", "🇨🇦", True),
    # Civil / National ranges
    (0xA00000, 0xAFFFFF, "United States", "US", "🇺🇸", False),
    (0xC00000, 0xC3FFFF, "Canada", "CA", "🇨🇦", False),
    (0x400000, 0x43FFFF, "United Kingdom", "GB", "🇬🇧", False),
    (0x3C0000, 0x3FFFFF, "Germany", "DE", "🇩🇪", False),
    (0x380000, 0x3BFFFF, "France", "FR", "🇫🇷", False),
    (0x300000, 0x33FFFF, "Italy", "IT", "🇮🇹", False),
    (0x340000, 0x37FFFF, "Spain", "ES", "🇪🇸", False),
    (0x480000, 0x487FFF, "Netherlands", "NL", "🇳🇱", False),
    (0x4B0000, 0x4B7FFF, "Switzerland", "CH", "🇨🇭", False),
    (0x4CA000, 0x4CAFFF, "Ireland", "IE", "🇮🇪", False),
    (0x4A8000, 0x4AFFFF, "Sweden", "SE", "🇸🇪", False),
    (0x478000, 0x47FFFF, "Norway", "NO", "🇳🇴", False),
    (0x440000, 0x447FFF, "Austria", "AT", "🇦🇹", False),
    (0x448000, 0x44FFFF, "Belgium", "BE", "🇧🇪", False),
    (0x458000, 0x45FFFF, "Denmark", "DK", "🇩🇰", False),
    (0x460000, 0x467FFF, "Finland", "FI", "🇫🇮", False),
    (0x468000, 0x46FFFF, "Greece", "GR", "🇬🇷", False),
    (0x488000, 0x48FFFF, "Poland", "PL", "🇵🇱", False),
    (0x490000, 0x497FFF, "Portugal", "PT", "🇵🇹", False),
    (0x4B8000, 0x4BFFFF, "Turkey", "TR", "🇹🇷", False),
    (0x840000, 0x87FFFF, "Japan", "JP", "🇯🇵", False),
    (0x7C0000, 0x7FFFFF, "Australia", "AU", "🇦🇺", False),
    (0xC80000, 0xC87FFF, "New Zealand", "NZ", "🇳🇿", False),
    (0xE40000, 0xE7FFFF, "Brazil", "BR", "🇧🇷", False),
    (0x0D0000, 0x0D7FFF, "Mexico", "MX", "🇲🇽", False),
    (0x780000, 0x7BFFFF, "China", "CN", "🇨🇳", False),
    (0x800000, 0x83FFFF, "India", "IN", "🇮🇳", False),
    (0x718000, 0x71FFFF, "South Korea", "KR", "🇰🇷", False),
    (0x896000, 0x896FFF, "United Arab Emirates", "AE", "🇦🇪", False),
    (0x06A000, 0x06A3FF, "Qatar", "QA", "🇶🇦", False),
    (0x768000, 0x76FFFF, "Singapore", "SG", "🇸🇬", False),
    (0x100000, 0x1FFFFF, "Russia", "RU", "🇷🇺", False),
    (0x008000, 0x00FFFF, "South Africa", "ZA", "🇿🇦", False),
    (0x738000, 0x73FFFF, "Israel", "IL", "🇮🇱", False),
    (0x899000, 0x8993FF, "Taiwan", "TW", "🇹🇼", False),
    (0xF00000, 0xFFFFFF, "ICAO Special", "XX", "🌐", False),
)


def lookup_country(icao_hex: str) -> tuple[str, str, str]:
    """Return (country_name, iso_code, flag_emoji) for a 24-bit ICAO hex address."""
    try:
        icao_int = int(icao_hex.strip(), 16)
    except (ValueError, AttributeError):
        return ("Unknown", "", "")

    for start, end, name, iso, flag, _mil in _ICAO_COUNTRY_RANGES:
        if start <= icao_int <= end:
            return (name, iso, flag)
    return ("Unknown", "", "")


def is_military_icao(icao_hex: str) -> bool:
    """Return True if the 24-bit ICAO hex address falls in a known military allocation."""
    try:
        icao_int = int(icao_hex.strip(), 16)
    except (ValueError, AttributeError):
        return False

    for start, end, _name, _iso, _flag, is_mil in _ICAO_COUNTRY_RANGES:
        if start <= icao_int <= end:
            return is_mil
    return False


# Common 3-letter ICAO airline / operator callsign prefixes
AIRLINE_PREFIXES: dict[str, str] = {
    # North America
    "UAL": "United Airlines",
    "AAL": "American Airlines",
    "DAL": "Delta Air Lines",
    "SWA": "Southwest Airlines",
    "ASA": "Alaska Airlines",
    "JBU": "JetBlue Airways",
    "SKW": "SkyWest Airlines",
    "FDX": "FedEx Express",
    "UPS": "UPS Airlines",
    "FFT": "Frontier Airlines",
    "NKS": "Spirit Airlines",
    "ACA": "Air Canada",
    "HAL": "Hawaiian Airlines",
    "VOI": "Volaris",
    "WJA": "WestJet",
    "AMX": "Aeromexico",
    "RPA": "Republic Airways",
    "ENY": "Envoy Air",
    "JIA": "PSA Airlines",
    "ASH": "Mesa Airlines",
    "GJS": "GoJet Airlines",
    "QXE": "Horizon Air",
    "AAY": "Allegiant Air",
    "SCX": "Sun Country Airlines",
    "MXY": "Breeze Airways",
    "VXP": "Avelo Airlines",
    "EJA": "NetJets",
    "LXJ": "Flexjet",
    "GTI": "Atlas Air",
    "ABX": "ABX Air",
    "ATN": "Air Transport International",
    # Europe
    "BAW": "British Airways",
    "DLH": "Lufthansa",
    "AFR": "Air France",
    "KLM": "KLM Royal Dutch Airlines",
    "RYR": "Ryanair",
    "EZY": "easyJet",
    "SWR": "Swiss International Air Lines",
    "AUA": "Austrian Airlines",
    "IBE": "Iberia",
    "SAS": "Scandinavian Airlines",
    "VIR": "Virgin Atlantic",
    "EIN": "Aer Lingus",
    "THY": "Turkish Airlines",
    "TAP": "TAP Air Portugal",
    "FIN": "Finnair",
    "LOT": "LOT Polish Airlines",
    "NAX": "Norwegian Air Shuttle",
    "WZZ": "Wizz Air",
    "VLG": "Vueling",
    # Asia-Pacific & Middle East
    "ANA": "All Nippon Airways",
    "JAL": "Japan Airlines",
    "QFA": "Qantas",
    "UAE": "Emirates",
    "QTR": "Qatar Airways",
    "ETD": "Etihad Airways",
    "SIA": "Singapore Airlines",
    "CPA": "Cathay Pacific",
    "KAL": "Korean Air",
    "AAR": "Asiana Airlines",
    "EVA": "EVA Air",
    "CAL": "China Airlines",
    "CCA": "Air China",
    "CES": "China Eastern Airlines",
    "CSN": "China Southern Airlines",
    "AIC": "Air India",
    "IGO": "IndiGo",
    "ANZ": "Air New Zealand",
    # Latin America
    "LAN": "LATAM Airlines",
    "GLO": "GOL Linhas Aereas",
    "AZU": "Azul Brazilian Airlines",
    "AVA": "Avianca",
    "CMP": "Copa Airlines",
    # Military / Government
    "RCH": "USAF Air Mobility Command",
    "CNV": "US Navy",
    "PAT": "US Army",
}


def lookup_airline(callsign: str) -> str:
    """Return airline/operator name from a 3-letter ICAO callsign prefix, or empty string."""
    if not callsign:
        return ""
    cs = callsign.strip().upper()
    if len(cs) < 3:
        return ""
    # Skip US N-number tail registrations (e.g. N172SP)
    if cs[0] == "N" and cs[1].isdigit():
        return ""
    prefix = cs[:3]
    if not prefix.isalpha():
        return ""
    return AIRLINE_PREFIXES.get(prefix, "")


def decode_emitter_category(tc: int, ca: int, is_military: bool = False) -> str:
    """Decode ADS-B TC 1-4 emitter category into a normalized aircraft category string.

    Returns one of: 'heavy', 'large', 'light', 'rotorcraft', 'uav', 'military', 'unknown'.
    """
    if is_military:
        return "military"
    if tc == 4:
        if ca in (1, 2):
            return "light"
        if ca in (3, 4):
            return "large"
        if ca == 5:
            return "heavy"
        if ca == 6:
            return "military"
        if ca == 7:
            return "rotorcraft"
    elif tc == 3:
        if ca in (1, 2, 3, 4):
            return "light"
        if ca == 6:
            return "uav"
        if ca == 7:
            return "heavy"
    return "unknown"


def lookup_aircraft_meta(
    icao_hex: str,
    callsign: str = "",
    tc: Optional[int] = None,
    ca: Optional[int] = None,
) -> dict[str, str]:
    """Convenience helper returning registration, country, iso, flag, airline, and category."""
    country, iso, flag = lookup_country(icao_hex)
    mil = is_military_icao(icao_hex)
    registration = decode_us_n_number(icao_hex)
    airline = lookup_airline(callsign)
    if tc is not None and ca is not None:
        category = decode_emitter_category(tc, ca, is_military=mil)
    elif mil:
        category = "military"
    else:
        category = "unknown"
    return {
        "registration": registration,
        "country": country,
        "iso": iso,
        "flag": flag,
        "airline": airline,
        "category": category,
    }

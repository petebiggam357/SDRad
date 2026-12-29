"""Persistent user presets, lockouts, and radio settings store."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import tempfile
from typing import Optional

from sdrad.bands import DemodMode


@dataclass
class Preset:
    name: str
    freq_hz: int
    mode: str = DemodMode.NFM.value
    bandwidth_hz: int = 12_500
    band_id: str = "free"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Preset":
        return cls(
            name=str(data.get("name", "Station")),
            freq_hz=int(data.get("freq_hz", 99_500_000)),
            mode=str(data.get("mode", DemodMode.NFM.value)),
            bandwidth_hz=int(data.get("bandwidth_hz", 12_500)),
            band_id=str(data.get("band_id", "free")),
        )


def default_starter_presets() -> list[Preset]:
    return [
        Preset("FM 88.1", 88_100_000, DemodMode.WFM.value, 200_000, "fm"),
        Preset("FM 99.5", 99_500_000, DemodMode.WFM.value, 200_000, "fm"),
        Preset("NOAA WX 1", 162_550_000, DemodMode.NFM.value, 15_000, "wx"),
        Preset("Marine Ch 16", 156_800_000, DemodMode.NFM.value, 15_000, "marine"),
        Preset("Air Guard", 121_500_000, DemodMode.AM.value, 10_000, "air"),
        Preset("FRS Ch 1", 462_562_500, DemodMode.NFM.value, 12_500, "walkie"),
        Preset("2m Calling", 146_520_000, DemodMode.NFM.value, 12_500, "ham2m"),
        Preset("CB Ch 19", 27_185_000, DemodMode.AM.value, 8_000, "cb"),
    ]


@dataclass
class RadioSettings:
    freq_hz: int = 88_100_000
    band_id: str = "fm"
    region_id: str = "americas"
    sdr_uri: str = "auto"
    rtltcp_address: str = "127.0.0.1:1234"
    custom_soapy_args: str = ""
    mode: str = DemodMode.WFM.value
    auto_mode: bool = True
    volume: float = 0.70
    squelch_auto: bool = True
    squelch_snr_db: float = 6.0
    hang_time_sec: float = 2.5
    # Manual 32.8 dB avoids R820T hardware DVB-T AGC front-end overload on local FM broadcast bands
    gain_auto: bool = False
    gain_tenth_db: int = 328
    # 1.44 MSps = exact 48 kHz x 30 integer decimation (<15% CPU, zero audio underruns, crisp spectrum)
    sample_rate_hz: int = 1_440_000
    ppm: int = 0
    bias_tee: bool = False
    direct_sampling: int = 0
    upconverter_offset_hz: int = 0
    deemphasis_us: int = 75
    simple_view: bool = False
    auto_record_chatter: bool = False
    stereo_fm: bool = True
    noise_reduction: bool = False
    ctcss_squelch_hz: float = 0.0
    home_lat: Optional[float] = None
    home_lon: Optional[float] = None
    adsb_gain_tenth_db: int = 445
    adsb_sbs_enabled: bool = False
    presets: list[Preset] = field(default_factory=default_starter_presets)
    lockout_freqs_hz: list[int] = field(default_factory=list)


def _default_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg) / "sdrad"
    elif os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"]) / "sdrad"
    else:
        base = Path.home() / ".config" / "sdrad"
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write_probe"
        probe.touch()
        probe.unlink(missing_ok=True)
        return base / "settings.json"
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "sdrad-config"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback / "settings.json"


class UserConfigStore:
    """Loads and persists `RadioSettings` as JSON."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or _default_config_path()

    def load(self) -> RadioSettings:
        if not self.path.exists():
            return RadioSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return RadioSettings()

        presets_raw = raw.get("presets")
        if isinstance(presets_raw, list) and presets_raw:
            presets = [Preset.from_dict(p) for p in presets_raw if isinstance(p, dict)]
        else:
            presets = default_starter_presets()

        lockouts = [int(f) for f in raw.get("lockout_freqs_hz", []) if isinstance(f, (int, float))]

        raw_sr = int(raw.get("sample_rate_hz", 1_440_000))
        norm_sr = max(240_000, min(6_000_000, raw_sr))

        raw_home_lat = raw.get("home_lat")
        raw_home_lon = raw.get("home_lon")
        try:
            home_lat = float(raw_home_lat) if raw_home_lat is not None else None
            home_lon = float(raw_home_lon) if raw_home_lon is not None else None
        except (TypeError, ValueError):
            home_lat = None
            home_lon = None
        if home_lat is not None and not (-90.0 <= home_lat <= 90.0):
            home_lat = None
        if home_lon is not None and not (-180.0 <= home_lon <= 180.0):
            home_lon = None
        if home_lat is None or home_lon is None:
            home_lat = None
            home_lon = None

        adsb_gain = max(0, min(496, int(raw.get("adsb_gain_tenth_db", 445))))

        return RadioSettings(
            freq_hz=int(raw.get("freq_hz", 88_100_000)),
            band_id=str(raw.get("band_id", "fm")),
            region_id=str(raw.get("region_id", "americas")),
            sdr_uri=str(raw.get("sdr_uri", "auto")),
            rtltcp_address=str(raw.get("rtltcp_address", "127.0.0.1:1234")),
            custom_soapy_args=str(raw.get("custom_soapy_args", "")),
            mode=str(raw.get("mode", DemodMode.WFM.value)),
            auto_mode=bool(raw.get("auto_mode", True)),
            volume=float(raw.get("volume", 0.70)),
            squelch_auto=bool(raw.get("squelch_auto", True)),
            squelch_snr_db=float(raw.get("squelch_snr_db", 6.0)),
            hang_time_sec=float(raw.get("hang_time_sec", 2.5)),
            gain_auto=bool(raw.get("gain_auto", False)),
            gain_tenth_db=int(raw.get("gain_tenth_db", 328)),
            sample_rate_hz=norm_sr,
            ppm=int(raw.get("ppm", 0)),
            # Safety: default bias_tee to persisted value only if explicitly set
            bias_tee=bool(raw.get("bias_tee", False)),
            direct_sampling=int(raw.get("direct_sampling", 0)),
            upconverter_offset_hz=int(raw.get("upconverter_offset_hz", 0)),
            deemphasis_us=int(raw.get("deemphasis_us", 75)),
            simple_view=bool(raw.get("simple_view", False)),
            auto_record_chatter=bool(raw.get("auto_record_chatter", False)),
            stereo_fm=bool(raw.get("stereo_fm", True)),
            noise_reduction=bool(raw.get("noise_reduction", False)),
            ctcss_squelch_hz=float(raw.get("ctcss_squelch_hz", 0.0)),
            home_lat=home_lat,
            home_lon=home_lon,
            adsb_gain_tenth_db=adsb_gain,
            adsb_sbs_enabled=bool(raw.get("adsb_sbs_enabled", False)),
            presets=presets,
            lockout_freqs_hz=lockouts,
        )

    def save(self, settings: RadioSettings) -> None:
        payload = asdict(settings)
        payload["presets"] = [p.to_dict() for p in settings.presets]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

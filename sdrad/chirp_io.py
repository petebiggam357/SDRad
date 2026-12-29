"""CHIRP .csv & SDRad .json frequency list import/export."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from sdrad.bands import DEFAULT_BANDWIDTH_HZ, DemodMode, find_band_for_freq
from sdrad.presets import Preset


_MODE_MAP = {
    "FM": DemodMode.NFM,
    "NFM": DemodMode.NFM,
    "FMN": DemodMode.NFM,
    "WFM": DemodMode.WFM,
    "AM": DemodMode.AM,
    "USB": DemodMode.USB,
    "LSB": DemodMode.LSB,
    "CW": DemodMode.CW,
    "CWR": DemodMode.CW,
    "DIG": DemodMode.USB,
    "PKT": DemodMode.NFM,
}


def import_presets_file(path: Path) -> list[Preset]:
    """Import presets from a CHIRP `.csv`, simple `Name,Frequency,Mode` `.csv`, or `.json` file."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("presets"), list):
            return [Preset.from_dict(p) for p in raw["presets"] if isinstance(p, dict)]
        if isinstance(raw, list):
            return [Preset.from_dict(p) for p in raw if isinstance(p, dict)]
        return []

    presets: list[Preset] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if not row:
                continue
            # Normalize keys case-insensitively
            norm = {str(k).strip().lower(): str(v).strip() for k, v in row.items() if k is not None and v is not None}
            freq_str = norm.get("frequency") or norm.get("freq") or norm.get("freq_mhz") or ""
            if not freq_str:
                continue
            try:
                freq_val = float(freq_str)
            except ValueError:
                continue
            freq_hz = int(round(freq_val * 1_000_000)) if freq_val < 10_000.0 else int(round(freq_val))
            name = norm.get("name") or norm.get("label") or f"{freq_hz / 1e6:.4f} MHz"
            mode_raw = (norm.get("mode") or "NFM").upper()
            mode = _MODE_MAP.get(mode_raw, DemodMode.NFM)
            band = find_band_for_freq(freq_hz)
            bw = DEFAULT_BANDWIDTH_HZ[mode]
            presets.append(
                Preset(
                    name=name[:40],
                    freq_hz=freq_hz,
                    mode=mode.value,
                    bandwidth_hz=bw,
                    band_id=band.id,
                )
            )
    return presets


def export_presets_chirp_csv(presets: list[Preset], path: Path) -> None:
    """Export SDRad presets in standard CHIRP-compatible CSV format."""
    fieldnames = [
        "Location", "Name", "Frequency", "Duplex", "Offset", "Tone",
        "rToneFreq", "cToneFreq", "DtcsCode", "DtcsPolarity", "Mode",
        "TStep", "Skip", "Comment",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for idx, p in enumerate(presets):
            chirp_mode = "FM" if p.mode == "NFM" else p.mode
            writer.writerow(
                {
                    "Location": idx,
                    "Name": p.name,
                    "Frequency": f"{p.freq_hz / 1_000_000.0:.6f}",
                    "Duplex": "",
                    "Offset": "0.000000",
                    "Tone": "",
                    "rToneFreq": "88.5",
                    "cToneFreq": "88.5",
                    "DtcsCode": "023",
                    "DtcsPolarity": "NN",
                    "Mode": chirp_mode,
                    "TStep": "12.50",
                    "Skip": "",
                    "Comment": f"SDRad ({p.band_id})",
                }
            )


def export_presets_json(presets: list[Preset], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"presets": [p.to_dict() for p in presets]}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

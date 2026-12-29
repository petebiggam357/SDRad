# Contributing to SDRad

Thanks for helping make SDRad easier to use for everyone with an SDR!

## Development Setup

On Ubuntu / Pop!_OS / Debian:

```bash
sudo apt-get update
sudo apt-get install -y python3-numpy python3-scipy python3-pyqt6 python3-pytest librtlsdr2 libsoapysdr0.8
```

Run the receiver directly from source (no build step required):

```bash
./sdrad-launcher --demo
```

## Running Tests

The full test suite runs cleanly headless (and automatically skips USB tests when no RTL-SDR is plugged in):

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=. pytest -v
```

## Adding International Presets or Regional Channels

1. Add regional channel generators or `WorldPreset` entries in [`sdrad/international.py`](sdrad/international.py).
2. Wire any new regional Quick-Tune prefix (e.g. `pmr`, `uhfcb`, `ukcb`) inside `parse_quick_tune()` in [`sdrad/bands.py`](sdrad/bands.py).
3. Add frequency accuracy assertions to [`tests/test_international.py`](tests/test_international.py).

## Adding a New SDR Backend

1. Subclass `BaseRFSource` from [`sdrad/engine/hardware.py`](sdrad/engine/hardware.py), emitting normalized `complex64` IQ blocks via a background consumer thread so USB/socket reads never stall.
2. Register enumeration and URI instantiation in `discover_all_sdr_devices()` and `create_rf_source()` in [`sdrad/engine/hardware.py`](sdrad/engine/hardware.py).
3. Add unit or loopback tests in [`tests/test_multi_sdr.py`](tests/test_multi_sdr.py).

## Code Style & Guardrails

- Keep audio/DSP filters **stateful across blocks** and prefer exact `48 kHz` integer decimation ratios when hardware permits.
- Never commit `.wav` recordings, raw `.iq` captures, or machine-specific absolute paths.
- Keep `README.md` synchronized with any new CLI flags, shortcuts, regions, or SDR backends.

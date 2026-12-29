# Changelog

All notable changes to **SDRad** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Version remains pinned at `0.0.1-alpha` during private pre-release development.

## [0.0.1-alpha] - 2026-12-28

### Added
- **Tactile "Normal Radio" PyQt6 UI** (`sdrad/ui/`):
  - Single-frequency tabletop radio faceplate with custom `SMeterWidget` (including live `AF` audio output bar), weighted analog `RotaryDialWidget`, faceplate **RF Gain** (`Auto` + `0–49.6 dB` slider), clickable horizontal band scale, 60 FPS FFT spectrum + phosphor waterfall, and one-click **Simple View**.
  - Universal **Quick-Tune** bar supporting natural frequencies (`99.5`, `146.520 mhz`, `5.8 ghz`) and regional channels (`ch 16`, `wx 1`, `frs 5`, `cb 19`, `pmr 8`, `uhfcb 40`, `ukcb 19`, `iss`, `wwv 10`, `10m`).
- **Multi-SDR Hardware Support** (`sdrad/engine/`):
  - Native `librtlsdr.so.2` async USB driver (`8 × 64 KB` URBs, DVB-T digital AGC off, auto `+250 kHz` LO offset, Bias-Tee safe default OFF, Direct Sampling, Ham It Up `+125 MHz` upconverter preset) for **Nooelec NESDR**, **RTL-SDR Blog**, and generic RTL2832U receivers.
  - Zero-pip `libSoapySDR` (`CF32`) driver supporting **HackRF**, **Airspy / HF+**, **SDRplay**, **LimeSDR**, **bladeRF**, **PlutoSDR**, **USRP (UHD)**, and **SoapyRemote** (automatically filtering ALSA soundcards and duplicate RTL-SDR entries).
  - Pure-Python **`rtl_tcp://host:port`** network SDR client supporting standard `RTL0` headers and 5-byte commands.
  - Built-in multi-band **Demo RF Signal Generator** (`--demo` / `sim:demo`) for unplugged testing and demos.
- **Click-Free Real-Time DSP & Audio**:
  - Exact `48 kHz` integer-multiple decimation (`1.92 MSps` `÷8 ÷5` and `1.152 MSps` `÷4 ÷6`) with 100% stateful Butterworth SOS filters (no per-block `resample_poly` seam clicks).
  - `WFM` (with `75 / 50 µs` de-emphasis), `NFM` (voice bandpass + AGC), `AM`, `USB`, `LSB`, and `CW` demodulators with clickless adaptive noise-floor squelch.
  - Low-latency PipeWire / PulseAudio (`libpulse-simple.so.0`) output with `pw-play` and headless fallbacks, plus manual and auto-chatter 48 kHz 16-bit WAV recording.
- **Wideband FFT Chatter Scanner**:
  - Packs entire bands (NOAA Weather, Marine VHF, Walkie-Talkie clusters) into single `~1.4 MHz` Welch FFT capture hops.
  - Anti-sideband-skirt prominence check, configurable **Hang Time**, **Hold** (`Space`), **Next >>** (`N`, round-robin without lockout), **Lockout** (`L`), and clickable Chatter History log.
- **7 World Regions & 210+ International Presets** (`sdrad/international.py`):
  - **Americas (US / CA)**, **Europe & UK** (`PMR446`, `Freenet`, `UK FM CB`, `VOLMET`), **Japan** (`76–95 MHz` Wide-FM, `Tokushou 422 MHz`, `JARL`), **Australia & NZ** (exact 80-channel `UHF CB`), **Latin America & Brazil**, **Asia-Pacific** (`409 MHz`, `Korea FRS`), **Space / Satellites** (`ISS`, `NOAA/METEOR APT`, radiosondes), and **Worldwide HF / Time** (`WWV`, `CHU`, `2182 kHz`, `FT8`, `10m/11m DX`).
- **Developer & Packaging Tooling**:
  - GitHub Actions CI (`ubuntu-24.04` headless `pytest`), MIT `LICENSE`, `udev/99-sdrad-rtlsdr.rules`, `scripts/install-desktop.sh`, `assets/icon.svg`, and 22 automated tests.

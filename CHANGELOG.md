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
- **FM Stereo + Live 57 kHz RDS / RBDS Decoder** (`sdrad/engine/rds_stereo.py`):
  - `19 kHz` pilot-locked coherent `38 kHz` FM Stereo decoding with weak-signal mono blend.
  - Real-time `57 kHz` RDS/RBDS CRC-10 decoder extracting `PI` / US `K`/`W` callsigns, `PS` Station Name, `PTY` genre, and `RadioText` (verified live over-the-air on `KWAV-FM 96.9`, `KPIG 107.5`, and `K-LOVE 88.9`).
- **30s Instant Chatter Replay & Voice Clarity Noise Reduction** (`sdrad/engine/timeshift.py`):
  - Rolling 30-second stereo ring buffer (`↺ Replay 10s` shortcut `R` + `Save 15s` WAV clip export).
  - Vectorized RF impulse noise blanker + overlap-add Wiener spectral voice denoiser (`NR` toggle, shortcut `V`).
- **Built-In Digital Decoders & CTCSS Tone Squelch** (`sdrad/engine/decoders.py`):
  - Sub-audible EIA CTCSS (`67.0–254.1 Hz`) tone detector & optional tone squelch.
  - Zero-setup Bell 202 AFSK1200 AX.25 **APRS / ISS** packet decoder, **NOAA SAME** alert header decoder, and **137 MHz NOAA APT** weather satellite line image decoder with PNG export.
- **CHIRP `.csv` Import/Export & Sample Packs** (`sdrad/chirp_io.py`, `presets/*.csv`):
  - One-click import/export for standard CHIRP `.csv` and SDRad `.json` frequency lists plus starter packs for Airband, Marine VHF, and ISS/Satellites.
- **Cross-Platform Audio, Loaders & Packaging**:
  - Stereo `48 kHz` audio upgrade with PipeWire/PulseAudio, `PortAudio`, `sounddevice`, and `pw-play` fallbacks, plus Windows/macOS `.dll`/`.dylib` library search paths and manual `build-packages.yml` PyInstaller workflow (`ubuntu-24.04`, `windows-latest`, `macos-14`).
- **Developer & Packaging Tooling**:
  - GitHub Actions CI (`ubuntu-24.04` headless `pytest`), MIT `LICENSE`, `udev/99-sdrad-rtlsdr.rules`, `scripts/install-desktop.sh`, `assets/icon.svg`, and 48 automated tests.

### Fixed & Optimized
- **Plug-and-Play Out-of-the-Box Defaults & HF-Override Safety Guard**:
  - Default startup now tunes directly to **`88.1 MHz` FM Stereo** with auto-detected hardware defaults for Nooelec / RTL-SDR (`1.44 MSps` exact `48 kHz × 30` integer decimation, `45.5 ms` block budget, `32.8 dB` manual R820T gain, `Auto-Squelch`, `Direct Sampling = Off`, `Upconverter = 0 Hz`).
  - Added 1-click **`Auto-Detect Optimal Defaults`** inside **⚙ Device Settings**, an automatic **HF Override Warning Banner** (`Direct Sampling` / `Upconverter` active above `30 MHz`) with 1-click **`Reset to Normal Tuner`**, and automatic HF-override clearing when entering **ADS-B 1090** mode.
- **1090 MHz ADS-B Aviation Radar & Dark Map Upgrade (`sdrad/engine/adsb.py`, `sdrad/engine/adsb_meta.py`, Electron Radar/Map UI)**:
  - Added one-click **`Radio | ✈ ADS-B 1090`** mode switcher that switches hardware to `1090.0 MHz` at `2.0 MSps` (exact `0.5 µs` Mode-S chip rate), auto-saves Radio RF gain and applies persisted `1090 MHz` manual gain (default `44.5 dB`), and cleanly restores your previous Radio station, sample rate, and gain when switching back.
  - Built zero-pip vectorized Mode-S DF4/DF5/DF11/DF17/DF18/DF20/DF21 decoder with exact 24-bit CRC (`0xFFF409`) + 1-bit FEC, single-frame **Local CPR** (`decode_cpr_local`) + Global Even/Odd CPR, Home QTH distance/bearing & 36-sector **Antenna Polar Coverage** (`polar_max_nm`), Mode-A squawk & emergency alerts (`7700` Emergency, `7600` Lost Comms, `7500` Hijack), offline US N-number/country/airline/emitter-category metadata (`adsb_meta.py`), **CSV / GeoJSON** export, and optional local **SBS-1 TCP `:30003`** broadcaster.
  - Upgraded the Electron ADS-B view with **PPI Radar** vs interactive pan/zoom **Dark Map** (CartoDB Dark tiles with seamless offline graticule fallback, zero external JS CDN dependencies), distinct rotated aircraft category silhouettes (Heavy/Jet, Light Prop, Helicopter, Military/UAV), altitude-colored trails, click-to-follow lock, Home QTH inline editor, high-contrast Emergency Squawk banner, **1-Click Airband AM Crossover** (`121.5 Guard`, `122.8 UNICOM`, `123.45 Air`), and sortable/searchable live aircraft table with rich telemetry card.
- **Explicit FM Stereo / FM Mono Mode Buttons & Always-Visible Device Settings**:
  - Added first-class **`FM Stereo`** / **`FM Mono`** (`FMS` / `FM`) mode buttons in both Electron and PyQt6, kept **`⚙ Device Settings`** (`Ctrl+,`) always visible with full device/gain/`rtl_tcp`/SoapySDR controls inside one modal (removing unsupported `window.prompt()`).
- **Cross-Platform Electron Desktop App, Drift-Locked WebAudio & Diagnostic Logging (`electron/`, `sdrad/server.py`, `sdrad/logging_util.py`)**:
  - Added full cross-platform Electron desktop frontend (`./sdrad-electron`, `sdrad-electron.bat`, and `electron-builder` configs for Linux `.AppImage`/`.deb`, Windows NSIS `.exe`, and macOS `.dmg`) backed by a zero-dependency local HTTP + `TCP_NODELAY` SSE + 48 kHz Stereo PCM server (`sdrad.server`) and a drift-locking fractional-resampling Chromium `AudioWorklet` ring player (with smooth fade-in/out and live buffer/underrun telemetry).
  - Added rotating file + in-memory diagnostic logger (`sdrad/logging_util.py`, `~/.config/sdrad/logs/sdrad.log` / `%APPDATA%\sdrad\logs\sdrad.log`), `/api/log` + `/api/logs` endpoints, and a live **Logs** tab with 1-click **Copy Diagnostics** in the Electron app.
  - Added Windows `sdrad-launcher.bat`, `%APPDATA%\sdrad` config path, `tempfile.gettempdir()` fallbacks, Windows `os.add_dll_directory` discovery for Radioconda / PothosSDR / `rtlsdr.dll`, and expanded `README.md` with step-by-step Linux, macOS, and Windows (Zadig) installation & troubleshooting guides.
- **Adaptive Auto-Squelch (`squelch_auto`) & Optimal R820T Gain**:
  - Added mode-aware adaptive Auto-Squelch (on by default) using lower-tail RF noise spread (`p40 - p15`, immune to strong neighboring broadcast stations) with syllable/flutter holdover and automatic Chatter Scanner threshold synchronization, plus one-click `Auto` toggles in both Electron and PyQt6 UIs.
  - Changed default RF gain to `32.8 dB` manual (avoiding R820T hardware DVB-T AGC overload on local FM bands, boosting `88.1 MHz` SNR by `+5.6 dB`) and tuned `RtlSdrDevice` to `8 × 128 KB` URBs (`0` `reg=17` / `0` `reg=05` / `0` `reg=06` I2C errors).
- **Live Stereo+RDS Audio Smoothness & Responsive UI**:
  - Pinned `OPENBLAS_NUM_THREADS=1`, replaced `scipy.signal.upfirdn` with a strided-BLAS polyphase FIR decimator (`as_strided`), cached the `19 kHz` pilot phasor, and decimated `<2.4 kHz` RDS baseband `÷8` before bit recovery — dropping live locked FM Stereo+RDS block processing on `96.9 MHz` / `88.1 MHz` from `47.1 ms` (138% budget) to `6.0–13.5 ms` (`<40%` of the `34.1 ms` budget) with zero dropped blocks.
  - Removed the controller lock around DSP block execution (`_on_iq_block`), capped spectrum path tessellation to 384 smoothed points, moved USB/SoapySDR discovery to a background Qt worker, and widened the PipeWire/PulseAudio playback cushion to 140 ms with chunk coalescing.
- **Zero USB / SoapySDR Collisions & Coalesced I2C Control**:
  - Replaced wildcard `SoapySDRDevice_enumerateStrArgs("")` with targeted USB-VID driver probing and Linux sysfs RTL-SDR descriptor lookup — eliminating `RtApiJack` errors, `[INFO] [UHD]` startup stalls, and `usb_claim_interface error -6` collisions while streaming.
  - Upgraded `RtlSdrDevice` to `15 × 128 KB` async URBs with `_async_ready` startup synchronization, uint16 LUT IQ conversion, and a non-blocking coalescing USB control worker that deduplicates `rtlsdr_set_tuner_gain_mode` writes and retries transient Endpoint-0 `-9` transfers cleanly.
  - Added `FM 88.1` to default starter presets and demo RF stations, and expanded automated test suite to 38 tests.

<p align="center">
  <img src="assets/banner.svg" width="100%" alt="SDRad — Effortless tabletop-radio SDR receiver, world presets &amp; chatter scanner" />
</p>

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.0.1--alpha-38bdf8?style=for-the-badge" alt="Version 0.0.1-alpha" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-48%20tests%20passing-22c55e?style=for-the-badge" alt="Tests Passing" /></a>
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Win%20%7C%20macOS-1c2635?style=for-the-badge" alt="Cross-Platform Electron &amp; PyQt6" />
  <img src="https://img.shields.io/badge/SDR-RTL--SDR%20%7C%20SoapySDR%20%7C%20rtl__tcp-f59e0b?style=for-the-badge" alt="Multi-SDR Support" />
  <img src="https://img.shields.io/badge/presets-7%20World%20Regions%20%2B%20HF%2FSat-38bdf8?style=for-the-badge" alt="World Presets" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-64748b?style=for-the-badge" alt="MIT License" /></a>
</p>

<p align="center">
  <strong>Plug in any SDR, pick your region, type a channel or hit Scan for Chatter, and listen like a normal radio.</strong><br/>
  Cross-Platform Electron &amp; PyQt6 Apps • Adaptive Auto-Squelch • 1090 MHz ADS-B Aircraft Radar • Nooelec / RTL-SDR / SoapySDR / rtl_tcp • FM Stereo + RDS • 210+ World Presets
</p>

---

## Interface Preview

**1090 MHz ADS-B Dark Aviation Map & Live Air Traffic (Electron App)** — interactive pan/zoom Esri World Dark Gray Base map (with offline graticule fallback), Home QTH range rings, rotated category icons, altitude trails, offline N-number/airline/squawk enrichment, 1-click Airband AM crossover, CSV/GeoJSON export, & SBS-1 (`:30003`) feed:

<p align="center">
  <img src="assets/screenshot-adsb-map.png" width="100%" alt="SDRad 1090 MHz ADS-B Dark Aviation Map showing Esri Dark Gray coastlines, Home QTH range rings, aircraft icons, live aircraft table, and telemetry card" />
</p>

**1090 MHz ADS-B PPI Radar Scope (Electron App)** — classic polar radar scope with configurable NM range, auto-boosted `44.5 dB` 1090 MHz gain, and instant switching back to Radio mode:

<p align="center">
  <img src="assets/screenshot-adsb.png" width="100%" alt="SDRad 1090 MHz ADS-B PPI Radar Scope with 50 NM range rings, aircraft trails, airline metadata, and emergency squawk monitoring" />
</p>

**Cross-Platform Electron Radio App** (`99.500 MHz` FM Stereo, `S9`, `SNR +55.1 dB`, Adaptive Auto-Squelch, `Radio | ✈ ADS-B 1090` switcher, `48 kHz` Stereo WebAudio `AudioWorklet`, & Chatter Scanner):

<p align="center">
  <img src="assets/screenshot-electron-radio.png" width="100%" alt="SDRad Electron tabletop radio UI showing 99.500 MHz FM Stereo signal peak, glowing waterfall, S-meter, Auto-Squelch, and Chatter Scanner" />
</p>

**Live FM Stereo + Real Over-the-Air RDS Decoding (PyQt6 Native App)** (`KWAV-FM 96.9 MHz`, `S9+10`, `SNR +30.5 dB`, `Adult Hits • Christmas KWAV` decoded live on a Nooelec/RTL-SDR `R820T`):

<p align="center">
  <img src="assets/screenshot-main.png" width="100%" alt="SDRad live RTL-SDR reception showing FM Stereo, RDS station name and RadioText, S-meter, AF output bar, FFT spectrum, and waterfall" />
</p>

**Multi-SDR Selector, World Presets & Live Digital Decoder Tab** (APRS/ISS, NOAA SAME, CTCSS Tone Squelch, & 137 MHz APT image view):

<p align="center">
  <img src="assets/screenshot-world.png" width="100%" alt="SDRad World Presets browser and Live Decoder tab showing APRS, NOAA SAME alerts, CTCSS tone squelch, and APT weather satellite panel" />
</p>

---

## Why SDRad vs. Traditional SDR Apps?

| Capability | Traditional SDR (e.g., CubicSDR) | **SDRad** |
| :--- | :--- | :--- |
| **Desktop Apps** | Single toolkit | **Cross-Platform Electron App** (48 kHz Stereo `AudioWorklet`) **+ Native PyQt6 App** |
| **Out-of-the-Box Setup** | Manual gain, sample rate & LO setup | Auto-detects connected SDR (`1.44 MSps` exact `48 kHz × 30`, `32.8 dB` R820T gain, `88.1 MHz` FM Stereo) + **Auto-Detect Optimal Defaults** & HF-override safety banner |
| **Tuning Model** | Raw center LO vs. modem offset math | Single-frequency tabletop radio — type `88.1`, `96.9`, `ch 16`, or `pmr 8` |
| **Squelch** | Constant manual tweaking per band | **Adaptive Auto-Squelch** (live noise-floor spread + syllable holdover) with manual override |
| **0 Hz DC Spike** | Manually drag modem away from center | Automatic **+250 kHz LO offset** & rolling DC removal |
| **Chatter Scanning** | Manual clicking across spectrum | Wideband `~1.4 MHz` FFT hops, Auto-Squelch sync, **Hang Time**, **Hold**, **Next >>**, & **Lockout** |
| **Channel Lists** | DIY bookmarks or Google searches | Built-in regional directories (**FM, WX, Air, Walkie, Marine, Ham, Rail, CB, Sat, HF**) |
| **International Use** | Manual FM range & de-emphasis edits | One-click **7 World Regions** (`50/75 µs`, Japan Wide-FM, PMR446, AU UHF CB 80ch) |
| **Audio Path** | Variable resample glitches | Strided-BLAS polyphase FIR + exact `48 kHz` stereo, **FM Stereo + RDS**, & **Voice Clarity NR** |
| **Missed Chatter** | Lost forever if `Rec` was off | Rolling **30s Timeshift** (`↺ Replay 10s` & `Save 15s` WAV clip) |
| **Digital Modes** | Virtual audio cables + CLI tools | Built-in **1090 MHz ADS-B Aviation Radar & Dark Map** (Local CPR, Home QTH, Polar Coverage, Squawk Alerts, CSV/GeoJSON/SBS-1 `:30003`, 1-Click Airband AM Crossover), **CTCSS**, **APRS/ISS**, **NOAA SAME**, & **137 MHz APT** |
| **Frequency Lists** | Manual entry | One-click **CHIRP `.csv` & `.json` Import/Export** + sample packs |
| **Multi-SDR Switching** | Restart or re-bind streams | Live top-bar dropdown across **RTL-SDR**, **SoapySDR**, **`rtl_tcp`**, & **Demo** |

---

## 1090 MHz ADS-B Aircraft Radar

Turn the exact same SDR dongle into a live Mode-S (`DF4`/`DF5`/`DF11`/`DF17`/`DF18`/`DF20`/`DF21`) aircraft radar in one click — no `dump1090` install, no second radio, and zero external JavaScript map libraries:

- **1-Click `Radio | ✈ ADS-B 1090` Switching**: Automatically pauses streaming, clears any active HF override (`Direct Sampling` / `Upconverter`), switches to `1090.0 MHz @ 2.0 MSps` (exact `0.5 µs` Mode-S chip rate), and boosts RF gain to **`44.5 dB`** (persisted). Clicking **Radio** cleanly restores your exact previous station, sample rate, and Radio gain.
- **Home QTH & Single-Frame Local CPR**: Enter your receiver `Lat / Lon` once to lock aircraft positions from a **single CPR frame** (~2× faster on indoor antennas), compute exact **Distance (NM)** & **Bearing**, and plot a 36-sector **Antenna Polar Coverage** polygon (`polar_max_nm`).
- **Dark Map & PPI Radar Toggle**: Switch smoothly between a classic polar **PPI Radar Scope** and an interactive pan/zoom **Dark Aviation Map** (keyless **Esri World Dark Gray Base** tiles with seamless offline lat/lon graticule fallback), altitude-colored trails, rotated category icons (**Heavy/Large Jet**, **Light Prop**, **Rotorcraft**, **Military/UAV**), and click-to-follow lock.
- **100% Offline Aircraft Enrichment & Emergency Squawks**: Deterministic US `N-number` decoding from 24-bit ICAO hex, country/flag lookup, 3-letter airline lookup, emitter categories, and a flashing **Emergency Alert Banner** for squawk **`7700`** (Emergency), **`7600`** (Lost Comms), and **`7500`** (Hijack).
- **1-Click Airband AM Crossover**: Jump straight from tracking a flight overhead to listening on AM voice with **`121.5 Guard`**, **`122.8 UNICOM`**, or **`123.45 Air`** in a single hardware retune.
- **Export & External Feeds**: Download live traffic as **CSV** or **GeoJSON**, or toggle the built-in local **SBS-1 BaseStation (`TCP 30003`)** broadcaster for external radar tools.

---

## Supported SDR Hardware

| Receiver Family | Backend | Frequency Range | Auto-Detected |
| :--- | :--- | :--- | :--- |
| **Nooelec NESDR** (SMArt, SMArt v5, XTR) | Native `librtlsdr.so.2` async (`8 × 128 KB` URBs + coalesced I2C worker) | 24 – 1764 MHz *(0.1 – 28.8 MHz Direct Samp)* | Yes |
| **RTL-SDR Blog** (V3 / V4) & Generic RTL2832U | Native `librtlsdr.so.2` async | 24 – 1764 MHz *(HF via Direct Samp / Upconv)* | Yes |
| **HackRF One** | Zero-pip `libSoapySDR` (`CF32`) | 1 MHz – 6 GHz | Yes |
| **Airspy** (R2, Mini, HF+ Discovery) | Zero-pip `libSoapySDR` (`CF32`) | 1 kHz – 1.8 GHz *(model dependent)* | Yes |
| **SDRplay** (RSP1A / RSPdx / RSPduo) | Zero-pip `libSoapySDR` (`CF32`) | 1 kHz – 2 GHz | Yes |
| **LimeSDR / bladeRF / PlutoSDR / USRP (UHD)** | Zero-pip `libSoapySDR` (`CF32`) | Up to 6 GHz | Yes |
| **Remote `rtl_tcp://host:port`** | Pure-Python TCP client (`RTL0` + 5-byte cmds) | Remote tuner range | Manual URI |
| **Built-in Demo RF Signal Generator** | Synthetic multi-band IQ (`--demo`) | Full band demo | Always available |

> SDRad uses targeted USB-VID SoapySDR probing and Linux sysfs descriptor lookup so it never probes ALSA/JACK audio modules (`RtApiJack`), never collides with an active `librtlsdr.so.2` stream (`usb_claim_interface error -6`), and keeps startup discovery fast on a background thread.

---

## 7 World Regions & 210+ Built-In Presets

Switch regions directly from the top bar — SDRad automatically updates FM band limits, channel step size, FM de-emphasis (`75 µs` vs `50 µs`), weather/VOLMET channels, walkie-talkies, and CB tables:

| Region | FM Band & De-emphasis | Regional Walkie / CB / Highlights |
| :--- | :--- | :--- |
| **Americas (US / CA)** | `87.9–107.9 MHz` (200 kHz, `75 µs`) | NOAA WX `1–7`, FRS/GMRS `1–22`, MURS `1–5`, FCC CB `1–40`, Railroad AAR `07–97` |
| **Europe & UK** | `87.5–108.0 MHz` (100 kHz, `50 µs`) | **PMR446 `1–16`**, Germany **Freenet `1–6`**, **UK FM CB `1–40`**, London/Paris/Frankfurt **VOLMET**, IARU R1 Ham |
| **Japan (JP)** | **`76.0–95.0 MHz`** (100 kHz, `50 µs`) | Wide-FM (`TBS`, `Bunka`, `Nippon`), **Tokushou 422 MHz** (`L1–L9`, `B01–B11`), JARL `145.000` / `433.000`, Haneda ATIS |
| **Australia & NZ** | `87.5–108.0 MHz` (100 kHz, `50 µs`) | Exact **80-ch ACMA/RSM UHF CB** (`Ch 5` Emg, `Ch 11` Call, `Ch 18` Campers, `Ch 40` Hwy), CTAF `126.7`, VK/ZL Ham |
| **Latin America & Brazil** | `76.1–107.9 MHz` (100 kHz, `75 µs`) | Extended FM Brazil, FRS/GMRS, PX/CB `1–40`, `27.555 USB` Intl DX |
| **Asia-Pacific** | `87.5–108.0 MHz` (100 kHz, `50 µs`) | **409 MHz Public Walkie `1–20`**, **Korea FRS `1–25`**, ASEAN PMR446, Region 3 Ham |
| **Global / Space & HF** | `76.0–108.0 MHz` (`50 µs`) | **ISS Voice/SSTV (`145.800`)**, **NOAA/METEOR APT (`137 MHz`)**, Radiosondes (`403 MHz`), **WWV/CHU**, `2182 kHz`, **FT8**, **`10m/11m DX`** |

---

## Installation & Setup (Linux, macOS & Windows)

SDRad ships with **two cross-platform desktop apps** sharing the exact same high-speed RF/DSP engine:
- **Electron Desktop App** (`./sdrad-electron` / `sdrad-electron.bat`) — modern Chromium UI with built-in **48 kHz Stereo WebAudio `AudioWorklet`** (works on Linux, Windows, and macOS with zero OS audio driver setup).
- **Native PyQt6 Desktop App** (`./sdrad-launcher` / `sdrad-launcher.bat`) — lightweight native Qt desktop UI using PipeWire/PulseAudio, PortAudio, or `sounddevice`.

### Try Instantly Without Hardware (`--demo`)

No SDR plugged in yet? Clone and launch with `--demo` to test FM, Weather, Marine, Airband, Auto-Squelch, and Chatter Scanning immediately:

```bash
git clone https://github.com/petebiggam357/SDRad.git
cd SDRad
./sdrad-electron --demo    # Electron desktop app
# or: ./sdrad-launcher --demo  (PyQt6 native app)
```

---

### Linux (Ubuntu / Pop!_OS / Debian, Fedora, Arch)

#### 1. Install System Packages

**Ubuntu / Pop!_OS / Debian:**
```bash
sudo apt-get update
sudo apt-get install -y python3-numpy python3-scipy python3-pyqt6 librtlsdr2 libsoapysdr0.8
# Optional for HackRF, Airspy, LimeSDR, bladeRF, USRP:
# sudo apt-get install -y soapysdr-module-all
```

**Fedora:**
```bash
sudo dnf install -y python3-numpy python3-scipy python3-pyqt6 rtl-sdr SoapySDR
```

**Arch / Manjaro:**
```bash
sudo pacman -S --needed python-numpy python-scipy python-pyqt6 rtl-sdr soapysdr
```

#### 2. Non-Root USB Rules & DVB-T Kernel Blacklist (Recommended for RTL-SDR / Nooelec)

```bash
sudo cp udev/99-sdrad-rtlsdr.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
echo "blacklist dvb_usb_rtl28xxu" | sudo tee /etc/modprobe.d/blacklist-rtlsdr.conf
sudo modprobe -r dvb_usb_rtl28xxu 2>/dev/null || true
```
*(Unplug and replug your RTL-SDR dongle once after applying the rules.)*

#### 3. Launch

```bash
# Option A: Electron Cross-Platform Desktop App
cd electron && npm install && cd ..   # skip if global `electron` is already installed
./sdrad-electron --freq 88.1

# Option B: Native PyQt6 Desktop App
./sdrad-launcher --freq 88.1

# Optional: Add SDRad with its SVG icon to your Linux application menu
./scripts/install-desktop.sh
```

---

### macOS (Apple Silicon M1–M4 & Intel)

#### 1. Install Native SDR Libraries & Node via Homebrew

```bash
brew install python node librtlsdr soapysdr portaudio
# Optional SoapySDR hardware plugins:
# brew install soapyhackrf soapyairspy soapyrtlsdr
```

#### 2. Install Python Engine & Launch

```bash
git clone https://github.com/petebiggam357/SDRad.git
cd SDRad
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[audio]"

# Option A: Electron Desktop App (recommended — uses built-in WebAudio)
cd electron && npm install && cd ..
./sdrad-electron

# Option B: Native PyQt6 App
sdrad
```

---

### Windows 10 / 11

#### 1. Install the WinUSB Driver with Zadig (One-Time Setup for Nooelec / RTL-SDR)

1. Plug in your Nooelec / RTL-SDR Blog USB dongle.
2. Download and run **[Zadig](https://zadig.akeo.ie/)**.
3. Click **Options → List All Devices** and uncheck *Ignore Hubs or Composite Parents* if needed.
4. Select **`Bulk-In, Interface (Interface 0)`** (confirm USB ID is `0BDA 2838`).
5. Set the target driver to **`WinUSB`** and click **Replace Driver** (or **Install Driver**).

#### 2. Install SDR Libraries & Python Engine

- **Option A (Easiest — All-in-One via [Radioconda](https://github.com/ryanvolz/radioconda)):**
  Install Radioconda (includes Python 3.12, `numpy`, `scipy`, `librtlsdr`, and `SoapySDR` DLLs pre-configured — SDRad automatically detects `C:\Radioconda\Library\bin` and `%USERPROFILE%\radioconda\Library\bin`). Then inside the Radioconda Prompt:
  ```powershell
  git clone https://github.com/petebiggam357/SDRad.git
  cd SDRad
  pip install -e ".[audio]"
  ```
- **Option B (Standard Python 3.10+):**
  1. Install [Python 3.12 (64-bit)](https://www.python.org/downloads/) (check *"Add Python to PATH"*) and [Node.js LTS](https://nodejs.org/) (for Electron).
  2. Download the 64-bit Windows `rtlsdr.dll` & `libusb-1.0.dll` from [osmocom/rtl-sdr releases](https://github.com/osmocom/rtl-sdr/releases) and place them in the `SDRad` folder (or `C:\Program Files\RTL-SDR`).
  3. Install SDRad:
     ```powershell
     git clone https://github.com/petebiggam357/SDRad.git
     cd SDRad
     python -m venv .venv
     .venv\Scripts\activate
     pip install -e ".[audio]"
     ```

#### 3. Launch on Windows

```powershell
# Option A: Electron Desktop App (double-click sdrad-electron.bat or run from terminal)
cd electron && npm install && cd ..
.\sdrad-electron.bat

# Option B: Native PyQt6 App (double-click sdrad-launcher.bat or run `sdrad`)
.\sdrad-launcher.bat
```

---

### Remote / Raspberry Pi Network Streaming (`rtl_tcp`)

Stream an SDR over Wi-Fi or LAN with zero local USB drivers needed:

```bash
# On the remote Linux host / Raspberry Pi with the SDR plugged in:
rtl_tcp -a 0.0.0.0 -p 1234

# On any Linux, macOS, or Windows client:
./sdrad-electron --sdr rtltcp://192.168.1.50:1234
```
*(Or pick **Connect `rtl_tcp://host:port...`** right from the top receiver dropdown.)*

---

### Building Standalone Installers (Linux, Windows & macOS)

- **Electron Installers (`electron-builder`):**
  ```bash
  cd electron
  npm install
  npm run dist:linux   # .AppImage + .deb
  npm run dist:win     # Windows NSIS .exe installer
  npm run dist:mac     # macOS .dmg
  ```
- **PyQt6 Single-File Executables (`PyInstaller`):**
  Trigger the manual `.github/workflows/build-packages.yml` workflow in GitHub Actions to produce `SDRad-0.0.1-alpha-linux-x86_64`, `SDRad-0.0.1-alpha-windows-x86_64`, and `SDRad-0.0.1-alpha-macos-arm64` artifacts.

---

## CLI Options

Both `./sdrad-electron` and `./sdrad-launcher` (`python3 -m sdrad`) support:

| Flag | Description |
| :--- | :--- |
| `--sdr soapy:driver=hackrf` | Select any SDR URI (`auto`, `rtlsdr:0`, `soapy:driver=...`, `rtltcp://host:1234`, `sim:demo`) |
| `--region europe` | Pick world region (`americas`, `europe`, `japan`, `au_nz`, `latam`, `asia`, `global`) |
| `--band marine` | Start on a specific band (`fm`, `wx`, `air`, `walkie`, `marine`, `ham2m`, `ham70cm`, `rail`, `cb`, `sat`, `hf`, `free`) |
| `--freq "88.1"` | Jump straight to a frequency or channel (`"88.1"`, `"96.9"`, `"ch 16"`, `"pmr 8"`, `"uhfcb 40"`, `"iss"`) |
| `--scan` | Start the Chatter Scanner immediately on launch |
| `--simple` | Launch in compact **Simple View** (PyQt6 CLI; toggleable in both apps) |
| `--demo` | Start with the built-in Demo RF Signal Generator |

---

## Quick-Tune Examples

Press `/` (or `Ctrl+L`) and type naturally:

| What You Type | Where SDRad Tunes | Auto Mode |
| :--- | :--- | :--- |
| `88.1`, `96.9`, or `fm 101.5` | `88.100 MHz` / `96.900 MHz` / `101.500 MHz` FM Broadcast | `WFM` |
| `wx 1` or `noaa 1` | `162.550 MHz` NOAA Weather Channel 1 | `NFM` |
| `marine 16` (or `ch 16` in Marine) | `156.800 MHz` Marine VHF Distress & Calling | `NFM` |
| `frs 5` or `gmrs 20` | `462.6625 MHz` / `462.6750 MHz` Walkie-Talkie | `NFM` |
| `murs 3` | `151.940 MHz` VHF MURS Walkie-Talkie | `NFM` |
| `pmr 8` / `freenet 1` | `446.09375 MHz` EU PMR446 Ch 8 / `149.025 MHz` DE Freenet | `NFM` |
| `uhfcb 40` / `ukcb 19` | `477.400 MHz` AU/NZ Highway / `27.78125 MHz` UK FM CB | `NFM` |
| `tokushou l1` / `cn409 1` | `422.050 MHz` Japan / `409.750 MHz` Asia Public Walkie | `NFM` |
| `iss` / `wwv 10` / `10m` | `145.800 MHz` ISS / `10.000 MHz` WWV / `28.400 MHz` 10m DX | `NFM/AM/USB` |
| `guard` or `123.45` | `121.500 MHz` / `123.450 MHz` Airband ATC | `AM` |
| `cb 19` | `27.185 MHz` CB Highway / Trucker Chatter | `AM` |
| `aar 42` | `160.740 MHz` Railroad AAR Channel 42 | `NFM` |
| `5.8 ghz` | `5800.000 MHz` (requires capable wideband SDR e.g. HackRF) | `NFM` |

---

## Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `/` or `Ctrl+L` | Focus Quick-Tune frequency / channel input |
| `Left` / `Right` | Step frequency down / up (`Shift` for 10× step) |
| `Up` / `Down` | Next / Previous named channel in current band |
| `S` | Start / Stop **Chatter Scanner** |
| `N` | Jump to **Next Active Station** (round-robin, no lockout) |
| `Space` | Toggle **Hold** while scanning (or **Mute** while listening) |
| `L` | **Lockout** current noisy/continuous frequency |
| `R` | **↺ Replay last 10 seconds** from rolling 30s buffer |
| `V` | Toggle **Voice Clarity / NR** (noise blanker + spectral denoiser) |
| `M` | Mute / Unmute audio |
| `Alt+1` – `Alt+9` | Jump to Saved Presets 1–9 (PyQt6) |

---

## First-Time Radio Tips & Troubleshooting

### Getting Clean Reception
- **Auto-Squelch (On by default):** Continuously measures the live lower-tail RF noise spread (`p40 - p15`) so neighboring broadcast stations never skew the threshold, automatically adapting per mode (`WFM`, `NFM`, `AM`, `SSB/CW`) with syllable/flutter holdover. Uncheck **Auto** next to Squelch at any time for manual `0 dB` (Open) through `+30 dB` control.
- **RF Gain:** Defaults to **`32.8 dB` manual gain** (the RTL-SDR / Nooelec R820T sweet spot that prevents strong local FM towers from overloading the front-end). Adjust the slider or enable **Auto (AGC)** as needed.
- **Built-In Error & Diagnostic Logs:** Open the **Logs** tab in the Electron app (or view `~/.config/sdrad/logs/sdrad.log` / `%APPDATA%\sdrad\logs\sdrad.log`) to inspect backend, USB/I2C, DSP, and WebAudio buffer diagnostics or click **Copy Diagnostics**.
- **Antenna Placement:** Keep telescopic antennas vertical for FM/VHF/UHF and near a window (away from laptops, monitors, and USB-C power bricks).
- **HF / Shortwave (`< 24 MHz`):** Open **Settings** and enable **Q-ADC Direct Sampling** (Nooelec NESDR v5 / RTL-SDR Blog V3 & V4) or click **Ham It Up (+125 MHz)** if using an upconverter.
- **4.5V Bias-Tee Safety:** Leave Bias-Tee **OFF** unless you are powering an active LNA/antenna (passive DC-shorted antennas will short the bias rail).

### Troubleshooting

| Symptom | Fix |
| :--- | :--- |
| **Linux:** `Failed to open RTL-SDR (-3 / -6)` | Run `sudo modprobe -r dvb_usb_rtl28xxu`, install `udev/99-sdrad-rtlsdr.rules`, replug the dongle, and close Gqrx / `rtl_tcp` / CubicSDR if running. |
| **Windows:** Dongle not found | Re-run **Zadig** on `Bulk-In, Interface (Interface 0)` → `WinUSB` (especially after switching USB ports or a Windows Update) and verify 64-bit `rtlsdr.dll` + `libusb-1.0.dll` are in the `SDRad` folder or Radioconda. |
| **macOS / Windows:** No sound in PyQt6 app | Run `pip install sounddevice` (or use `./sdrad-electron` / `sdrad-electron.bat`, which plays 48 kHz stereo directly through Chromium WebAudio). |

### Where Files Are Saved

| Data | Linux / macOS | Windows |
| :--- | :--- | :--- |
| **Settings, Presets & Lockouts** | `~/.config/sdrad/settings.json` | `%APPDATA%\sdrad\settings.json` |
| **Diagnostic & Error Logs** | `~/.config/sdrad/logs/sdrad.log` | `%APPDATA%\sdrad\logs\sdrad.log` |
| **WAV Recordings & 15s Clips** | `~/Music/SDRad/` | `%USERPROFILE%\Music\SDRad\` |

---

## Architecture

```text
SDRad/
├── electron/
│   ├── package.json           # Electron v35 + electron-builder (Linux AppImage/deb, Win NSIS, macOS DMG)
│   ├── main.js                # Spawns Python RF/DSP server, auto-enables 48 kHz WebAudio, releases USB on quit
│   ├── preload.js             # Secure contextBridge preload
│   └── renderer/              # High-contrast tabletop radio UI (HTML5 Canvas spectrum/waterfall + AudioWorklet)
├── sdrad/
│   ├── server.py              # Zero-dependency localhost HTTP + 22 FPS SSE + 48 kHz Stereo PCM audio server
│   ├── logging_util.py        # Rotating file + in-memory diagnostic & error logger (sdrad.log)
│   ├── international.py       # 7 world regions, regional channel tables & 210+ global presets
│   ├── chirp_io.py            # CHIRP .csv & SDRad .json preset import/export
│   ├── bands.py               # Region-aware band builder & universal Quick-Tune parser
│   ├── presets.py             # Cross-platform JSON persistence (~/.config/sdrad or %APPDATA%\sdrad)
│   ├── main.py                # Native PyQt6 CLI entrypoint
│   ├── engine/
│   │   ├── hardware.py        # Native librtlsdr async driver (15×128 KB URBs + coalesced I2C worker + sysfs)
│   │   ├── soapy_driver.py    # Zero-pip ctypes libSoapySDR CF32 driver with USB-VID pre-filtering
│   │   ├── rtltcp_driver.py   # Pure-Python rtl_tcp://host:port network SDR client
│   │   ├── rds_stereo.py      # 19 kHz pilot-locked FM Stereo + decimated 57 kHz RDS/RBDS (PI/PS/RT/PTY)
│   │   ├── timeshift.py       # 30s Replay/Clip ring buffer, impulse blanker & Wiener voice denoiser
│   │   ├── decoders.py        # CTCSS detector, AFSK1200 APRS, NOAA SAME alerts & 137 MHz APT image
│   │   ├── adsb.py            # 1090 MHz Mode-S DF4/5/11/17/18/20/21 decoder (CRC-24 FEC, Local/Global CPR, squawk, CSV/GeoJSON, SBS-1 :30003)
│   │   ├── adsb_meta.py       # Offline US N-number decoder, ICAO24 country/flag, airline lookup & emitter categories
│   │   ├── dsp.py             # Strided-BLAS polyphase FIR, Auto-Squelch, WFM/NFM/AM/USB/LSB/CW, Welch FFT
│   │   ├── audio.py           # Cross-platform stereo audio (PipeWire/Pulse/PortAudio/sounddevice)
│   │   ├── recorder.py        # Thread-safe 48 kHz 16-bit stereo WAV recorder
│   │   ├── scanner.py         # Wideband FFT Chatter Scanner, anti-skirt check & round-robin Next
│   │   └── controller.py      # Thread-safe RadioController orchestrating DSP, audio listeners & scanners
│   └── ui/                    # Native PyQt6 tabletop radio faceplate & custom QPainter widgets
├── sdrad-electron             # Linux / macOS Electron launcher
├── sdrad-electron.bat         # Windows Electron launcher
├── sdrad-launcher             # Linux / macOS PyQt6 launcher
├── sdrad-launcher.bat         # Windows PyQt6 launcher
├── presets/                   # Ready-to-import CHIRP CSV packs (Airband, Marine, Space/ISS)
├── assets/                    # Hero banner SVG, app icon SVG & live product screenshots
├── scripts/install-desktop.sh # Portable Linux desktop launcher installer
├── udev/99-sdrad-rtlsdr.rules # Non-root RTL-SDR USB permissions rules
├── .github/workflows/
│   ├── ci.yml                 # Headless Ubuntu 24.04 pytest CI workflow
│   └── build-packages.yml     # Manual cross-platform PyInstaller build workflow (Linux/Win/macOS)
└── tests/                     # 48 unit, DSP, ADS-B 1090, Auto-Squelch, RDS, decoder, Electron, multi-SDR & UI tests
```

---

## Verification & Tests

Run the full automated test suite (48 tests covering 1090 MHz Mode-S ADS-B decoding, single-frame Local CPR, Home QTH distance/bearing/polar coverage, offline N-number/airline/country metadata, emergency squawks, CSV/GeoJSON/SBS-1 `:30003` export, Adaptive Auto-Squelch, locked Stereo+RDS real-time DSP budgets, Electron HTTP/SSE/PCM server, FM Stereo + RDS CRC-10/PS/RT, CTCSS, APRS/ISS AFSK1200, NOAA SAME alerts, 137 MHz APT image decoding, 30s Timeshift Replay, Voice Clarity NR, CHIRP `.csv` import/export, international regions, multi-SDR discovery & `rtl_tcp`, live RTL-SDR async streaming, and offscreen PyQt6 UI verification):

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=. pytest -v
```

---

## Contributing & License

Contributions for additional regional presets, Quick-Tune aliases, and SDR backends are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md). Licensed under the [MIT License](LICENSE).

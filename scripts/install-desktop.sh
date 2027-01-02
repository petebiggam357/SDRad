#!/usr/bin/env bash
set -euo pipefail

QUIET=0
if [[ "${1:-}" == "--quiet" ]]; then
  QUIET=1
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="${DATA_HOME}/applications"
ICON_PNG_DIR="${DATA_HOME}/icons/hicolor/512x512/apps"
ICON_SVG_DIR="${DATA_HOME}/icons/hicolor/scalable/apps"
DESKTOP_FILE="${APP_DIR}/sdrad.desktop"

mkdir -p "${APP_DIR}" "${ICON_PNG_DIR}" "${ICON_SVG_DIR}"

if [[ -f "${REPO_DIR}/assets/icon.png" ]]; then
  cp -f "${REPO_DIR}/assets/icon.png" "${ICON_PNG_DIR}/sdrad.png"
fi
if [[ -f "${REPO_DIR}/assets/icon.svg" ]]; then
  cp -f "${REPO_DIR}/assets/icon.svg" "${ICON_SVG_DIR}/sdrad.svg"
fi

# Remove old mixed-case desktop entry if present so COSMIC/GNOME don't show duplicates
rm -f "${APP_DIR}/SDRad.desktop"

cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Name=SDRad
Comment=Effortless Tabletop-Radio SDR Receiver, World Presets & Chatter Scanner
Exec=${REPO_DIR}/sdrad-electron
Icon=sdrad
Terminal=false
StartupWMClass=sdrad
Categories=AudioVideo;Audio;HamRadio;Utility;
Keywords=sdr;radio;rtl-sdr;nooelec;soapysdr;hackrf;airspy;scanner;fm;airband;marine;adsb;
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${DATA_HOME}/icons/hicolor" >/dev/null 2>&1 || true
fi

if [[ "${QUIET}" -eq 0 ]]; then
  echo "Installed desktop launcher: ${DESKTOP_FILE}"
  echo "Installed hicolor icons: ${ICON_PNG_DIR}/sdrad.png"
fi

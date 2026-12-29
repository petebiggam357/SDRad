#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="${APP_DIR}/SDRad.desktop"

mkdir -p "${APP_DIR}"

cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Name=SDRad
Comment=Effortless Tabletop-Radio SDR Receiver, World Presets & Chatter Scanner
Exec=${REPO_DIR}/sdrad-electron
Icon=${REPO_DIR}/assets/icon.png
Terminal=false
StartupWMClass=sdrad-desktop
Categories=AudioVideo;Audio;HamRadio;Utility;
Keywords=sdr;radio;rtl-sdr;nooelec;soapysdr;hackrf;airspy;scanner;fm;airband;marine;
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
fi

echo "Installed desktop launcher: ${DESKTOP_FILE}"

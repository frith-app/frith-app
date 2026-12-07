#!/usr/bin/env bash
# Double-click launcher for macOS Finder.
# Opens Terminal and runs Shiel's one-click installer + Setup Wizard in your browser.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$HERE/install.sh" ]]; then
  exec bash "$HERE/install.sh"
else
  exec bash <(curl -fsSL https://raw.githubusercontent.com/frith-app/frith-app/main/install.sh)
fi

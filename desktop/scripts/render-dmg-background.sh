#!/usr/bin/env bash
# Re-render the macOS DMG background (PNG @1x/@2x + HiDPI TIFF) from desktop/dmg/background.html.
# Needs Google Chrome and macOS tiffutil/sips. Run from anywhere.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)/dmg"
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
[ -x "$chrome" ] || { echo "Chrome not found at: $chrome (set CHROME=...)" >&2; exit 1; }
prof="$(mktemp -d)"; trap 'rm -rf "$prof"' EXIT
shot() { # scale outfile
  "$chrome" --headless=new --disable-gpu --no-first-run --user-data-dir="$prof" \
    --allow-file-access-from-files --hide-scrollbars --default-background-color=00000000 \
    --force-device-scale-factor="$1" --window-size=640,440 --virtual-time-budget=3000 \
    --screenshot="$2" "file://$here/background.html" >/dev/null 2>&1
}
shot 1 "$here/background.png"
shot 2 "$here/background@2x.png"
tiffutil -cathidpicheck "$here/background.png" "$here/background@2x.png" -out "$here/background.tiff"
for f in background.png background@2x.png; do sips -g pixelWidth -g pixelHeight "$here/$f" | tail -2 | tr '\n' ' '; echo "$f"; done

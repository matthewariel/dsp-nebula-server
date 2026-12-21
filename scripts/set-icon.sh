#!/usr/bin/env bash
# Puts a new app icon in place: checks SRC.png (scripts/check-icon.py: a still PNG, square, 256x256 or 512x512,
# under 200 KB) and copies it to assets/icon.png, which the Unraid template and ca_profile.xml point to.
# It does not resize: scale a bigger picture down first. scripts/make-icon.py still draws the original icon.
# Usage: scripts/set-icon.sh SRC.png
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# -ne 1 ]]; then echo "Usage: $0 SRC.png" >&2; exit 2; fi
src="$1"
python3 "$here/check-icon.py" "$src" || { echo "Not changed: assets/icon.png" >&2; exit 1; }
cp -- "$src" "$here/../assets/icon.png"
chmod 644 "$here/../assets/icon.png"
echo "assets/icon.png replaced; commit it (the template's Icon URL reads it from main)."

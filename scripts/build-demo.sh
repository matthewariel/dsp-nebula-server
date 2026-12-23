#!/usr/bin/env bash
# Builds the demo site into OUTDIR: the real page (web/) with a fake server that runs in the visitor's browser (demo/).
# Only static files, and only relative paths, so it works from any folder of any web server.
#   OUTDIR/index.html   sends people on to demo/ (GitHub Pages publishes the whole folder, and the demo is one part of it)
#   OUTDIR/demo/        the demo; the files of demo/ here go into its folder parts/
#   web/app.js, views.js, tracker.js and fonts/ are copied as they are; index.html gets demo/head.html, bar.html,
#   foot.html and demo/page.js.
# DEMO_URL: the address the demo will have (with its demo/), for the link's picture (Discord wants a full one). DEMO_VERSION: the image version
# to show, a release x.y.z (default: the newest one in notices.json; set it when web/ has more than that release). The
# game and Nebula versions are the Dockerfile's.
# Usage: scripts/build-demo.sh OUTDIR
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $# == 1 && -n "$1" ]] || { echo "Usage: scripts/build-demo.sh OUTDIR" >&2; exit 2; }
out="$1"
# Only an empty folder or an older demo is written over.
if [[ -e "$out" && ! -f "$out/demo/parts/server.js" ]] && [[ ! -d "$out" || -n "$(ls -A "$out")" ]]; then
  echo "$out is not empty and not a demo; choose another folder" >&2; exit 1
fi
url="${DEMO_URL:-https://matthewariel.github.io/dsp-nebula-server/demo/}"
site="$out/demo"
mkdir -p "$site/parts"
rm -rf "$site/fonts"
cp "$root/demo/root.html" "$out/index.html"
cp "$root"/web/{app,views,tracker}.js "$site/"
cp -R "$root/web/fonts" "$site/fonts"
cp "$root"/demo/*.js "$root"/demo/page.css "$root"/demo/preview.png "$site/parts/"
python3 - "$root" "$site" "${url%/}/" "${DEMO_VERSION:-}" <<'PY'
import json, re, sys
from pathlib import Path
root, out, url, version = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
docker = (root / "Dockerfile").read_text()
pin = lambda name: re.search(rf"^ARG {name}=(\S+)$", docker, re.M).group(1)
version = version or json.loads((root / "notices.json").read_text())["latest"]
if not re.fullmatch(r"https?://[A-Za-z0-9.:/_-]+/", url) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
    sys.exit("DEMO_URL is not a plain address, or DEMO_VERSION is not a release (x.y.z)")
part = lambda name: (root / "demo" / name).read_text()
head = part("head.html").replace("@URL@", url).replace("@VERSIONS@", f"{version} {pin('DSP_GAME_VERSION')} {pin('NEBULA_VERSION')}")
page = (root / "web" / "index.html").read_text()
# Each place must be there exactly once: a change of index.html that moves one stops the build.
for old, new in (("<title>DSP Nebula server</title>\n", head), ("<body>\n", "<body>\n" + part("bar.html")),
                 ('<dialog id="dlg">', part("foot.html") + '<dialog id="dlg">'),
                 ('<script type="module" src="app.js">', '<script type="module" src="parts/page.js"></script>\n<script type="module" src="app.js">')):
    if page.count(old) != 1:
        sys.exit(f"web/index.html: {old.strip()!r} is there {page.count(old)} times, not once; see scripts/build-demo.sh")
    page = page.replace(old, new)
# So are the places of the page that demo/places.js and demo/page.css name: a renamed id or class stops the build too.
# In app.js they are the strings after id:, class: and className =.
script = (root / "web" / "app.js").read_text()
ids = set(re.findall(r'\bid="([^"]+)"', page) + re.findall(r"\bid: '([^']+)'", script))
classes = " ".join(re.findall(r'\bclass="([^"]+)"', page) + re.findall(r"\bclass(?:Name =|:) (`[^`]*`|'[^']*'|[^,{}\n]*)", script))
classes = set(re.findall(r"[\w-]+", re.sub(r"\$\{.*?\}", " ", classes)))
css = re.sub(r"(?s)/\*.*?\*/|\{[^{}]*\}", " ", part("page.css"))
names = re.findall(r"([#.])([A-Za-z][\w-]*)", css + " ".join(re.findall(r": '([^']+)'", part("places.js"))))
gone = sorted({kind + name for kind, name in names if not name.startswith("demo-") and name not in (ids if kind == "#" else classes)})
if gone:
    sys.exit(f"demo/places.js or demo/page.css names what web/index.html and web/app.js do not have (any more): {', '.join(gone)}")
(out / "index.html").write_text(page)
PY
echo "The demo is in $out ($(du -sh "$out" | cut -f1)). Look at it: python3 -m http.server -b 127.0.0.1 -d $out 8000"

#!/usr/bin/env bash
# Offline checks of the repository itself: the Unraid template and ca_profile.xml (fields Community Applications
# needs, links to this repository, the icon), the compose file, the workflow (actions pinned by commit), the
# Dockerfile's pinned base, the icon (made by scripts/make-icon.py, not animated), and the syntax of every script.
# Also: the advice for an appdata folder on an Unraid user share (shfs) is in the template, README, docs, log line and
# page, and the template's Appdata volume is what the container's check looks at (on and off, with a made-up mountinfo).
# Usage: tests/test-repo.sh
# shellcheck disable=SC2016  # check takes code to eval later, in single quotes on purpose
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
fails=0; checks=0
ok() { checks=$((checks + 1)); }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); echo "FAIL $*"; }
check() { if eval "$2"; then ok; else bad "$1"; fi; }

repo_url=https://github.com/matthewariel/dsp-nebula-server
raw=https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main
image=ghcr.io/matthewariel/dsp-nebula-server

# --- templates: one file per app, each checked
python3 - "$repo_url" "$raw" "$image" templates/*.xml <<'PY' || fails=$((fails + 1))
import re, sys, xml.etree.ElementTree as ET
repo, raw, image, files = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
problems, names = [], set()
for f in files:
    r = ET.parse(f).getroot()
    t = lambda tag: (r.findtext(tag) or "").strip()
    def need(cond, what):
        if not cond:
            problems.append(f"{f}: {what}")
    need(r.tag == "Container" and r.get("version") == "2", "not a version 2 Container template")
    need(t("Name").startswith("Dyson-Sphere-Program-") and re.fullmatch(r"[A-Za-z0-9-]+", t("Name")),
         "Name must start with Dyson-Sphere-Program- (letters, digits, dashes)")
    need(t("Name") != "Dyson-Sphere-Program", "Name clashes with a plain Dyson-Sphere-Program template")
    need(t("Name") not in names, "two templates with the same Name"); names.add(t("Name"))
    need(t("Repository") == f"{image}:latest", f"Repository is not {image}:latest")
    need(t("TemplateURL") == f"{raw}/{f}", "TemplateURL is not the raw URL of this file")
    need(t("Support") == f"{repo}/issues", "Support is not this repository's issues")
    need(t("Project") == repo, "Project is not this repository")
    need(t("Icon") == f"{raw}/assets/icon.png", "Icon is not assets/icon.png of this repository")
    need(t("Category") in ("GameServers:",), "Category is not GameServers:")
    need(t("Overview").startswith("Dyson Sphere Program (DSP)"), "Overview does not open with Dyson Sphere Program (DSP)")
    terms = t("ExtraSearchTerms").split()
    need(all(w in terms for w in "dyson sphere program dsp nebula multiplayer dedicated server".split()),
         "ExtraSearchTerms lacks some of: dyson sphere program dsp nebula multiplayer dedicated server")
    for tag in ("Overview", "Requires"):
        need("<" not in t(tag) and ">" not in t(tag) and "&lt;" not in t(tag), f"{tag} has something that reads as an HTML tag")
    need(re.fullmatch(r"(--init|--stop-timeout=\d+)( (--init|--stop-timeout=\d+))*", t("ExtraParams")) is not None,
         "ExtraParams holds more than --init and --stop-timeout")
    for c in r.findall("Config"):
        need("<" not in (c.get("Description") or ""), f"Config {c.get('Name')}: description reads as HTML")
p = ET.parse("ca_profile.xml").getroot()
if not (p.findtext("Profile") or "").strip():
    problems.append("ca_profile.xml: empty Profile")
if (p.findtext("Icon") or "").strip() != f"{raw}/assets/icon.png":
    problems.append("ca_profile.xml: Icon is not assets/icon.png of this repository")
if (p.findtext("WebPage") or "").strip() != repo:
    problems.append("ca_profile.xml: WebPage is not this repository")
for x in problems:
    print("FAIL", x)
sys.exit(1 if problems else 0)
PY
ok

# --- names: the repository and the image under their one name everywhere
check "compose uses the image" 'grep -q "image: $image:latest" docker-compose.yml'
old="$(git ls-files -z --cached --others --exclude-standard 2>/dev/null | xargs -0 grep -l -E 'dsp-nebula-docker|matthewariel/dsp-server|ghcr\.io/[a-z]+/dsp-server' -- 2>/dev/null | grep -v '^tests/test-repo.sh$' || true)"
check "no old repository or image names (${old//$'\n'/ })" '[[ -z "$old" ]]'

# --- icon: the committed file is what the script draws, a PNG and not animated (no acTL chunk).
# The pixels are compared, not the file bytes: zlib builds (zlib, zlib-ng) compress the same pixels differently.
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
python3 scripts/make-icon.py "$tmp/icon.png" >/dev/null
same_pixels() {
  python3 - "$1" "$2" <<'PIXELS'
import struct, sys, zlib
def pixels(path):
    data, pos, idat, head = open(path, "rb").read(), 8, b"", None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IHDR": head = data[pos + 8:pos + 8 + n]
        if kind == b"IDAT": idat += data[pos + 8:pos + 8 + n]
        pos += 12 + n
    return head, zlib.decompress(idat)
sys.exit(0 if pixels(sys.argv[1]) == pixels(sys.argv[2]) else 1)
PIXELS
}
check "assets/icon.png has the pixels scripts/make-icon.py draws" 'same_pixels assets/icon.png "$tmp/icon.png"'
check "icon is a PNG" '[[ "$(head -c 8 assets/icon.png | od -An -tx1 | tr -d " \n")" == 89504e470d0a1a0a ]]'
check "icon is not animated" '! grep -q acTL assets/icon.png'

# --- licence: one SPDX id for this project, the same in the image label, the templates, README and notices
spdx="$(sed -n 's/.*org\.opencontainers\.image\.licenses="\([^"]*\)".*/\1/p' Dockerfile)"
check "image licence label is GPL-3.0-only or GPL-3.0-or-later ($spdx)" '[[ "$spdx" == GPL-3.0-only || "$spdx" == GPL-3.0-or-later ]]'
for f in templates/*.xml; do check "$f: <License> is $spdx" 'grep -q "<License>$spdx</License>" "$f"'; done
check "README names $spdx" 'grep -q "^$spdx, see \[LICENSE\](LICENSE)" README.md'
check "THIRD-PARTY-NOTICES names $spdx" 'grep -q "are under the $spdx, see" THIRD-PARTY-NOTICES.md'

# --- build: base pinned by digest, packages from a dated snapshot
check "base image pinned by digest" 'grep -qE "^FROM [a-z/]+:[a-z0-9.-]+@sha256:[0-9a-f]{64}$" Dockerfile'
check "package snapshot pinned" 'grep -qE "^ARG ARCH_SNAPSHOT=[0-9]{4}/[0-9]{2}/[0-9]{2}$" Dockerfile'

# --- workflows: every action pinned by a full commit id, no pull_request_target, write access only where it pushes
for wf in .github/workflows/*.yml; do
  unpinned="$(grep -E '^\s*(-\s*)?uses:' "$wf" | grep -vE 'uses:\s*[^@[:space:]]+@[0-9a-f]{40}(\s|$)' || true)"
  check "$wf: actions pinned by commit (${unpinned})" '[[ -z "$unpinned" ]]'
  check "$wf: no pull_request_target" '! grep -q pull_request_target "$wf"'
  check "$wf: packages: write appears once" '[[ "$(grep -c "packages: write" "$wf")" -le 1 ]]'
done

# --- release tags: "latest" only goes to the newest <nebula>-r<N>, compared by number
newest() { printf '%s\n' "$@" | scripts/newest-release.sh; }
check "newest release: by number" '[[ "$(newest 0.9.27-r2 0.9.27-r10 0.9.9-r30 0.10.1-r1 v1 0.10.1-r1-test)" == 0.10.1-r1 ]]'
check "newest release: a later fix for an older Nebula is not newest" '[[ "$(newest 0.9.28-r1 0.9.27-r3)" == 0.9.28-r1 ]]'
check "newest release: revisions by number" '[[ "$(newest 0.9.27-r9 0.9.27-r10)" == 0.9.27-r10 ]]'

# --- storage on an Unraid user share: the default stays /mnt/user, the advice is everywhere it should be
pool_path=/mnt/cache/appdata/dyson-sphere-program-nebula
appdata_field() {  # appdata_field TEMPLATE ATTRIBUTE: an attribute of the template's Appdata config
  python3 -c 'import sys, xml.etree.ElementTree as E
c = [c for c in E.parse(sys.argv[1]).getroot().findall("Config") if c.get("Name") == "Appdata"]
print(c[0].get(sys.argv[2]) if c else "")' "$1" "$2"
}
for f in templates/*.xml; do
  target="$(appdata_field "$f" Target)"; default="$(appdata_field "$f" Default)"; desc="$(appdata_field "$f" Description)"
  over="$(python3 -c 'import sys, xml.etree.ElementTree as E; print(E.parse(sys.argv[1]).getroot().findtext("Overview"))' "$f")"
  check "$f: Appdata default stays /mnt/user/appdata/... ($default)" '[[ "$default" == /mnt/user/appdata/* ]]'
  for what in "$pool_path" "23 min"; do
    check "$f: Appdata description names '$what'" '[[ "$desc" == *"$what"* ]]'
    check "$f: Overview names '$what'" '[[ "$over" == *"$what"* ]]'
  done
  # The container's check looks at the folder the template mounts: on through shfs, off on the pool's own file system.
  mi="$tmp/mountinfo"
  printf '%s\n' "600 500 0:61 / / rw - overlay overlay rw" "700 600 0:52 /appdata/x $target rw,noatime - fuse.shfs shfs rw" >"$mi"
  check "$f: Appdata ($target) on shfs is noticed" '[[ -n "$target" && "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_shfs")" == "$target" ]]'
  printf '%s\n' "600 500 0:61 / / rw - overlay overlay rw" "700 600 0:52 /appdata/x $target rw,noatime - btrfs /dev/nvme0n1p1 rw" >"$mi"
  check "$f: Appdata on a pool is not" '[[ -z "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_shfs")" ]]'
done
for f in README.md docs/how-it-works.md; do
  for what in "$pool_path" "23 min" "1 min" "47 s" "not like-for-like" "## Storage on Unraid"; do
    check "$f names '$what'" 'grep -qF -- "$what" "$f"'
  done
done
check "no exclusive-shares advice anywhere" '! grep -rniE "exclusive share|Permit exclusive|stop the array" --exclude-dir=.git --exclude-dir=tests --exclude=LICENSE .'
check "README: install step points to the storage advice" 'grep -qF "See [Storage on Unraid](#storage-on-unraid)." README.md'
check "README: troubleshooting row for the Storage: line" 'grep -qE "^\| The first start takes a long time .*Storage:" README.md'
# The log line and the page say the same thing.
for what in "$pool_path" "when the appdata share is kept on that pool only" "That works, but"; do
  check "log line names '$what'" 'grep "^STORAGE_NOTE=" bin/lib.sh | grep -qF -- "$what"'
  check "page note names '$what'" 'grep -qF -- "$what" web/tracker.js'
done

# --- every script parses
for f in bin/entrypoint.sh bin/lib.sh bin/firstrun.sh bin/server.sh bin/steam-login.sh scripts/*.sh tests/*.sh; do
  check "bash -n $f" 'bash -n "$f"'
done
for f in bin/dsp-mods scripts/make-icon.py tests/test_mods.py; do
  check "python syntax $f" 'python3 -c "import ast, sys; ast.parse(open(sys.argv[1]).read())" "$f"'
done
# The setup page: its script and the list of steps parse as JavaScript modules (when node is there).
if command -v node >/dev/null; then
  sed -n '/<script type="module">/,/<\/script>/{/<\/\?script/d;p}' web/index.html >"$tmp/page.mjs"
  cp web/tracker.js "$tmp/tracker.mjs"
  for f in "$tmp/page.mjs" "$tmp/tracker.mjs" tests/test-tracker.mjs; do check "node --check ${f##*/}" 'node --check "$f"'; done
  check "the page loads tracker.js" 'grep -q "from '"'"'./tracker.js'"'"'" web/index.html'
fi

if ((fails)); then echo "$fails of $checks checks failed"; exit 1; fi
echo "All $checks checks passed"

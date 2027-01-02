#!/usr/bin/env bash
# Offline checks of the repository itself: the Unraid template and ca_profile.xml (fields Community Applications
# needs, links to this repository, the icon), the compose file, the workflow (actions pinned by commit), the
# Dockerfile's pinned base, the icon (a square PNG of a sensible size, not animated), and the syntax of every script.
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
    # The container's name on Unraid: short and lower case, as the compose file's container_name.
    need(t("Name") == "dsp-nebula", "Name is not dsp-nebula")
    need(t("Name") not in names, "two templates with the same Name"); names.add(t("Name"))
    need(t("Repository") == f"{image}:latest", f"Repository is not {image}:latest")
    need(t("TemplateURL") == f"{raw}/{f}", "TemplateURL is not the raw URL of this file")
    # Support: this repository's issues, or an Unraid forum [Support] thread (a one-line change in the template).
    need(t("Support") == f"{repo}/issues" or re.fullmatch(r"https://forums\.unraid\.net/topic/\d+-[a-z0-9-]+/?", t("Support")),
         "Support is neither this repository's issues nor an Unraid forum thread")
    need(t("Project") == repo, "Project is not this repository")
    need(t("Icon") == f"{raw}/assets/icon.png", "Icon is not assets/icon.png of this repository")
    need(t("Category") in ("GameServers:",), "Category is not GameServers:")
    need(t("Overview").startswith("Dyson Sphere Program (DSP)"), "Overview does not open with Dyson Sphere Program (DSP)")
    # Short and sweet: details live in the README and the settings' help texts.
    need(len(re.findall(r"[.!?](\s|$)", t("Overview"))) <= 3 and len(t("Overview")) <= 600, "Overview is longer than 3 sentences / 600 characters")
    need("README" in t("Overview") and "Memory" in t("Overview"), "Overview does not point to Memory in the README")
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

# --- docs/screenshots (scripts/screenshots.py): a forum post shows these five files live from the main branch and keeps the
# width and height they had when it was written. Another name leaves a hole there, another size shows them squeezed.
shots_problem="$(python3 - <<'PY'
import struct
from pathlib import Path
names, folder, out = ["backups", "saves", "server", "settings", "setup"], Path("docs/screenshots"), []
got = sorted(p.name for p in folder.glob("*"))
if got != [f"{n}.png" for n in names]:
    out.append(f"the files are {', '.join(got) or 'missing'}, not {', '.join(names)} (.png)")
for p in sorted(folder.glob("*.png")):
    d = p.read_bytes()
    size = struct.unpack(">II", d[16:24]) if d[:8] == b"\x89PNG\r\n\x1a\n" else "no PNG"
    if size != (1280, 900):
        out.append(f"{p.name} is {size}, not 1280x900")
    if len(d) >= 300_000:
        out.append(f"{p.name} has {len(d)} bytes, not below 300000")
print("; ".join(out))
PY
)"
check "docs/screenshots: five names, 1280x900, below 300 kB. They must never change: a forum post shows these files from main and keeps the size of its first day${shots_problem:+ ($shots_problem)}" '[[ -z "$shots_problem" ]]'
check "README shows the five screenshots" '[[ "$(grep -oE "\(docs/screenshots/[a-z]+\.png\)" README.md | sort -u | wc -l)" == 5 ]]'

# --- icon: assets/icon.png (see assets/ICON.md): a PNG, square, 256x256, small, not animated (no acTL chunk).
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
icon_size() { python3 -c 'import struct, sys; d = open(sys.argv[1], "rb").read(24); print("%dx%d" % struct.unpack(">II", d[16:24]))' "$1"; }
check "icon is 256x256 ($(icon_size assets/icon.png))" '[[ "$(icon_size assets/icon.png)" == 256x256 ]]'
check "icon is under 200 KB" '[[ "$(stat -c %s assets/icon.png)" -lt 204800 ]]'
check "icon has its source note" 'grep -q "Nano Banana" assets/ICON.md'
check "README: Credits name the icon's source" 'grep -qF "was made by Matthew with Nano" README.md'
check "icon: $(python3 scripts/check-icon.py assets/icon.png 2>&1)" 'python3 scripts/check-icon.py assets/icon.png >/dev/null'
check "icon is a PNG" '[[ "$(head -c 8 assets/icon.png | od -An -tx1 | tr -d " \n")" == 89504e470d0a1a0a ]]'
check "icon is not animated" '! grep -q acTL assets/icon.png'
check "icon is under 200 KB" '(( $(stat -c %s assets/icon.png) < 204800 ))'
check "template and ca_profile point to assets/icon.png on main" 'grep -qF "<Icon>https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/assets/icon.png</Icon>" templates/dyson-sphere-program-nebula.xml && grep -qF "<Icon>https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/assets/icon.png</Icon>" ca_profile.xml'
# The original drawing still works (the fallback), and the checker and set-icon.sh do what they say.
python3 - "$tmp" <<'PNGS'
import struct, sys, zlib
def png(path, w, h, extra=b"", pad=0):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"".join(b"\0" + b"\0\0\0" * w for _ in range(h))
    body = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + extra
    body += chunk(b"IDAT", zlib.compress(rows)) + (chunk(b"tEXt", b"pad\0" + b"x" * pad) if pad else b"")
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + body + chunk(b"IEND", b""))
d = sys.argv[1]
png(f"{d}/ok512.png", 512, 512)
png(f"{d}/wide.png", 512, 256)
png(f"{d}/small.png", 128, 128)
png(f"{d}/big.png", 256, 256, pad=210 * 1024)
png(f"{d}/anim.png", 256, 256, extra=struct.pack(">I", 8) + b"acTL" + b"\0" * 8 + b"\0\0\0\0")
open(f"{d}/notpng.png", "wb").write(b"GIF89a" + b"\0" * 40)
PNGS
check "check-icon: 512x512 is fine" 'python3 scripts/check-icon.py "$tmp/ok512.png" >/dev/null'
for bad in wide small big anim notpng; do
  check "check-icon: refuses $bad.png" '! python3 scripts/check-icon.py "$tmp/$bad.png" >/dev/null'
done
mkdir -p "$tmp/repo/scripts" "$tmp/repo/assets"
cp scripts/set-icon.sh scripts/check-icon.py "$tmp/repo/scripts/"
cp assets/icon.png "$tmp/repo/assets/icon.png"
check "set-icon.sh: refuses a bad picture and leaves the icon" '! "$tmp/repo/scripts/set-icon.sh" "$tmp/wide.png" >/dev/null 2>&1 && cmp -s assets/icon.png "$tmp/repo/assets/icon.png"'
check "set-icon.sh: copies a good one into assets/icon.png" '"$tmp/repo/scripts/set-icon.sh" "$tmp/ok512.png" >/dev/null && cmp -s "$tmp/ok512.png" "$tmp/repo/assets/icon.png"'

# --- license: one SPDX id for this project, the same in the image label, the templates, README and notices
spdx="$(sed -n 's/.*org\.opencontainers\.image\.licenses="\([^"]*\)".*/\1/p' Dockerfile)"
check "image license label is GPL-3.0-only or GPL-3.0-or-later ($spdx)" '[[ "$spdx" == GPL-3.0-only || "$spdx" == GPL-3.0-or-later ]]'
for f in templates/*.xml; do check "$f: <License> is $spdx" 'grep -q "<License>$spdx</License>" "$f"'; done
check "README names $spdx" 'grep -q "^$spdx, see \[LICENSE\](LICENSE)" README.md'
check "THIRD-PARTY-NOTICES names $spdx" 'grep -q "are under the $spdx, see" THIRD-PARTY-NOTICES.md'

# --- build: base pinned by digest, packages from a dated snapshot
check "base image pinned by digest" 'grep -qE "^FROM [a-z/]+:[a-z0-9.-]+@sha256:[0-9a-f]{64}$" Dockerfile'
check "package snapshot pinned" 'grep -qE "^ARG ARCH_SNAPSHOT=[0-9]{4}/[0-9]{2}/[0-9]{2}$" Dockerfile'

# --- workflows: every action pinned by a full commit id (a workflow of this repository is of the same commit anyway), no
# pull_request_target, write access only where it pushes
for wf in .github/workflows/*.yml; do
  unpinned="$(grep -E '^\s*(-\s*)?uses:' "$wf" | grep -vE 'uses:\s*([^@[:space:]]+@[0-9a-f]{40}|\./\.github/workflows/[a-z]+\.yml)(\s|$)' || true)"
  check "$wf: actions pinned by commit (${unpinned})" '[[ -z "$unpinned" ]]'
  check "$wf: no pull_request_target" '! grep -q pull_request_target "$wf"'
  check "$wf: packages: write only in the dev and release jobs" '[[ "$(grep -c "packages: write" "$wf")" -le 2 ]]'
done

# --- release tags: v<MAJOR>.<MINOR>.<PATCH>, ranked by number above the old <nebula>-r<N> tags
newest() { printf '%s\n' "$@" | scripts/newest-release.sh; }
check "newest release: SemVer by number" '[[ "$(newest v1.9.3 v1.10.0 v1.2.10 v2.0.0-rc1 v1 v01.0.0 1.0.0)" == v1.10.0 ]]'
check "newest release: a v-tag ranks above every <nebula>-r<N>" '[[ "$(newest 0.9.27-r2 v1.0.0 0.10.99-r9)" == v1.0.0 ]]'
check "newest release: old tags still compared by number" '[[ "$(newest 0.9.27-r2 0.9.27-r10 0.9.9-r30 0.10.1-r1 0.10.1-r1-test)" == 0.10.1-r1 ]]'
check "newest release: dates are not release tags" '[[ "$(newest v1.0.0 2026.12.20 2026.12.20.2)" == v1.0.0 ]]'
check "newest release: --sorted lists oldest first" '[[ "$(printf "%s\n" v1.0.1 0.9.27-r2 v1.0.0 | scripts/newest-release.sh --sorted | tr "\n" " ")" == "0.9.27-r2 v1.0.0 v1.0.1 " ]]'
check "newest release: no tags, no output" '[[ -z "$(newest)" ]]'
demo_on="$(sed -n '/^on:/,/^permissions:/p' .github/workflows/demo.yml)"
check "demo workflow: only by hand or called" '[[ "$demo_on" == *"workflow_dispatch:"*"workflow_call:"* && ! "$demo_on" =~ push|branches|schedule|pull_request|workflow_run ]]'
check "demo workflow: called once, after the release is out" '[[ "$(grep -c "uses: ./.github/workflows/demo.yml" .github/workflows/build.yml)" == 1 ]] && sed -n "/^  demo:/,\$p" .github/workflows/build.yml | grep -qx "    needs: release"'
# Its first step, as it is, in a made-up repository: which release the demo is made of.
demo_step="$(sed -n '/id: which/,/^      - /p' .github/workflows/demo.yml | sed -n 's/^          //p')"
demo_repo="$tmp/demo-repo"; mkdir -p "$demo_repo/scripts" && cp scripts/newest-release.sh "$demo_repo/scripts/"
(
  set -e; cd "$demo_repo"; export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
  git init -q -b main; git config user.name test; git config user.email test@example.invalid
  save() { echo "$1" >which; git add -A; git commit -qm "$1"; }
  save old; git tag v1.1.0
  : >scripts/build-demo.sh; chmod +x scripts/build-demo.sh; save new; git tag v1.2.0
  git checkout -q -b fix v1.1.0; save fix; git tag v1.1.1
  git checkout -q main; save ahead
) >/dev/null 2>&1 || echo "could not make the repository for the demo's checks"
demo_of() {  # demo_of TYPE NAME: what a run on that branch or tag takes: "files version publish"
  git -C "$demo_repo" checkout -q "$2" -- && : >"$tmp/demo-env" && : >"$tmp/demo-out"
  (cd "$demo_repo" && GITHUB_REF_TYPE="$1" GITHUB_REF_NAME="$2" GITHUB_ENV="$tmp/demo-env" GITHUB_OUTPUT="$tmp/demo-out" \
    bash -eo pipefail -c "$demo_step" >/dev/null 2>&1) || { echo failed; return; }
  echo "$(cat "$demo_repo/which") $(sed -n 's/^DEMO_VERSION=//p' "$tmp/demo-env") $(sed -n 's/^publish=//p' "$tmp/demo-out")"
}
check "demo workflow: a release is published" '[[ "$(demo_of tag v1.2.0)" == "new 1.2.0 yes" ]]'
check "demo workflow: by hand it is the newest release, not the branch" '[[ "$(demo_of branch main)" == "new 1.2.0 yes" ]]'
check "demo workflow: a fix for an older line does not take the demo back" '[[ "$(demo_of tag v1.1.1)" == *" no" ]]'
git -C "$demo_repo" tag -d v1.2.0 >/dev/null
check "demo workflow: a release without a demo stops it" '[[ "$(demo_of branch main)" == failed ]]'
check "demo workflow: write access only in the publish job" '! sed "/^  publish:/,\$d" .github/workflows/demo.yml | grep -q ": write"'
check "workflow: release tags are v-tags only" 'grep -qF "tags: ['"'"'v[0-9]+.[0-9]+.[0-9]+'"'"']" .github/workflows/build.yml && ! grep -qE "^ +tags:.*-r\[0-9\]" .github/workflows/build.yml'
check "workflow: refuses a tag that is not vMAJOR.MINOR.PATCH" 'grep -qF "is not vMAJOR.MINOR.PATCH (like v1.0.0)" .github/workflows/build.yml'
check "workflow: release only from main" 'grep -qF "merge-base --is-ancestor \"\$GITHUB_SHA\" origin/main" .github/workflows/build.yml'
check "workflow: pushes dev and dev-<commit> on dev" 'grep -qF "scripts/build.sh \"\$IMAGE:dev\" \"\$IMAGE:\$SHORT\"" .github/workflows/build.yml'
check "workflow: the dev job never pushes latest" '! awk "/^  dev:/,/^  release:/" .github/workflows/build.yml | grep -q latest'
check "workflow: the build job (pull requests, main) cannot push" '! awk "/^  build:/,/^  dev:/" .github/workflows/build.yml | grep -qE "packages: write|docker push|docker login"'
check "workflow: release notes from scripts/release-notes.sh" 'grep -qF "scripts/release-notes.sh \"\$GITHUB_REF_NAME\"" .github/workflows/build.yml'
notes_rc=0; notes="$(scripts/release-notes.sh HEAD 9.99 2>/dev/null)" || notes_rc=$?
check "release notes: work for HEAD (exit 0)" '[[ $notes_rc == 0 ]]'
check "release notes: a non-empty line follows \"## Changes\"" '[[ -n "$(sed -n "/^## Changes\$/,\$p" <<<"$notes" | sed 1d | grep -m1 -v "^[[:space:]]*\$")" ]]'
game_pin="$(sed -n "s/^ARG DSP_GAME_VERSION=//p" Dockerfile)"; nebula_pin="$(sed -n "s/^ARG NEBULA_VERSION=//p" Dockerfile)"
check "release notes: first line names the pinned game and Nebula" '[[ "$(head -n 1 <<<"$notes")" == "**For Dyson Sphere Program $game_pin and Nebula $nebula_pin** (tested together; the container keeps both up to date by itself)" ]]'
check "release notes: then the Wine version" '[[ "$(sed -n 3p <<<"$notes")" == "Wine 9.99" ]]'
check "the proof of the backup scenarios fits this dsp-backup (tests/torture_prove.py)" 'python3 tests/torture_prove.py --fits'
check "workflow runs the backup scenarios, with new numbers every time" 'grep -qE "run: python3 tests/torture_backup.py --seconds 60$" .github/workflows/build.yml'
# An action is left out when dsp-backup lacks its command, so a changed help text must not switch actions off unseen.
check "the backup scenarios leave no action out for a command that is there" '! python3 tests/torture_backup.py --list | sed -n "s/.*has no .world \([a-z-]*\).*/\1/p" | grep -qFf - bin/dsp-backup'
check "workflow runs the backup tests in the image" 'grep -qF "dsp-nebula-server:ci tests/test_backup.py" .github/workflows/build.yml'

# --- notices.json: what running servers read from main (CONTRIBUTING, Update notices). Every entry must be one that
# bin/dsp-notice shows as it is, no notice may ask for a release that is not out, and latest must be a published one
# (a tag; not checked in a checkout without tags).
notices_ok() {  # notices_ok FILE [TAG ...]: prints what is wrong
  python3 - "$@" <<'PY'
import importlib.machinery, importlib.util, json, re, sys
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("dsp_notice", "bin/dsp-notice")
nt = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_notice", loader))
loader.exec_module(nt)
problems = []
try:
    raw = json.load(open(sys.argv[1]))
    data = nt.clean(raw)
except ValueError as err:
    raw, data = None, None
    problems.append(f"not JSON: {err}")
if raw is not None and data is None:
    problems.append('needs "v": 1 and a list of notices')
if data:
    latest = nt.version(data["latest"])
    if not latest:
        problems.append("latest is not x.y.z")
    if data["notices"] != [{k: n.get(k) for k in ("id", "level", "below", "title", "text")} if isinstance(n, dict) else n
                           for n in raw["notices"]]:
        problems.append("a notice would be left out or changed (id, level, below, title up to 80, text up to 400, "
                        "at most 5, no id twice, plain characters)")
    for n in data["notices"]:
        if latest and nt.version(n["below"]) > latest:
            problems.append(f"{n['id']}: below {n['below']} is newer than latest")
        if re.search(r"https?://|www\.", n["title"] + n["text"]):
            problems.append(f"{n['id']}: no links")
    tags = [t[1:] for t in sys.argv[2:] if nt.version(t[1:])]
    if tags and data["latest"] not in tags:
        problems.append(f"latest {data['latest']} is not a published release")
print("; ".join(problems))
PY
}
mapfile -t release_tags < <(git tag -l 'v*' 2>/dev/null)
wrong="$(notices_ok notices.json "${release_tags[@]}")"
check "notices.json is right (${wrong})" '[[ -z "$wrong" ]]'
note='{"id": "a", "level": "critical", "below": "1.1.1", "title": "t", "text": "x"}'
notices_case() { printf '%s' "$1" >"$tmp/notices.json"; notices_ok "$tmp/notices.json" v1.1.0 v1.1.1; }
check "notices check: a good one" '[[ -z "$(notices_case "{\"v\": 1, \"latest\": \"1.1.1\", \"notices\": [$note]}")" ]]'
check "notices check: latest that is not published" '[[ "$(notices_case "{\"v\": 1, \"latest\": \"1.1.2\", \"notices\": []}")" == *"not a published release"* ]]'
check "notices check: below newer than latest" '[[ "$(notices_case "{\"v\": 1, \"latest\": \"1.1.0\", \"notices\": [$note]}")" == *"newer than latest"* ]]'
check "notices check: a level it does not know" '[[ "$(notices_case "{\"v\": 1, \"latest\": \"1.1.1\", \"notices\": [${note/critical/urgent}]}")" == *"left out"* ]]'
check "notices check: a link" '[[ "$(notices_case "{\"v\": 1, \"latest\": \"1.1.1\", \"notices\": [${note/\"x\"/\"see https://x\"}]}")" == *"no links"* ]]'
check "notices check: not JSON" '[[ "$(notices_case "{")" == *"not JSON"* ]]'
check "dsp-notice reads notices.json of this repository's main" 'grep -qF "\"$raw/notices.json\"" bin/dsp-notice'
check "the page and the log link to the releases page, fixed in the code" 'grep -qF "RELEASES = '"'"'$repo_url/releases'"'"'" web/views.js && grep -qF "RELEASES = \"$repo_url/releases\"" bin/dsp-notice'
check "workflow and CONTRIBUTING run the update notice tests" 'grep -qF "python3 tests/test_notice.py" .github/workflows/build.yml && grep -qF "python3 tests/test_notice.py" CONTRIBUTING.md'
check "README: what the update notices send and how to turn them off" 'grep -qF "### Important updates" README.md && grep -qF "What GitHub sees" README.md && grep -qF "UPDATE_NOTICES=off" README.md'
check "image: dsp-notice is copied, executable and looked for" 'grep -qE "^COPY .*bin/dsp-notice " Dockerfile && grep -qE "^ +/usr/local/bin/dsp-notice " Dockerfile && grep -qF "usr/local/bin/dsp-notice" scripts/inspect-image.sh'

# --- the update and backup settings: one default, the same in the code, the template, the compose file and the README
tpl=templates/dyson-sphere-program-nebula.xml
tpl_attr() {  # tpl_attr TARGET ATTRIBUTE
  python3 -c 'import sys, xml.etree.ElementTree as E
c = [c for c in E.parse(sys.argv[1]).getroot().findall("Config") if c.get("Target") == sys.argv[2]]
print(c[0].get(sys.argv[3]) if c else "MISSING")' "$tpl" "$1" "$2"
}
# Settings live in the WebUI (data/settings.json); a variable only seeds the first value. Each one: a commented example
# in the compose file with the code's default, a row in the README's variables table, and not in the template.
for pair in AUTO_UPDATE:on UPDATE_CHECK_HOURS:6 NEBULA_VERSION: MODS: WORKERS:auto STEAM_OFFLINE:1 \
            BACKUP_KEEP:12 BACKUP_EVERY:60 BACKUP_COMPRESSION:2 BACKUP_THREADS:auto BACKUP_ACTIVITY:on STOP_WAIT:90 STEAM_WAIT:180 STEAM_CLOSE_WINDOWS:off WORLD_LOAD_TIMEOUT_MIN:30 \
            TRASH_DAYS:14 EXTRA_ARGS: UPDATE_NOTICES:on SAVE: RESTORE:; do
  var="${pair%%:*}"; def="${pair#*:}"
  check "template has no $var (set in the WebUI)" '[[ "$(tpl_attr "$var" Default)" == MISSING ]] && ! grep -q "\b$var\b" "$tpl"'
  check "compose has $var: \"$def\" as a commented example" 'grep -qE "^      # $var: \"$def\" " docker-compose.yml && ! grep -qE "^      $var:" docker-compose.yml'
  check "README lists $var" 'grep -qE "^\| \`$var\` \|" README.md'
done
for var in AUTO_UPDATE UPDATE_CHECK_HOURS NEBULA_VERSION MODS WORKERS STEAM_OFFLINE BACKUP_KEEP BACKUP_EVERY BACKUP_COMPRESSION BACKUP_THREADS BACKUP_ACTIVITY STOP_WAIT WORLD_LOAD_TIMEOUT_MIN TRASH_DAYS STEAM_WAIT STEAM_CLOSE_WINDOWS EXTRA_ARGS UPDATE_NOTICES; do
  check "README: $var sets the first value only" 'grep -qE "^\| \`$var\` \| First value only" README.md'
done
# ENV_WINS=on: the variables overrule the WebUI; the headless example uses it.
for var in ENV_WINS JOIN_PASSWORD PLAYER_COMMANDS COMMANDS_PASSWORD AUTO_PAUSE INVINCIBLE; do
  check "README lists $var" 'grep -qE "^\| \`$var\` \|" README.md'
  check "template has no $var" '! grep -q "\b$var\b" "$tpl"'
done
for var in JOIN_PASSWORD PLAYER_COMMANDS COMMANDS_PASSWORD AUTO_PAUSE INVINCIBLE; do
  check "README: $var only with ENV_WINS" 'grep -qE "^\| \`$var\` \| Only with \`ENV_WINS=on\`" README.md'
done
check "README: Without the WebUI" 'grep -qF "### Without the WebUI" README.md && grep -qF "needs a browser once" README.md'
hl=docker-compose.headless.yml
check "headless: the image, WEBUI off and ENV_WINS on" 'grep -qF "image: $image:latest" $hl && grep -qE "^      WEBUI: \"off\" " $hl && grep -qE "^      ENV_WINS: \"on\" " $hl'
check "headless: ports, stop time and init as in docker-compose.yml" '[[ "$(grep -E "^    (init|restart|stop_grace_period|container_name)|^      - \"" docker-compose.yml | sed "s/ *#.*//")" == "$(grep -E "^    (init|restart|stop_grace_period|container_name)|^      - \"" $hl | sed "s/ *#.*//")" ]]'
win=docker-compose.windows.yml
check "windows: image, ports, stop time and init as in docker-compose.yml" '[[ "$(grep -E "^    (image|init|restart|stop_grace_period|container_name)|^      - \"" docker-compose.yml | sed "s/ *#.*//")" == "$(grep -E "^    (image|init|restart|stop_grace_period|container_name)|^      - \"" $win | sed "s/ *#.*//")" ]]'
check "windows: PUID, PGID, LOGIN_URL and WEBUI as in docker-compose.yml" '[[ "$(grep -E "^      [A-Z_]+:" docker-compose.yml | sed "s/ *#.*//")" == "$(grep -E "^      [A-Z_]+:" $win | sed "s/ *#.*//")" ]]'
check "windows: a volume with a fixed name, or the saves seem gone in another folder" 'grep -qE "^      - data:/appdata " $win && grep -qE "^    name: dsp-nebula " $win'
check "headless: the join password is a secret, never in the file" 'grep -qF "JOIN_PASSWORD_FILE: /run/secrets/join_password" $hl && ! grep -qE "^ *(JOIN|COMMANDS)_PASSWORD:" $hl'
check "headless and README: how to change the password in the file" 'grep -qF "up -d --force-recreate" $hl && grep -qF "docker-compose.headless.yml up -d --force-recreate" README.md'
check "headless and README: a \$ in a password, and BACKUP_KEEP with an existing server" 'grep -qF "write \$ as \$\$" $hl && grep -qF "write each \`\$\` as \`\$\$\`" README.md && grep -qF "Check BACKUP_KEEP below first" $hl && grep -qF "**Already have a server?**" README.md'
check "headless: UPDATE_NOTICES as an example, and README says where the log tells it" 'grep -qE "^      # UPDATE_NOTICES: \"on\" " $hl && grep -qF "With \`WEBUI=off\` only the log says so" README.md'
check "headless: every variable is one the README lists" '[[ -z "$(sed -n "/^    environment:/,/^    secrets:/p" $hl | grep -oE "^      (# )?[A-Z_]+:" | tr -d " #:" | sed "s/_FILE$//" | while read -r v; do grep -qE "^\| .*\`$v\`" README.md || echo "$v"; done)" ]]'

# UPS is gone (Nebula's -ups never holds on a dedicated server): nowhere offered as settable, only named as ignored.
check "template has no UPS" '[[ "$(tpl_attr UPS Default)" == MISSING ]] && ! grep -q "\bUPS\b" "$tpl"'
check "compose has no UPS, not even as an example" '! grep -q "\bUPS\b" docker-compose.yml'
check "README: UPS is not used and is ignored" 'grep -qE "^\| \`UPS\` \| Not used anymore\..*is ignored, with one line in the log" README.md'
check "README: no setting for ticks per second" '! grep -qiE "ticks per second, worker|\"ups\"|settings reset ups|Settings > Game\*\)\. Simulation speed" README.md'
check "the template names no game speed setting" '! grep -qi "the game.s speed" "$tpl"'
check "how-it-works: says why there is no ticks per second setting" 'grep -qF "Ticks per second: not a setting" docs/how-it-works.md && grep -qF "a later stats plugin" docs/how-it-works.md && ! grep -qF "| \`ups\` | \`UPS\` |" docs/how-it-works.md'
check "code: no ups setting" '! grep -qE "\"ups\": (\"UPS\"|\()|\"nebula_version\": \"\", \"ups\"|key == \"ups\"" bin/dsp-backup && grep -qF "SETTINGS_RETIRED = (\"ups\",)" bin/dsp-backup'
for var in SAVE RESTORE; do check "README: $var is a one-shot action, not a setting" 'grep -qE "^\| \`$var\` \| Not a setting: a one-shot action" README.md'; done
check "README: SAVE and RESTORE are covered by the WebUI's buttons" 'grep -qF "\`SAVE\` and \`RESTORE\` are for Compose and \`docker run\`" README.md && grep -qF "buttons do the same without restarting the container" README.md'
check "README: Environment variables (Compose / docker run)" 'grep -qF "### Environment variables (Compose / docker run)" README.md'
check "README: Settings are set in the WebUI" 'grep -qF "Every setting is set in the WebUI" README.md'
check "compose: points to the README's variables table" 'grep -qF "README, \"Environment variables" docker-compose.yml'
check "compose: only PUID, PGID, LOGIN_URL and WEBUI are set" '[[ "$(sed -n "/^    environment:/,/^    volumes:/p" docker-compose.yml | grep -cE "^      [A-Z_]+:")" == 4 ]]'
# The code's defaults, the same as the compose examples and the README.
for pair in auto_update:True update_check_hours:6 nebula_version:'""' workers:'"auto"' steam_offline:True stop_wait:90 world_load_timeout_min:30 trash_days:14 steam_wait:180 steam_close_windows:False extra_args:'""' update_notices:True; do
  key="${pair%%:*}"; def="${pair#*:}"
  check "code default $key $def" 'grep -qF "\"$key\": $def" bin/dsp-backup'
done
check "code default BACKUP_KEEP 12" 'grep -qF "SETTINGS_DEFAULTS = {\"backups_on\": True, \"backup_keep\": 12," bin/dsp-backup'
check "code default BACKUP_EVERY 60" 'grep -qF "\"backup_every\": 60," bin/dsp-backup'
check "code default BACKUP_ACTIVITY on" 'grep -qF "\"backup_activity\": True," bin/dsp-backup'
check "code default BACKUP_THREADS auto" 'grep -qF "\"backup_threads\": \"auto\"," bin/dsp-backup'
check "README: extra backups after big changes" 'grep -qF "**Extra backup after big changes.**" README.md'
check "the keeper reads the settings, not a BACKUP_KEEP of its own" '! grep -qF "BACKUP_KEEP=" bin/server.sh'
check "code default BACKUP_COMPRESSION 2" 'grep -qF "DEFAULT_STEP = 2" bin/dsp-backup'
check "template: a Backups path at /backups" '[[ "$(tpl_attr /backups Type)" == Path && "$(tpl_attr /backups Default)" == /mnt/user/appdata/dsp-nebula/backups ]]'
check "template and README: Backups recommend a share on the array" '[[ "$(tpl_attr /backups Description)" == *"a share on the array, such as /mnt/user/backups/dsp-nebula"* ]] && grep -qF "/mnt/user/backups/dsp-nebula" README.md'
check "template: Backups says the same disk is not a real backup" '[[ "$(tpl_attr /backups Description)" == *"not against a failed disk"* ]]'
check "README: compression table has every step" '[[ "$(grep -cE "^ *\| \`[0-4]\` (off|fast|balanced|strong|max)" README.md)" == 5 ]]'
for what in "## Backups" "### Restore" "dsp-backup list" "not against a failed disk" "5 minutes" "Waiting for Nebula" "did not load with game"; do
  check "README names '$what'" 'grep -qF -- "$what" README.md'
done
for what in "## Updates" "## Backups" "swap-1" "update=off" "SCHED_IDLE"; do
  check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'
done
check "Dockerfile copies the new scripts" 'grep -qE "^COPY .*bin/update\.sh.*bin/dsp-backup bin/dsp-steam bin/dsp-stop bin/dsp-web /usr/local/bin/$" Dockerfile'
check "Dockerfile makes dsp-web executable" 'grep -qE "^ *(RUN chmod 755 .*)?/usr/local/bin/dsp-web( |$|\\\\)" Dockerfile'
check "inspect-image knows the new scripts" 'grep -qF "update\.sh" scripts/inspect-image.sh && grep -qF "dsp-backup" scripts/inspect-image.sh && grep -qF "dsp-web" scripts/inspect-image.sh'
check "workflow runs the WebUI tests" 'grep -qF "python3 tests/test_web.py" .github/workflows/build.yml && grep -qF "node tests/test-views.mjs" .github/workflows/build.yml'
check "workflow and CONTRIBUTING run the demo's tests" '[[ -z "$(for t in "node tests/test-demo.mjs" "python3 tests/test_demo.py"; do grep -LF "$t" .github/workflows/build.yml CONTRIBUTING.md; done)" ]]'
# Feedback: the forum thread has one address everywhere, and the forms of a new issue are there under the names the page asks for.
check "the page and the issue page link to the template's forum thread" 'thread="$(sed -n "s|.*<Support>\(.*\)</Support>.*|\1|p" templates/dyson-sphere-program-nebula.xml)"; [[ -n "$thread" ]] && grep -qF "const FORUM = '"'"'$thread'"'"';" web/views.js && grep -qxF "    url: $thread" .github/ISSUE_TEMPLATE/config.yml'
check "the issue forms use labels this repository has" '[[ "$(grep -h "^labels:" .github/ISSUE_TEMPLATE/*.yml | sort | xargs)" == "labels: [bug] labels: [enhancement]" ]]'
check "CONTRIBUTING lists the WebUI tests" 'grep -qF "python3 tests/test_web.py" CONTRIBUTING.md && grep -qF "node tests/test-views.mjs" CONTRIBUTING.md'

# --- storage on Unraid: the default is /mnt/user/... (works on every server; Matthew, 1.1.0); the pool path /mnt/cache/...
# is the faster choice the docs point to, and a pool that does not exist (a folder in RAM) stops the container.
pool_path=/mnt/cache/appdata/dsp-nebula
appdata_field() {  # appdata_field TEMPLATE ATTRIBUTE: an attribute of the template's Appdata config
  python3 -c 'import sys, xml.etree.ElementTree as E
c = [c for c in E.parse(sys.argv[1]).getroot().findall("Config") if c.get("Name") == "Appdata"]
print(c[0].get(sys.argv[2]) if c else "")' "$1" "$2"
}
for f in templates/*.xml; do
  target="$(appdata_field "$f" Target)"; default="$(appdata_field "$f" Default)"; desc="$(appdata_field "$f" Description)"
  over="$(python3 -c 'import sys, xml.etree.ElementTree as E; print(E.parse(sys.argv[1]).getroot().findtext("Overview"))' "$f")"
  check "$f: Appdata default is the user share path ($default)" '[[ "$default" == /mnt/user/appdata/dsp-nebula ]]'
  for what in "in place of cache" "/mnt/cache/appdata/dsp-nebula" "instead of 23" "on that pool only"; do
    check "$f: Appdata description names '$what'" '[[ "$desc" == *"$what"* ]]'
  done
  check "$f: Overview leaves the storage detail to the README and Appdata" '[[ "$over" != *"$pool_path"* ]]'
  # The container's check looks at the folder the template mounts: on through shfs, off on the pool's own file system.
  mi="$tmp/mountinfo"
  printf '%s\n' "600 500 0:61 / / rw - overlay overlay rw" "700 600 0:52 /appdata/x $target rw,noatime - fuse.shfs shfs rw" >"$mi"
  check "$f: Appdata ($target) on shfs is noticed" '[[ -n "$target" && "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_shfs")" == "$target" ]]'
  printf '%s\n' "600 500 0:61 / / rw - overlay overlay rw" "700 600 0:52 /appdata/x $target rw,noatime - btrfs /dev/nvme0n1p1 rw" >"$mi"
  check "$f: Appdata on a pool is not" '[[ -z "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_shfs")" ]]'
  check "$f: Appdata on a pool is not in RAM" '[[ -z "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_ram")" ]]'
  # A pool that does not exist: Docker makes the folder in Unraid's RAM-based root file system.
  for fs in rootfs tmpfs ramfs; do
    printf '%s\n' "600 500 0:61 / / rw - overlay overlay rw" "700 600 0:2 /mnt/cache/appdata/x $target rw - $fs rootfs rw" \
      "701 600 0:2 /mnt/cache/appdata/x/backups /backups rw - $fs rootfs rw" "702 600 0:9 / /tmp rw - tmpfs tmpfs rw" >"$mi"
    check "$f: Appdata ($target) and Backups on $fs are noticed (not /tmp)" '[[ "$(WINEPREFIX=/x DSP_MOUNTINFO="$mi" bash -c "source bin/lib.sh; storage_ram" | tr "\n" " ")" == "$target /backups " ]]'
  done
done
for f in README.md docs/how-it-works.md; do
  for what in "$pool_path" "23 min" "1 min" "## Storage on Unraid"; do
    check "$f names '$what'" 'grep -qF -- "$what" "$f"'
  done
done
for what in "47 s" "not like-for-like"; do check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'; done
# Links between the documents: the file is there, and the heading a link names too.
check "README and docs: every link inside the repo leads somewhere" 'python3 tests/check_links.py'
check "README: first what it is, then the demo, before the picture" '[[ "$(sed -n 3p README.md)" == "This Docker image runs"* && "$(sed -n 6p README.md)" == *"(https://matthewariel.github.io/dsp-nebula-server/demo/)"* ]]'
# Unraid's stop time-outs: recommended (not required), with the real mechanism, everywhere it is explained: the
# README and the WebUI's Stop wait help (the template no longer has a Stop wait field).
for what in "Strongly recommended" "Docker stop timeout" "Shutdown time-out" "*Stop* button" "last"; do
  check "README: stopping names '$what'" 'grep -qF -- "$what" README.md'
done
for what in "Docker stop timeout" "Shutdown time-out" "last autosave"; do
  check "WebUI: Stop wait help names '$what'" 'grep -qF -- "$what" web/views.js'
done
# Slim template (1.1.0): exactly seven Configs. Shown: the game port, the WebUI port, Appdata and Backups; under
# "Show more settings": WEBUI, PUID and PGID. Every other setting is in the WebUI (Settings and Backups tabs).
configs="$(python3 -c 'import sys, xml.etree.ElementTree as E
print(" ".join(c.get("Target") + ":" + c.get("Display") for c in E.parse(sys.argv[1]).getroot().findall("Config")))' "$tpl")"
check "template: exactly the seven core settings ($configs)" '[[ "$configs" == "8469:always 6080:always /appdata:always /backups:always WEBUI:advanced PUID:advanced PGID:advanced" ]]'
check "template: Appdata and Backups default to /mnt/user/appdata/dsp-nebula" '[[ "$(tpl_attr /appdata Default)" == /mnt/user/appdata/dsp-nebula && "$(tpl_attr /backups Default)" == /mnt/user/appdata/dsp-nebula/backups ]]'
check "template: the shown values match the defaults" 'python3 -c "import sys, xml.etree.ElementTree as E
sys.exit(any((c.text or \"\") != (c.get(\"Default\") if \"|\" not in c.get(\"Default\") else c.get(\"Default\").split(\"|\")[0]) for c in E.parse(sys.argv[1]).getroot().findall(\"Config\")))" "$tpl"'
check "entrypoint: stops on a folder in RAM before the WebUI and any mode but shell" '[[ "$(grep -n "storage_ram" bin/entrypoint.sh | head -n1 | cut -d: -f1)" -lt "$(grep -n "DSP_WEBUI=on" bin/entrypoint.sh | cut -d: -f1)" ]] && grep -qF "[[ -n \"\$ram\" && \"\$mode\" != shell ]]" bin/entrypoint.sh'
for what in "is in the server's memory (RAM)" "Fix the pool's name" "/mnt/user/appdata/dsp-nebula"; do
  check "entrypoint: the RAM stop says '$what'" 'grep -qF -- "$what" bin/entrypoint.sh'
done
for what in "works on every server" "in the server's memory (RAM)" "The container stops at once"; do
  check "README: storage names '$what'" 'grep -qF -- "$what" README.md'
done
check "docs: storage_ram" 'grep -qF "storage_ram" docs/how-it-works.md'
check "template: WEBUI on|off" '[[ "$(tpl_attr WEBUI Default)" == "on|off" && "$(tpl_attr WEBUI Display)" == advanced ]]'
check "template: no WEBUI_PIN (the PIN is set in the WebUI only)" '[[ "$(tpl_attr WEBUI_PIN Default)" == MISSING ]] && ! grep -q WEBUI_PIN "$tpl"'
check "template: says the rest is set in the WebUI" 'grep -qF "is set in the" "$tpl" && grep -qF "WebUI: its Settings and Backups tabs" "$tpl"'
check "template: the WebUI port is the WebUI" '[[ "$(tpl_attr 6080 Default)" == 8479 ]] && grep -qF "<WebUI>http://[IP]:[PORT:6080]/</WebUI>" "$tpl"'
over="$(python3 -c 'import sys, xml.etree.ElementTree as E; print(E.parse(sys.argv[1]).getroot().findtext("Overview"))' "$tpl")"
check "template: Overview mentions the WebUI" '[[ "$over" == *WebUI* ]]'
for var in WEBUI TRASH_DAYS WORLD_LOAD_TIMEOUT_MIN; do check "README lists $var" 'grep -qE "^\| \`$var\` \|" README.md'; done
check "README: advice to keep player commands off" 'grep -qF "Keep player commands off and use the WebUI as the admin panel" README.md && grep -qF "no per-player admins" README.md'
for what in "## WebUI" "### PIN" "WEBUI=off" "seeded from template" "Use template value" "saves/import" "dsp-backup settings reset pin" "Back up save now" "Host"; do
  check "README names '$what'" 'grep -qF -- "$what" README.md'
done
for what in "## WebUI" "dsp-web --setup-only" "127.0.0.1:6081" "settings.json" "DNS rebinding" "poll_interval=None"; do
  check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'
done
# 1.1.0 review: what happens to other named saves, a rollback to 1.0, a world that keeps failing, and the WebUI's
# limits are written down where users and maintainers look.
for what in "saves/worlds/main/kept/" "Going back to 1.0.0 after switching saves" "no save name, only the badge" "**Needs attention:**" "previous/failed-<time>/" "only from your home network"; do
  check "README names '$what'" 'grep -qF -- "$what" README.md'
done
for what in "migrated_at" "previous.restore/" "ionice -c2 -n7" "world apply --final" "settings-unreadable" "100.64.0.0/10"; do
  check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'
done
check "README: SAVE also names a save in the Save folder" 'grep -qF "or the name of a save file in the running save" README.md'
check "compose: the WebUI stays on this machine by default" 'grep -qE "^      - \"127\.0\.0\.1:8479:6080/tcp\"" docker-compose.yml'
check "template: Support is the Unraid forum thread" 'grep -qE "<Support>https://forums\.unraid\.net/topic/201684-[a-z0-9-]+/</Support>" templates/dyson-sphere-program-nebula.xml'
check "ca_profile: Forum is the same thread" 'grep -qE "<Forum>https://forums\.unraid\.net/topic/201684-[a-z0-9-]+/</Forum>" ca_profile.xml'
check "setup page: says why a Steam sign-in is needed (real Steam, no emulator)" 'grep -q "id=\"why-steam\"" web/index.html && grep -q "no Steam emulator, no" web/index.html'
check "setup page: that note stands out while Steam asks for the sign-in" 'grep -qF "classList.toggle('"'"'spotlight'"'"', status.state === '"'"'waiting-for-sign-in'"'"')" web/app.js && grep -q "\.note\.spotlight" web/index.html'
check "setup page: a place for the time estimate under the title" 'grep -q "<p id=\"setup-eta\"" web/index.html && grep -q "setup-eta" web/app.js'
check "setup page: the Needs you badge is drawn" 'grep -qF "row.needs ? h('"'"'span'"'"', { class: '"'"'needs-you'"'"' }, '"'"'Needs you'"'"')" web/app.js && grep -q "\.needs-you" web/index.html'
check "README: other hosts say it is tested on Unraid" 'grep -q "^\*\*Tested on Unraid.\*\* " README.md'
check "README: docker run gives the stop the same 150 s as Compose" 'grep -q -- "--stop-timeout 150" README.md && grep -q "stop_grace_period: 150s" docker-compose.yml'
check "README: docker run keeps the WebUI on this machine" 'grep -q -- "-p 127.0.0.1:8479:6080/tcp" README.md'
check "README: amd64 only is said" 'grep -q "64-bit x86 CPU (amd64)" README.md'
check "compose memory comment matches the README plan" 'grep -q "40-45 GB for a late-game save of 8-10 GB" README.md && grep -q "40-45 GB for" docker-compose.yml && grep -q "50-60 GB for 12 GB or more" docker-compose.yml'
check "compose has WEBUI, and no WEBUI_PIN" 'grep -qE "^      WEBUI: \"on\" " docker-compose.yml && ! grep -q WEBUI_PIN docker-compose.yml'
check "template: ExtraParams keeps --stop-timeout=150" 'grep -qF "<ExtraParams>--init --stop-timeout=150</ExtraParams>" "$tpl"'
check "template: Requires does not list the time-outs" 'python3 -c "import sys, xml.etree.ElementTree as E; sys.exit(\"timeout\" in E.parse(sys.argv[1]).getroot().findtext(\"Requires\").lower())" "$tpl"'
for what in "## Stopping and Unraid's time-outs" "Strongly recommended" "Docker stop timeout" "Shutdown time-out" "52 s" "_lastexit_" "## Releases" "To stay on one version, set the image tag to" "\`dev\` is built from" "not for a live server" "0.9.27-r1" "CONTRIBUTING.md"; do
  check "README names '$what'" 'grep -qF -- "$what" README.md'
done
changes="$(python3 -c 'import sys, xml.etree.ElementTree as E; print(E.parse(sys.argv[1]).getroot().findtext("Changes"))' "$tpl")"
for what in "dsp-nebula-server/releases" "dev tag is for testers" "game and Nebula versions"; do
  check "template: Changes names '$what'" '[[ "$changes" == *"$what"* ]]'
done
for what in "main** holds released code only" "Community Applications reads the Unraid template from main" "Pull requests target **dev**" "Feature branches** start from dev" "merge of dev into main, then a tag \`vMAJOR.MINOR.PATCH\`"; do
  check "CONTRIBUTING names '$what'" 'grep -qF -- "$what" CONTRIBUTING.md'
done
for what in "DOCKER_TIMEOUT" "rc.docker" "DockerClient.php" "FileMode.Create"; do
  check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'
done
check "no exclusive-shares advice anywhere" '! grep -rniE "exclusive share|Permit exclusive|stop the array" --exclude-dir=.git --exclude-dir=tests --exclude=LICENSE .'
check "README: install step points to the storage advice" 'grep -qF "See [Storage on Unraid](#storage-on-unraid)." README.md'
check "README: troubleshooting row for the Storage: line" 'grep -qE "^\| The first start takes a long time .*Storage:" README.md'
# The log line and the page say the same thing.
for what in "the same folder under /mnt/cache instead of /mnt/user" "when the appdata share is kept on that pool only" "That works, but" "It is the same folder, so nothing is lost or downloaded again."; do
  check "log line names '$what'" 'sed -n "/^storage_note() {/,/^}/p" bin/lib.sh | grep -qF -- "$what"'
  check "page note names '$what'" 'grep -qF -- "$what" web/tracker.js'
done

# --- 1.1.0 feedback: the container is dsp-nebula; the PIN only in the WebUI; users say save, not world.
check "README: no WEBUI_PIN, the PIN is set in the WebUI only" '! grep -q WEBUI_PIN README.md && grep -qF "The PIN lives in the WebUI only" README.md'
check "README: forgot the PIN, reset in the console" 'grep -qF "\`dsp-backup settings reset pin\`. That removes the PIN" README.md'
check "README: the install step names dsp-nebula" 'grep -qF "install *dsp-nebula*" README.md'
check "README: docker run names the container dsp-nebula" 'grep -q -- "--name dsp-nebula " README.md && grep -q "docker logs -f dsp-nebula" README.md'
check "compose: the container is dsp-nebula" 'grep -qE "^    container_name: dsp-nebula$" docker-compose.yml'
check "template: Appdata is /mnt/user/appdata/dsp-nebula" '[[ "$(tpl_attr /appdata Default)" == /mnt/user/appdata/dsp-nebula ]]'
# Shown text says save: the template's names and help, the compose comments, the README outside code blocks and
# inline code (folder and command names), and the page's own text. Ids, API paths and folders keep "world".
wording="$(python3 - "$tpl" <<'PY'
import re, sys, xml.etree.ElementTree as E
ok = re.compile(r"^(saves/worlds/?|worlds/<id>/?|saves/worlds/main/kept/|WORLD_LOAD_TIMEOUT_MIN)$")  # a variable's name
def words(where, text):
    for w in re.findall(r"[A-Za-z_./<>-]*worlds?[A-Za-z_./<>-]*", text, re.I):
        if not ok.match(w):
            print(f"{where}:{w}")
r = E.parse(sys.argv[1]).getroot()
words("template", r.findtext("Overview") + r.findtext("Requires"))
for c in r.findall("Config"):
    words("template", c.get("Name") + " " + c.get("Description"))
words("compose", "\n".join(l.split("#", 1)[1] for l in open("docker-compose.yml") if "#" in l))
md = re.sub(r"(?ms)^```.*?^```", "", open("README.md").read())
md = re.sub(r"`[^`]*`", "", md)
words("README", md)
html = open("web/index.html").read()
words("index.html", " ".join(re.findall(r">([^<]*)<", re.sub(r"(?s)<style>.*?</style>|<!--.*?-->", "", html))))
for f in ("web/app.js", "web/tracker.js", "web/views.js"):
    for line in open(f):
        line = re.sub(r"\$\{[^}]*\}", "", line.split("// ")[0])
        for lit in re.findall(r"'((?:[^'\\]|\\.)*)'|`([^`]*)`", line):
            t = lit[0] or lit[1]
            if " " in t.strip() and "/api/" not in t and not t.startswith("card "):  # text, not an id, class or path
                for w in re.findall(r"\b[Ww]orlds?\b", t):
                    print(f"{f}:{t[:60]}")
PY
)"
check "no \"world\" in shown text (${wording//$'\n'/ })" '[[ -z "$wording" ]]'
check "page: a Saves tab, no Worlds tab" 'grep -qF ">Saves</button>" web/index.html && ! grep -qF ">Worlds<" web/index.html'
check "page: backup settings on the Backups tab, not Settings" 'grep -qF "jobCard(), backupSettings(g)," web/app.js && ! sed -n "/^function drawSettings/,/^}/p" web/app.js | grep -q "v.backups"'
check "page: drop zone and file picker on the Saves tab" 'grep -qF "Drop a save here" web/app.js && grep -qF "type: '"'"'file'"'"', multiple: true" web/app.js'
check "page: the drop area has a .dsv and a .server tile, before the path help" 'grep -qF "tile('"'"'.dsv'"'"', '"'"'The game'"'"'" web/app.js && grep -qF "tile('"'"'.server'"'"', '"'"'The players'"'"'" web/app.js && [[ "$(sed -n "/^function drawImport/,/^}/p" web/app.js | grep -oE "dropZone\(\)|map\(importRow\)|uploadList\(\)|Where are my saves" | tr "\n" " ")" == "dropZone() map(importRow) uploadList() Where are my saves " ]]'
check "page and docs: Back up save now, Game port, Roll back to this backup, Make a new save from it" '! grep -nE "Back up now|Join port|Restore as (a )?(new save|copy)|Restore over|Tell me about important" web/app.js web/views.js web/index.html README.md docs/how-it-works.md'
check "page: an import is told above the rows of the import card" 'grep -A1 -F "importNowEl()," web/app.js | grep -qF "rows.map(importRow)" && grep -qF "class: '"'"'row-error'"'"'" web/app.js'
check "no old names of the page in bin/" '! grep -rnE "Back up[[:space:]]now|Join port" bin'
check "README: compression threads under a CPU limit, no word of one core for every backup" 'grep -qF "it uses 1, because the game and the backup share the limit" README.md && ! grep -qE "runs on one CPU" README.md'
check "README: player.key and who you are in an imported save" 'grep -qF "\`player.key\`" README.md && grep -qF "Never share" README.md'
check "README: coming back from another PC without player.key" 'grep -qF "type \`/playerdata load NAME\`" README.md'
check "README: the wrong Steam account is changed with the button, not by deleting the folder" '! grep -qF "delete the \`steam\` folder" README.md && grep -qE "^\| Signed in with the wrong Steam account.*Steam did not let the game start.*Use another Steam account" README.md'
check "README: the Steam account card in both lists of the Settings tab" 'grep -qF "*Advanced*, *Steam account*, *Access*" README.md && grep -qF -- "- *Settings > Steam account*:" README.md'
check "README and docs: closing the windows of Steam is in the lists of the Advanced settings" 'grep -qF "closing" <<<"$(grep -A2 -F -- "- *Settings > Advanced*:" README.md)" && grep -qF "STEAM_CLOSE_WINDOWS" <<<"$(sed -n "/^## Server settings/,/^|/p" docs/how-it-works.md)"'
check "page: no number for what closing Steam's windows saves, as in the README" '! grep -F "steam_close_windows" web/views.js | grep -qE "[0-9] ?[GM]B"'
check "README: without the WebUI, --force while players are connected" 'grep -A3 -F "**Another Steam account:**" README.md | grep -qF -- "--force"'
check "page: the Thunderstore link is on a line of its own" 'grep -qE "^ *h\(.p., \{\}, h\(.a., \{ class: .touch., href: THUNDERSTORE" web/app.js'
check "page: the save finder chooses a folder, without the HTTPS-only picker" 'grep -qF "webkitdirectory: true" web/app.js && ! grep -q "showDirectoryPicker(" web/app.js'
check "README: the save folder paths are the page's" 'grep -qF "%USERPROFILE%\Documents\Dyson Sphere Program\Save" README.md && grep -qF "steamapps/compatdata/1366540/pfx/drive_c/users/steamuser/Documents/Dyson Sphere Program/Save" README.md'
check "page: the file picker hides no file of a save (no accept filter)" '! grep -qE "type: .file.*accept:|accept: .\.dsv" web/app.js'
check "page: the Server log sits outside the redrawn tab" 'grep -qF "<div id=\"server-log\" hidden></div>" web/index.html && ! sed -n "/^function drawServer/,/^}/p" web/app.js | grep -q "logCard"'
check "page: Download logs in the Server log panel" 'grep -qF "dlBtn, backupBtn, stopBtn)" web/app.js && grep -qF "fetch('"'"'/api/logs.tar.gz'"'"'" web/app.js && grep -qF "\"/api/logs.tar.gz\"" bin/dsp-web'
check "README: support asks for the logs download" 'grep -qF "WebUI > Server > *Download logs*, and attach the file" README.md'
check "page: the redraw key leaves out the clock" 'grep -qF "const key = tabKey(tab, state" web/app.js'
check "page: Other port? scrolls to and focuses the Game port row" 'grep -qF "jumpTo = '"'"'join_port'"'"'; showTab" web/app.js && grep -qF "getElementById(\`setting-\${jumpTo}\`)" web/app.js'
check "page: links in the theme color" 'grep -qF "a, a:visited { color: var(--accent); }" web/index.html'
check "README: the import folder is not called a drop zone" '! grep -q "drop zone" README.md && grep -qF "uploads from the WebUI land here too" README.md'
check "README: the upload names .dsv.<mod> files and the room it needs" 'grep -qF "\`.moddsv\` and \`.dsv.<mod>\` files. You can also drop or choose" README.md && grep -qF "the upload, then its copy when it is imported" README.md'
check "README: game speed with nobody connected" 'grep -qF "With nobody connected, Nebula pauses the game and the line says so" README.md'
check "page: the Server log panel and the game speed" 'grep -qF "h('"'"'h2'"'"', {}, '"'"'Server log'"'"')" web/app.js && grep -qF "h('"'"'p'"'"', { class: '"'"'kicker'"'"' }, '"'"'Game speed'"'"')" web/app.js'
# --- theme Orbital: bundled fonts (OFL, licenses next to them, in the notices), nothing loaded from the internet
for f in inter exo-2 jetbrains-mono; do
  check "web/fonts/$f.woff2 is a WOFF2 font" '[[ "$(head -c 4 "web/fonts/$f.woff2")" == wOF2 ]]'
  check "web/fonts/$f-OFL.txt is the OFL" 'grep -qF "SIL Open Font License, Version 1.1" "web/fonts/$f-OFL.txt"'
  check "THIRD-PARTY-NOTICES names $f-OFL.txt" 'grep -qF "\`$f-OFL.txt\`" THIRD-PARTY-NOTICES.md'
  check "index.html loads fonts/$f.woff2" 'grep -qF "url(fonts/$f.woff2)" web/index.html'
done
check "the page loads nothing from the internet" '! grep -qE "https?://(fonts\.|cdn|unpkg|ajax)" web/index.html web/app.js web/views.js web/tracker.js'
check "page: the motion stops for prefers-reduced-motion" 'grep -qF "@media (prefers-reduced-motion: reduce)" web/index.html'
check "page: touch targets of 44 px" 'grep -qF "min-height: 44px" web/index.html'
check "page: the header names dsp-nebula, Nebula and the game" 'grep -qF "dsp-nebula \${v.image}" web/views.js && grep -qF "for DSP \${v.game}" web/views.js'
check "README: first start names the save like a galaxy" 'grep -qF "cygnus-drift" README.md'
check "docs: the players and game speed contract for the stats plugin" 'grep -qF "### Players and game speed (for the stats plugin)" docs/how-it-works.md'
check "README: the Saves section explains the upload and the folders" 'grep -qF "## Saves" README.md && grep -qF "its own folder in \`saves/worlds/\`" README.md && grep -qF "Tick the ones to" README.md && grep -qF "each with its \`.server\` (the players" README.md'
check "entrypoint: the server log for the WebUI" 'grep -qF "export DSP_LOG_FILE=" bin/entrypoint.sh && grep -qF "DSP_LOG_FILE" bin/lib.sh'
for what in "**Server log**" "**Game speed**" "**Uploads**" "Users call a world a **save**"; do
  check "docs name '$what'" 'grep -qF -- "$what" docs/how-it-works.md'
done
check "image: dsp-stop is copied, executable and looked for" 'grep -qE "^COPY .*bin/dsp-stop " Dockerfile && grep -qE "^ +/usr/local/bin/dsp-stop " Dockerfile && grep -qF "usr/local/bin/dsp-stop" scripts/inspect-image.sh'
check "image: dsp-steam is copied, executable and looked for" 'grep -qE "^COPY .*bin/dsp-steam " Dockerfile && grep -qE "^ +/usr/local/bin/dsp-steam " Dockerfile && grep -qF "usr/local/bin/dsp-steam" scripts/inspect-image.sh'
check "the request file has one name" '[[ "$(grep -hoE "/tmp/dsp-steam-request" bin/lib.sh bin/entrypoint.sh bin/dsp-steam | sort | uniq -c | wc -l)" == 1 ]] && grep -qF /tmp/dsp-steam-request bin/entrypoint.sh && grep -qF "STEAM_REQUEST=/tmp/dsp-steam-request" bin/lib.sh'

# --- every script parses
for f in bin/entrypoint.sh bin/lib.sh bin/firstrun.sh bin/update.sh bin/server.sh bin/steam-login.sh scripts/*.sh tests/*.sh; do
  check "bash -n $f" 'bash -n "$f"'
done
for f in bin/dsp-mods bin/dsp-backup bin/dsp-web bin/dsp-notice bin/dsp-steam bin/dsp-stop scripts/check-icon.py scripts/screenshots.py tests/test_mods.py tests/test_backup.py tests/test_web.py tests/test_notice.py tests/test_demo.py tests/torture_backup.py tests/torture_prove.py; do
  check "python syntax $f" 'python3 -c "import ast, sys; ast.parse(open(sys.argv[1]).read())" "$f"'
done
# The WebUI: no inline script (the Content-Security-Policy forbids it); app.js, views.js and the list of steps parse
# as JavaScript modules (when node is there).
check "index.html has no inline script" '[[ "$(grep -c "<script" web/index.html)" == 1 ]] && grep -qF "<script type=\"module\" src=\"app.js\"></script>" web/index.html'
check "index.html has no inline event handlers" '! grep -qiE " on[a-z]+=" web/index.html'
check "the page never sets innerHTML" '! grep -qF "innerHTML" web/app.js web/views.js'
check "app.js loads tracker.js and views.js" 'grep -q "from '"'"'./tracker.js'"'"'" web/app.js && grep -q "from '"'"'./views.js'"'"'" web/app.js'
check "app.js loads noVNC only when needed" 'grep -qF "import('"'"'./core/rfb.js'"'"')" web/app.js && ! grep -qE "^import .*core/rfb" web/app.js'
for f in tests/install/*.py tests/install/unraid/*.py; do check "python syntax $f" 'python3 -c "import ast, sys; ast.parse(open(sys.argv[1]).read())" "$f"'; done
check "install tests: every planted mistake still fits" 'python3 tests/install/prove.py --fits'
check "install tests: the template of each older release, as it was" 'for v in 1.0.0 1.1.0 1.2.0; do git rev-parse -q --verify "v$v^{commit}" >/dev/null || continue; git show "v$v:templates/dyson-sphere-program-nebula.xml" | cmp -s - "tests/install/forms/$v.xml" || exit 1; done'
if command -v node >/dev/null; then
  for f in app tracker views; do cp "web/$f.js" "$tmp/$f.mjs"; done
  for f in "$tmp/app.mjs" "$tmp/tracker.mjs" "$tmp/views.mjs" tests/test-tracker.mjs tests/test-views.mjs; do check "node --check ${f##*/}" 'node --check "$f"'; done
fi

if ((fails)); then echo "$fails of $checks checks failed"; exit 1; fi
echo "All $checks checks passed"

#!/usr/bin/env bash
# Offline checks for bin/lib.sh and firstrun.sh: worker thread choice, cpu counting, options.xml edit, Steam
# sign-in state (also across a log Steam has moved aside), the offline flags in loginusers.vdf, game version and
# version pair, Steam's app record, download progress, moving the game, mod list, and the first-run failure paths
# under set -euo pipefail (a fresh Steam folder, no Steam installer, Steam gone before a sign-in).
# Needs bash and python only; starts no container, no Wine, no Steam. Exit code 0 = every check passed.
# Usage: tests/test-lib.sh
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
command -v python >/dev/null || { mkdir -p "$tmp/bin"; ln -s "$(command -v python3)" "$tmp/bin/python"; PATH="$tmp/bin:$PATH"; }
export WINEPREFIX="$tmp/prefix"
# shellcheck source=../bin/lib.sh
source "$here/../bin/lib.sh"

fails=0; checks=0
eq() {  # eq NAME WANT GOT
  checks=$((checks + 1))
  if [[ "$2" != "$3" ]]; then fails=$((fails + 1)); echo "FAIL $1: want '$2', got '$3'"; fi
}

# --- cpu lists
eq "list range" 4 "$(cpu_list_count 0-3)"
eq "list mixed" 7 "$(cpu_list_count '0-3,8,10-11')"
eq "list single" 1 "$(cpu_list_count 5)"
eq "list newline" 16 "$(cpu_list_count $'8-15,24-31\n')"
eq "list empty" 0 "$(cpu_list_count '')"
eq "list junk" 0 "$(cpu_list_count 'abc')"

# --- cpus the container may use
cg="$tmp/cg"; mkdir -p "$cg"
export DSP_CGROUP_ROOT="$cg"
echo 8-11 >"$cg/cpuset.cpus.effective"; echo "max 100000" >"$cg/cpu.max"
eq "cpuset only" 4 "$(cpus_allowed)"
echo "200000 100000" >"$cg/cpu.max"
eq "quota smaller" 2 "$(cpus_allowed)"
echo "250000 100000" >"$cg/cpu.max"
eq "quota rounds up" 3 "$(cpus_allowed)"
echo "600000 100000" >"$cg/cpu.max"
eq "cpuset smaller" 4 "$(cpus_allowed)"
rm "$cg/cpu.max" "$cg/cpuset.cpus.effective"
mkdir -p "$cg/cpuset" "$cg/cpu"
echo 0-5 >"$cg/cpuset/cpuset.effective_cpus"; echo -1 >"$cg/cpu/cpu.cfs_quota_us"; echo 100000 >"$cg/cpu/cpu.cfs_period_us"
eq "v1 no quota" 6 "$(cpus_allowed)"
echo 300000 >"$cg/cpu/cpu.cfs_quota_us"
eq "v1 quota" 3 "$(cpus_allowed)"
rm -r "$cg/cpuset" "$cg/cpu"
eq "no cgroup files" "$(nproc)" "$(cpus_allowed)"
echo 0-31 >"$tmp/online"
eq "host cpus" 32 "$(DSP_CPU_ONLINE="$tmp/online" cpus_host)"
eq "host cpus fallback" "$(nproc --all)" "$(DSP_CPU_ONLINE="$tmp/none" cpus_host)"

# --- the rule: workers_pick WORKERS ALLOWED HOST
eq "auto 4 of 32" 3 "$(workers_pick auto 4 32)"
eq "auto 16 of 32" 15 "$(workers_pick auto 16 32)"
eq "auto 3" 2 "$(workers_pick auto 3 32)"
eq "auto 2" 2 "$(workers_pick auto 2 32)"
eq "auto 1" 1 "$(workers_pick auto 1 32)"
eq "auto whole host" 31 "$(workers_pick auto 32 32)"
eq "auto capital" 3 "$(workers_pick AUTO 4 32)"
eq "auto host 2" 1 "$(workers_pick auto 2 2)"
eq "auto host 1" 0 "$(workers_pick auto 1 1)"
eq "game" game "$(workers_pick game 4 32)"
eq "number" 5 "$(workers_pick 5 4 32)"
eq "number 0" 0 "$(workers_pick 0 4 32)"
eq "number 1" 1 "$(workers_pick 1 4 32)"
eq "number 08" 8 "$(workers_pick 08 4 32)"
eq "number capped" 31 "$(workers_pick 64 4 32)"
for bad in "" many -3 2.5 "4 4" 1000; do
  if workers_pick "$bad" 4 32 >/dev/null; then eq "refuse '$bad'" refused accepted; else eq "refuse '$bad'" refused refused; fi
done
eq "describe 0" "the game's automatic count (host cpus minus 1 = 31)" "$(workers_describe 0 32)"
eq "describe 1" "no worker threads (main thread only)" "$(workers_describe 1 32)"
eq "describe 3" "3 worker threads" "$(workers_describe 3 32)"

# --- options.xml
count_in() { python -c 'import sys, xml.etree.ElementTree as E; f = E.parse(sys.argv[1]).find("Gameplay/ParallelFramework"); print(f.get("enabled"), f.findtext("ParallelThreadCount"))' "$1"; }
x="$tmp/options.xml"
# The first-run file server.sh writes: no ParallelFramework yet.
printf '%s\n' '<Options><CurrentVersion><VersionNumber>6</VersionNumber></CurrentVersion><Gameplay><DataUploadToTheMilkyWay>2</DataUploadToTheMilkyWay></Gameplay><Miscellaneous><Language>1033</Language></Miscellaneous></Options>' >"$x"
options_set_workers "$x" 3
eq "seed file" "1 3" "$(count_in "$x")"
eq "seed file keeps the rest" 1033 "$(python -c 'import sys, xml.etree.ElementTree as E; print(E.parse(sys.argv[1]).findtext("Miscellaneous/Language"))' "$x")"
# A file as the game writes it.
cat >"$x" <<'XML'
<Options>
  <CurrentVersion>
    <VersionNumber>6</VersionNumber>
  </CurrentVersion>
  <Gameplay>
    <AutosavingInterval>480</AutosavingInterval>
    <ParallelFramework enabled="1">
      <ParallelThreadCount>0</ParallelThreadCount>
      <AutoThreadStrategy>1</AutoThreadStrategy>
      <ThreadBarrierStrategy frame-event="1" frame-spin="0" phase-event="0" phase-spin="80" />
    </ParallelFramework>
  </Gameplay>
  <Control />
</Options>
XML
options_set_workers "$x" 7
eq "game file" "1 7" "$(count_in "$x")"
eq "game file keeps the rest" "480 1 80" "$(python -c 'import sys, xml.etree.ElementTree as E; t = E.parse(sys.argv[1]); print(t.findtext("Gameplay/AutosavingInterval"), t.findtext("Gameplay/ParallelFramework/AutoThreadStrategy"), t.find("Gameplay/ParallelFramework/ThreadBarrierStrategy").get("phase-spin"))' "$x")"
before="$(stat -c %i "$x")"
options_set_workers "$x" 7
eq "same value: file untouched" "$before" "$(stat -c %i "$x")"
echo '<Options><Gameplay>' >"$x"
if options_set_workers "$x" 3 2>/dev/null; then eq "broken xml" refused accepted; else eq "broken xml" refused refused; fi
eq "broken xml left alone" '<Options><Gameplay>' "$(<"$x")"
if options_set_workers "$tmp/missing.xml" 3; then eq "missing file" refused accepted; else eq "missing file" refused refused; fi

# --- Steam sign-in state, from a made-up log in Steam's format
logdir="$STEAM_DIR/logs"; mkdir -p "$logdir"; slog="$logdir/steamui_login.txt"
cat >"$slog" <<'LOG'
[2026-01-01 10:00:00] Client version: 1
[2026-01-01 10:00:00] [ None ] SetLoginState: WaitingForLibraryReady - OK
[2026-01-01 10:00:05] [ WaitingForLibraryReady ] SetLoginState: Success - OK
LOG
STEAM_LOG_MARK="$(log_mark "$slog")"
eq "nothing since the start" "" "$(steam_login_state)"
if STEAM_OFFLINE=1 steam_ready; then eq "old success does not count" no yes; else eq "old success does not count" no no; fi
if steam_needs_login; then eq "no state: not asking" no yes; else eq "no state: not asking" no no; fi
printf '%s\r\n' '[2026-01-02 10:00:00] Client version: 1' '[2026-01-02 10:00:00] [ None ] SetLoginState: WaitingForCredentials - OK' \
  '[2026-01-02 10:00:00] [ WaitingForCredentials ] UI Request: connect' >>"$slog"
eq "asking for sign-in" WaitingForCredentials "$(steam_login_state)"
if steam_needs_login; then eq "needs login" yes yes; else eq "needs login" yes no; fi
printf '%s\n' '[2026-01-02 10:01:00] [ WaitingForCredentials ] SetLoginState: WaitingForServerResponse - OK' >>"$slog"
if steam_needs_login; then eq "signing in: not asking" no yes; else eq "signing in: not asking" no no; fi
printf '%s\n' '[2026-01-02 10:01:05] [ WaitingForLibraryReady ] SetLoginState: Success - OK' >>"$slog"
eq "success" Success "$(steam_login_state)"
if STEAM_OFFLINE=1 steam_ready; then eq "ready" yes yes; else eq "ready" yes no; fi
# A mark from the old line-count format still works.
STEAM_LOG_MARK="$(wc -l <"$slog")"
eq "count-only mark" "" "$(steam_login_state)"
# Steam moved the log aside at its start: the new file is shorter than the mark, and another file.
STEAM_LOG_MARK="$(log_mark "$slog")"
mv "$slog" "${slog%.txt}.previous.txt"
printf '%s\n' '[2026-01-03 10:00:00] [ None ] SetLoginState: WaitingForLibraryReady - OK' \
  '[2026-01-03 10:00:05] [ WaitingForLibraryReady ] SetLoginState: Success - OK' >"$slog"
if STEAM_OFFLINE=1 steam_ready; then eq "moved log: ready" yes yes; else eq "moved log: ready" yes no; fi
# The same file, emptied and written again (shorter than the mark).
for _ in 1 2 3 4 5 6; do echo '[2026-01-03 10:00:06] x' >>"$slog"; done
STEAM_LOG_MARK="$(log_mark "$slog")"
echo '[2026-01-04 10:00:00] [ None ] SetLoginState: WaitingForCredentials - OK' >"$slog"
eq "emptied log" WaitingForCredentials "$(steam_login_state)"
# No log at all (a fresh Steam): empty, and no failure under set -e.
rm -f "$slog"
eq "no log" "" "$(set -euo pipefail; steam_login_state)"
eq "mark of no file" 0:0 "$(log_mark "$slog")"

# --- the offline flags in loginusers.vdf: the file is replaced, never cut short, and keeps its mode
vdf="$STEAM_DIR/config/loginusers.vdf"; mkdir -p "${vdf%/*}"
printf '"users"\n{\n\t"1"\n\t{\n\t\t"AccountName"\t\t"x"\n\t\t"WantsOfflineMode"\t\t"0"\n\t}\n}\n' >"$vdf"; chmod 600 "$vdf"
steam_set_offline 1
eq "offline flags" '"WantsOfflineMode" "1"|"SkipOfflineModeWarning" "1"' \
  "$(grep -E 'Offline' "$vdf" | tr -s '\t' ' ' | sed 's/^ //' | paste -sd'|')"
eq "vdf mode kept" 600 "$(stat -c %a "$vdf")"
eq "no temp file left" "" "$(ls -A "${vdf%/*}" | grep -v '^loginusers.vdf$' || true)"
before="$(<"$vdf")"
chmod 500 "${vdf%/*}"
if steam_set_offline 0 2>/dev/null; then eq "cannot write: refused" refused accepted; else eq "cannot write: refused" refused refused; fi
chmod 700 "${vdf%/*}"
eq "cannot write: file unchanged" "$before" "$(<"$vdf")"
rm -rf "${vdf%/*}"

# --- the exit when a sign-in is needed: one message, code 78, no wait with STEAM_FAIL_HOLD=0, a stop ends the wait
rc=0; out="$( (steam_running() { return 1; }; STEAM_FAIL_HOLD=0 steam_login_needed "sign in again") 2>&1)" || rc=$?
eq "exit code" 78 "$rc"
eq "one line" 1 "$(wc -l <<<"$out")"
eq "message" "ERROR: sign in again" "${out#* }"
start=$SECONDS
( steam_running() { return 1; }; STEAM_FAIL_HOLD=2 steam_login_needed "x" ) >/dev/null 2>&1 && rc=0 || rc=$?
eq "hold: exit code" 78 "$rc"
eq "hold: waited" yes "$( ((SECONDS - start >= 2)) && echo yes || echo no)"
start=$SECONDS
( steam_running() { return 1; }; STEAM_FAIL_HOLD=60 steam_login_needed "x" ) >/dev/null 2>&1 &
pid=$!; sleep 1; kill -TERM "$pid"; rc=0; wait "$pid" || rc=$?
eq "stop during hold: exit code" 78 "$rc"
eq "stop during hold: quick" yes "$( ((SECONDS - start < 10)) && echo yes || echo no)"

# --- setup status for the page: valid JSON, a detail cannot break it
LOGIN_STATUS_FILE="$tmp/status/status.json"
login_status game-download '40% of "1.9" GB\'
eq "status json" 'game-download|40% of 1.9 GB' "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["detail"])' "$LOGIN_STATUS_FILE")"
login_status starting
eq "status without detail" 'starting|' "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["detail"])' "$LOGIN_STATUS_FILE")"

# --- storage on an Unraid user share (shfs): found from a made-up mountinfo in the kernel's format
mi="$tmp/mountinfo"
# What a container sees: its own root, /proc, and the volumes. Unraid's /mnt/user is fuse.shfs; /mnt/cache is the
# pool's own file system (btrfs, xfs or zfs).
mi_line() {  # mi_line MOUNTPOINT FSTYPE SOURCE [OPTIONAL FIELDS]
  echo "$((RANDOM % 900 + 100)) 600 0:52 /appdata/dyson-sphere-program-nebula $1 rw,noatime ${4:+$4 }- $2 $3 rw"
}
mi_base() {
  echo "600 500 0:61 / / rw,relatime - overlay overlay rw,lowerdir=/x,upperdir=/y,workdir=/z"
  echo "601 600 0:64 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw"
  echo "602 600 0:52 /docker/containers/abc/hostname /etc/hostname rw,noatime - btrfs /dev/loop2 rw"
}
{ mi_base; mi_line /appdata fuse.shfs shfs; } >"$mi"
eq "shfs: /appdata found" /appdata "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; mi_line /appdata fuse.shfs shfs "shared:12 master:3"; } >"$mi"
eq "shfs: with optional fields" /appdata "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; mi_line /steam fuse.shfs shfs; mi_line /game xfs /dev/md1p1; mi_line /data fuse.shfs shfs; mi_line /mods btrfs /dev/nvme0n1p1; } >"$mi"
eq "shfs: four volumes, two on shfs" "/steam /data" "$(DSP_MOUNTINFO="$mi" storage_shfs | tr '\n' ' ' | sed 's/ $//')"
{ mi_base; mi_line /appdata btrfs /dev/nvme0n1p1; } >"$mi"
eq "pool path (/mnt/cache): nothing" "" "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; mi_line /appdata zfs cache/appdata; } >"$mi"
eq "exclusive share on zfs: nothing" "" "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; mi_line /appdata xfs /dev/sdb1; mi_line /seed fuse.shfs shfs; mi_line /appdata-old fuse.shfs shfs; mi_line /mnt/data fuse.shfs shfs; } >"$mi"
eq "shfs elsewhere: nothing" "" "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; echo "700 600 0:80 / /data rw fuse.shfs shfs rw"; echo "701 600 0:80 / /game rw -"; mi_line /data/extra fuse.shfs shfs; } >"$mi"
eq "broken lines skipped, sub-folder found" /data/extra "$(DSP_MOUNTINFO="$mi" storage_shfs)"
eq "no mountinfo: nothing, no failure" "" "$(set -euo pipefail; DSP_MOUNTINFO="$tmp/none" storage_shfs)"
# The check: one log line and DSP_STORAGE for shfs, nothing at all otherwise.
{ mi_base; mi_line /appdata fuse.shfs shfs; } >"$mi"
out="$(DSP_MOUNTINFO="$mi"; storage_check; echo "storage=$DSP_STORAGE")"
eq "check on: one line" 2 "$(wc -l <<<"$out")"
eq "check on: storage" storage=shfs "$(tail -n 1 <<<"$out")"
eq "check on: the line" "Storage: /appdata is on an Unraid user share (/mnt/user, through shfs). That works, but the first start is much slower there (about 23 min instead of about 1 min). To speed it up, set the Appdata path to /mnt/cache/appdata/dyson-sphere-program-nebula (your pool's name in place of cache), or turn on Settings > Global Share Settings > Permit exclusive shares so that appdata becomes an exclusive share." "$(head -n 1 <<<"$out" | cut -d' ' -f2-)"
eq "check on: not an error" no "$(grep -qiE 'error|warning' <<<"$out" && echo yes || echo no)"
{ mi_base; mi_line /steam fuse.shfs shfs; mi_line /data fuse.shfs shfs; } >"$mi"
eq "check on: both folders named" yes "$(DSP_MOUNTINFO="$mi"; storage_check | grep -q '^\[[0-9:]*\] Storage: /steam, /data is on' && echo yes || echo no)"
{ mi_base; mi_line /appdata btrfs /dev/nvme0n1p1; } >"$mi"
out="$(DSP_MOUNTINFO="$mi"; DSP_STORAGE=stale; storage_check; echo "storage=$DSP_STORAGE")"
eq "check off: no log, storage empty" storage= "$out"
# The page gets it in status.json.
LOGIN_STATUS_FILE="$tmp/status/status.json"
{ mi_base; mi_line /appdata fuse.shfs shfs; } >"$mi"
( DSP_MOUNTINFO="$mi"; storage_check >/dev/null; login_status starting )
eq "status: storage shfs" shfs "$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["storage"])' "$LOGIN_STATUS_FILE")"
{ mi_base; mi_line /appdata btrfs /dev/nvme0n1p1; } >"$mi"
( DSP_MOUNTINFO="$mi"; storage_check >/dev/null; login_status starting )
eq "status: storage empty" "" "$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["storage"])' "$LOGIN_STATUS_FILE")"
( unset DSP_STORAGE; login_status starting )
eq "status: no check run, storage empty" "" "$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["storage"])' "$LOGIN_STATUS_FILE")"
# server.sh runs the check before the setup, once per start (not again after its own restart for a new sign-in);
# steam-login.sh before its first status.
eq "server.sh runs the check" 1 "$(grep -c '^\[\[ -n "\${DSP_SIGNED_IN_AGAIN:-}" \]\] || storage_check$' "$here/../bin/server.sh")"
eq "server.sh: check before the setup" yes "$(awk '/storage_check$/ { c = NR } /^  first_run$/ { f = NR } END { print (c && f && c < f) ? "yes" : "no" }' "$here/../bin/server.sh")"
eq "steam-login.sh: check before the first status" yes "$(awk '/^storage_check$/ { c = NR } /^login_status starting$/ { f = NR } END { print (c && f && c < f) ? "yes" : "no" }' "$here/../bin/steam-login.sh")"

# --- the page's list of steps: the step of each state, when a step began, a failure at the step under way
field() { python -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$LOGIN_STATUS_FILE" "$1"; }
for pair in wine-prefix:wine steam-install:steam-install starting:steam-start waiting-for-sign-in:sign-in \
  saving:save-sign-in signed-in:save-sign-in game-download:game game-move:game mods:mods \
  server-starting:server-start server-loading:server-start server-running:server-running; do
  eq "step of ${pair%%:*}" "${pair#*:}" "$(status_step "${pair%%:*}")"
done
for s in failed steam-stopped lost ""; do
  if status_step "$s" >/dev/null; then eq "no step of its own: '$s'" refused accepted; else eq "no step of its own: '$s'" refused refused; fi
done
# The page's own table (web/tracker.js, STEP_OF) says the same.
page_map="$(sed -n "/^export const STEP_OF = {/,/^};/s/^ *'\([a-z-]*\)': '\([a-z-]*\)',\$/\1 \2/p" "$here/../web/tracker.js")"
eq "page table: every state" 12 "$(wc -l <<<"$page_map")"
while read -r s step; do eq "page table: $s" "$(status_step "$s")" "$step"; done <<<"$page_map"
rm -f "$LOGIN_STATUS_FILE"
login_status wine-prefix
eq "step" wine "$(field step)"
eq "step began now" yes "$( (( $(field step_since) == $(field since) )) && echo yes || echo no)"
eq "last step: the server" server-running "$(field last)"
python - "$LOGIN_STATUS_FILE" <<'PY2'
import json, sys
d = json.load(open(sys.argv[1])); d["step_since"] -= 100; d["since"] -= 100
open(sys.argv[1], "w").write(json.dumps(d, separators=(",", ":")))
PY2
begun="$(field step_since)"
login_status game-download "10% of 1.9 GB"
eq "new step: begins now" game:later "$(field step):$( (( $(field step_since) > begun )) && echo later)"
python - "$LOGIN_STATUS_FILE" <<'PY2'
import json, sys
d = json.load(open(sys.argv[1])); d["step_since"] -= 100
open(sys.argv[1], "w").write(json.dumps(d, separators=(",", ":")))
PY2
begun="$(field step_since)"
login_status game-download "20% of 1.9 GB"
eq "same step: keeps its start" "$begun" "$(field step_since)"
login_status game-move "Moving the game into place"
eq "same step, other state: keeps its start" "$begun game-move" "$(field step_since) $(field state)"
login_status failed "Could not move the game"
eq "failure: at the step under way" "failed game $begun" "$(field state) $(field step) $(field step_since)"
eq "failure: message" "Could not move the game" "$(field detail)"
rm -f "$LOGIN_STATUS_FILE"
login_status steam-stopped
eq "failure before any step" "steam-stopped|" "$(field state)|$(field step)"
LOGIN_LAST=save-sign-in login_status saving
eq "steam-login mode: last step" save-sign-in "$(field last)"
# The health check's seds find the step's start and the write time, each its own.
printf '{"state":"server-loading","detail":"","since":222,"step":"server-start","step_since":111,"last":"server-running"}\n' >"$tmp/hs.json"
eq "health check reads step_since" 111 "$(sed -n 's/.*"step_since":\([0-9]*\).*/\1/p' "$tmp/hs.json")"
eq "health check reads since" 222 "$(sed -n 's/.*"since":\([0-9]*\).*/\1/p' "$tmp/hs.json")"
eq "health check's seds match entrypoint.sh" 2 "$(grep -cF -e "sed -n 's/.*\"step_since\":\\([0-9]*\\).*/\\1/p'" -e "sed -n 's/.*\"since\":\\([0-9]*\\).*/\\1/p'" "$here/../bin/entrypoint.sh")"

# --- the page follows the server's load: running once the game has loaded, then it closes; a game that ends first
# is a failed start. Stand-ins for the page and the game.
glog="$tmp/LogOutput.log"; : >"$glog"
rm -f "$LOGIN_STATUS_FILE"; login_status server-loading "Loading the save x"
sleep 30 & gpid=$!
( source "$here/../bin/firstrun.sh"; setup_page_stop() { echo stopped >"$tmp/page"; }; sleep() { command sleep 0.1; }
  setup_page_follow "$gpid" "$glog" ) & fpid=$!
command sleep 0.5
eq "follow: still loading" server-loading "$(field state)"
echo '[Info   :NebulaMultiplayerMod] Listening server on port 8469' >>"$glog"
command sleep 0.5
eq "follow: listening is not loaded yet" server-loading "$(field state)"
echo '[Info   :NebulaMultiplayerMod] ==== Game load completed ====' >>"$glog"
wait "$fpid"
eq "follow: running" "server-running server-running" "$(field state) $(field step)"
eq "follow: page closed" stopped "$(cat "$tmp/page" 2>/dev/null)"
kill "$gpid" 2>/dev/null; wait "$gpid" 2>/dev/null || true
: >"$glog"; rm -f "$tmp/page"; login_status server-loading
sleep 30 & gpid=$!
( source "$here/../bin/firstrun.sh"; setup_page_stop() { echo stopped >"$tmp/page"; }; sleep() { command sleep 0.1; }
  setup_page_follow "$gpid" "$glog" ) & fpid=$!
command sleep 0.3; kill "$gpid"; wait "$gpid" 2>/dev/null || true; wait "$fpid"
eq "follow: game ended while loading" "failed server-start" "$(field state) $(field step)"
eq "follow: page left open for the message" "" "$(cat "$tmp/page" 2>/dev/null)"
# No "Listening" for a long time: the page says so once and keeps following.
: >"$glog"; rm -f "$tmp/page"; login_status server-loading "Loading the save x"
sleep 30 & gpid=$!
( source "$here/../bin/firstrun.sh"; setup_page_stop() { echo stopped >"$tmp/page"; }; sleep() { command sleep 0.1; }
  FOLLOW_LONG=1 setup_page_follow "$gpid" "$glog" "Loading the save x" ) & fpid=$!
command sleep 2.5
eq "follow: long load is said" "server-loading|Loading the save x. Still loading after 0 minutes." "$(field state)|$(field detail)"
eq "follow: page still open" "" "$(cat "$tmp/page" 2>/dev/null)"
echo '[Info   :NebulaMultiplayerMod] ==== Game load completed ====' >>"$glog"
wait "$fpid"
eq "follow: long load then running" "server-running stopped" "$(field state) $(cat "$tmp/page" 2>/dev/null)"
kill "$gpid" 2>/dev/null; wait "$gpid" 2>/dev/null || true

# --- game version, from a list in the game's format (BOM, CRLF, not in order)
g="$tmp/game"; mkdir -p "$g/Updates"
printf '\xef\xbb\xbf0.4.11.4516,True,2018-10-12\r\n0.10.35.29659,False,2026-12-07\r\n0.10.35.29642,True,2026-12-04\r\n0.9.27.1,True,2023-01-01\r\n\r\n' >"$g/Updates/Versions.txt"
eq "game version" 0.10.35.29659 "$(game_version "$g")"
eq "game version: no file" "" "$(game_version "$tmp/none")"
echo "junk" >"$g/Updates/Versions.txt"
eq "game version: junk" "" "$(game_version "$g")"
printf '%s\n' nebula-NebulaMultiplayerMod-0.9.27 xiaoye97-BepInEx-5.4.17 nebula-NebulaMultiplayerModApi-2.1.0 >"$tmp/profile.lock"
eq "nebula version" 0.9.27 "$(nebula_version "$tmp/profile.lock")"
eq "nebula version: no file" "" "$(nebula_version "$tmp/none.lock")"

# --- the version line: one line, and it warns only for a pair known to be wrong
export DSP_NEBULA_PIN=0.9.27 DSP_GAME_PIN=0.10.35.29659
rc=0; out="$(version_line 0.10.35.29659 0.9.27)" || rc=$?
eq "pair ok" "0 Versions: game 0.10.35.29659, Nebula 0.9.27 (a matching pair)" "$rc $out"
rc=0; out="$(version_line 0.10.36.30000 0.9.27)" || rc=$?
eq "pair wrong: code" 1 "$rc"
eq "pair wrong: one line" 1 "$(wc -l <<<"$out")"
eq "pair wrong: text" "WARNING: game 0.10.36.30000 does not match Nebula 0.9.27, which needs game 0.10.35.29659. The server may not load; see Updating in the README." "$out"
rc=0; out="$(version_line 0.10.36.30000 0.9.28)" || rc=$?
eq "other nebula: no verdict" "0 yes" "$rc $([[ "$out" == "Versions: game 0.10.36.30000, Nebula 0.9.28 (not the pair"* ]] && echo yes || echo no)"
rc=0; out="$(version_line "" "")" || rc=$?
eq "nothing known" "0 yes" "$rc $([[ "$out" == "Versions: game unknown, Nebula unknown"* ]] && echo yes || echo no)"
# The image's pair (Dockerfile) is the one the README names, and the pinned Nebula has a checksum in dsp-mods.
dfile="$here/../Dockerfile"; pin_nebula="$(sed -n 's/^ARG NEBULA_VERSION=//p' "$dfile")"; pin_game="$(sed -n 's/^ARG DSP_GAME_VERSION=//p' "$dfile")"
eq "README names the image's pair" 1 "$(grep -c "^Versions: game $pin_game, Nebula $pin_nebula (a matching pair)\$" "$here/../README.md")"
eq "dsp-mods has the pinned Nebula's checksum" 1 "$(grep -c "\"nebula-NebulaMultiplayerMod-$pin_nebula\": \"[0-9a-f]\{64\}\"" "$here/../bin/dsp-mods")"

# --- Steam's app record
eq "no record" "" "$(app_state_flags)"
app_manifest_stub
eq "stub: update required" 2 "$(app_state_flags)"
eq "stub: file name" "$STEAM_DIR/steamapps/appmanifest_1366540.acf" "$(app_manifest)"
eq "stub: fields" '"appid" "1366540"|"Universe" "1"|"StateFlags" "2"|"installdir" "Dyson Sphere Program"|' \
  "$(grep -v '^[{}"]' "$(app_manifest)" | tr -s '\t' ' ' | sed 's/^ //' | tr '\n' '|')"
if app_installed; then eq "stub is not installed" no yes; else eq "stub is not installed" no no; fi
# As Steam rewrites it: CRLF, more fields, another field with a similar name.
printf '"AppState"\r\n{\r\n\t"appid"\t\t"1366540"\r\n\t"StateFlags"\t\t"4"\r\n\t"FullValidateStateFlags"\t\t"9"\r\n}\r\n' >"$(app_manifest)"
eq "installed flags" 4 "$(app_state_flags)"
if app_installed; then eq "flags without files" no yes; else eq "flags without files" no no; fi
lib="$(steam_game_dir)"; mkdir -p "$lib/DSPGAME_Data" "$lib/.hidden"; echo exe >"$lib/DSPGAME.exe"; echo d >"$lib/DSPGAME_Data/a"; echo h >"$lib/.hidden/b"
if app_installed; then eq "installed" yes yes; else eq "installed" yes no; fi

# --- download progress, from a log in Steam's format
clog="$STEAM_DIR/logs/content_log.txt"
printf '%s\r\n' '[2026-01-01 10:00:00] AppID 1366540 update started : download 0/999, store 0/0, reuse 0/0, delta 0/0, stage 0/999 ' >"$clog"
CONTENT_MARK="$(log_mark "$clog")"
eq "progress: nothing logged yet" "" "$(game_progress 100)"
eq "phase: nothing logged yet" "" "$(game_phase)"
printf '%s\r\n' '[2026-01-02 10:00:00] AppID 1366540 state changed : Update Required,Update Queued,' \
  '[2026-01-02 10:00:01] AppID 1366540 App update changed : Running Update,Preallocating,' \
  '[2026-01-02 10:00:01] AppID 13665400 update started : download 0/5, store 0/0, reuse 0/0, delta 0/0, stage 0/5 ' \
  '[2026-01-02 10:00:02] AppID 1366540 update started : download 0/1899018464, store 0/0, reuse 0/0, delta 0/0, stage 0/4877237372 ' \
  '[2026-01-02 10:00:02] AppID 1366540 App update changed : Running Update,Downloading,Staging,' >>"$clog"
eq "progress: start" "0% of 1.9 GB" "$(game_progress 0)"
eq "progress: part" "32% of 1.9 GB" "$(game_progress 1540000)"
eq "progress: never 100" "99% of 1.9 GB" "$(game_progress 9000000)"
eq "phase: downloading" Downloading "$(game_phase)"
printf '%s\r\n' '[2026-01-02 10:01:00] AppID 1366540 App update changed : Running Update,' \
  '[2026-01-02 10:01:00] AppID 1366540 App update changed : Running Update,Verifying Staged,' >>"$clog"
eq "phase: verifying" "Verifying Staged" "$(game_phase)"
printf '%s\r\n' '[2026-01-02 10:01:05] AppID 1366540 App update changed : Running Update,Committing,' >>"$clog"
eq "phase: committing" Committing "$(game_phase)"
printf '%s\r\n' '[2026-01-02 10:01:06] AppID 1366540 App update changed : None' >>"$clog"
eq "phase: none" None "$(game_phase)"

# --- moving the game into place
dst="$tmp/gamedst"; mkdir -p "$dst/DSPGAME_Data"; echo stale >"$dst/DSPGAME_Data/old"
game_adopt "$lib" "$dst"
eq "adopt: files" ".hidden/b DSPGAME.exe DSPGAME_Data/a " "$(cd "$dst" && find . -type f | sed 's|^\./||' | LC_ALL=C sort | tr '\n' ' ')"
if game_present "$dst"; then eq "adopt: is a game" yes yes; else eq "adopt: is a game" yes no; fi
eq "adopt: source empty" "" "$(ls -A "$lib")"
if game_adopt "$lib" "$dst" 2>/dev/null; then eq "adopt: nothing to move" refused accepted; else eq "adopt: nothing to move" refused refused; fi
if game_present "$dst"; then eq "adopt: game kept" yes yes; else eq "adopt: game kept" yes no; fi

# --- which mods the setup asks for
# shellcheck source=../bin/firstrun.sh
source "$here/../bin/firstrun.sh"
eq "mods: the image's Nebula" "nebula-NebulaMultiplayerMod-0.9.27" "$(mods_spec)"
eq "mods: latest" "nebula-NebulaMultiplayerMod" "$(NEBULA_VERSION=Latest mods_spec)"
eq "mods: chosen version" "nebula-NebulaMultiplayerMod-0.9.20" "$(NEBULA_VERSION=0.9.20 mods_spec)"
eq "mods: extra packages" "nebula-NebulaMultiplayerMod-0.9.27 a-B c-D-1.0.0" "$(MODS=' a-B,  c-D-1.0.0 ' mods_spec)"
eq "mods: no pin in the image" "nebula-NebulaMultiplayerMod" "$(DSP_NEBULA_PIN='' mods_spec)"

# --- a setup failure: one message, on the page too, exit 1
rc=0; out="$( (steam_running() { return 1; }; STEAM_FAIL_HOLD=0 setup_failed "no download") 2>&1)" || rc=$?
eq "setup failed: exit code" 1 "$rc"
eq "setup failed: message" "ERROR: no download" "${out#* }"
eq "setup failed: page" 'failed|no download' "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["detail"])' "$LOGIN_STATUS_FILE")"

# --- first-run failure paths, under set -euo pipefail as in server.sh. Each ends through setup_failed or the hold:
# a message, the page state, exit 1. STEAM_FAIL_HOLD=0 skips the 5-minute wait. Steam and Wine are stand-ins.
# Each runs in a bash process of its own: in a subshell whose status is tested (|| rc=$?) bash ignores set -e.
isolated() {  # isolated CODE: lib.sh and firstrun.sh as server.sh has them, then CODE
  bash -c 'set -euo pipefail; source "$1"; source "$2"; LOGIN_STATUS_FILE="$3"; eval "$4"' _ \
    "$here/../bin/lib.sh" "$here/../bin/firstrun.sh" "$LOGIN_STATUS_FILE" "$1"
}
page_state() { python -c 'import json, sys; print(json.load(open(sys.argv[1]))["state"])' "$LOGIN_STATUS_FILE"; }
# A fresh Steam folder: no steamapps/downloading (Steam makes it once a download begins), no sign-in log yet.
export FRESH="$tmp/fresh/Steam"; mkdir -p "$FRESH"
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH"
  start_steam() { STEAM_LOG_MARK=0:0; rm -rf "$STEAM_DIR/steamapps/downloading"; log "Starting Steam (stand-in)"; }
  steam_set_offline() { :; }; steam_running() { return 1; }
  GAME_STALL=3 STEAM_FAIL_HOLD=0 game_install' 2>&1)" || rc=$?
eq "fresh download: exit code" 1 "$rc"
eq "fresh download: the stall message" yes "$(grep -q 'ERROR: Steam is not downloading the game' <<<"$out" && echo yes || echo no)"
eq "fresh download: page" failed "$(page_state)"
eq "fresh download: app record" 2 "$(STEAM_DIR="$FRESH" app_state_flags)"
# A record that says "installed" while Steam's folder has no game (a move cut short): written again as "update required".
eq "stale record before" 4 "$(app_state_flags)"
isolated 'start_steam() { STEAM_LOG_MARK=0:0; }; steam_set_offline() { :; }; steam_running() { return 1; }
  GAME_STALL=0 STEAM_FAIL_HOLD=0 game_install' >/dev/null 2>&1 || true
eq "stale record: download again" 2 "$(app_state_flags)"
# No Steam installer: the setup message and the page, not curl's own text and a bare exit.
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/none"; curl() { return 6; }; steam_running() { return 1; }
  STEAM_FAIL_HOLD=0 install_steam' 2>&1)" || rc=$?
eq "no installer: exit code" 1 "$rc"
eq "no installer: message" "ERROR: Could not download the Steam installer. Check the internet connection, then start again." "$(tail -n 1 <<<"$out" | cut -d" " -f2-)"
eq "no installer: page" failed "$(page_state)"
# Steam goes away before anybody signed in: the page keeps "steam-stopped", the same hold, exit 1.
rc=0; out="$(isolated '
  sleep() { :; }; vnc_start() { :; }; init_prefix() { :; }; install_steam() { :; }; steam_fonts() { :; }
  steam_set_offline() { :; }; start_steam() { :; }; steam_running() { return 1; }; steam_window_up() { return 1; }
  steam_user() { echo 0x0; }
  STEAM_FAIL_HOLD=0 steam_sign_in' 2>&1)" || rc=$?
eq "steam gone: exit code" 1 "$rc"
eq "steam gone: one message" 1 "$(grep -c 'ERROR: Steam is no longer running' <<<"$out")"
eq "steam gone: page" steam-stopped "$(page_state)"
# Somebody signs in: the view of the Steam window closes at once, before the wait for Steam to save its session.
mkdir -p "$tmp/signed/Steam/config"; : >"$tmp/signed/Steam/config/loginusers.vdf"
export SIGNED="$tmp/signed/Steam"
out="$(isolated '
  STEAM_DIR="$SIGNED"; SIGN_IN_MARK="$SIGNED/.sign-in-needed"
  sleep() { echo "wait $1"; }; vnc_start() { echo vnc-start; }; vnc_stop() { echo vnc-stop; }
  init_prefix() { :; }; install_steam() { :; }; steam_fonts() { :; }; steam_set_offline() { :; }; start_steam() { :; }
  steam_logged_in() { return 0; }; steam_shutdown() { echo steam-shutdown; }
  steam_sign_in 2>/dev/null | grep -E "^(vnc-|wait|steam-)" | tr "\n" " "' 2>&1)" || true
eq "signed in: view closed before the save wait" "vnc-start vnc-stop wait 30 steam-shutdown " "$out"

if ((fails)); then echo "$fails of $checks checks failed"; exit 1; fi
echo "All $checks checks passed"

#!/usr/bin/env bash
# Offline checks for bin/lib.sh and firstrun.sh: the CPU cores and worker threads, options.xml edit, Steam
# sign-in state (also across a log Steam has moved aside), the offline flags in loginusers.vdf, game version and
# version pair, Steam's app record, download progress, moving the game, mod list, and the first-run failure paths
# under set -euo pipefail (a fresh Steam folder, no Steam installer, Steam gone before a sign-in), and Steam's windows closed
# while a stand-in Steam runs.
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
eq "list with zeros in front" 3 "$(cpu_list_count '08-09,010')"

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
eq "cpu set v1" 0-5 "$(cpus_set)"
# The setting cpus:LIST: what of LIST the container may use, in order and each once; nothing for what is no list.
eq "pick v1" 4,5 "$(cpus_pick cpus:4-7)"
rm -r "$cg/cpuset" "$cg/cpu"
eq "no cgroup files" "$(nproc)" "$(cpus_allowed)"
own="$(python3 -c 'import os; print(*sorted(os.sched_getaffinity(0)), sep=",")')"
eq "cpu set without cgroup files: what this process may use" "$own" "$(cpus_set)"
: >"$cg/cpuset.cpus.effective"
eq "cpu set from an empty file: the same" "$own" "$(cpus_set)"
# Cpus_allowed_list also names cpus that the machine does not have (here 1000 more).
eq "cpu set without cgroup files: only cpus there are" "$own $(nproc)" "$(sed() { echo 0-1023; }; echo "$(cpus_set) $(cpus_allowed)")"
echo 0-3,16-19 >"$cg/cpuset.cpus.effective"
eq "cpu set v2" 0-3,16-19 "$(cpus_set)"
eq "pick all" 0,1,16,17 "$(cpus_pick cpus:0-1,16-17)"
eq "pick some" 2,3 "$(cpus_pick cpus:2-15)"
eq "pick unsorted, twice, capitals, spaces" 0,1,2,17 "$(cpus_pick 'CPUS: 17, 1-2 ,0-2')"
eq "pick zeros in front" 1,2,3 "$(cpus_pick cpus:01-08)"
eq "pick a very large range" 0,1,2,3,16,17,18,19 "$(cpus_pick cpus:0-9999)"
for bad in cpus:4-15 cpus:20 cpus: 'cpus:,' 'cpus:0,' cpus:3-0 cpus:0-3,2-1 cpus:0-10000 cpus:-1 cpus:a cpus:0x1 'cpus:0 1' 'cpus:$(id)' 'cpus:want[0]'; do
  eq "pick nothing: $bad" "" "$(cpus_pick "$bad")"
done
# The cpus the host keeps isolated (Linux spreads no threads over them) are left out, and told apart from those not allowed.
export DSP_CPU_SYS="$tmp/sys"; mkdir "$DSP_CPU_SYS"
eq "isolated: no such file" "" "$(cpus_isolated 2>&1)"
eq "pick with no such file" "2,3|" "$(cpus_pick cpus:2-15)|$(cpus_pick cpus:2-15 isolated)"
for t in "" "(null)" "1-" "a"; do
  echo "$t" >"$DSP_CPU_SYS/isolated"
  eq "isolated: '$t' is none" "|2,3|" "$(cpus_isolated)|$(cpus_pick cpus:2-15)|$(cpus_pick cpus:2-15 isolated)"
done
echo 2-9,17 >"$DSP_CPU_SYS/isolated"
eq "pick without the isolated ones" "0,1,16|2,3,17" "$(cpus_pick cpus:0-7,16-17)|$(cpus_pick cpus:0-7,16-17 isolated)"
eq "pick: only isolated ones" "|2,3" "$(cpus_pick cpus:2-3)|$(cpus_pick cpus:2-3 isolated)"
eq "pick: no list, nothing isolated of it" "|" "$(cpus_pick cpus:3-2)|$(cpus_pick cpus:3-2 isolated)"
eq "isolated cpus count for Auto as before" 8 "$(cpus_allowed)"
echo >"$DSP_CPU_SYS/isolated"
rm "$cg/cpuset.cpus.effective"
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
eq "chosen cores: as auto, of that many" "7 2 1 3" "$(workers_pick cpus:0-3,16-19 8 32) $(workers_pick cpus:0,16 2 32) $(workers_pick CPUS:5 1 32) $(workers_pick cpus:0-3 4 4)"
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

# --- CPU cores (Manual): server.sh's part with it, run as it is, with a taskset that only writes down what it is asked
cores="$tmp/cores"; mkdir -p "$cores/bin" "$cores/cg" "$cores/docs"
printf '#!/bin/sh\necho "taskset $*" >>"%s/calls"\nexit "${TASKSET_RC:-0}"\n' "$cores" >"$cores/bin/taskset"
chmod +x "$cores/bin/taskset"
cores_block="$(sed -n '/^workers="\${DSP_CFG_WORKERS-/,/^# From here on Steam may run/p' "$here/../bin/server.sh")"
cores_run() {  # cores_run WORKERS [CPU SET] [QUOTA] [ISOLATED]: the log, what taskset was asked, then "PINNED|its mark for the next run|worker threads"
  rm -f "$cores/calls" "$cores/cg/"*; echo '<Options />' >"$cores/docs/options.xml"; echo "${4:-}" >"$DSP_CPU_SYS/isolated"
  echo "${2:-0-31}" >"$cores/cg/cpuset.cpus.effective"; echo "${3:-max} 100000" >"$cores/cg/cpu.max"; echo 0-31 >"$cores/online"
  ( set -euo pipefail
    export PATH="$cores/bin:$PATH" DSP_CGROUP_ROOT="$cores/cg" DSP_CPU_ONLINE="$cores/online"
    docs="$cores/docs"; WORKERS_DEFAULT=auto; DSP_CFG_WORKERS="$1"
    log() { echo "$*"; }; die() { echo "die: $*"; exit 1; }
    eval "$cores_block"
    if [[ -f "$cores/calls" ]]; then sed "s/ $$\$/ SELF/" "$cores/calls"; fi
    echo "$pinned|$(env | sed -n 's/^DSP_CPUS_PINNED=//p')|$(count_in "$docs/options.xml")" ) 2>&1 | paste -sd'~'
}
eq "cores: Auto touches nothing" "Workers: 31 worker threads (worker threads: auto; this container may use 32 of 32 host cpus)~||1 31" "$(cores_run "")"
eq "cores: the chosen ones" "CPU cores: the game and Steam run on the 8 CPU threads chosen in the settings (0,1,2,3,16,17,18,19)~Workers: 7 worker threads (worker threads: cpus:0-3,16-19; this container may use 32 of 32 host cpus)~taskset -cp 0,1,2,3,16,17,18,19 SELF~0,1,2,3,16,17,18,19|1|1 7" \
  "$(cores_run cpus:0-3,16-19)"
eq "cores: some of them allowed" "CPU cores: the game and Steam run on the 4 CPU threads chosen in the settings (2,3,18,19)~WARNING: CPU cores: this container may not use all of the chosen ones (0-3,16-19): its CPU pinning leaves some out, or this CPU does not have them~Workers: 3 worker threads (worker threads: cpus:0-3,16-19; this container may use 8 of 32 host cpus)~taskset -cp 2,3,18,19 SELF~2,3,18,19|1|1 3" \
  "$(cores_run cpus:0-3,16-19 2-5,18-21)"
none="WARNING: CPU cores: this container may use none of the chosen CPU threads (0-3), so Auto applies. Choose again: Settings > Game > CPU cores (without the WebUI: WORKERS)~Workers: 7 worker threads (worker threads: auto; this container may use 8 of 32 host cpus)~"
eq "cores: none of them allowed, then Auto" "${none}||1 7" "$(cores_run cpus:0-3 8-15)"
eq "cores: taskset fails, then Auto" "${none}taskset -cp 0,1,2,3 SELF~||1 7" "$(TASKSET_RC=1 cores_run cpus:0-3 0-7)"
eq "cores: a cpu quota below them counts for the worker threads" "CPU cores: the game and Steam run on the 8 CPU threads chosen in the settings (0,1,2,3,4,5,6,7)~Workers: 2 worker threads (worker threads: cpus:0-7; this container may use 3 of 32 host cpus)~taskset -cp 0,1,2,3,4,5,6,7 SELF~0,1,2,3,4,5,6,7|1|1 2" \
  "$(cores_run cpus:0-7 0-15 250000)"
eq "cores: a quota above them does not" "1 3" "$(cores_run cpus:0-3 0-15 800000 | sed 's/.*|//')"
eq "cores: one CPU thread, no workers" "CPU cores: the game and Steam run on the 1 CPU thread chosen in the settings (5)~Workers: no worker threads (main thread only) (worker threads: cpus:5; this container may use 32 of 32 host cpus)~taskset -cp 5 SELF~5|1|1 1" \
  "$(cores_run cpus:5)"
# Isolated ones: never moved onto one, or all of Steam and the game would stay on it, also in the next run with Auto (the mark).
iso() { echo "WARNING: CPU cores: isolated on the host, so left out: $1 (Unraid: Settings > CPU Pinning > CPU Isolation)"; }
eq "cores: half of them isolated" "CPU cores: the game and Steam run on the 2 CPU threads chosen in the settings (2,3)~$(iso 4,5)~Workers: 2 worker threads (worker threads: cpus:2-5; this container may use 8 of 32 host cpus)~taskset -cp 2,3 SELF~2,3|1|1 2" \
  "$(cores_run cpus:2-5 0-7 "" 4-7)"
eq "cores: some isolated, some not allowed" "CPU cores: the game and Steam run on the 2 CPU threads chosen in the settings (2,3)~WARNING: CPU cores: this container may not use all of the chosen ones (2-9): its CPU pinning leaves some out, or this CPU does not have them~$(iso 4,5,6,7)~2,3|1|1 2" \
  "$(cores_run cpus:2-9 0-7 "" 4-31 | sed 's/~Workers:.*SELF~/~/')"
eq "cores: all of them isolated, then Auto, and nothing was moved" "${none//(0-3)/(4-7)}||1 7" "$(cores_run cpus:4-7 0-7 "" 4-7 | sed "s|~$(iso 4,5,6,7)~|~|")"
eq "cores: ... and the log says why" 1 "$(cores_run cpus:4-7 0-7 "" 4-7 | grep -cF "~$(iso 4,5,6,7)~Workers: ")"
eq "cores: isolated ones that were not chosen: no word" "CPU cores: the game and Steam run on the 4 CPU threads chosen in the settings (0,1,2,3)~Workers: 3 worker threads (worker threads: cpus:0-3; this container may use 8 of 32 host cpus)~taskset -cp 0,1,2,3 SELF~0,1,2,3|1|1 3" \
  "$(cores_run cpus:0-3 0-7 "" 4-7)"
eq "cores: Auto with isolated ones, as before" "Workers: 7 worker threads (worker threads: auto; this container may use 8 of 32 host cpus)~||1 7" "$(cores_run auto 0-7 "" 4-7)"
echo >"$DSP_CPU_SYS/isolated"
eq "cores: junk (a mode without the settings) is Auto too" "||1 31" "$(cores_run cpus:lots 2>&1 | sed 's/.*~//')"
eq "cores: 1.1's values stay" "Workers: 6 worker threads (worker threads: 6; this container may use 8 of 32 host cpus)~||1 6" "$(cores_run 6 0-7)"
eq "cores: ... and game" "Workers: left to the game (worker threads: game; this container may use 8 of 32 host cpus)" "$(cores_run game 0-7 | sed 's/~.*//')"
eq "cores: anything else is refused" "die: WORKERS must be auto or a list of CPU threads such as cpus:0-3,8-11 (or game, or a number from 0 to 999), not 'lots'" "$(cores_run lots)"
# The next run of the script (exec keeps the cpus) takes all of them back first, for itself and a wineserver that is still there.
again_block="$(sed -n '/^if \[\[ -n "\${DSP_CPUS_PINNED:-}" \]\]; then$/,/^fi$/p' "$here/../bin/server.sh")"
again_run() { rm -f "$cores/calls"; (set -euo pipefail; PATH="$cores/bin:$PATH"; pgrep() { [[ "$*" == "-x wineserver" ]] && echo "${server:-}"; }
  eval "$again_block"; echo "mark: ${DSP_CPUS_PINNED-none}"; sed "s/ $$\$/ SELF/" "$cores/calls" 2>/dev/null || true) 2>&1 | paste -sd'~'; }
online="$(cat /sys/devices/system/cpu/online 2>/dev/null || echo 0-1023)"
eq "cores: the next run takes all CPUs" "mark: none~taskset -acp $online SELF" "$(DSP_CPUS_PINNED=1 again_run)"
eq "cores: ... with a wineserver" "mark: none~taskset -acp $online SELF~taskset -acp $online 4321" "$(DSP_CPUS_PINNED=1 server=4321 again_run)"
eq "cores: ... and goes on when taskset fails" "mark: none~taskset -acp $online SELF" "$(DSP_CPUS_PINNED=1 TASKSET_RC=1 again_run)"
eq "cores: a run that was not on chosen ones touches nothing" "mark: none" "$(again_run)"
eq "cores: before anything is started and any setting is read" yesyes "$(awk '/DSP_CPUS_PINNED:-/ { p = NR } /^mode=/ { m = NR } /source "\$hooks"/ { h = NR } END { print (p && p < m) ? "yes" : "no", (p < h) ? "yes" : "no" }' OFS= "$here/../bin/server.sh")"
# The same with the real taskset: what is started after it is on the chosen CPU, and a run after an exec is on all again.
read -r one two _ <<<"$(python3 -c 'import os; print(*sorted(os.sched_getaffinity(0)))')"
if command -v taskset >/dev/null && [[ -n "$two" ]]; then
  cat >"$cores/real.sh" <<REAL
set -euo pipefail
source "$here/../bin/lib.sh"
pgrep() { :; }  # never a wineserver of this computer
log() { :; }; docs="$cores/docs"; WORKERS_DEFAULT=auto
mine() { sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' /proc/self/status; }
if [[ -z "\${2:-}" ]]; then
$cores_block
echo "\$(mine)"; exec bash "\$0" "\$1" again
fi
$again_block
mine
REAL
  eq "cores: for real, then all of them after the exec" "$two|$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "/proc/$$/status")" "$(DSP_CGROUP_ROOT="$cores/none" DSP_CFG_WORKERS="cpus:$two" bash "$cores/real.sh" x | paste -sd'|')"
  # cpus_hold with a pretend game whose threads take all CPUs back again and again, with threads that come and go all the time.
  cat >"$cores/hold.py" <<'HOLD'
import os, signal, subprocess, sys, tempfile, threading, time
lib, one, full = sys.argv[1], int(sys.argv[2]), os.sched_getaffinity(0)
GAME = '''
import os, sys, threading, time
full = os.sched_getaffinity(0)
def churn():
    while True:
        ts = [threading.Thread(target=time.sleep, args=(0.0005,)) for _ in range(10)]
        [t.start() for t in ts]; [t.join() for t in ts]
keep = [threading.get_native_id()]
def stay():
    keep.append(threading.get_native_id())
    time.sleep(600)
def add(n):
    for _ in range(n): threading.Thread(target=stay, daemon=True).start()
add(4)
threading.Thread(target=churn, daemon=True).start()
time.sleep(0.3)
for line in sys.stdin:  # "wide": every thread asks for all CPUs, as the game does when a thread starts; one more starts
    add(1); time.sleep(0.2)
    for t in keep: os.sched_setaffinity(t, full)
    print(*keep, flush=True)
time.sleep(600)
'''
def cpus(tid): return os.sched_getaffinity(tid)
def within(s, what):
    end = time.monotonic() + s
    while not what():
        if time.monotonic() > end: return False
        time.sleep(0.02)
    return True
game = subprocess.Popen([sys.executable, "-c", GAME], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
def named(*cmd): return subprocess.Popen([*cmd], executable=sys.executable)
IDLE = "import time; time.sleep(600)"
server = named("/usr/bin/wineserver", "-c", IDLE)
steam = named("wine", "-c", IDLE, "C:\\Steam\\Steam.EXE", "-silent")
others = [named("python", "-c", IDLE, x) for x in ("dsp-web", "steam.executable", "/usr/bin/wineserver")]
# Only these: a real Windows program on the computer that runs this test is left alone.
proc = tempfile.TemporaryDirectory()
for p in (game, server, steam, *others): os.symlink(f"/proc/{p.pid}", f"{proc.name}/{p.pid}")
HOLD_IT = 'set -euo pipefail; source "$1"; cpus_hold "$2" "$3" & echo $!; wait $!'
def hold():
    return subprocess.Popen(["bash", "-c", HOLD_IT, "_", lib, str(one), str(game.pid)], stdout=subprocess.PIPE,
                            text=True, env=dict(os.environ, DSP_CPUS_HOLD_EVERY="0.3", DSP_PROC=proc.name))
try:
    said = []
    h = hold()
    pid = int(h.stdout.readline())
    for n in range(3):
        game.stdin.write("wide\n"); game.stdin.flush()
        tids = [int(t) for t in game.stdout.readline().split()]
        said.append(len(tids) == 6 + n and within(5, lambda: all(cpus(t) == {one} for t in tids)))
    print("threads back:", *said)
    print("wineserver, Steam:", within(5, lambda: cpus(server.pid) == cpus(steam.pid) == {one}))
    time.sleep(0.7)
    print("others left alone:", all(cpus(p.pid) == full for p in others))
    print("one process, ended at once:", end="")
    os.kill(pid, signal.SIGTERM); t = time.monotonic(); h.wait(10)
    print("", time.monotonic() - t < 1 and not os.path.exists(f"/proc/{pid}"))
    h = hold(); h.stdout.readline(); time.sleep(0.6)
    print("runs with the game:", h.poll() is None)
    game.kill(); game.wait()
    print("ends with it:", within(5, lambda: h.poll() is not None), h.returncode)
finally:
    for p in (game, server, steam, *others, h):
        p.kill(); p.wait()
    proc.cleanup()
HOLD
  eq "cores: cpus_hold" "threads back: True True True|wineserver, Steam: True|others left alone: True|one process, ended at once: True|runs with the game: True|ends with it: True 0" \
    "$(python3 "$cores/hold.py" "$here/../bin/lib.sh" "$one" 2>&1 | paste -sd'|')"
else
  echo "one CPU or no taskset here: the checks with real processes are left out"
fi
eq "cores: the game's pid is held, in the background" 1 "$(grep -cF 'if [[ -n "$pinned" ]]; then cpus_hold "$pinned" "$game_pid" & hold_pid=$!; fi' "$here/../bin/server.sh")"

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
# What Steam may write about an account without the game, and what it writes about a full disk.
owned() { ( line="$1"; content_log_app() { echo "AppID 1366540 update canceled : $line"; }; steam_not_owned && echo no || echo yes ); }
eq "owned: the words" "no no yes yes" "$(owned 'Failed (No License)') $(owned 'No subscription') $(owned 'Not enough disk space') $(owned 'Suspended')"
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

# --- the Wine prefix counts as made only once wineboot finished (a stop while it is made is redone)
pf="$tmp/pfx"
pf_run() {  # pf_run: init_prefix with a stand-in wineboot; prints what happened
  ( WINEPREFIX="$pf/prefix"; PREFIX_READY="$WINEPREFIX/.dsp-prefix-ready"; STEAM_DIR="$WINEPREFIX/drive_c/Program Files (x86)/Steam"
    wineboot() { echo wineboot >>"$pf/calls"; : >"$WINEPREFIX/system.reg"; mkdir -p "$WINEPREFIX/drive_c/windows"; }
    wineserver() { :; }
    init_prefix >/dev/null 2>&1; echo "calls=$(cat "$pf/calls" 2>/dev/null | wc -l) ready=$([[ -f "$PREFIX_READY" ]] && echo y || echo n) old=$([[ -e "$WINEPREFIX/old" ]] && echo y || echo n)" )
}
rm -rf "$pf"; mkdir -p "$pf"
eq "prefix: a new one is made and marked" "calls=1 ready=y old=n" "$(pf_run)"
eq "prefix: a marked one is left alone" "calls=1 ready=y old=n" "$(pf_run)"
rm -rf "$pf"; mkdir -p "$pf/prefix"; : >"$pf/prefix/system.reg"; : >"$pf/prefix/old"
eq "prefix: cut short (no marker, no Steam) is made again" "calls=1 ready=y old=n" "$(pf_run)"
rm -rf "$pf"; mkdir -p "$pf/prefix/drive_c/Program Files (x86)/Steam"; : >"$pf/prefix/system.reg"; : >"$pf/prefix/old"
: >"$pf/prefix/drive_c/Program Files (x86)/Steam/steam.exe"
eq "prefix: from before the marker, with Steam: kept and marked" "calls=0 ready=y old=y" "$(pf_run)"
rm -rf "$pf"

# --- storage on an Unraid user share (shfs): found from a made-up mountinfo in the kernel's format
mi="$tmp/mountinfo"
# What a container sees: its own root, /proc, and the volumes. Unraid's /mnt/user is fuse.shfs; /mnt/cache is the
# pool's own file system (btrfs, xfs or zfs).
mi_line() {  # mi_line MOUNTPOINT FSTYPE SOURCE [OPTIONAL FIELDS]
  echo "$((RANDOM % 900 + 100)) 600 0:52 /appdata/dsp-nebula $1 rw,noatime ${4:+$4 }- $2 $3 rw"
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
eq "pool on zfs: nothing" "" "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; mi_line /appdata xfs /dev/sdb1; mi_line /seed fuse.shfs shfs; mi_line /appdata-old fuse.shfs shfs; mi_line /mnt/data fuse.shfs shfs; } >"$mi"
eq "shfs elsewhere: nothing" "" "$(DSP_MOUNTINFO="$mi" storage_shfs)"
{ mi_base; echo "700 600 0:80 / /data rw fuse.shfs shfs rw"; echo "701 600 0:80 / /game rw -"; mi_line /data/extra fuse.shfs shfs; } >"$mi"
eq "broken lines skipped, sub-folder found" /data/extra "$(DSP_MOUNTINFO="$mi" storage_shfs)"
eq "no mountinfo: nothing, no failure" "" "$(set -euo pipefail; DSP_MOUNTINFO="$tmp/none" storage_shfs)"
# The pool path of the folder at /appdata: from the root field, so the note names the user's own folder.
{ mi_base; echo "710 600 0:52 /appdata/dsp-nebula-test /appdata rw,noatime - fuse.shfs shfs rw"; } >"$mi"
eq "pool path: own folder" /mnt/cache/appdata/dsp-nebula-test "$(DSP_MOUNTINFO="$mi" storage_pool_path)"
{ mi_base; echo '711 600 0:52 /appdata/my\040server /appdata rw,noatime - fuse.shfs shfs rw'; } >"$mi"
eq "pool path: a space in the name" "/mnt/cache/appdata/my server" "$(DSP_MOUNTINFO="$mi" storage_pool_path)"
for r in / /appdata/../etc '/appdata/a"b'; do
  { mi_base; echo "712 600 0:52 $r /appdata rw,noatime - fuse.shfs shfs rw"; } >"$mi"
  eq "pool path: not told for root $r" "" "$(DSP_MOUNTINFO="$mi" storage_pool_path)"
done
{ mi_base; mi_line /appdata btrfs /dev/nvme0n1p1; } >"$mi"
eq "pool path: none on a pool" "" "$(DSP_MOUNTINFO="$mi" storage_pool_path)"
{ mi_base; echo "713 600 0:52 /appdata/dsp-nebula-test /appdata rw,noatime - fuse.shfs shfs rw"; } >"$mi"
out="$(DSP_MOUNTINFO="$mi"; storage_check; echo "path=$DSP_STORAGE_PATH")"
eq "check on: the line names the own folder" yes "$(head -n 1 <<<"$out" | grep -qF 'set the Appdata path to /mnt/cache/appdata/dsp-nebula-test (your pool' && echo yes || echo no)"
eq "check on: the page gets it" path=/mnt/cache/appdata/dsp-nebula-test "$(tail -n 1 <<<"$out")"
# The check: one log line and DSP_STORAGE for shfs, nothing at all otherwise.
{ mi_base; mi_line /appdata fuse.shfs shfs; } >"$mi"
out="$(DSP_MOUNTINFO="$mi"; storage_check; echo "storage=$DSP_STORAGE")"
eq "check on: one line" 2 "$(wc -l <<<"$out")"
eq "check on: storage" storage=shfs "$(tail -n 1 <<<"$out")"
eq "check on: the line" "Storage: /appdata is on an Unraid user share (/mnt/user, through shfs). That works, but the first start is much slower there (about 23 min instead of about 1 min). To speed it up, set the Appdata path to /mnt/cache/appdata/dsp-nebula (your pool's name in place of cache), when the appdata share is kept on that pool only. It is the same folder, so nothing is lost or downloaded again." "$(head -n 1 <<<"$out" | cut -d' ' -f2-)"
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
  saving:save-sign-in signed-in:save-sign-in update-check:update backup:update waiting-for-nebula:update \
  game-download:game game-move:game game-update:game mods:mods \
  server-starting:server-start server-loading:server-start rolled-back:server-start stopping:server-start stopped:server-start \
  server-running:server-running; do
  eq "step of ${pair%%:*}" "${pair#*:}" "$(status_step "${pair%%:*}")"
done
for s in failed steam-stopped lost ""; do
  if status_step "$s" >/dev/null; then eq "no step of its own: '$s'" refused accepted; else eq "no step of its own: '$s'" refused refused; fi
done
# The page's own table (web/tracker.js, STEP_OF) says the same.
page_map="$(sed -n "/^export const STEP_OF = {/,/^};/s/^ *'\([a-z-]*\)': '\([a-z-]*\)',\$/\1 \2/p" "$here/../web/tracker.js")"
eq "page table: every state" 21 "$(wc -l <<<"$page_map")"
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
eq "pair ok" "0 Versions: game 0.10.35.29659, Nebula 0.9.27 (made for game 0.10.35.29659: a matching pair; this image was tested with the same pair)" "$rc $out"
rc=0; out="$(version_line 0.10.36.30000 0.9.27)" || rc=$?
eq "pair wrong: code" 1 "$rc"
eq "pair wrong: one line" 1 "$(wc -l <<<"$out")"
eq "pair wrong: text" "WARNING: game 0.10.36.30000 does not match Nebula 0.9.27, which is made for game 0.10.35.29659. Nebula's own check follows in the log; see Updating in the README." "$out"
# With the build the profile's Nebula is made for (state.json), the image's pin does not matter.
rc=0; out="$(version_line 0.10.36.30100 0.9.28 0.10.36.30100)" || rc=$?
eq "made-for pair ok" "0 Versions: game 0.10.36.30100, Nebula 0.9.28 (made for game 0.10.36.30100: a matching pair)" "$rc $out"
rc=0; out="$(version_line 0.10.36.30200 0.9.28 0.10.36.30100)" || rc=$?
eq "made-for pair wrong" "1 WARNING: game 0.10.36.30200 does not match Nebula 0.9.28, which is made for game 0.10.36.30100. Nebula's own check follows in the log; see Updating in the README." "$rc $out"
printf '{"nebula": "0.9.28", "needs_game": "0.10.36.30100", "spec": []}\n' >"$tmp/state.json"
eq "made for: from state.json" 0.10.36.30100 "$(made_for "$tmp/state.json" 0.9.28)"
eq "made for: another Nebula" "" "$(made_for "$tmp/state.json" 0.9.27)"
eq "made for: no file" "" "$(made_for "$tmp/none.json" 0.9.28)"
rc=0; out="$(version_line 0.10.36.30000 0.9.28)" || rc=$?
eq "other nebula: no verdict" "0 yes" "$rc $([[ "$out" == "Versions: game 0.10.36.30000, Nebula 0.9.28 (not the pair"* ]] && echo yes || echo no)"
rc=0; out="$(version_line "" "")" || rc=$?
eq "nothing known" "0 yes" "$rc $([[ "$out" == "Versions: game unknown, Nebula unknown"* ]] && echo yes || echo no)"
# The image's pair (Dockerfile) is the one the README names, and the pinned Nebula has a checksum in dsp-mods.
dfile="$here/../Dockerfile"; pin_nebula="$(sed -n 's/^ARG NEBULA_VERSION=//p' "$dfile")"; pin_game="$(sed -n 's/^ARG DSP_GAME_VERSION=//p' "$dfile")"
eq "README names the image's pair" 1 "$(grep -c "^Versions: game $pin_game, Nebula $pin_nebula (made for game $pin_game: a matching pair; this image was tested with the same pair)\$" "$here/../README.md")"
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
game_speed 0 1000; eq "speed: one reading is not enough" "" "$SPEED_TEXT"
game_speed 231000 4000; eq "speed: a line of 240 Mbps" " · 246 Mbps · about 60 s left" "$SPEED_TEXT"
game_speed 2310000 7000; eq "speed: a fast line" " · 1.2 Gbps · about 10 s left" "$SPEED_TEXT"
game_speed 2310000 30000; game_speed 2310000 33000; eq "speed: nothing comes in" " · 0 Mbps" "$SPEED_TEXT"
game_speed 2310500 36000; game_speed 2312000 48000; eq "speed: only the last 15 seconds count" " · 0.4 Mbps" "${SPEED_TEXT% · about*}"
game_speed 5 50000; eq "speed: started over" "" "$SPEED_TEXT"
game_speed; eq "speed: forgotten" "0" "${#SPEED_KB[@]}"
eq "speed: words" "0 Mbps|0.5 Mbps|9.9 Mbps|10 Mbps|999 Mbps|1.0 Gbps|2.4 Gbps" \
  "$(for b in 0 500000 9900000 9960000 999000000 999600000 2400000000; do speed_text $b; echo; done | paste -sd'|')"
eq "time left: words" "10 s|40 s|90 s|2 min|12 min|1 h 0 min|1 h 20 min" \
  "$(for t in 5 42 94 95 720 3580 4800; do left_text $t; done | paste -sd'|')"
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
eq "mods: empty is the newest Nebula" "nebula-NebulaMultiplayerMod" "$(mods_spec)"
eq "mods: latest" "nebula-NebulaMultiplayerMod" "$(NEBULA_VERSION=Latest mods_spec)"
eq "mods: chosen version" "nebula-NebulaMultiplayerMod-0.9.20" "$(NEBULA_VERSION=0.9.20 mods_spec)"
eq "mods: extra packages" "nebula-NebulaMultiplayerMod a-B c-D-1.0.0" "$(MODS=' a-B,  c-D-1.0.0 ' mods_spec)"
eq "mods: the image's pin is not used" "nebula-NebulaMultiplayerMod" "$(DSP_NEBULA_PIN=0.9.27 mods_spec)"
eq "spec names" "a-B c-D nebula-NebulaMultiplayerMod" "$(spec_names nebula-NebulaMultiplayerMod-0.9.27 c-D-1.0.0 a-B)"
# When a profile is rebuilt at start: another list of packages, or a pinned version it does not have. Not for a
# package named without a version (moving that to the newest is the update's part), so an old profile built from
# the image's pin is kept as it is (migration).
mp="$tmp/mods"; mkdir -p "$mp/BepInEx/core"
printf '%s\n' nebula-NebulaMultiplayerMod-0.9.27 xiaoye97-BepInEx-5.4.17 a-B-2.0.0 >"$mp/profile.lock"
needed() { if DSP_MODS_DIR="$mp" mods_needed; then echo build; else echo keep; fi; }
echo "nebula-NebulaMultiplayerMod-0.9.27" >"$mp/managed.txt"
eq "mods needed: an old profile from the image's pin, Nebula now unpinned" keep "$(needed)"
eq "mods needed: pinned to what it has" keep "$(NEBULA_VERSION=0.9.27 needed)"
eq "mods needed: pinned to another version" build "$(NEBULA_VERSION=0.9.28 needed)"
eq "mods needed: a mod added" build "$(MODS=a-B needed)"
echo "nebula-NebulaMultiplayerMod a-B" >"$mp/managed.txt"
eq "mods needed: same packages" keep "$(MODS=a-B needed)"
eq "mods needed: same packages, pinned as it has" keep "$(MODS=a-B-2.0.0 needed)"
eq "mods needed: a mod pinned to another version" build "$(MODS=a-B-2.1.0 needed)"
eq "mods needed: a mod removed" build "$(needed)"
echo incomplete >"$mp/managed.txt"
eq "mods needed: a build cut short" build "$(MODS=a-B needed)"
rm "$mp/managed.txt"
eq "mods needed: somebody else's profile" keep "$(NEBULA_VERSION=0.9.28 needed)"
rm -r "$mp/BepInEx"
eq "mods needed: no profile" build "$(needed)"

# --- a setup failure: one message, on the page too, exit 1
rc=0; out="$( (steam_running() { return 1; }; STEAM_FAIL_HOLD=0 setup_failed "no download") 2>&1)" || rc=$?
eq "setup failed: exit code" 1 "$rc"
eq "setup failed: message" "ERROR: no download" "${out#* }"
eq "setup failed: page" 'failed|no download' "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["detail"])' "$LOGIN_STATUS_FILE")"

# --- the wait for Steam at a start (the part of server.sh from "Starting Steam" on), with a Steam that is played: TRIES has one
# word for each start of it: ok, stuck (never done, asks for nothing), asks (wants a sign-in), slow (stuck while it downloads an
# update of itself, then ok). Seconds pass only in sleep. Prints the log and what was done, one per line.
steam_start() {  # steam_start TRIES [SETUP]
  local d="$tmp/ss"; rm -rf "$d"; mkdir -p "$d/steam/config" "$d/steam/logs"; : >"$d/steam/config/loginusers.vdf"; : >"$d/wine.log"
  ( set -euo pipefail
    STEAM_DIR="$d/steam" STEAM_WINE_LOG="$d/wine.log" LOGIN_STATUS_FILE="$d/status.json" SIGN_IN_MARK="$d/mark" steam_args=(-silent)
    setup="${2:-auto}" steam_offline=1 steam_wait=20 STEAM_OFFLINE=1 STEAM_FAIL_HOLD=0 tries=0 up=0 t=0 words=($1)
    DSP_SIGNED_IN_AGAIN=""
    say() { printf '[x] [ None ] SetLoginState: %s - OK\n' "$1" >>"$STEAM_DIR/logs/steamui_login.txt"; }
    log() { echo "$*"; }
    sleep() { t=$((t + $1)); if [[ "${words[tries - 1]}" == slow ]]; then
      if ((t < 100)); then echo "[x] Downloading update ($t of 103,640 KB)..." >>"$STEAM_WINE_LOG"; else echo "[x] Download complete." >>"$STEAM_WINE_LOG"; ((t != 104)) || say Success; fi; fi; }
    steam_running() { ((up)); }; steam_set_offline() { echo "OFFLINE $1"; }; wine_crash_quiet() { :; }; wine() { :; }; wineserver() { echo "WINESERVER $*"; }
    steam_shutdown() { echo "CLOSE after $t"; up=0; }
    save_next_run() { echo "SAVE again"; }
    restart_self() { echo "RESTART signed_in_again=$DSP_SIGNED_IN_AGAIN"; exit 0; }
    start_steam() { STEAM_LOG_MARK="$(log_mark "$STEAM_DIR/logs/steamui_login.txt")"; up=1; t=0; tries=$((tries + 1)); echo "START $*"
      case "${words[tries - 1]}" in ok) say Success ;; asks) say WaitingForCredentials ;; *) say WaitingForLibraryReady ;; esac; }
    eval "$(sed -n '/^login_status server-starting "Starting Steam"$/,/^sleep 5/p' "$srv")"
    echo GOES ON ) 2>&1 | grep -v '^Waiting for Steam\|^OFFLINE 1$' | paste -sd'|'
}
srv="$here/../bin/server.sh"
once_more="Steam did not finish signing in within 20 s and does not ask for a sign-in either; closing it and starting it once more|CLOSE after 20|WINESERVER -k|START -silent"
eq "Steam's start: signs in" "START -silent|GOES ON" "$(steam_start ok)"
eq "Steam's start: hangs once, started once more" "START -silent|$once_more|GOES ON" "$(steam_start "stuck ok")"
eq "Steam's start: hangs twice, given up" "START -silent|$once_more|ERROR: Steam did not finish signing in, twice, within 20 s each time. Restart the container to try again. If that does not help, the saved sign-in may have expired. Details: /data/logs/steam-wine.log|CLOSE after 20" \
  "$(steam_start "stuck stuck ok")"
eq "Steam's start: asks for a sign-in, as before: no second start" "START -silent|The saved Steam sign-in has expired.|CLOSE after 8|SAVE again|RESTART signed_in_again=1" "$(steam_start "asks ok")"
eq "Steam's start: asks after it hung" "START -silent|$once_more|The saved Steam sign-in has expired.|CLOSE after 8|SAVE again|RESTART signed_in_again=1" "$(steam_start "stuck asks")"
eq "Steam's start: not closed while it downloads its own update" "START -silent|GOES ON" "$(steam_start slow)"
eq "Steam's start: the time of the health check begins anew with the second start" yes \
  "$(awk '/^  login_status_anew server-starting "Starting Steam once more"$/ { r = NR } /^  steam_again / { s = NR } END { print (r && r < s) ? "yes" : "no" }' "$srv")"

# --- a save the game does not take (load_refused, load_watch). The lines are the ones the game writes to its own log: first the
# scene behind the menu, then the save.
lr="$tmp/lr"; mkdir -p "$lr"; echo '[Info   :NebulaMultiplayerMod] Starting dedicated server, loading save : x' >"$lr/mods.log"
menu=('Frame 1 Load Complete' 'Game loaded, time cost: 0.214834s' 'Frame 3 Load Complete' 'GameMain.Begin()' 'Game loaded. Loading total time: 1.029 s' 'GameMain.End()' 'GameMain.OnDestroy()')
refused() { printf '%s\r\n' "$@" >"$lr/player.log"; load_refused "$lr/mods.log" "$lr/player.log"; }
eq "refused: the menu only" "" "$(refused "${menu[@]}")"
eq "refused: a huge save still loads" "" "$(refused "${menu[@]}" 'Frame 1 Load Complete')"
eq "refused: an error of a mod in the middle of a load" "" "$(refused "${menu[@]}" 'Frame 1 Load Complete' 'NullReferenceException: x' 'Frame 3 Load Complete' 'Frame 5 Load Complete')"
eq "refused: ... and the load goes well" "" "$(refused "${menu[@]}" 'Frame 1 Load Complete' 'NullReferenceException: x' 'Frame 3 Load Complete' 'Frame 9 Load Complete' 'GameMain.Begin()' 'Game loaded. Loading total time: 2.689 s')"
eq "refused: an error before the save" "" "$(refused 'NullReferenceException: x' "${menu[@]}" 'IOException: y' 'Frame 1 Load Complete')"
eq "refused: an incomplete save" "Incomplete game save" "$(refused "${menu[@]}" 'Frame 1 Load Complete' 'Incomplete game save' 'GameMain.OnDestroy()' 'Frame 3 Load Complete' 'Game loaded. Loading total time: 0.4 s')"
eq "refused: an error while it reads the save" "EndOfStreamException: Unable to read beyond the end of the stream." \
  "$(refused "${menu[@]}" 'Frame 1 Load Complete' 'EndOfStreamException: Unable to read beyond the end of the stream.' '  at System.IO.BinaryReader' 'Frame 3 Load Complete' 'Game loaded. Loading total time: 9 s' 'NullReferenceException: later')"
echo '==== Game load completed ====' >>"$lr/mods.log"
eq "refused: loaded after all" "" "$(load_refused "$lr/mods.log" "$lr/player.log")"
watch_load() {  # watch_load: load_watch with a program in the game's place; seconds pass only in its sleep
  ( set -euo pipefail; game="$lr/game" DSP_WORLD=w1 LOAD_LAST="$lr/last" load_refused_file="$lr/why" load_started=$(($(date +%s) - 40)) n=0
    mkdir -p "$game/BepInEx"; cp "$lr/mods.log" "$game/BepInEx/LogOutput.log"; rm -f "$lr/last" "$lr/why"
    command sleep 60 & game_pid=$!
    log() { echo "$*"; }; sleep() { n=$((n + 1)); command sleep 0.02; if [[ -n "${1:-}" ]] && ((n == ${later:-0})); then eval "$then"; fi; if ((n == 20)); then command kill -KILL "$game_pid"; fi; }
    eval "$(sed -n '/^load_watch() {$/,/^}$/p; /^game_loaded() /p' "$srv" | sed "s#/data/logs#$lr#")"
    load_watch; echo "looks $n"; kill "$game_pid" 2>/dev/null || true; wait "$game_pid" 2>/dev/null || true ) 2>&1 | paste -sd'|'
}
took="$(watch_load)"
eq "load watch: a good load is timed" "looks 0|1" "$took|$(grep -cE '^\{"world":"w1","seconds":4[0-9]\}$' "$lr/last")"
eq "load watch: ... and read again, for that save only" "yes||" "$( (LOAD_LAST="$lr/last"; [[ "$(load_last w1)" == 4? ]] && echo yes))|$( (LOAD_LAST="$lr/last"; load_last w2))|$( (LOAD_LAST="$lr/none"; load_last w1))"
sed -i '$d' "$lr/mods.log"
out="$(watch_load)"; looks="$(sed -n 's/.*looks \([0-9]*\)$/\1/p' <<<"$out")"
eq "load watch: a refused save ends the game, after 30 s of 5 s looks" "Saves: ERROR: the game did not take the save (EndOfStreamException: Unable to read beyond the end of the stream.). It runs without a world now; ending it|yes|1" \
  "$(sed 's/|[^|]*looks.*//' <<<"$out")|$( ((looks >= 6 && looks <= 8)) && echo yes || echo "no: $looks")|$(grep -c EndOfStream "$lr/why")"
refused "${menu[@]}" 'Frame 1 Load Complete' >/dev/null
out="$(watch_load)"
eq "load watch: a load that goes on is left alone" "0 no" "$(grep -c 'ERROR' <<<"$out") $([[ -e "$lr/why" ]] && echo yes || echo no)"
eq "load watch: only with a save to load, and it ends with every stop" "1 1" "$(grep -cF 'if [[ "$worlds" != off && -n "$loaded_stem" ]]; then load_watch & load_watch_pid=$!; fi' "$srv") $(sed -n '/^keeper_end() {$/,/^}$/p' "$srv" | grep -c 'kill "$load_watch_pid"')"
eq "load watch: the game's log of the last start is emptied before the game runs" yes "$(awk '/^: >\/data\/logs\/player.log$/ { e = NR } /^wine DSPGAME.exe / { g = NR } END { print (e && e < g) ? "yes" : "no" }' "$srv")"

# --- a crash in Wine must end the program: the crash window is turned off once per prefix, before Steam starts
crash_reg() {  # crash_reg LINE ...: the calls of Wine for a prefix whose registry file has these lines
  local d="$tmp/crash"; rm -rf "$d"; mkdir -p "$d"; : >"$d/calls"
  if (($#)); then printf '%s\n' 'WINE REGISTRY Version 2' '' "$@" >"$d/user.reg"; fi
  ( WINEPREFIX="$d"; wine() { echo "$*" >>"$d/calls"; }; wine_crash_quiet ); cat "$d/calls"
}
crash_key='[Software\\Wine\\WineDbg] 1798888396'
crash_set='reg add HKCU\Software\Wine\WineDbg /v ShowCrashDialog /t REG_DWORD /d 0 /f'
eq "crash window: turned off before Steam starts" yes "$(declare -f start_steam | awk '/wine_crash_quiet/ { c = NR } /log_mark/ { l = NR } END { print (c && c < l) ? "yes" : "no" }')"
eq "crash window: a new prefix" "$crash_set" "$(crash_reg)"
eq "crash window: an older prefix" "$crash_set" "$(crash_reg '[Software\\Wine\\Other] 1' '"ShowCrashDialog"=dword:00000000x')"
eq "crash window: on in the registry" "$crash_set" "$(crash_reg "$crash_key" '#time=1' '"ShowCrashDialog"=dword:00000001')"
eq "crash window: off already, Wine is not called" "" "$(crash_reg "$crash_key" '#time=1' '"ShowCrashDialog"=dword:00000000')"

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
# Another Steam account was asked for while the container waits before its exit: it starts again instead. Without the
# request, and in the steam-login mode (no restart_self), it ends as before.
hold_asked() { isolated 'STEAM_REQUEST="$FRESH/steam-request"; '"$1"'
  steam_account_restart() { echo again; exit 0; }
  STEAM_FAIL_HOLD=1 hold_then_exit 78' 2>/dev/null; echo "rc=$?"; }
eq "hold: another Steam account was asked for" "again rc=0" "$(hold_asked 'restart_self() { :; }; echo {} >"$STEAM_REQUEST"' | paste -sd' ')"
eq "hold: no request" "rc=78" "$(hold_asked 'restart_self() { :; }; rm -f "$STEAM_REQUEST"' | paste -sd' ')"
eq "hold: the steam-login mode has nothing to start again" "rc=78" "$(hold_asked 'echo {} >"$STEAM_REQUEST"' | paste -sd' ')"
# A page that has Steam's window open must not look on while Steam runs with the old account again.
eq "another account: the view of Steam's window closes before the start" "pkill -x x11vnc|steam_shutdown|again" "$(isolated '
  save_next_run() { :; }   # server.sh has it
  script_args=(); log() { :; }; restart_self() { echo again; exit 0; }
  pkill() { echo "pkill $*"; return 1; }; steam_shutdown() { echo steam_shutdown; }
  steam_account_restart' 2>&1 | paste -sd'|')"
# The game's log on the container's output, with the lines of server.sh itself: the join password of a handshake is cut out,
# also behind bytes that are no UTF-8, and the process that end_game ends is the tail, after which nothing is left running.
tail_out="$(bash -c 'set -euo pipefail; game="$1"; mkdir -p "$game/BepInEx"; log="$game/BepInEx/LogOutput.log"
  printf "first\n  Authorization: Basic c2VjcmV0\xff\xfeZZ\r\n  authorization: Basic eHl6\nlast\n" >"$log"
  eval "$2"
  for _ in {1..100}; do kids="$(pgrep -P "$tail_pid" || true)"; [[ -z "$kids" ]] || break; sleep 0.05; done
  sleep 0.3; echo "$(ps -o comm= -p "$tail_pid") ${kids:+with its filter}"
  kill "$tail_pid"
  for _ in {1..100}; do kill -0 $tail_pid $kids 2>/dev/null || { echo ended; break; }; sleep 0.05; done' _ "$tmp/tail" \
  "$(sed -n '/^tail -n +1 -F /,/^tail_pid=/p' "$here/../bin/server.sh")" 2>/dev/null | paste -sd'|')"
eq "container log: no join password of a handshake" "first|  Authorization: (removed)|  authorization: (removed)|last|tail with its filter|ended" "$tail_out"
# The first download with an account that does not own the game: said in plain words at once, not after the long wait.
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/notowned"; mkdir -p "$STEAM_DIR/logs"
  start_steam() { STEAM_LOG_MARK=0:0; echo "[2027-01-01 10:00:00] AppID 1366540 update canceled : Failed (No License)" >"$STEAM_DIR/logs/content_log.txt"; }
  steam_set_offline() { :; }; steam_running() { return 1; }; sleep() { :; }
  GAME_STALL=100000 STEAM_FAIL_HOLD=0 game_install' 2>&1)" || rc=$?
eq "first download, not owned: ended, and said so" "1 yes" "$rc $(grep -q 'ERROR: .*does not own' <<<"$out" && echo yes)"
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

# --- notes for the page: ids only, valid JSON, no duplicates
LOGIN_STATUS_FILE="$tmp/status/status.json"
( DSP_NOTICES=""; notice_add backup-space; notice_add steam-sign-in; notice_add backup-space; notice_add 'Bad"id'; login_status starting )
eq "notices: a list of ids" '["backup-space", "steam-sign-in"]' "$(python -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))["notices"]))' "$LOGIN_STATUS_FILE")"
( unset DSP_NOTICES; login_status starting )
eq "notices: none" '[]' "$(python -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))["notices"]))' "$LOGIN_STATUS_FILE")"
eq "json_get" "mods|true|" "$(json_get action <<<'{"action":"mods"}')|$(json_get watch <<<'{"watch":true}')|$(json_get x <<<'not json')"

# What the last run left in /tmp goes at a start of the container, before anything can read it. Its server's process number too:
# a switch asked for in the first seconds would signal it.
for f in dsp-mode dsp-login/status.json dsp-web.pid dsp-save-stop dsp-start dsp-server.pid dsp-load-refused; do
  eq "container start: /tmp/$f of the last run goes" 1 "$(grep -cE "^  rm -f .*/tmp/$f( |\$)" "$here/../bin/entrypoint.sh")"
done

# --- the health check knows the update states (entrypoint.sh)
for s in update-check backup game-update waiting-for-nebula rolled-back; do
  eq "health check: $s" 1 "$(grep -cE "^ *[a-z|-]*\b$s\b[a-z|-]*\)" "$here/../bin/entrypoint.sh")"
done

# --- the game swap (update.sh): cut short at every step, then finished or undone at the next start
# shellcheck source=../bin/update.sh
source "$here/../bin/update.sh"
mkgame() {  # mkgame DIR BUILD: a stand-in game folder of that build
  mkdir -p "$1/DSPGAME_Data" "$1/Updates"; echo "$2" >"$1/DSPGAME.exe"; echo "$2" >"$1/DSPGAME_Data/data"
  echo "$2,False,2026-12-19" >"$1/Updates/Versions.txt"
}
listing() { (cd "$1" && find . -path './.*' -prune -o -type f -print | sed 's|^\./||' | LC_ALL=C sort | tr '\n' ' '); }
G="$tmp/swap/game"; N="$tmp/swap/new"
reset_swap() { rm -rf "$tmp/swap"; mkdir -p "$G" "$N"; mkgame "$G" 1.0.0.1; echo stale >"$G/old-only"; mkgame "$N" 1.0.0.2; }
reset_swap
game_swap "$N" "$G"
eq "swap: new game in place" 1.0.0.2 "$(game_version "$G")"
eq "swap: previous kept" "1.0.0.1 yes" "$(game_version "$G/.previous") $([[ -f "$G/.previous/old-only" ]] && echo yes)"
eq "swap: no journal left, nothing stale" "no no" "$([[ -e "$G/$SWAP_JOURNAL" ]] && echo yes || echo no) $([[ -e "$G/old-only" ]] && echo yes || echo no)"
game_swap_back "$G"
eq "swap back: old game again" "1.0.0.1 no no" "$(game_version "$G") $([[ -e "$G/.previous" ]] && echo yes || echo no) $([[ -e "$G/.failed" ]] && echo yes || echo no)"
eq "swap back: its files" "DSPGAME.exe DSPGAME_Data/data Updates/Versions.txt old-only " "$(listing "$G")"
# Cut short in swap-1, after the exe went to .previous and before the rest did.
reset_swap; journal_write "$G" swap-1; mkdir -p "$G/.previous"; mv "$G/DSPGAME.exe" "$G/.previous/"
game_swap_recover "$G" "$N" >/dev/null
eq "cut in swap-1: finished" "1.0.0.2 1.0.0.1 no" "$(game_version "$G") $(game_version "$G/.previous") $([[ -e "$G/old-only" ]] && echo yes || echo no)"
# Cut short in swap-2, half of the new game moved in.
reset_swap; journal_write "$G" swap-2; mkdir -p "$G/.previous"; move_entries "$G" "$G/.previous"; mv "$N/DSPGAME_Data" "$G/"
game_swap_recover "$G" "$N" >/dev/null
eq "cut in swap-2: finished" "1.0.0.2 DSPGAME.exe DSPGAME_Data/data Updates/Versions.txt " "$(game_version "$G") $(listing "$G")"
# Cut short in swap-2 and Steam's folder is gone: back to the previous game.
reset_swap; journal_write "$G" swap-2; mkdir -p "$G/.previous"; move_entries "$G" "$G/.previous"; mv "$N/DSPGAME_Data" "$G/"; rm -rf "$N"
game_swap_recover "$G" "$N" >/dev/null
eq "cut in swap-2, no new game: previous back" "1.0.0.1 DSPGAME.exe DSPGAME_Data/data Updates/Versions.txt old-only " "$(game_version "$G") $(listing "$G")"
# Cut short while going back (back-1, back-2).
reset_swap; game_swap "$N" "$G"; journal_write "$G" back-1; mkdir -p "$G/.failed"; mv "$G/DSPGAME.exe" "$G/.failed/"
game_swap_recover "$G" "$N" >/dev/null
eq "cut in back-1: back" "1.0.0.1 no no" "$(game_version "$G") $([[ -e "$G/.failed" ]] && echo yes || echo no) $([[ -e "$G/$SWAP_JOURNAL" ]] && echo yes || echo no)"
reset_swap; game_swap "$N" "$G"; journal_write "$G" back-2; mkdir -p "$G/.failed"; move_entries "$G" "$G/.failed"; mv "$G/.previous/Updates" "$G/"
game_swap_recover "$G" "$N" >/dev/null
eq "cut in back-2: back" "1.0.0.1 DSPGAME.exe DSPGAME_Data/data Updates/Versions.txt old-only " "$(game_version "$G") $(listing "$G")"
# The move into place fails halfway (a full disk), at once and again at the next start: the previous game comes
# back, and the half-moved download is dropped, so /game never stays without a game.
reset_swap
rc=0; ( game_adopt() { [[ "$1" != "$N" ]] || { mv "$1/DSPGAME_Data" "$2/"; return 1; }; command_adopt "$@"; }
  command_adopt() { local e; for e in "$1"/*; do rm -rf "${2:?}/${e##*/}"; mv "$e" "$2/"; done; }
  game_swap "$N" "$G" ) || rc=$?
eq "move fails: swap says so, journal left" "1 swap-2" "$rc $(journal_state "$G")"
( game_adopt() { [[ "$1" != "$N" ]] || { return 1; }; command_adopt "$@"; }
  command_adopt() { local e; shopt -s dotglob; for e in "$1"/*; do rm -rf "${2:?}/${e##*/}"; mv "$e" "$2/"; done; }
  game_swap_recover "$G" "$N" >/dev/null )
eq "move fails: previous game back, download dropped" "1.0.0.1 no no no" "$(game_version "$G") $([[ -e "$G/.previous" ]] && echo yes || echo no) $([[ -e "$N" ]] && echo yes || echo no) $([[ -e "$G/$SWAP_JOURNAL" ]] && echo yes || echo no)"
eq "move fails: the old files" "DSPGAME.exe DSPGAME_Data/data Updates/Versions.txt old-only " "$(listing "$G")"
reset_swap
eq "no journal: nothing done" "1.0.0.1" "$(game_swap_recover "$G" "$N"; game_version "$G")"
eq "server.sh: a cut-short swap is seen to before the first run" 1 "$(awk '/game_swap_recover/ { r = NR } /^  first_run$/ { f = NR } END { print (r && f && r < f) ? 1 : 0 }' "$here/../bin/server.sh")"
eq "server.sh: the kept mod profile is not staged" 1 "$(grep -c -- '--exclude /.previous/' "$here/../bin/server.sh")"
# The staged instance never sees the kept folders: server.sh links /game/* without dot files.
eq "server.sh stages without dot files" 1 "$(grep -c '^for entry in /game/\*; do$' "$here/../bin/server.sh")"
# A stop cut short leaves _lastexit_ truncated (tests/test_backup.py, ExitSave): the exit save is kept as
# _lastexit_prev before the game is asked to save, and the save to load is picked by its header before Steam starts.
eq "server.sh: the earlier exit save is kept before the save request" 1 "$(awk '/^save_and_stop\(\)/ { s = 1 } s && /dsp-backup keep-exit/ { k = NR } s && /kill -INT "\$game_pid"/ { i = NR; s = 0 } END { print (k && i && k < i) ? 1 : 0 }' "$here/../bin/server.sh")"
eq "server.sh: the game never picks the save itself" 0 "$(grep -c 'args+=(-load-latest)' "$here/../bin/server.sh")"
eq "server.sh: the save is picked by its header, before Steam starts" 1 "$(awk '/loaded_stem="\$\(dsp-backup pick\)"/ { p = NR } /^start_steam / { s = NR } END { print (p && s && p < s) ? 1 : 0 }' "$here/../bin/server.sh")"
eq "server.sh: a named SAVE is checked too" 1 "$(grep -c 'loaded_stem="$(dsp-backup pick "$SAVE")" || die' "$here/../bin/server.sh")"

# --- worlds in server.sh: the order at the start, SAVE once per value, the switch (SIGHUP) branch
srv="$here/../bin/server.sh"
line_of() { grep -n -m1 -F -- "$1" "$srv" | cut -d: -f1; }
before() { local a b; a="$(line_of "$1")"; b="$(line_of "$2")"; [[ -n "$a" && -n "$b" ]] && ((a < b)) && echo yes || echo "no ($1 @${a:-none} / $2 @${b:-none})"; }
eq "worlds: the HUP trap is set first" yes "$(before "trap 'restart_for=switch' HUP" 'source /usr/local/bin/lib.sh')"
eq "worlds: pid file after the trap" yes "$(before "trap 'restart_for=switch' HUP" 'printf '"'"'%s\n'"'"' "$$" >/tmp/dsp-server.pid')"
eq "worlds: init before SAVE" yes "$(before 'dsp-backup world init' 'dsp-backup world save-var "$SAVE"')"
eq "worlds: SAVE before the switch is applied" yes "$(before 'dsp-backup world save-var "$SAVE"' '  world_apply')"
eq "worlds: applied before the setup (Steam)" yes "$(before '  world_apply' '  first_run')"
eq "worlds: applied before RESTORE" yes "$(before '  world_apply' 'dsp-backup restore "$RESTORE"')"
eq "worlds: applied before the save is picked" yes "$(before '  world_apply' 'loaded_stem="$(dsp-backup pick)"')"
eq "worlds: a request while getting ready restarts before Steam" yes "$(awk '/^switch_early$/ { e = NR } /^start_steam / { s = NR } END { print (e && s && e < s) ? "yes" : "no" }' "$srv")"
# One that ended the wait for a Nebula release: right after it, before the backups, RESTORE and the mods.
eq "worlds: a request while it waits for Nebula restarts at once" yes "$(awk '/^  update_on_start$/ { u = NR } /^  switch_early$/ { e = NR } /^init_prefix$/ { i = NR } END { print (u && u < e && e < i) ? "yes" : "no" }' "$srv")"
early() {  # early RESTART_FOR SAVE_STEM [REQUEST] [RESTORED] [LOADED: no or yes, the game has started]
  local d="$tmp/early"; rm -rf "$d"; mkdir -p "$d"; : >"$d/.save-applied"; : >"$d/.restart-request.json"
  if [[ -n "${3:-}" ]]; then : >"$d/.world-request.json"; fi
  bash -c 'set -euo pipefail; restart_for="$1"; save_stem="$2"; script_args=(); log() { :; }
    restart_self() { echo "again $DSP_RESTART"; exit 0; }
    if [[ -n "$4" ]]; then load_started=1; game_loaded() { [[ "$loaded" == yes ]]; }; loaded="$4"; fi
'"$(sed -n '/^save_next_run() {$/,/^}$/p; /^switch_early() {$/,/^}$/p' "$srv" | sed "s#/data/#$d/#g")"'
    if [[ -n "$3" ]]; then restored="$3"; fi
    switch_early; echo on' _ "$1" "$2" "${4:-}" "${5:-}"
  (cd "$d" && find . -type f | LC_ALL=C sort | paste -sd' ')
}
eq "worlds: no request, the start goes on" "on ./.restart-request.json ./.save-applied" "$(early "" x | paste -sd' ')"
eq "worlds: a restart then; SAVE's save, not loaded yet, is loaded by the next run" "again switch " "$(early switch x | paste -sd' ')"
eq "worlds: a restart then, SAVE was applied before" "again switch ./.save-applied" "$(early switch "" | paste -sd' ')"
eq "worlds: a switch then goes before SAVE" "again switch ./.save-applied ./.world-request.json" "$(early switch x req | paste -sd' ')"
eq "worlds: a restart then, RESTORE goes before SAVE" "again switch ./.save-applied" "$(early switch x "" restored-1 | paste -sd' ')"
eq "worlds: a restart while SAVE's save loads: the next run loads it" "again switch " "$(early switch x "" "" no | paste -sd' ')"
eq "worlds: a restart once SAVE's save has loaded: the play since then stays" "again switch ./.save-applied" "$(early switch x "" "" yes | paste -sd' ')"
eq "worlds: SAVE empty clears the marker" 1 "$(grep -c '^    rm -f /data/.save-applied$' "$srv")"
eq "worlds: a SAVE that cannot load stops the start" 1 "$(grep -cF '((save_rc != 2)) || die' "$srv")"
eq "worlds: SAVE once comes before the 1.0 SAVE" yes "$(before 'elif [[ -n "$save_stem" ]]; then' 'elif [[ -n "${SAVE:-}" && "$worlds" == off ]]; then')"
eq "worlds: the early HUP is not reset later" 0 "$(grep -c '^restart_for=""$' <(sed -n '/^trap .restart_for=update. USR1/,$p' "$srv"))"
eq "worlds: the wait loop sees an early request" 1 "$(grep -c '^while \[\[ -z "\$restart_for" \]\]; do$' "$srv")"
sw="$(sed -n '/^  switch)$/,/;;$/p' "$srv")"
eq "worlds: switch branch ends the keeper, saves, then starts again" yes "$(awk '/keeper_end/ { k = NR } /save_and_stop/ { s = NR } /restart_self/ { e = NR } END { print (k && s && e && k < s && s < e) ? "yes" : "no" }' <<<"$sw")"
eq "worlds: switch branch marks the status" 1 "$(grep -c 'login_status_anew switching' <<<"$sw")"
# The stop of a switch, a restart, an update and a rollback, run with stand-ins: a line in the log for every step, each
# with the save's name where it matters, and the same steps in status.json for the page.
# The page reads the status at any moment: it is replaced, never taken away first.
echo '{"state":"server-starting","step":"server-start","step_since":1000}' >"$LOGIN_STATUS_FILE"
( date() { [[ -f "$LOGIN_STATUS_FILE" ]] || echo "the status is missing" >&2; command date "$@"; }; login_status_anew server-loading x ) 2>"$tmp/anew"
eq "status: a new time for the same step, without a moment without the file" "server-loading yes  0" \
  "$(field state) $([[ "$(field step_since)" -gt 1000 ]] && echo yes) $(cat "$tmp/anew") $(grep -cE 'rm [^;]*LOGIN_STATUS_FILE' "$srv")"
eq "load_text" "golden-lantern (_lastexit_, 130 MB)|x (1.2 GB)|x (40 kB)|x (_autosave_0)|x" \
  "$(load_text golden-lantern _lastexit_ 130200300)|$(load_text x x 1234567890)|$(load_text "" x 40000)|$(load_text x _autosave_0 "")|$(load_text x "" "")"
stop_run() {  # stop_run KIND [REQUEST] [LOG]: the branch of KIND; prints the log lines and "STATUS state|detail"
  # LOG: the game's log, by default one that says the save is loaded. KIND ended: the game ended by itself.
  # With STEM set, SAVE names a save that this start was to load; the last line then says what the next start loads.
  local d="$tmp/stop"; rm -rf "$d"; mkdir -p "$d/save" "$d/BepInEx"
  printf '%s\n' "${3-==== Game load completed ====}" >"$d/BepInEx/LogOutput.log"
  if [[ -n "${2:-}" ]]; then printf '%s\n' "$2" >"$d/.world-request.json"; fi
  ( set -euo pipefail
    LOGIN_STATUS_FILE="$d/status.json" DSP_WORLD=golden-lantern mode=other STOP_WAIT=5 saves="$d/save" game="$d" worlds=on load_refused_file="$d/refused" UPDATE_PENDING="$d/none" tail_pid="" save_stop_request="$d/none"
    page_was_open=""; follow_pid=""; script_args=(); hold_pid=""; save_stem="${STEM:-}"; load_started=1; start_request="$d/start"
    : >"$d/.save-applied"; update_rollback() { echo "back to the pair before"; }
    stopped() { echo "STOPPED"; if [[ -n "${PICKED:-}" ]]; then echo '{"action": "switch", "to": "x"}' >"$d/.world-request.json"; fi; }
    sleep 60 & game_pid=$!
    if [[ "$1" == ended ]]; then kill "$game_pid"; wait "$game_pid" 2>/dev/null || true; rc=3; fi
    if [[ -n "${4:-}" ]]; then echo "$4" >"$load_refused_file"; fi
    log() { echo "$*"; }
    eval "$(declare -f login_status | sed '1s/login_status/real_status/')"
    login_status() { real_status "$@"; echo "STATUS $1|${2:-}"; }
    keeper_end() { :; }; follow_end() { :; }; wineserver() { :; }
    dsp-backup() { if [[ "$*" == *--refused ]]; then echo "CALL $*"; return 3; fi; }; needs_attention() { echo "ATTENTION $1"; exit 0; }
    steam_up=1; steam_running() { ((steam_up)); }; steam_shutdown() { steam_up=0; }
    restart_self() { if [[ -n "${STEM:-}" ]]; then if [[ -f "$d/.save-applied" ]]; then echo "next: the newest save"; else echo "next: SAVE's save"; fi; fi; exit 0; }
    eval "$({ sed -n '/^save_next_run() {$/,/^}$/p; /^rollback_restart() {$/,/^}$/p; /^stop_by=""/,/^stop_wait=""$/p; /^stop_begin() {$/,/^}$/p; /^stop_record() {$/,/^}$/p; /^exit_save_whole() {$/,/^}$/p; /^dsv_whole() {$/,/^}$/p; /^AUTOSAVE_QUIET_S=/p; /^autosave_now() {$/,/^}$/p; /^autosave_wait() {$/,/^}$/p; /^stop_end() /p; /^save_and_stop() {$/,/^}$/p; /^stop_wait_now() {$/,/^}$/p; /^stop_state=""$/p; /^stop_step() /p; /^end_game() {$/,/^}$/p; /^game_loaded() /p; /^steam_refused() {$/,/^}$/p; /^stop_saving() /p' "$srv"
             if [[ "$1" == ended ]]; then sed -n '/^log "Game process ended/,$p' "$srv"; else
               printf 'restart_for=%s\n' "$1"; sed -n '/^next_step="$restart_for"$/,/^esac$/p' "$srv"; fi; } | sed "s#/data/#$d/#g")" ) 2>&1
}
closing="Closing the game...|STATUS %s|Closing the game|Closing Steam...|STATUS %s|Closing Steam|"
asking="Stop requested: asking the server to save and exit|"
slow="${asking}Stop: Stop wait (5 s) ran out before the save was finished|"
eq "stop: a switch says every step" "STATUS switching|Saving before the switch|Saves: saving golden-lantern before the switch to personal-game-test1...|${slow}${closing//%s/switching}Saves: the save before the switch did not complete; the newest complete save goes along|Restarting the server to switch saves" \
  "$(stop_run switch '{"action": "switch", "to": "personal-game-test1"}' | paste -sd'|')"
eq "stop: a restore" "STATUS switching|Saving before the restore|Saves: saving golden-lantern before the restore..." \
  "$(stop_run switch '{"action": "restore", "backup": "x"}' | head -n 2 | paste -sd'|')"
eq "stop: a restart" "STATUS server-starting|Saving before the restart|Saves: saving golden-lantern before the restart...|${slow}${closing//%s/server-starting}WARNING: the save before the restart did not complete|Restarting the server for the new settings" \
  "$(stop_run switch | paste -sd'|')"
eq "stop: an update" "STATUS server-starting|Saving before the update|Saves: saving golden-lantern before the update...|${slow}${closing//%s/server-starting}WARNING: the save before the restart did not complete|Restarting the server to apply the update" \
  "$(stop_run update | paste -sd'|')"
eq "stop: a rollback" "Nebula did not load with this game; ending the game|${closing//%s/server-starting}back to the pair before|" "$(stop_run rollback | paste -sd'|')|"
eq "stop: status.json has state, detail and since" "server-starting|Closing Steam|True" \
  "$(python -c 'import json, sys, time; d = json.load(open(sys.argv[1])); print("%s|%s|%s" % (d["state"], d["detail"], abs(time.time() - d["since"]) < 60))' "$tmp/stop/status.json")"
# The save had not loaded yet: nothing to save, and no word of a save that failed.
early="Saves: golden-lantern had not finished loading; nothing to save|Stop requested: asking the server to exit|"
eq "stop: a switch during the load" "STATUS switching|Stopping the load|${early}${closing//%s/switching}Restarting the server to switch saves" \
  "$(stop_run switch '{"action": "switch", "to": "personal-game-test1"}' "Loading" | paste -sd'|')"
eq "stop: a restart during the load" "STATUS server-starting|Stopping the load|${early}${closing//%s/server-starting}Restarting the server for the new settings" \
  "$(stop_run switch "" "Loading" | paste -sd'|')"
# SAVE's save had not loaded when the server starts again: the next start loads it, and not the newest one in its place.
for kind in switch update save-stop rollback; do
  eq "stop: $kind before SAVE's save has loaded: the next start loads it" "next: SAVE's save" "$(STEM=x stop_run "$kind" "" "Loading" | tail -n 1)"
  eq "stop: $kind once SAVE's save has loaded: the play since then stays" "next: the newest save" "$(STEM=x stop_run "$kind" | tail -n 1)"
done
eq "stop: another save was picked while it was stopped: that one goes before SAVE" "next: the newest save" "$(STEM=x PICKED=1 stop_run save-stop "" "Loading" | tail -n 1)"
# The game ended by itself. Before its save had loaded, the page shows the steps to the save before.
steam="Closing Steam...|STATUS server-starting|Closing Steam|"
eq "ended during the load: the page shows the steps" "Game process ended (exit 3)|${steam}Saves: restarting to switch back" \
  "$(stop_run ended "" "Loading" | paste -sd'|')"
eq "ended because the game refused the save: it waits for somebody" \
  "Game process ended (exit 3)|${steam}CALL world failed the game refused it (Incomplete game save) --refused|ATTENTION The save golden-lantern did not load: the game refused it (Incomplete game save). It may be damaged. Restore a backup of it, or pick another save." \
  "$(stop_run ended "" "Loading" "Incomplete game save" | paste -sd'|')"
eq "ended while it ran: the status stays" "Game process ended (exit 3)|Closing Steam..." "$(stop_run ended | paste -sd'|')"
eq "stop: the container's own stop names the save too" 1 "$(grep -cF 'log "Saves: saving ${DSP_WORLD:-the save} ${1:-before the stop}..."' "$srv")"
# The start: Steam, then the save that loads, each in the log and in status.json, before the game runs.
eq "start: the page shows Steam starting" yes "$(before 'login_status server-starting "Starting Steam"' 'start_steam "${steam_args[@]}"')"
eq "start: the loading line comes before the game" yes "$(before 'log "Saves: loading $(load_text' 'wine DSPGAME.exe "${args[@]}"')"
eq "start: a new game has its line too" yes "$(before 'log "Saves: creating the new game' 'wine DSPGAME.exe "${args[@]}"')"
eq "start: the keeper knows when the load began" 1 "$(grep -cF 'DSP_LOAD_STARTED="$load_started"' "$srv")"
eq "worlds: restart_self ignores HUP, drops the pid file, gives HUP its default back" 1 "$(grep -cF "restart_self() { trap '' HUP; rm -f /tmp/dsp-server.pid; export JOIN_PASSWORD COMMANDS_PASSWORD; exec env --default-signal=HUP /usr/local/bin/server.sh \"\$@\"; }" "$srv")"
eq "worlds: no other exec of server.sh" 1 "$(grep -c 'exec .*/usr/local/bin/server.sh' "$srv")"
# The real mechanism: a run started by restart_self can trap HUP again (a second switch in one container run).
rs_dir="$(mktemp -d)"
cat >"$rs_dir/next.sh" <<'NEXT'
trap 'echo caught; exit 0' HUP
kill -HUP $$
sleep 2; echo missed
NEXT
eq "worlds: after restart_self a HUP reaches the new trap" caught "$(bash -c "$(grep '^restart_self()' "$srv" | sed "s#/usr/local/bin/server.sh#bash $rs_dir/next.sh#")"'; restart_self' 2>&1)"
# A container that starts with HUP ignored (Docker on Unraid, at some starts): bash cannot trap it then, so the script starts
# once more with HUP's default. The top of server.sh itself, up to there; `env` that does not help: it goes on, no loop.
{ sed -n '/^set -euo pipefail$/,/^unset DSP_HUP_RESET$/p' "$srv" | sed "s#/usr/local/bin/server.sh#bash $rs_dir/top.sh#; s#/tmp/dsp-server.pid#$rs_dir/pid#"
  printf '%s\n' "echo start >>$rs_dir/starts" 'kill -HUP $$; echo "asked: [$restart_for] args: [$*] left: [${DSP_HUP_RESET:-}] pids: [$SETUP_PAGE_PID $SETUP_WEB_PID]"'; } >"$rs_dir/top.sh"
top() { rm -f "$rs_dir/starts"; SETUP_PAGE_PID=7 SETUP_WEB_PID=8 bash -c "$1 exec bash $rs_dir/top.sh one 'two three'" 2>&1; echo "starts: $(grep -c . "$rs_dir/starts")"; }
eq "worlds: a container that starts with HUP ignored takes requests" "asked: [switch] args: [one two three] left: [] pids: [7 8]|starts: 1" "$(top "trap '' HUP;" | paste -sd'|')"
eq "worlds: the usual start is not done twice" "asked: [switch] args: [one two three] left: [] pids: [7 8]|starts: 1" "$(top "" | paste -sd'|')"
cp "$rs_dir/top.sh" "$rs_dir/keep.sh"; sed -i 's/ --default-signal=HUP//' "$rs_dir/top.sh"; echo 'echo run >>'"$rs_dir/runs" | cat - "$rs_dir/top.sh" >"$rs_dir/t" && mv "$rs_dir/t" "$rs_dir/top.sh"
eq "worlds: ... when that does not help it goes on, no loop" "asked: [] args: [one two three] left: [] pids: [7 8]|starts: 1|runs: 2" "$({ top "trap '' HUP;"; echo "runs: $(grep -c . "$rs_dir/runs")"; } | paste -sd'|')"
mv "$rs_dir/keep.sh" "$rs_dir/top.sh"
eq "worlds: ... and without that the request is lost" "asked: [] args: [one two three]" "$(sed -i 's/^if \[\[ "$(trap -p HUP)".*/if false; then/' "$rs_dir/top.sh"; top "trap '' HUP;" | head -1 | cut -d' ' -f1-6)"
rm -rf "$rs_dir"
eq "worlds: a failed load after a switch goes back or waits" 1 "$(grep -c 'dsp-backup world failed' "$srv")"
eq "worlds: the keeper runs with worlds on" 1 "$(grep -cF '|| "$worlds" != off ]]; then' "$srv")"
eq "worlds: off outside mode server" 1 "$(grep -cF 'update=off; backups=off; worlds=off; fi' "$srv")"
# needs_attention: waits without cpu, a HUP starts the script again, a TERM ends it with 0
na="$(sed -n '/^needs_attention() {$/,/^}$/p' "$srv")"
fake_bin="$tmp/na-bin"; mkdir -p "$fake_bin"
out="$( (
  LOGIN_STATUS_FILE="$tmp/na/status.json"; script_args=()
  mkdir -p "$tmp/na"; echo '{"state":"server-loading","step":"server-start","step_since":1000}' >"$LOGIN_STATUS_FILE"
  eval "$na"; restart_self() { exec "$fake_bin/again" "$@"; }
  printf '#!/bin/bash\necho "again attention=[$DSP_NEEDS_ATTENTION] restart=$DSP_RESTART"\n' >"$fake_bin/again"; chmod +x "$fake_bin/again"
  me=$BASHPID; ( sleep 0.5; cp "$LOGIN_STATUS_FILE" "$tmp/na/waiting.json"; kill -HUP "$me" ) &
  needs_attention "world x did not load"
) 2>&1)"
eq "needs attention: HUP starts again" "again attention=[] restart=switch" "$(tail -n 1 <<<"$out")"
eq "needs attention: on the page" "needs-attention|world x did not load|world x did not load" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["detail"] + "|" + d["needs_attention"])' "$tmp/na/waiting.json")"
eq "needs attention: the start after it counts its time from now, not from before the wait" "server-starting||yes" \
  "$(python -c 'import json, sys, time; d = json.load(open(sys.argv[1])); print(d["state"] + "|" + d["needs_attention"] + "|" + ("yes" if time.time() - d["step_since"] < 60 else "no"))' "$tmp/na/status.json")"
rc=0; ( LOGIN_STATUS_FILE="$tmp/na/status.json"; script_args=(); eval "$na"; me=$BASHPID; ( sleep 0.5; kill -TERM "$me" ) & needs_attention "x" ) >/dev/null 2>&1 || rc=$?
eq "needs attention: a stop ends it" 0 "$rc"
# Two signals close together: the sleep is gone when the second one ends it (this kill says so every time), and that
# must not end the script (set -e).
na_twice() {
  ( set -euo pipefail
    LOGIN_STATUS_FILE="$tmp/na/status.json"; script_args=(); eval "$na"; restart_self() { echo again; exit 0; }
    me=$BASHPID; ( sleep 0.5; command kill "-$1" "$me" ) &
    kill() { command kill "$@"; return 1; }
    needs_attention "x" ) 2>/dev/null
}
rc=0; out="$(na_twice HUP)" || rc=$?
eq "needs attention: a second HUP does not end it" "0 again" "$rc $(tail -n 1 <<<"$out")"
rc=0; na_twice TERM >/dev/null || rc=$?
eq "needs attention: a stop right after a HUP ends it with 0" 0 "$rc"
# A save picked while it was still getting there (here: as the page is told) is not lost. (The TERM is for when it is.)
rc=0; out="$( ( set -euo pipefail
  script_args=(); restart_for=""; trap 'restart_for=switch' HUP
  eval "$na"; me=$BASHPID
  login_status() { kill -HUP "$me"; }; ( trap - HUP; sleep 20; kill -TERM "$me" ) >/dev/null 2>&1 & late=$!
  restart_self() { kill "$late"; echo again; exit 0; }
  needs_attention "x" ) 2>/dev/null)" || rc=$?
eq "needs attention: a HUP before it waits is not lost" "0 again" "$rc $(tail -n 1 <<<"$out")"
# status.json carries the world fields, as valid JSON whatever the text
( DSP_WORLD=main DSP_SWITCHING=two DSP_SWITCH_FAILED=$'b did not load: "x"\\y\nz' DSP_NEEDS_ATTENTION="" login_status switching "Saving" )
eq "status: world fields" 'switching|server-start|main|two|b did not load: xy z|' "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print("|".join(str(d[k]) for k in ("state", "step", "world", "switching", "switch_failed", "needs_attention")))' "$LOGIN_STATUS_FILE")"
for s in switching needs-attention stopping stopped; do
  eq "health check: $s" 1 "$(grep -cE "^ *[a-z|-]*\b$s\b[a-z|-]*\)" "$here/../bin/entrypoint.sh")"
done

# --- the WebUI (bin/dsp-web): started by entrypoint.sh in mode server unless WEBUI=off, supervised by a loop that
# keeps the same process across server.sh's restarts; the setup page's start and stop in both cases
ep="$here/../bin/entrypoint.sh"
blk="$(sed -n '/^if \[\[ "\$mode" == server && "\${WEBUI:-on}"/,/^fi$/p' "$ep")"
eq "webui: the loop is started before the modes" yes "$(awk '/^if \[\[ "\$mode" == server && "\$\{WEBUI:-on\}"/ { l = NR } /^case "\$mode" in$/ { c = NR } END { print (l && c && l < c) ? "yes" : "no" }' "$ep")"
eq "webui: after the drop to PUID (setpriv)" yes "$(awk '/exec setpriv/ { s = NR } /^if \[\[ "\$mode" == server && "\$\{WEBUI:-on\}"/ { l = NR } END { print (s && l && s < l) ? "yes" : "no" }' "$ep")"
eq "webui: the loop ignores HUP (the switch signal)" 1 "$(grep -c "( trap '' HUP; n=0" <<<"$blk")"
webui_case() {  # webui_case MODE WEBUI: what the stand-in dsp-web saw, or "none"
  local out="$tmp/webui-out" lpid spid
  rm -f "$out" "$tmp/webui-stub.pid"
  printf '#!/bin/bash\necho "$$" >"%s"\necho "started DSP_WEBUI=$DSP_WEBUI args=$*" >>"%s"\nexec sleep 30\n' "$tmp/webui-stub.pid" "$out" >"$tmp/webstub"
  chmod +x "$tmp/webstub"
  ( mode="$1"; if [[ "$2" == unset ]]; then unset WEBUI; else WEBUI="$2"; fi; unset DSP_WEBUI
    DSP_WEB_CMD="$tmp/webstub"; eval "$blk"; echo "${!:-}" >"$tmp/webui-loop.pid" )
  for _ in $(seq 30); do [[ -s "$tmp/webui-stub.pid" ]] && break; command sleep 0.05; done
  lpid="$(cat "$tmp/webui-loop.pid" 2>/dev/null)"; spid="$(cat "$tmp/webui-stub.pid" 2>/dev/null)"
  if [[ -n "$lpid" ]]; then kill "$lpid" 2>/dev/null || true; fi
  if [[ -n "$spid" ]]; then kill "$spid" 2>/dev/null || true; fi
  cat "$out" 2>/dev/null || echo none
}
eq "webui: on by default in mode server" "started DSP_WEBUI=on args=" "$(webui_case server unset)"
eq "webui: on" "started DSP_WEBUI=on args=" "$(webui_case server on)"
eq "webui: off" none "$(webui_case server off)"
eq "webui: OFF" none "$(webui_case server OFF)"
eq "webui: not in other modes" none "$(webui_case steam-login on)"
# --- update notices (bin/dsp-notice): one loop per container in mode server, whatever WEBUI says, started like the
# WebUI (after the drop to PUID, before server.sh takes over the process, so its restarts keep it)
nblk="$(sed -n "/^  ( trap '' HUP; unset .*; exec nice .*dsp-notice/p" "$ep")"
eq "notices: one loop, in mode server only" 1 "$(grep -c "^  ( trap '' HUP; unset JOIN_PASSWORD COMMANDS_PASSWORD; exec nice -n 19 .*dsp-notice}\" loop ) &\$" "$ep")"
eq "notices: behind the mode check alone" 'if [[ "$mode" == server ]]; then' "$(grep -B1 "exec nice .*dsp-notice" "$ep" | head -n 1)"
eq "notices: started after setpriv and before the modes" yes "$(awk '/exec setpriv/ { s = NR } /exec nice .*dsp-notice/ { l = NR } /^case "\$mode" in$/ { c = NR } END { print (s && l && c && s < l && l < c) ? "yes" : "no" }' "$ep")"
eq "notices: server.sh never starts a loop, it only logs" "dsp-notice log" "$(grep -v '^#' "$here/../bin/server.sh" | grep -o 'dsp-notice [a-z]*')"
printf '#!/bin/bash\necho "$* ${JOIN_PASSWORD-none} ${COMMANDS_PASSWORD-none}" >"%s"\n' "$tmp/notice-out" >"$tmp/noticestub"; chmod +x "$tmp/noticestub"
( export JOIN_PASSWORD=x COMMANDS_PASSWORD=y; DSP_NOTICE_CMD="$tmp/noticestub"; eval "$nblk"; wait "$!" )
eq "notices: runs dsp-notice loop, without the multiplayer passwords" "loop none none" "$(cat "$tmp/notice-out")"
# setup_page_start/stop: websockify on 127.0.0.1:6081 always; dsp-web --setup-only only when the WebUI is not running.
sp_case() {  # sp_case DSP_WEBUI: what was started, then whether both are gone after setup_page_stop
  ( mkdir -p "$tmp/sp-bin"; : >"$tmp/sp-calls"
    printf '#!/bin/bash\necho "websockify $*" >>"%s"\nexec sleep 30\n' "$tmp/sp-calls" >"$tmp/sp-bin/websockify"
    printf '#!/bin/bash\necho "dsp-web $*" >>"%s"\nexec sleep 30\n' "$tmp/sp-calls" >"$tmp/sp-bin/dsp-web"
    chmod +x "$tmp/sp-bin/websockify" "$tmp/sp-bin/dsp-web"
    PATH="$tmp/sp-bin:$PATH"; DSP_WEB_CMD="$tmp/sp-bin/dsp-web"; DSP_WEBUI="$1"; SETUP_PAGE_PID=""; SETUP_WEB_PID=""
    source "$here/../bin/firstrun.sh"; vnc_stop() { :; }
    setup_page_start; setup_page_start  # twice: the second does nothing
    a="$SETUP_PAGE_PID" b="$SETUP_WEB_PID"
    command sleep 0.3
    sort "$tmp/sp-calls" | paste -sd'|'
    setup_page_stop
    command sleep 0.2
    alive=""; for p in $a $b; do kill -0 "$p" 2>/dev/null && alive+=" $p"; done
    echo "pids=${SETUP_PAGE_PID:-}${SETUP_WEB_PID:-} alive=${alive:-none}" )
}
eq "setup page: WebUI on" "websockify 127.0.0.1:6081 localhost:5900|pids= alive=none" "$(sp_case on | paste -sd'|')"
eq "setup page: WebUI off" "dsp-web --setup-only|websockify 127.0.0.1:6081 localhost:5900|pids= alive=none" "$(sp_case "" | paste -sd'|')"
rs_calls="$(sed -e ':a' -e '/\\$/{N;s/\\\n//;ba' -e '}' "$here/../bin/server.sh" | grep -E '\brestart_self "' )"
eq "setup page: every restart passes both pids on" "10 10" "$(grep -c . <<<"$rs_calls") $(grep -cE 'SETUP_PAGE_PID="\$\{SETUP_PAGE_PID:-\}" +SETUP_WEB_PID="\$\{SETUP_WEB_PID:-\}" +restart_self "' <<<"$rs_calls")"
# The WebUI's loop is a child of server.sh (the same process as entrypoint.sh): a bare wait would wait for it forever.
bare="$(python3 - "$here/../bin/server.sh" "$here/../bin/lib.sh" "$here/../bin/firstrun.sh" "$here/../bin/update.sh" <<'PY'
import re, sys
for f in sys.argv[1:]:
    for n, line in enumerate(open(f), 1):
        code = re.sub(r"(^|\s)#.*$", "", line)
        if re.search(r"(^|[\s;&|(])wait(\s*($|;|&|\|\||\))|\s+-n\b)", code):
            print(f"{f.rsplit('/', 1)[1]}:{n}")
PY
)"
eq "no bare wait or wait -n in the server scripts" "" "$bare"
# Settings: seeded at each start in mode server, before the worlds; MODS comes from them.
eq "settings: seeded before world init" yes "$(before 'dsp-backup settings seed' 'dsp-backup world init')"
eq "settings: read (settings_load --started) after the seed and before the setup" yesyes "$(before 'dsp-backup settings seed' '  settings_load --started')$(before '  settings_load --started' '  first_run')"
# The template's variables stay as they came in (the next start seeds from them): server.sh never writes them.
eq "settings: server.sh never writes a template variable" "" "$(grep -nE '^[[:space:]]*(export[[:space:]]+)?(MODS|UPS|EXTRA_ARGS|WORKERS|STEAM_OFFLINE|STEAM_WAIT|STEAM_CLOSE_WINDOWS|STOP_WAIT|AUTO_UPDATE|UPDATE_CHECK_HOURS|NEBULA_VERSION|TRASH_DAYS|WORLD_LOAD_TIMEOUT_MIN)=' "$srv" "$here/../bin/lib.sh" "$here/../bin/update.sh" "$here/../bin/firstrun.sh")"
eq "settings: the keeper gets no AUTO_UPDATE of its own (it reads the settings)" 0 "$(grep -c 'AUTO_UPDATE=' "$srv")"
eq "settings: extra arguments and workers from the settings" 2 "$(grep -cE '^read -ra extra <<<"\$\{DSP_CFG_EXTRA_ARGS-\$\{EXTRA_ARGS:-\}\}"; args\+=|^workers="\$\{DSP_CFG_WORKERS-\$\{WORKERS:-\}\}"; workers="\$\{workers:-\$WORKERS_DEFAULT\}"$' "$srv")"
# Ticks per second is gone (Nebula's -ups never holds on a dedicated server): no -ups in the game's arguments, no
# DSP_CFG_UPS, and a UPS that is still set gets exactly one log line.
eq "ups: the game gets no -ups" 0 "$(grep -vE '^[[:space:]]*(#|log )' "$srv" | grep -c -- '-ups')"
eq "ups: no DSP_CFG_UPS anywhere" 0 "$(cat "$here"/../bin/*.sh "$here"/../bin/dsp-backup "$here"/../bin/dsp-web | grep -c DSP_CFG_UPS)"
ups_note="$(sed -n '/^if \[\[ -n "\${UPS:-}" \]\]; then$/,/^fi$/p' "$srv")"
eq "ups: a set UPS is named as ignored in the log" "Settings: UPS=90 is ignored: Nebula's -ups does not hold on a dedicated server (the game always runs at 60 ticks per second)." \
  "$(UPS=90 bash -c 'log() { printf "%s\n" "$*"; }; '"$ups_note")"
eq "ups: no line when UPS is not set" "" "$(UPS='' bash -c 'log() { printf "%s\n" "$*"; }; '"$ups_note")"
eq "ups: the line comes in mode server too, before the setup" yes "$(before 'if [[ -n "${UPS:-}" ]]; then' '  first_run')"
eq "settings: the stop wait is read at the stop" 1 "$(grep -cF 'stop_wait="$(stop_wait_now)"; stop_wait=$((10#$stop_wait)); left=$stop_wait' "$srv")"
eq "settings: and the exit save gets what the wait for an autosave has left of it" yes "$(before 'left=$((stop_wait - autosave_waited))' 'for _ in $(seq "$left"); do')"
# settings_load against the real dsp-backup, in a data folder of its own: the variable seeds the first value, a
# change in the WebUI wins, "Use template value" takes the variable again; the environment is never written.
sl="$tmp/sl"; mkdir -p "$sl/bin" "$sl/data"
printf '#!/usr/bin/env bash\nexec python3 -I %q "$@"\n' "$here/../bin/dsp-backup" >"$sl/bin/dsp-backup"; chmod +x "$sl/bin/dsp-backup"
sl_run() {  # sl_run CODE: in a bash of its own, lib.sh, firstrun.sh and update.sh sourced, PATH with dsp-backup
  ( export PATH="$sl/bin:$PATH" DSP_DATA="$sl/data" DSP_BACKUP_AS_ROOT=1 DSP_BACKUPS="$sl/backups" DSP_WORLDS="$sl/worlds"
    set -euo pipefail
    # shellcheck source=../bin/lib.sh
    source "$here/../bin/lib.sh"; source "$here/../bin/firstrun.sh"; source "$here/../bin/update.sh"
    eval "$1" ) 2>/dev/null
}
web_set() { printf '%s' "$1" | PATH="$sl/bin:$PATH" DSP_DATA="$sl/data" DSP_BACKUP_AS_ROOT=1 dsp-backup settings set --json >/dev/null 2>&1; }
eq "settings_load: seeded from the variables (UPS is not one)" "unset|4|0|-x|on|0.9.20|nebula-NebulaMultiplayerMod-0.9.20 A-B|1|40" \
  "$(UPS=40 WORKERS=4 STEAM_OFFLINE=0 EXTRA_ARGS=-x NEBULA_VERSION=0.9.20 MODS=A-B sl_run 'dsp-backup settings seed; settings_load --started; echo "${DSP_CFG_UPS-unset}|$DSP_CFG_WORKERS|$DSP_CFG_STEAM_OFFLINE|$DSP_CFG_EXTRA_ARGS|$DSP_CFG_AUTO_UPDATE|$DSP_CFG_NEBULA_VERSION|$(mods_spec)|$(updates_on && echo 1)|$UPS"')"
web_set '{"set": {"workers": "game", "steam_offline": true, "extra_args": "", "auto_update": false, "nebula_version": "", "mods": []}}'
eq "settings_load: the WebUI wins over the variables" "game|1||off||nebula-NebulaMultiplayerMod|0|40|0.9.20" \
  "$(UPS=40 WORKERS=4 STEAM_OFFLINE=0 EXTRA_ARGS=-x NEBULA_VERSION=0.9.20 MODS=A-B sl_run 'dsp-backup settings seed; settings_load; echo "$DSP_CFG_WORKERS|$(steam_offline_want)|$DSP_CFG_EXTRA_ARGS|$DSP_CFG_AUTO_UPDATE|$DSP_CFG_NEBULA_VERSION|$(mods_spec)|$(updates_on && echo 1 || echo 0)|$UPS|$NEBULA_VERSION"')"
eq "settings_load: not exported (the next start reads the variables as they came in)" "" \
  "$(UPS=40 sl_run 'settings_load; env | grep "^DSP_CFG_" || true')"
web_set '{"set": {"workers": " CPUS:19,16-18, 0-3,2 "}}'
eq "settings_load: the chosen CPU cores" "cpus:0-3,16-19" "$(WORKERS=4 sl_run 'dsp-backup settings seed; settings_load; echo "$DSP_CFG_WORKERS"')"
web_set '{"reset": ["workers"]}'
eq "settings_load: Use template value takes the variable again" "4" "$(UPS=40 WORKERS=4 sl_run 'settings_load; echo "$DSP_CFG_WORKERS"')"
# A settings.json from a 1.1 test build with a stored ups: the seed drops it, nothing reads it, nothing fails.
python3 -c 'import json, sys; p = sys.argv[1]; d = json.load(open(p)); d["values"]["ups"] = 90; d["origin"]["ups"] = {"from": "webui", "at": 1}; json.dump(d, open(p, "w"))' "$sl/data/settings.json"
eq "settings_load: an old stored ups does no harm and is dropped" "unset|default|no ups" \
  "$(sl_run 'dsp-backup settings seed; settings_load --started; dsp-backup settings show >/dev/null; echo "${DSP_CFG_UPS-unset}|${DSP_CFG_WORKERS:-default}|$(grep -q "\"ups\"" "$DSP_DATA/settings.json" "$DSP_DATA/.settings-started.json" && echo ups || echo no ups)"')"
eq "settings_load: workers left at the default give the hook's default" "|auto" "$(sl_run 'settings_load; workers="${DSP_CFG_WORKERS-${WORKERS:-}}"; echo "$DSP_CFG_WORKERS|${workers:-auto}"')"
eq "settings_load: without dsp-backup the variables apply" "unset|33|0" \
  "$(WORKERS=33 AUTO_UPDATE=off sl_run 'dsp-backup() { return 2; }; log() { :; }; settings_load; echo "${DSP_CFG_WORKERS-unset}|${DSP_CFG_WORKERS-${WORKERS:-}}|$(updates_on && echo 1 || echo 0)"')"
# Other modes (no settings_load): the environment, as before.
eq "no settings: the variables" "nebula-NebulaMultiplayerMod-0.9.1 X-Y|0|1" \
  "$(NEBULA_VERSION=0.9.1 MODS=X-Y AUTO_UPDATE=OFF STEAM_OFFLINE=1 sl_run 'echo "$(mods_spec)|$(updates_on && echo 1 || echo 0)|$(steam_offline_want)"')"
eq "steam offline: from the setting over the variable" "0|1|0" \
  "$(STEAM_OFFLINE=1 sl_run 'DSP_CFG_STEAM_OFFLINE=0; a=$(steam_offline_want); DSP_CFG_STEAM_OFFLINE=1; b=$(steam_offline_want); unset DSP_CFG_STEAM_OFFLINE; c=$(STEAM_OFFLINE=0 steam_offline_want); echo "$a|$b|$c"')"
# stop_wait_now (server.sh): read at the stop; when that fails, the value read at the start, the variable, 90.
swn="$(sed -n '/^stop_wait_now() {$/,/^}$/p' "$srv")"
eq "stop wait: read at the stop" 45 "$(sl_run "$swn"'; mode=server; printf "%s" "{\"set\": {\"stop_wait\": 45}}" | dsp-backup settings set --json >/dev/null; stop_wait_now')"
mkdir -p "$sl/broken"; printf '#!/bin/sh\nexit 1\n' >"$sl/broken/dsp-backup"; chmod +x "$sl/broken/dsp-backup"
eq "stop wait: settings not readable, then the start's value" 70 "$(sl_run "$swn"'; mode=server; PATH="$sl/broken:$PATH"; DSP_CFG_STOP_WAIT=70; stop_wait_now')"
eq "stop wait: other modes, the variable" 120 "$(STOP_WAIT=120 sl_run "$swn"'; mode=other; stop_wait_now')"
eq "stop wait: junk, then 90" 90 "$(STOP_WAIT=soon sl_run "$swn"'; mode=other; stop_wait_now')"
eq "settings: the keeper gets no BACKUP_KEEP of its own" 0 "$(grep -c 'BACKUP_KEEP=' "$srv")"
eq "settings: backups off for a mode becomes DSP_BACKUPS_OFF" 1 "$(grep -cF 'if [[ "$backups" == off ]]; then export DSP_BACKUPS_OFF=1' "$srv")"
eq "status: server-starting right after world_apply" yes "$(awk '/^  world_apply --final$/ { w = NR } /^  login_status server-starting "Getting ready to start"$/ { if (w && NR == w + 2) print "yes" }' "$srv")"
# Review fixes (1.1.0): a pending switch is finished before SAVE is read, the last apply holds "needs attention"
# across restarts, the PIN leaves the environment, every restart keeps the setup page's pids, and the health check
# counts needs-attention as healthy (an autoheal restart would land there again).
eq "worlds: a pending request is applied before SAVE" yes "$(before '  if [[ -f /data/.world-request.json ]]; then world_apply; fi' 'dsp-backup world save-var "$SAVE"')"
eq "worlds: the final apply comes after SAVE" yes "$(before 'dsp-backup world save-var "$SAVE"' '  world_apply --final')"
eq "worlds: world_apply passes its flag on" 1 "$(grep -cF 'out="$(dsp-backup world apply --json "$@")"' "$srv")"
# A switch that failed in any way: the server waits, it never goes on to a new game (exit 3 is what dsp-backup gives, anything else is a crash).
apply_ends() (  # apply_ends CODE REQUEST: what world_apply does when `world apply` ends with CODE; REQUEST yes: it is still to be done
  d="$(mktemp -d)"; trap 'rm -rf "$d"' EXIT
  [[ "$2" == yes ]] && echo '{"to": "b"}' >"$d/.world-request.json"
  login_status() { :; }; needs_attention() { echo "waits: $1"; exit; }; json_get() { [[ "$1" == error ]] && echo "disk full"; return 0; }
  dsp-backup() { return "$code"; }; code="$1"
  eval "$(sed -n '/^world_apply() {$/,/^}$/p' "$srv" | sed "s#/data/#$d/#g")"
  world_apply; echo "goes on"
)
eq "worlds: apply went well" "goes on" "$(apply_ends 0 no)"
eq "worlds: apply stopped halfway: waits" "waits: disk full" "$(apply_ends 3 yes)"
eq "worlds: apply crashed with the switch still to be done: waits" "waits: the switch did not finish (exit 1); the log says why" "$(apply_ends 1 yes)"
eq "worlds: apply failed with nothing to be done: goes on" "goes on" "$(apply_ends 2 no)"
eq "settings: WEBUI_PIN is only warned about and unset (the PIN is set in the WebUI only)" 3 "$(cat "$here"/../bin/*.sh "$here"/../bin/dsp-backup "$here"/../bin/dsp-web | grep -c WEBUI_PIN)"
eq "settings: WEBUI_PIN leaves the environment before the game starts" yes "$(before 'unset WEBUI_PIN' '  first_run')"
eq "settings: a set WEBUI_PIN is named in the log" 1 "$(grep -cF 'log "WebUI: WEBUI_PIN in the template is no longer used' "$srv")"
eq "every restart keeps the setup page's pids" "$(grep -c 'DSP_RESTART=' "$srv")" "$(grep -A1 'DSP_RESTART=' "$srv" | grep -c 'SETUP_WEB_PID=')"
eq "health check: needs-attention is healthy" 1 "$(grep -cE '^ *needs-attention\).*exit 0 ;;$' "$here/../bin/entrypoint.sh")"

# ENV_WINS=on: the variables win at every start, and the multiplayer passwords stay away from Steam, Wine and the game.
eq "env wins: over the WebUI's stored value, at each start" "9|game|9" \
  "$(web_set '{"set": {"workers": "game"}}'; a="$(WORKERS=9 ENV_WINS=on sl_run 'dsp-backup settings seed; settings_load --started; echo "$DSP_CFG_WORKERS"')"
     b="$(WORKERS=9 sl_run 'dsp-backup settings seed; settings_load; echo "$DSP_CFG_WORKERS"')"
     echo "$a|$b|$(WORKERS=9 ENV_WINS=on sl_run 'settings_load; echo "$DSP_CFG_WORKERS"')")"
pw_code="$(grep -E '^(export -n JOIN_PASSWORD|with_passwords\(\) )' "$srv")"
eq "passwords: taken out of the environment before the hooks and anything started" yesyes "$(before 'export -n JOIN_PASSWORD COMMANDS_PASSWORD' 'source /usr/local/bin/lib.sh')$(before 'export -n JOIN_PASSWORD COMMANDS_PASSWORD' 'if [[ -f "$hooks" ]]; then source "$hooks"; fi')"
eq "passwords: both dsp-backup commands that need them get them" 2 "$(grep -cE '^ *with_passwords dsp-backup (settings seed|multiplayer apply) ' "$srv")"
printf 'echo "next:${JOIN_PASSWORD-unset}:${COMMANDS_PASSWORD-unset}"\n' >"$tmp/pw-next.sh"
pw_run() { bash -c 'set -euo pipefail; trap "restart_for=switch" HUP
'"$pw_code"'
'"$(grep '^restart_self()' "$srv" | sed "s#/usr/local/bin/server.sh#bash $tmp/pw-next.sh#")"'
env | grep -c PASSWORD || true; with_passwords sh -c "echo with:\${JOIN_PASSWORD-unset}:\${COMMANDS_PASSWORD-unset}"
env | grep -c PASSWORD || true; with_passwords false || echo "status kept"; restart_self' 2>&1 | paste -sd' '; }
eq "passwords: only for those commands and this script's next run" "0 with:j w:unset 0 status kept next:j w:unset" "$(env -u COMMANDS_PASSWORD JOIN_PASSWORD='j w' bash -c "$(declare -f pw_run); pw_code=\$1; srv=\$2; tmp=\$3; pw_run" _ "$pw_code" "$srv" "$tmp")"
# The join password asked for cannot be used (exit code 3): the server stops there. Anything else: a warning, as before.
mp_code="$(sed -n '/^mp_rc=0$/,/^fi$/p' "$srv")"
mp_case() { bash -c 'set -euo pipefail; with_passwords() { return '"$1"'; }
  log() { echo "log $*"; }; setup_failed() { echo "stop $*"; exit 1; }
'"$mp_code"'
echo started' | cut -c1-38 | paste -sd'|'; }
eq "join password: exit code 3 stops the start, others do not" "started / stop Not starting: the join password f / log WARNING: Multiplayer: could not ap|started" "$(mp_case 0) / $(mp_case 3) / $(mp_case 2)"
eq "join password: checked before Steam and the game start" yesyes "$(before 'if ((mp_rc == 3)); then' 'start_steam "${steam_args[@]}"')$(before 'if ((mp_rc == 3)); then' 'wine DSPGAME.exe "${args[@]}"')"
eq "passwords: not for the steam-login mode either" 1 "$(grep -cE '^  steam-login\) unset JOIN_PASSWORD COMMANDS_PASSWORD; exec' "$ep")"

# --- the record of tried pairs
UPDATE_RECORD="$tmp/updates.json"
update_record bad 1.0.0.2 0.9.28; update_record good 1.0.0.1 0.9.27; update_record steam 1.0.0.3 1.0.0.4
eq "record" "1.0.0.2/0.9.28 1.0.0.1/0.9.27 1.0.0.3/1.0.0.4" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["bad"][0]["game"] + "/" + d["bad"][0]["nebula"], d["good"][0]["game"] + "/" + d["good"][0]["nebula"], d["steam"]["wanted"] + "/" + d["steam"]["had"])' "$UPDATE_RECORD")"
update_record good 1.0.0.2 0.9.28
eq "record: a pair that loads later is no longer bad" 0 "$(python -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["bad"]))' "$UPDATE_RECORD")"
update_record bad 1.0.0.5 0.9.30 crash; update_record steam 1.0.0.6 "" "no room"
eq "record: why" "crash no room" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["bad"][-1]["why"], d["steam"]["why"])' "$UPDATE_RECORD")"
update_record clear-steam
eq "record: clear-steam" "no 1" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print("yes" if "steam" in d else "no", len(d["bad"]))' "$UPDATE_RECORD")"

# --- update_on_start, with stand-ins for dsp-mods, dsp-backup, Steam and the page. Each case runs in a bash of
# its own under set -euo pipefail, as in server.sh; it prints the log and the calls, one per line.
U="$tmp/upd"; ubin="$U/bin"
update_case() {  # update_case PLAN_JSON [CODE]
  rm -rf "$U"; mkdir -p "$ubin" "$U/game" "$U/mods/BepInEx/core" "$U/steam"; mkgame "$U/game" 1.0.0.1
  echo nebula-NebulaMultiplayerMod >"$U/mods/managed.txt"; echo nebula-NebulaMultiplayerMod-0.9.27 >"$U/mods/profile.lock"
  printf '%s\n' "$1" >"$U/plan.json"
  cat >"$ubin/dsp-mods" <<'SH'
#!/usr/bin/env bash
echo "CALL dsp-mods $1" >>"$U/calls"
case "$1" in
  check) if grep -q '^ERR:' "$U/plan.json"; then sed 's/^ERR://' "$U/plan.json" >&2; exit 1; fi; cat "$U/plan.json" ;;
  build) echo nebula-NebulaMultiplayerMod-0.9.28 >"$U/mods/profile.lock" ;;
  rollback) echo nebula-NebulaMultiplayerMod-0.9.27 >"$U/mods/profile.lock" ;;
esac
SH
  printf '#!/usr/bin/env bash\necho "CALL dsp-backup $*" >>"$U/calls"\n' >"$ubin/dsp-backup"
  chmod +x "$ubin/dsp-mods" "$ubin/dsp-backup"
  : >"$U/calls"
  U="$U" PATH="$ubin:$PATH" bash -c '
    set -euo pipefail; source "$1"; source "$2"; source "$3"
    LOGIN_STATUS_FILE="$U/status.json"; STEAM_DIR="$U/steam"
    setup_page_start() { echo PAGE; }; sleep() { :; }
    game_download() { echo "DOWNLOAD $1 ($DETAIL_PREFIX)"; [[ -z "${STEAM_HAS:-}" ]] || mkgame "$(steam_game_dir)" "$STEAM_HAS"; }
    mkgame() { mkdir -p "$1/DSPGAME_Data" "$1/Updates"; echo "$2" >"$1/DSPGAME.exe"; echo "$2,False,x" >"$1/Updates/Versions.txt"; }
    df() { printf "x\n/dev/x 1 1 %s 1%% /\n" "${FREE_KB:-99999999}"; }
    eval "${4:-update_on_start}"' _ "$here/../bin/lib.sh" "$here/../bin/firstrun.sh" "$here/../bin/update.sh" "${2:-}" \
    2>&1 | sed 's/^\[[0-9:]*\] //' || true
  cat "$U/calls"
}
upd_env() { export DSP_GAME_DIR="$U/game" DSP_MODS_DIR="$U/mods" DSP_UPDATE_RECORD="$U/record.json" DSP_UPDATE_PENDING="$U/pending"; }
upd_env
plan_json() {  # ACTION TEXT NEEDS NEBULA FROM WATCH
  printf '{"action":"%s","text":"%s","needs_game":"%s","nebula":"%s","from_nebula":"%s","watch":%s}' "$@"
}
out="$(update_case "$(plan_json none "Versions: up to date" 1.0.0.1 0.9.27 0.9.27 false)")"
eq "update: nothing to do" "Versions: up to date|CALL dsp-mods check|no" "$(paste -sd'|' <<<"$out")|$([[ -e "$U/pending" ]] && echo yes || echo no)"
out="$(update_case "$(plan_json mods "Updating Nebula 0.9.27 → 0.9.28 (made for game 1.0.0.1)" 1.0.0.1 0.9.28 0.9.27 true)")"
eq "update: mods" "Updating Nebula 0.9.27 → 0.9.28 (made for game 1.0.0.1)|CALL dsp-mods check|CALL dsp-backup now update|CALL dsp-mods build" "$(paste -sd'|' <<<"$out")"
eq "update: mods: first load watched" "false true 1.0.0.1 0.9.28 0.9.27" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(str(d["game_changed"]).lower(), str(d["mods_changed"]).lower(), d["game"], d["nebula"], d["from_nebula"])' "$U/pending")"
out="$(STEAM_HAS=1.0.0.2 update_case "$(plan_json game "Updating the game 1.0.0.1 → 1.0.0.2 and Nebula 0.9.27 → 0.9.28" 1.0.0.2 0.9.28 0.9.27 true)")"
eq "update: game" "yes 1.0.0.2 1.0.0.1" "$(grep -q '^DOWNLOAD update (Update 1.0.0.1 → 1.0.0.2: )$' <<<"$out" && echo yes) $(game_version "$U/game") $(game_version "$U/game/.previous")"
eq "update: game: order" "PAGE|CALL dsp-mods check|CALL dsp-backup now update|CALL dsp-mods build" "$(grep -E '^(PAGE|CALL)' <<<"$out" | paste -sd'|')"
eq "update: game: both changed, watched" "true true 1.0.0.2" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(str(d["game_changed"]).lower(), str(d["mods_changed"]).lower(), d["game"])' "$U/pending")"
# Steam's newest build is newer than the one Nebula names (a hotfix): tried, watched, with the build it really is.
out="$(STEAM_HAS=1.0.0.3 update_case "$(plan_json game "Updating the game 1.0.0.1 → 1.0.0.2" 1.0.0.2 0.9.28 0.9.27 true)")"
eq "update: Steam has a newer build: tried" "yes 1.0.0.3 true 1.0.0.3" "$(grep -q '^Updates: Steam has game 1.0.0.3, newer than 1.0.0.2 that Nebula 0.9.28 is made for' <<<"$out" && echo yes) $(game_version "$U/game") $(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(str(d["game_changed"]).lower(), d["game"])' "$U/pending")"
# ... but not once that pair did not load; nor an older or unknown build.
out="$(STEAM_HAS=1.0.0.3 update_case "$(plan_json game "Updating the game 1.0.0.1 → 1.0.0.2" 1.0.0.2 0.9.28 0.9.27 true)" 'update_record bad 1.0.0.3 0.9.28; update_on_start')"
eq "update: Steam has a newer build that did not load before" "yes 1.0.0.1" "$(grep -q '^Updates: Nebula needs game 1.0.0.2, but Steam offers 1.0.0.3. Staying on game 1.0.0.1; checking again later.$' <<<"$out" && echo yes) $(game_version "$U/game")"
out="$(STEAM_HAS=1.0.0.3 update_case "$(plan_json game "Updating the game 1.0.0.1 → 1.0.0.4" 1.0.0.4 0.9.28 0.9.27 true)")"
eq "update: Steam has an older build" yes "$(grep -q '^Updates: Nebula needs game 1.0.0.4, but Steam offers 1.0.0.3. Staying on game 1.0.0.1; checking again later.$' <<<"$out" && echo yes)"
out="$(STEAM_HAS=1.0.0.3 update_case "$(plan_json game "Updating the game 1.0.0.1 → 1.0.0.2" 1.0.0.2 0.9.28 0.9.27 true)" 'update_record bad 1.0.0.3 0.9.28; update_on_start')"
eq "update: Steam has another build" yes "$(grep -q '^Updates: Nebula needs game 1.0.0.2, but Steam offers 1.0.0.3. Staying on game 1.0.0.1; checking again later.$' <<<"$out" && echo yes)"
eq "update: Steam has another build: nothing changed" "1.0.0.1 no no 1.0.0.3" "$(game_version "$U/game") $([[ -e "$U/steam/steamapps/common/Dyson Sphere Program" ]] && echo yes || echo no) $(grep -c 'dsp-mods build' <<<"$out" | sed 's/0/no/') $(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["steam"]["had"])' "$U/record.json")"
out="$(FREE_KB=4000000 update_case "$(plan_json game "Updating the game" 1.0.0.2 0.9.28 0.9.27 true)")"
eq "update: no room for the game" yes "$(grep -q '^Updates: not enough free disk space to update the game (needs about 10 GB, has 4.0 GB); staying on game 1.0.0.1.$' <<<"$out" && ! grep -q DOWNLOAD <<<"$out" && echo yes)"
eq "update: no room: not tried again by the running server" "not enough free disk space" "$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["steam"]["why"])' "$U/record.json")"
# Steam needs a sign-in on the server's own restart: dropped, and remembered so the running server does not
# restart for it again every hour.
out="$(update_case "$(plan_json game "Updating the game" 1.0.0.2 0.9.28 0.9.27 true)" 'game_download() { notice_add steam-sign-in; return 1; }; DSP_UNATTENDED=1 update_on_start')"
eq "update: sign-in needed: remembered" "1.0.0.1 Steam needs a new sign-in no" "$(game_version "$U/game") $(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["steam"]["why"])' "$U/record.json") $(grep -c 'dsp-mods build' <<<"$out" | sed 's/0/no/')"
# A start of the container forgets it (somebody may have just made room, or wants to sign in).
out="$(update_case "$(plan_json none x 1.0.0.1 0.9.27 0.9.27 false)" 'update_record steam 1.0.0.2 "" "no room"; update_on_start')"
eq "update: a container start tries again" no "$(python -c 'import json, sys; print("yes" if "steam" in json.load(open(sys.argv[1])) else "no")' "$U/record.json")"
out="$(update_case "$(plan_json none x 1.0.0.1 0.9.27 0.9.27 false)" 'update_record steam 1.0.0.2 "" "no room"; DSP_UNATTENDED=1 update_on_start')"
eq "update: the server's own restart does not" yes "$(python -c 'import json, sys; print("yes" if "steam" in json.load(open(sys.argv[1])) else "no")' "$U/record.json")"
# Steam's folder on another mount than /game: the move is a copy and needs room there.
out="$(STEAM_HAS=1.0.0.2 update_case "$(plan_json game "Updating the game" 1.0.0.2 0.9.28 0.9.27 true)" '
  stat() { case "${4:-}" in *steam*) echo /steam ;; *) echo /game ;; esac; }
  df() { case "$2" in *steam*) printf "x\n/dev/x 1 1 99999999 1%% /\n" ;; *) printf "x\n/dev/x 1 1 100000 1%% /\n" ;; esac; }
  update_on_start')"
eq "update: no room in the game folder for the move" "yes 1.0.0.1 no" "$(grep -q '^Updates: not enough free disk space in the game folder to move the update in' <<<"$out" && echo yes) $(game_version "$U/game") $([[ -e "$U/steam/steamapps/common/Dyson Sphere Program" ]] && echo yes || echo no)"
# backups=off (a hook): no backup before an update.
out="$(update_case "$(plan_json mods "x" 1.0.0.1 0.9.28 0.9.27 true)" 'backups=off; update_on_start')"
eq "update: backups off, none before the update" 0 "$(grep -c 'dsp-backup' <<<"$out")"
out="$(update_case "$(plan_json wait "The game was updated to 1.0.0.1, and Nebula does not support it yet." 1.0.0.0 0.9.27 0.9.27 false)" "DSP_WAIT_ONCE=1; rc=0; update_on_start || rc=\$?; echo rc=\$rc")"
eq "update: wait" "PAGE|The game was updated to 1.0.0.1, and Nebula does not support it yet.|rc=2|CALL dsp-mods check" "$(paste -sd'|' <<<"$out")"
eq "update: wait: the page" "waiting-for-nebula update" "$(python -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["state"], d["step"])' "$U/status.json")"
# A request (SIGHUP) ends the wait, also one from just before it: nothing is built or written, and no sleep is left.
wait_plan="$(plan_json wait "x" 1.0.0.0 0.9.27 0.9.27 false)"
hup='unset -f sleep; UPDATE_WAIT_S=20; restart_for=""; trap "restart_for=switch" HUP; me=$BASHPID; t0=$SECONDS
  ( sleep 15; kill "$me" ) >/dev/null 2>&1 &'
out="$(update_case "$wait_plan" "$hup"' ( sleep 0.7; kill -HUP "$me" ) & update_on_start; echo "$restart_for $((SECONDS - t0 < 10)) $(pgrep -P "$me" -x sleep || echo none)"')"
eq "update: wait: a request ends it" "PAGE|x|switch 1 none|CALL dsp-mods check|no" "$(paste -sd'|' <<<"$out")|$([[ -e "$U/pending" ]] && echo yes || echo no)"
out="$(update_case "$wait_plan" "$hup"' login_status() { kill -HUP "$me"; }; update_on_start; echo "$restart_for $((SECONDS - t0 < 10))"')"
eq "update: wait: a request before it" "switch 1" "$(grep '^switch' <<<"$out")"
out="$(update_case 'ERR:Mods: URLError: no network')"
eq "update: dsp-mods failed" "Updates: could not check (Mods: URLError: no network); starting with what is installed." "$(head -n 1 <<<"$out")"
out="$(update_case "$(plan_json none x 1.0.0.1 0.9.27 0.9.27 false)" 'rm "$DSP_MODS_DIR/managed.txt"; update_on_start')"
eq "update: a profile not ours" "Updates: the mods were not put there by this server (no managed.txt), so nothing is updated." "$out"

# --- after the first load: success remembered, failure rolled back
update_case "$(plan_json mods "x" 1.0.0.1 0.9.28 0.9.27 true)" >/dev/null
out="$(update_case "$(plan_json mods "x" 1.0.0.1 0.9.28 0.9.27 true)" 'update_on_start >/dev/null; update_rollback')"
eq "rollback: message" "Nebula 0.9.28 did not load with game 1.0.0.1; went back to game 1.0.0.1 with Nebula 0.9.27. The next Nebula release is tried by itself." "$(grep -v '^CALL' <<<"$out")"
eq "rollback: mods back, pair remembered" "CALL dsp-mods rollback 1.0.0.1/0.9.28 no" "$(grep 'rollback' <<<"$out" | head -n 1) $(python -c 'import json, sys; d = json.load(open(sys.argv[1]))["bad"][0]; print(d["game"] + "/" + d["nebula"])' "$U/record.json") $([[ -e "$U/pending" ]] && echo yes || echo no)"
out="$(STEAM_HAS=1.0.0.2 update_case "$(plan_json game "x" 1.0.0.2 0.9.28 0.9.27 true)" 'update_on_start >/dev/null; update_rollback')"
eq "rollback: the game too" "1.0.0.1 no" "$(game_version "$U/game") $([[ -e "$U/game/.previous" ]] && echo yes || echo no)"
out="$(update_case "$(plan_json none "x" 1.0.0.0 0.9.27 0.9.27 true)" 'update_on_start >/dev/null; update_rollback')"
eq "rollback: nothing changed, so it waits" "Nebula 0.9.27 did not load with game 1.0.0.1. The server waits for a Nebula release that supports it." "$(grep -v '^CALL' <<<"$out")"
out="$(update_case "$(plan_json mods "x" 1.0.0.1 0.9.28 0.9.27 true)" 'update_on_start >/dev/null; update_loaded; [[ -e "$DSP_UPDATE_PENDING" ]] || echo gone')"
eq "loaded: remembered as good" "Update done: game 1.0.0.1, Nebula 0.9.28|gone|1.0.0.1/0.9.28" "$(grep -v '^CALL' <<<"$out" | paste -sd'|')|$(python -c 'import json, sys; d = json.load(open(sys.argv[1]))["good"][0]; print(d["game"] + "/" + d["nebula"])' "$U/record.json")"
# --- an update is watched until it has loaded, over every restart, and a first load that hung is rolled back once
field() { json_get "$1" <"$U/pending"; }
last_bad() { python -c 'import json, sys; d = json.load(open(sys.argv[1]))["bad"]; print(len(d), d[-1]["game"] + "/" + d[-1]["nebula"], d[-1].get("why", "for good"), d[-1].get("mods", "-"), d[-1].get("retry_h", "-"))' "$U/record.json"; }
# The end of a rollback's message, with the day and the minute checked and taken out.
tried_again() { local at h; at="$(sed -n 's/.*tried again after .* (\(.*\))\.$/\1/p' <<<"$1" | tail -n 1)"
  case "$1" in *"after 24 hours ("*) h=24 ;; *"after 3 days ("*) h=72 ;; *"after 7 days ("*) h=168 ;; *) echo never; return ;; esac
  h=$(($(date -d "$at" +%s) - $(date +%s) - h * 3600)); ((h > -180 && h < 180)) && sed -n 's/.*tried again after \(.*\) (.*/\1/p' <<<"$1" | tail -n 1; }
update_case "$(plan_json mods "x" 1.0.0.1 0.9.28 0.9.27 true)" 'update_on_start' >/dev/null
again="$(plan_json none "x" 1.0.0.1 0.9.28 0.9.28 false)"
# again_case CODE: the next start of the same container; what the one before left is still there.
again_case() { printf '%s\n' "$again" >"$U/plan.json"; : >"$U/calls"
  U="$U" PATH="$ubin:$PATH" bash -c 'set -euo pipefail; source "$1"; source "$2"; source "$3"; LOGIN_STATUS_FILE="$U/status.json"; STEAM_DIR="$U/steam"
    game="$U/gamelog" DSP_WORLD=w1 LOAD_LAST="$U/last" load_started=""; mkdir -p "$game/BepInEx"; setup_page_start() { :; }
    PLAYER_LOG="$game/player.log"
    hangs() { local now; now="$(date +%s)"; load_started=$((now - $1)); echo "${2:-}" >"$game/BepInEx/LogOutput.log"; : >"$PLAYER_LOG"  # SECONDS [LOG] [SINCE THE LAST LINE] [THE SAME IN player.log]
      touch -d "@$((now - ${3:-$1}))" "$game/BepInEx/LogOutput.log"; touch -d "@$((now - ${4:-$1}))" "$PLAYER_LOG"; }
    eval "$4"' _ "$here/../bin/lib.sh" "$here/../bin/firstrun.sh" "$here/../bin/update.sh" "$1" 2>&1 | sed 's/^\[[0-9:]*\] //' || true; cat "$U/calls"; }
again_case 'update_unfinished; update_on_start; update_pending_fits' >/dev/null
eq "restarted before the first load: still watched, and it knows what to go back to" "true 0.9.28 0.9.27" "$(field mods_changed) $(field nebula) $(field from_nebula)"
out="$(again_case 'update_unfinished; echo "rolled back: ${DSP_ROLLED_BACK:-no}"')"
eq "stopped before it was judged: nothing is rolled back" "rolled back: no||true" "$(paste -sd'|' <<<"$out")|$(field hung)|$(field mods_changed)"
again_case 'update_mark hung true' >/dev/null  # as update_watch does, and then the container was killed
eq "a load that hung is noted with its mods" "true|nebula-NebulaMultiplayerMod" "$(field hung)|$(field mods)"
cp "$U/pending" "$U/hung"
out="$(again_case 'update_unfinished; echo "rolled back: ${DSP_ROLLED_BACK:-no}"; update_unfinished')"
eq "the next start goes back, once" "Nebula 0.9.28 did not load with game 1.0.0.1; went back to game 1.0.0.1 with Nebula 0.9.27. The next Nebula release is tried by itself. This may have been a one-off, so it is tried again after 24 hours (then).|rolled back: 1|CALL dsp-mods rollback|no" \
  "$(sed 's/ ([0-9: -]*)\.$/ (then)./' <<<"$out" | paste -sd'|')|$([[ -e "$U/pending" ]] && echo yes || echo no)"
eq "... and the pair may try once more after a day" "24 hours, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 24" "$(tried_again "$out"), $(last_bad)"
# Each try that hangs costs the players up to half an hour, so the next one comes later and later.
hang_again() { cp "${1:-$U/hung}" "$U/pending"; echo nebula-NebulaMultiplayerMod-0.9.28 >"$U/mods/profile.lock"
  out="$(again_case "${2:-update_unfinished}")"; echo "$(tried_again "$(grep -v '^CALL' <<<"$out")"), $(last_bad)"; }
eq "hung a second time: three days" "3 days, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 72" "$(hang_again)"
# Killed after the record was written, and before the rollback was done: the same hang counts once.
sed 's/"hung": "true"/"hung": "true", "retry_h": "72", "undo": "crash"/' "$U/hung" >"$U/undo"
eq "... that rollback carried out twice" "3 days, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 72" "$(hang_again "$U/undo")"
hang_again "$U/hung" 'update_record() { exit 1; }; update_unfinished' >/dev/null
eq "... the wait is noted before the record" "168 crash 72" "$(field retry_h) $(field undo) $(last_bad | grep -o '[0-9]*$')"
eq "hung a third time: a week" "7 days, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 168" "$(hang_again)"
eq "hung a fourth time: a week, too" "7 days, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 168" "$(hang_again)"
sed 's/"hung": "true"/"x": "y"/' "$U/hung" >"$U/ended"
eq "ended by itself after that: still a week" "7 days, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 168" "$(hang_again "$U/ended" 'update_rollback crash')"
eq "Nebula's own words after that: never again" "never, 1 1.0.0.1/0.9.28 for good nebula-NebulaMultiplayerMod -" "$(hang_again "$U/ended" 'update_rollback')"
rm -f "$U/record.json"
eq "ended by itself the first time: a day" "24 hours, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod -" "$(hang_again "$U/ended" 'update_rollback crash')"
eq "the first hang after that: a day" "24 hours, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod 24" "$(hang_again)"
sed 's/"mods": "nebula-NebulaMultiplayerMod"/"mods": "nebula-NebulaMultiplayerMod a-B"/' "$U/hung" >"$U/other"
eq "the first hang with other mods: a day" "24 hours, 1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod a-B 24" "$(hang_again "$U/other")"
echo nebula-NebulaMultiplayerMod-0.9.27 >"$U/mods/profile.lock"
cp "$U/hung" "$U/pending"  # the mods are the old ones by now
eq "hung, but other mods are there now: nothing to roll back" "|no" "$(again_case 'update_unfinished; update_pending_fits || rm -f "$UPDATE_PENDING"')|$([[ -e "$U/pending" ]] && echo yes || echo no)"
# A kill in the middle of a rollback: the mark is there, the record and the mods may be done or not.
rm -f "$U/record.json"; sed 's/"hung": "true"/"undo": "crash"/' "$U/hung" >"$U/pending"
eq "a rollback cut short is finished" "CALL dsp-mods rollback|1 1.0.0.1/0.9.28 crash nebula-NebulaMultiplayerMod -|no" "$(again_case 'update_unfinished' | grep CALL)|$(last_bad)|$([[ -e "$U/pending" ]] && echo yes || echo no)"
# What counts as hung: PENDING SECONDS LOG LAST_GOOD_LOAD [TIME-OUT] [SINCE THE LAST LINE] [THE SAME IN player.log]
hung() {
  printf '#!/usr/bin/env bash\necho "%s"\n' "${5:-30}" >"$ubin/dsp-backup"
  if [[ -n "$4" ]]; then printf '{"world":"w1","seconds":%s}\n' "$4" >"$U/last"; else rm -f "$U/last"; fi
  printf '{"game_changed":%s,"mods_changed":false,"game":"1","nebula":"1"}\n' "$1" >"$U/pending"
  again_case "hangs $2 '$3' ${6:-$2} ${7:-$2}; update_hung && echo hung || echo no" | head -n 1
}
saving="Starting dedicated server, loading save"
eq "hung: the save is not even begun, and not a line for 10 minutes" "no hung" "$(hung true 590 "" "") $(hung true 605 "" "")"
eq "hung: a slow start that still writes to one of the logs goes on" "no no hung" "$(hung true 1500 "" "" 30 20) $(hung true 1500 "" "" 30 1500 20) $(hung true 1500 "" "" 30 605 700)"
eq "hung: not begun after half an hour, whatever the logs do" "hung" "$(hung true 1805 "" "" 30 2 2)"
eq "hung: a huge save with no earlier load is never judged" "no" "$(hung true 90000 "$saving" "")"
eq "hung: a huge save that took 20 minutes before" "no hung" "$(hung true 3500 "$saving" 1200) $(hung true 3700 "$saving" 1200)"
eq "hung: a small save waits for the time-out of the settings" "no no hung" "$(hung true 310 "$saving" 95) $(hung true 1700 "$saving" 40) $(hung true 1900 "$saving" 40)"
eq "hung: no time-out in the settings" "no" "$(hung true 9000 "$saving" 40 0)"
eq "hung: nothing changed, so there is nothing to go back to" "no" "$(hung false 9000 "" "")"
# The watch sees it, and server.sh goes back the same way.
rm -f "$tmp/usr2"; printf '{"game_changed":true,"mods_changed":true,"game":"1","nebula":"1"}\n' >"$U/pending"
sleep 30 & gpid=$!
( trap 'echo got-usr2 >"$tmp/usr2"; exit 0' USR2; command sleep 20 & wait ) & spid=$!
command sleep 0.2
out="$( (UPDATE_PENDING="$U/pending"; sleep() { command sleep 0.02; }; update_hung() { return 0; }; : >"$U/empty"; update_watch "$gpid" "$U/empty" "$spid") | sed 's/^\[[0-9:]*\] //')"
wait "$spid" 2>/dev/null || true
eq "watch: a load that hangs -> SIGUSR2" "Updates: the first load after the update hangs|true|got-usr2" "$out|$(field hung)|$(cat "$tmp/usr2" 2>/dev/null)"
kill "$gpid" 2>/dev/null; wait "$gpid" 2>/dev/null || true
eq "server.sh: an unfinished rollback comes before the setup looks at the mods" yes "$(before 'then update_unfinished; fi' '  first_run')"
eq "server.sh: the watch is dropped without updates or setup, or when other versions start" "1 1" \
  "$(grep -A1 -F 'elif [[ "$setup" == off || "$update" == off || "${mods_rebuilt:-false}" == true ]]; then' "$srv" | grep -c '^  rm -f "$UPDATE_PENDING"$') $(grep -cF 'if [[ -f "$UPDATE_PENDING" ]] && ! update_pending_fits; then rm -f "$UPDATE_PENDING"; fi' "$srv")"
upd_env
# A mod the user added ends the game while it loads. first_run builds the mods with it, that first load is watched, the
# rollback puts the old mods back, and the next starts run with those until the list changes. The real plan().
am="$tmp/addmod"
add_case() {  # add_case MODS NEEDS CODE: CODE after first_run and update_on_start; prints the log and the calls
  mkdir -p "$am/bin" "$am/steam/config" "$am/game"; mkgame "$am/game" 1.0.0.2; : >"$am/steam/config/loginusers.vdf"
  cat >"$am/bin/dsp-mods" <<'SH'
#!/usr/bin/env bash
m="$am/mods"
echo "CALL $1" >&2
case "$1" in
  build) shift 2; rm -rf "$m/.previous"; mkdir "$m/.previous"; mv "$m/managed.txt" "$m/profile.lock" "$m/.previous/"
    echo "$*" >"$m/managed.txt"; for x in "$@"; do echo "$x-1.0.0"; done >"$m/profile.lock" ;;
  rollback) mv "$m/.previous/"* "$m/"; rmdir "$m/.previous" ;;
esac
[[ "$1" == check ]] || exit 0
python - "$real" "$@" <<'PY' | tail -n 1 >"$am/plan"
import importlib.machinery, importlib.util, json, sys
sys.dont_write_bytecode = True
path, _, root, game, record, nebula, *extra = sys.argv[1:]
loader = importlib.machinery.SourceFileLoader("dsp_mods", path)
mods = importlib.util.module_from_spec(importlib.util.spec_from_loader("dsp_mods", loader))
loader.exec_module(mods)
have, needs = mods.lock_versions(root + "/profile.lock"), open(root + "/needs").read().strip()
others = [f"{x} {have.get(x, 'none')} -> 1.0.0" for x in extra if x not in have]
print(json.dumps(mods.plan(game, "1.0.0", needs, have[mods.NEBULA], needs, others, mods.read_json(record))))
PY
echo "PLAN $(cat "$am/plan")" >&2; exec cat "$am/plan"
SH
  chmod +x "$am/bin/dsp-mods"; echo "$2" >"$am/mods/needs"
  am="$am" real="$(cd "$here/.." && pwd)/bin/dsp-mods" PATH="$am/bin:$PATH" DSP_CFG_MODS="$1" DSP_MODS_DIR="$am/mods" DSP_GAME_DIR="$am/game" \
    DSP_UPDATE_RECORD="$am/record.json" DSP_UPDATE_PENDING="$am/pending" bash -c '
    set -euo pipefail; source "$1"; source "$3"; source <(sed "s#/mods\\b#$am/mods#g" "$2")
    LOGIN_STATUS_FILE="$am/status.json"; STEAM_DIR="$am/steam"; SIGN_IN_MARK="$am/none"; backups=off; DSP_WAIT_ONCE=1
    steam_exe() { echo steam.exe; }; game_present() { return 0; }; setup_page_start() { :; }
    first_run; update_on_start; eval "$4"' _ "$here/../bin/lib.sh" "$here/../bin/firstrun.sh" "$here/../bin/update.sh" "${3:-}" 2>&1 \
    | sed 's/^\[[0-9:]*\] //' | grep -v '^PLAN' || true
}
for needs in 1.0.0.2 1.0.0.1; do  # Nebula made for this game, and for the one before it
  rm -rf "$am"; mkdir -p "$am/mods/BepInEx/core"
  echo nebula-NebulaMultiplayerMod >"$am/mods/managed.txt"; echo nebula-NebulaMultiplayerMod-1.0.0 >"$am/mods/profile.lock"
  out="$(add_case a-B "$needs" 'update_rollback crash')"
  eq "a mod added that crashes ($needs): built, and gone after the rollback" "1 1 The server did not load with the changed mods (game 1.0.0.2, Nebula 1.0.0); went back to the mods from before. This may have been a one-off, so it is tried again after 24 hours (then). nebula-NebulaMultiplayerMod-1.0.0" \
    "$(grep -c '^CALL build' <<<"$out") $(grep -c '^CALL rollback' <<<"$out") $(tail -n 1 <<<"$out" | sed 's/ ([0-9: -]*)\.$/ (then)./') $(paste -sd' ' "$am/mods/profile.lock")"
  out="$(add_case a-B "$needs" 'update_loaded; echo starts')"
  eq "a mod added that crashes ($needs): the next start has the old mods and says what is held back" "0 1 1 starts nebula-NebulaMultiplayerMod-1.0.0" \
    "$(grep -c '^CALL build' <<<"$out") $(grep -c '^Mods: the server did not load with the mods set now.* Extra mods, or Settings > Updates > Nebula version' <<<"$out") $(grep -c 'Held back: a-B none -> 1.0.0\. It is tried again after [0-9: -]*\.$' <<<"$out") $(tail -n 1 <<<"$out") $(paste -sd' ' "$am/mods/profile.lock")"
  # That start loaded, which says nothing about the mod: still held, at the next start and for the keeper's check.
  out="$(add_case a-B "$needs" 'echo starts')"
  eq "a mod added that crashes ($needs): still held after a good load with the old mods" "0 1 keep" \
    "$(grep -c '^CALL build' <<<"$out") $(grep -c 'Held back: a-B none -> 1.0.0\. It is tried again after [0-9: -]*\.$' <<<"$out") $(json_get action <"$am/plan")"
  out="$(add_case "" "$needs" 'echo starts; update_loaded')"
  eq "a mod added that crashes ($needs): taken out again, as before" "0 0 starts" \
    "$(grep -c '^CALL build' <<<"$out") $(grep -c 'Held back\|did not load' <<<"$out") $(tail -n 1 <<<"$out")"
  out="$(add_case "c-D" "$needs" 'echo starts; cat "$UPDATE_PENDING"')"
  eq "a mod added that crashes ($needs): another one in its place is built, and watched" '1 "mods_changed":true nebula-NebulaMultiplayerMod-1.0.0 c-D-1.0.0' \
    "$(grep -c '^CALL build' <<<"$out") $(grep -o '"mods_changed":true' <<<"$out") $(paste -sd' ' "$am/mods/profile.lock")"
done
# A crash may have been a one-off: held for a day. Nebula's own words: until the list changes.
held() { DSP_CFG_MODS="$1" UPDATE_RECORD="$am/held.json" mods_held && echo held || echo no; }
printf '{"bad": [{"game": "1.0.0.2", "nebula": "1", "why": "crash", "at": %s, "mods": "nebula-NebulaMultiplayerMod a-B"}]}' "$(($(date +%s) - 3600))" >"$am/held.json"
eq "mods held: that list, not another" "held no" "$(held a-B) $(held "a-B c-D")"
sed -i 's/"at": [0-9]*/"at": 1000/' "$am/held.json"
eq "mods held: a day after a crash" no "$(held a-B)"
printf '{"bad": [{"game": "1.0.0.2", "nebula": "1", "why": "crash", "at": %s, "retry_h": 72, "mods": "nebula-NebulaMultiplayerMod a-B"}]}' "$(($(date +%s) - 48 * 3600))" >"$am/held.json"
eq "mods held: two days after a second hang" held "$(held a-B)"
sed -i 's/"why": "crash", //' "$am/held.json"
eq "mods held: Nebula's own words" held "$(held a-B)"
# The watch: Nebula's words for a failed patch send SIGUSR2 to the server script.
wl="$tmp/watch.log"; : >"$wl"
sleep 30 & gpid=$!
( trap 'echo got-usr2 >"$tmp/usr2"; exit 0' USR2; sleep 20 & wait ) & spid=$!
command sleep 0.2
( sleep() { command sleep 0.1; }; update_watch "$gpid" "$wl" "$spid" ) & wpid=$!
echo '[Error  :NebulaMultiplayerMod] Nebula Multiplayer Mod is incompatible with game version, expected version 0.10.35.29659' >>"$wl"
wait "$wpid"; wait "$spid" 2>/dev/null || true
eq "watch: incompatible -> SIGUSR2" got-usr2 "$(cat "$tmp/usr2" 2>/dev/null)"
kill "$gpid" 2>/dev/null; wait "$gpid" 2>/dev/null || true
# Nebula failed and the game loaded on without it before the next look: still a failure, not "good".
rm -f "$tmp/usr2"; printf '%s\n' '[Error  :NebulaMultiplayerMod] Nebula Multiplayer Mod is incompatible with game version' '==== Game load completed ====' >"$wl"
sleep 30 & gpid=$!
( trap 'echo got-usr2 >"$tmp/usr2"; exit 0' USR2; sleep 20 & wait ) & spid=$!
command sleep 0.2
( sleep() { command sleep 0.1; }; update_loaded() { echo LOADED >"$tmp/usr2"; }; update_watch "$gpid" "$wl" "$spid" ) & wpid=$!
wait "$wpid"; wait "$spid" 2>/dev/null || true
eq "watch: failure and load in one look -> SIGUSR2" got-usr2 "$(cat "$tmp/usr2" 2>/dev/null)"
kill "$gpid" "$spid" 2>/dev/null; wait "$gpid" 2>/dev/null || true
unset DSP_GAME_DIR DSP_MODS_DIR DSP_UPDATE_RECORD DSP_UPDATE_PENDING

# --- a game update while nobody is there to sign in: dropped, with a note for the page
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/upd"; mkdir -p "$STEAM_DIR"; DSP_UNATTENDED=1
  start_steam() { STEAM_LOG_MARK=0:0; }; steam_set_offline() { :; }; steam_running() { return 1; }; sleep() { :; }
  steam_needs_login() { return 0; }; steam_sign_in() { echo SIGN-IN-PAGE; }
  r=0; game_download update || r=$?; echo "rc=$r notices=$DSP_NOTICES"' 2>&1)" || rc=$?
eq "unattended sign-in: update dropped" "yes no rc=1 notices=steam-sign-in" "$(grep -q 'Steam needs a new sign-in before the game can be updated' <<<"$out" && echo yes) $(grep -q SIGN-IN-PAGE <<<"$out" && echo yes || echo no) $(tail -n 1 <<<"$out")"
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/upd2"; mkdir -p "$STEAM_DIR"
  start_steam() { STEAM_LOG_MARK=0:0; }; steam_set_offline() { :; }; steam_running() { return 1; }; sleep() { :; }
  r=0; GAME_STALL=30 game_download update || r=$?; echo "rc=$r"' 2>&1)" || rc=$?
# Steam says that the account does not own the game: a game that is installed goes on without the update.
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/upd3"; mkdir -p "$STEAM_DIR/logs"
  start_steam() { STEAM_LOG_MARK=0:0; echo "[2027-01-01 10:00:00] AppID 1366540 update canceled : Failed (No License)" >"$STEAM_DIR/logs/content_log.txt"; }
  steam_set_offline() { :; }; steam_running() { return 1; }; sleep() { :; }
  r=0; game_download update || r=$?; echo "rc=$r"' 2>&1)" || true
eq "update download, not owned: dropped, and said so" "yes rc=1" "$(grep -q 'Updates: Steam says that the account that is signed in does not own' <<<"$out" && echo yes) $(tail -n 1 <<<"$out")"
rc=0; out="$(isolated '
  STEAM_DIR="$FRESH/upd2"; mkdir -p "$STEAM_DIR"
  start_steam() { STEAM_LOG_MARK=0:0; }; steam_set_offline() { :; }; steam_running() { return 1; }; sleep() { :; }
  r=0; GAME_STALL=30 game_download update || r=$?; echo "rc=$r"' 2>&1)" || rc=$?
eq "update download stalls: dropped, not a setup failure" "0 yes rc=1" "$rc $(grep -q 'Steam is not downloading the game update; staying on the game that is installed' <<<"$out" && echo yes) $(tail -n 1 <<<"$out")"

# --- Steam without its windows (steam_close_windows): a stand-in Steam that starts its browser again as the real one does
# steam.py DIR HOW: the browser is a main process and two parts. When the main one ends: "gives-up" tries once more, and with a file it
# cannot read writes Steam's line and stops trying; "insists" starts it whatever its file says; "silent" never tries and says nothing.
# Every process it starts gets a link in DIR/proc: a real Steam on the computer that runs this test is never looked at.
sw="$tmp/steam-web"; swexe="$STEAM_DIR/bin/cef/cef.win7x64/steamwebhelper.exe"
mkdir -p "$sw" "${swexe%/*}" "$STEAM_DIR/logs" "$STEAM_DIR/package"
cat >"$sw/steam.py" <<'PY'
import os, signal, subprocess, sys, time
d, how, exe, log = sys.argv[1:5]
NAME = "C:\\Program Files (x86)\\Steam\\bin\\cef\\cef.win7x64\\steamwebhelper.exe"
procs = []
def start(*args, name=NAME):
    p = subprocess.Popen([name, "-c", "import time; time.sleep(600)", *args], executable=sys.executable)
    os.symlink(f"/proc/{p.pid}", f"{d}/proc/{p.pid}")
    procs.append(p)
    return p
def browser():
    with open(f"{d}/starts", "a") as f: f.write("x\n")
    main = start("-lang=en_US")
    start("--type=gpu-process"); start("--type=utility", "--utility-sub-type=network.mojom.NetworkService")
    return main
def end(*_):
    for p in procs: p.kill(); p.wait()
    sys.exit(0)
signal.signal(signal.SIGTERM, end)
# Not Steam's browser, whatever they are called: these must live.
others = [start("steamwebhelper.exe", name="tail"), start(name="C:\\Other\\steamwebhelper.exe"), start(name=NAME + ".old"),
          start(name="C:\\Program Files (x86)\\Steam\\steam.exe")]
main = browser()
if how == "twice": browser()
open(f"{d}/up", "w").close()
given_up = False
while True:
    time.sleep(0.05)
    with open(f"{d}/others.tmp", "w") as f: f.write(str(sum(p.poll() is None for p in others)))
    os.replace(f"{d}/others.tmp", f"{d}/others")
    if main.poll() is None or given_up: continue
    if how != "silent" and (how == "insists" or os.access(exe, os.R_OK)): main = browser(); continue
    given_up = True
    if how != "silent":
        with open(log, "a") as f: f.write("chrome_ipc_client.cpp (123) : m_hCEFHandle != INVALID_PROCESS_HANDLE\n")
PY
# sw_run HOW CODE: CODE with the library's functions, a stand-in Steam and a game that runs and has loaded its save.
# Every wait is short; sw_wait CONDITION waits up to 10 s for it.
sw_run() {
  rm -rf "$sw/run"; mkdir -p "$sw/run/proc"; : >"$swexe"; chmod 640 "$swexe"; rm -f "$(app_manifest)" "$STEAM_DIR/package/"*
  SW="$sw/run" SWPY="$sw/steam.py" SWEXE="$swexe" HOW="$1" bash -c '
    set -euo pipefail
    source "$1"
    DSP_PROC="$SW/proc"; STEAM_WINE_LOG="$SW/wine.log"; export DSP_LOG_FILE="$SW/server.log"
    STEAM_WEB_EVERY_S=0.1 STEAM_WEB_AGE_S=0 STEAM_WEB_TRY_S=1 STEAM_WEB_STAYS_S=1 STEAM_WEB_REST_S=0
    echo "[x] SetLoginState: Success - OK" >"$STEAM_DIR/logs/steamui_login.txt"; : >"$STEAM_WINE_LOG"; : >"$DSP_LOG_FILE"
    sign_in_page=""
    pgrep() { [[ "$*" == "-x x11vnc" && -n "$sign_in_page" ]]; }
    wine() { :; }; wineserver() { :; }
    sleep 600 & game=$!
    echo "==== Game load completed ====" >"$SW/game.log"
    python3 "$SWPY" "$SW" "$HOW" "$SWEXE" "$STEAM_WINE_LOG" & steam=$!
    trap "kill $game $steam 2>/dev/null; wait $steam 2>/dev/null" EXIT
    steam_running() { kill -0 "$steam" 2>/dev/null; }
    sw_wait() { local i; for ((i = 0; i < 200; i++)); do eval "$1" && return 0; sleep 0.05; done; echo "waited for: $1"; cat "$DSP_LOG_FILE"; return 1; }
    sw_begin() { steam_web_keeper "$game" "$SW/game.log" >/dev/null & steam_web_pid=$!; }
    starts() { wc -l <"$SW/starts"; }
    rights() { stat -c %a "$SWEXE"; }
    said() { grep -cF -- "$1" "$DSP_LOG_FILE" || true; }
    sw_wait "[[ -f \$SW/up ]]"
    eval "$2"' _ "$here/../bin/lib.sh" "$2" 2>&1 | paste -sd'|'
}
eq "windows: only the browser itself and its parts are found" "3 1 2 bin/cef/cef.win7x64/steamwebhelper.exe" \
  "$(sw_run gives-up 'echo "$(steam_web_list | wc -l) $(steam_web_count main) $(steam_web_count part) $(steam_web_list | cut -d" " -f3 | sort -u)"')"
eq "windows: closed, Steam gives up, the file is as before, others live, one line" "0 0|starts 1|rights 640|others 4|lines 1 1|keeper runs|ends with the game" \
  "$(sw_run gives-up 'sw_begin; sw_wait "((\$(said \"its windows are closed; they used\")))"
     sleep 0.5; echo "$(steam_web_count main) $(steam_web_count part)"; echo "starts $(starts)"; echo "rights $(rights)"; echo "others $(cat "$SW/others")"
     echo "lines $(wc -l <"$DSP_LOG_FILE") $(said "GB of memory. They come back when Steam starts again.")"
     if kill -0 $steam_web_pid; then echo "keeper runs"; fi; kill $game; sw_wait "! kill -0 $steam_web_pid 2>/dev/null"; echo "ends with the game"')"
eq "windows: never before the save has loaded" "3|closed after it" \
  "$(sw_run gives-up ': >"$SW/game.log"; steam_web_nap() { sleep 0.1; }; sw_begin; sleep 1; steam_web_list | wc -l
     echo "==== Game load completed ====" >"$SW/game.log"; sw_wait "((\$(said \"its windows are closed\")))"; echo "closed after it"')"
eq "windows: a young browser is left alone, without a word" "3 0" \
  "$(sw_run gives-up 'STEAM_WEB_AGE_S=600; sw_begin; sleep 1; echo "$(steam_web_list | wc -l) $(wc -l <"$DSP_LOG_FILE")"')"
# Every reason to wait: said once, nothing is touched, and it goes on by itself when the reason is gone.
eq "windows: waits for the sign-in and says it once" "3 640 1 starts 1|closed after it 2" \
  "$(sw_run gives-up 'l="$STEAM_DIR/logs/steamui_login.txt"; echo "[x] SetLoginState: WaitingForCredentials - OK" >>"$l"; sw_begin; sleep 1
     echo "$(steam_web_list | wc -l) $(rights) $(said "left alone for now: Steam does not say that it is signed in (WaitingForCredentials)") starts $(starts)"
     echo "[x] SetLoginState: Success - OK" >>"$l"; sw_wait "((\$(said \"its windows are closed\")))"; echo "closed after it $(wc -l <"$DSP_LOG_FILE")"')"
eq "windows: what holds them open" \
  "|no word: Steam does not say that it is signed in (no word about it)|page: the sign-in page is open|download: Steam is busy with the game's files|installed: |update: Steam is updating itself|extracting: Steam is updating itself|done: |old update: |package: Steam is updating itself|old package: " \
  "$(sw_run gives-up 'b() { echo "$1: $(steam_web_blocked)"; }; steam_web_blocked; echo
     STEAM_LOG_MARK="$(log_mark "$STEAM_DIR/logs/steamui_login.txt")"; b "no word"; STEAM_LOG_MARK=0:0
     sign_in_page=1; b page; sign_in_page=""
     app_manifest_stub; b download; sed -i "s/\"2\"/\"4\"/" "$(app_manifest)"; b installed; rm "$(app_manifest)"
     echo "[ 42%] Downloading update (1 of 2 KB)..." >>"$STEAM_WINE_LOG"; b update; echo "[----] Extracting package..." >>"$STEAM_WINE_LOG"; b extracting
     echo "[----] Update complete, launching..." >>"$STEAM_WINE_LOG"; b done
     echo "Downloading update" >>"$STEAM_WINE_LOG"; STEAM_WINE_MARK="$(log_mark "$STEAM_WINE_LOG")"; b "old update"
     : >"$STEAM_DIR/package/steam.zip"; b package; touch -d "-10 min" "$STEAM_DIR/package/steam.zip"; b "old package"')"
# Steam that opens them again all the same: with a rest between two tries, and three of them at most.
eq "windows: no tight loop when Steam opens them again" "starts 2|rights 640|again 1|main 1" \
  "$(sw_run insists 'STEAM_WEB_REST_S=600; sw_begin; sw_wait "((\$(said \"it opened its windows again by itself\")))"; sleep 1.5
     echo "starts $(starts)"; echo "rights $(rights)"; echo "again $(said "it opened its windows again")"; echo "main $(steam_web_count main)"')"
eq "windows: three tries, then they stay" "starts 4|rights 640|main 1|1" \
  "$(sw_run insists 'sw_begin; sw_wait "! kill -0 $steam_web_pid 2>/dev/null"
     echo "starts $(starts)"; echo "rights $(rights)"; echo "main $(steam_web_count main)"; said "its windows stay open now: it opened them again 3 times"')"
# What is not as expected: one line, nothing ended.
eq "windows: two browsers are left alone" "6 1" "$(sw_run twice 'sw_begin; sleep 1; echo "$(steam_web_list | wc -l) $(said "its browser runs more than once")"')"
eq "windows: no rights to take away (root, some network folders): left alone" "3 640 starts 1 1" \
  "$(sw_run gives-up 'chmod() { :; }; sw_begin; sw_wait "! kill -0 $steam_web_pid 2>/dev/null"; unset -f chmod
     echo "$(steam_web_list | wc -l) $(rights) starts $(starts) $(said "stay as they are: the rights of a file cannot be taken away in this Steam folder")"')"
eq "windows: no file where the browser should be: left alone" "3 1" \
  "$(sw_run gives-up 'rm "$SWEXE"; sw_begin; sw_wait "! kill -0 $steam_web_pid 2>/dev/null"; echo "$(steam_web_list | wc -l) $(said "the file of its browser is not where it should be")"')"
# A stop in the very moment the file has no rights, and a kill there: they come back at the stop, and at the next start of Steam.
eq "windows: a stop in between gives the rights back, at once" "0 640 in time" \
  "$(sw_run silent 'STEAM_WEB_TRY_S=5; sw_begin; sw_wait "[[ \$(rights) == 0 ]]"; r="$(rights)"; t=$SECONDS; steam_web_end; echo "$r $(rights) $( ((SECONDS - t <= 1)) && echo in time)"')"
eq "windows: killed in between: the stop gives the rights back" "0 755" \
  "$(sw_run silent 'STEAM_WEB_TRY_S=5; sw_begin; sw_wait "[[ \$(rights) == 0 ]]"; exec 2>/dev/null; kill -KILL $steam_web_pid; sw_wait "! kill -0 $steam_web_pid 2>/dev/null"; r="$(rights)"; steam_web_end; echo "$r $(rights)"')"
eq "windows: all of it killed in between: the next start of Steam gives them back first" "0 755" \
  "$(sw_run silent 'STEAM_WEB_TRY_S=5; sw_begin; sw_wait "[[ \$(rights) == 0 ]]"; exec 2>/dev/null; kill -KILL $steam_web_pid; r="$(rights)"; kill $steam; wait $steam 2>/dev/null || true
     : >"$STEAM_DIR/steam.exe"; start_steam -silent >/dev/null; echo "$r $(rights)"; rm "$STEAM_DIR/steam.exe"')"
eq "windows: a file with other rights than none is not touched at a start" 644 "$(chmod 644 "$swexe"; steam_web_rights; stat -c %a "$swexe")"
# The setting: off unless it says so, and where server.sh starts and ends it.
eq "windows: the setting" "no no yes yes no yes" "$(for v in "" off on TRUE maybe 1; do STEAM_CLOSE_WINDOWS="$v" steam_close_windows_want && echo yes || echo no; done | paste -sd' ')"
eq "windows: the setting wins over the variable" "no" "$(DSP_CFG_STEAM_CLOSE_WINDOWS=off STEAM_CLOSE_WINDOWS=on steam_close_windows_want && echo yes || echo no)"
eq "windows: started after the game, ended before the save of a stop" "1 steam_web_end" \
  "$(grep -cF 'if steam_close_windows_want; then steam_web_keeper "$game_pid" "$game/BepInEx/LogOutput.log" & steam_web_pid=$!; fi' "$here/../bin/server.sh") $(sed -n '/^keeper_end() {$/{n;s/^ *//p}' "$here/../bin/server.sh")"
rm -rf "$STEAM_DIR/bin" "$STEAM_DIR/package" "$logdir/steamui_login.txt"

# --- the server log the WebUI shows: log() also appends to DSP_LOG_FILE when set, and never fails for it
out="$(log "one line")"
eq "log: the line on the output" yes "$([[ "$out" =~ ^\[[0-9]{2}:[0-9]{2}:[0-9]{2}\]\ one\ line$ ]] && echo yes)"
out="$(DSP_LOG_FILE="$tmp/server.log" log "to the file")"
eq "log: and in DSP_LOG_FILE" "$out" "$(cat "$tmp/server.log")"
out="$(DSP_LOG_FILE="$tmp/no/such/dir/server.log" bash -c 'set -euo pipefail; source "$1"; log "still goes"; echo rc=$?' _ "$here/../bin/lib.sh" 2>&1)"
eq "log: a file that cannot be written is left out, nothing else" "rc=0" "$(tail -n 1 <<<"$out")"
eq "log: no error text for it" "2 0" "$(wc -l <<<"$out" | tr -d ' ') $(grep -c 'No such' <<<"$out" || true)"
head -c 4194400 /dev/zero >"$tmp/server.log"
DSP_LOG_FILE="$tmp/server.log" log "after the move" >/dev/null
eq "log: past 4 MiB the file moves to .1" "4194400 1" "$(stat -c %s "$tmp/server.log.1") $(wc -l <"$tmp/server.log" | tr -d ' ')"

if ((fails)); then echo "$fails of $checks checks failed"; exit 1; fi
echo "All $checks checks passed"

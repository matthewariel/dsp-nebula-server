# shellcheck shell=bash
# Shared helpers for the container scripts.
# shellcheck disable=SC2034  # DSP_APP_ID_DEFAULT is used by the scripts that source this file
DSP_APP_ID_DEFAULT="${DSP_APP_ID:-1366540}"
STEAM_DIR="$WINEPREFIX/drive_c/Program Files (x86)/Steam"
# A log line on the container's output; in mode server also in DSP_LOG_FILE (data/logs/server.log, entrypoint.sh),
# which the WebUI's Server tab shows. A line that cannot be written there is only left out of the file.
log() {
  local line
  line="[$(date +%H:%M:%S)] $*"
  printf '%s\n' "$line"
  if [[ -n "${DSP_LOG_FILE:-}" ]]; then
    # Past 4 MiB it moves to .1, as dsp-backup and dsp-web do.
    { if (( $(stat -c %s "$DSP_LOG_FILE" 2>/dev/null || echo 0) > 4194304 )); then mv -f "$DSP_LOG_FILE" "$DSP_LOG_FILE.1"; fi
      printf '%s\n' "$line" >>"$DSP_LOG_FILE"; } 2>/dev/null || true
  fi
}
die() { log "ERROR: $*" >&2; exit 1; }

# --- Settings (the WebUI's Settings tab; data/settings.json, kept by dsp-backup)
# settings_load [--started]: the values server.sh uses (`dsp-backup settings shell`) into the shell variables
# DSP_CFG_AUTO_UPDATE, DSP_CFG_NEBULA_VERSION, DSP_CFG_WORKERS, DSP_CFG_STEAM_OFFLINE, DSP_CFG_STOP_WAIT,
# DSP_CFG_STEAM_WAIT, DSP_CFG_STEAM_CLOSE_WINDOWS, DSP_CFG_EXTRA_ARGS and DSP_CFG_MODS. They are not exported, and the environment variables of the
# same names (MODS, WORKERS, ...) stay as the template gave them: the next start seeds from those, and a value written
# over them would come back as "the template's" after a restart. Each reader takes DSP_CFG_X when it is set (also
# when empty) and the environment's X otherwise: `${DSP_CFG_X-${X:-default}}`. When dsp-backup cannot answer at all,
# nothing is set, so the environment applies, as before 1.1.
settings_load() {
  local out line
  if ! out="$(dsp-backup settings shell "$@")"; then
    log "WARNING: Settings: could not read them; using the environment's values"
    return 0
  fi
  while IFS= read -r line; do
    if [[ "$line" =~ ^(DSP_CFG_[A-Z_]+)=(.*)$ ]]; then printf -v "${BASH_REMATCH[1]}" '%s' "${BASH_REMATCH[2]}"; fi
  done <<<"$out"
}
# steam_offline_want: 1 when Steam runs in offline mode (the setting, else STEAM_OFFLINE, default 1), else 0.
steam_offline_want() {
  case "${DSP_CFG_STEAM_OFFLINE-${STEAM_OFFLINE:-1}}" in 1|on|true|yes) echo 1 ;; *) echo 0 ;; esac
}

start_display() {
  xdpyinfo >/dev/null 2>&1 && return 0
  # A restarted container keeps its filesystem: clear the previous run's X lock.
  local n="${DISPLAY#:}"; n="${n%%.*}"
  rm -f "/tmp/.X${n}-lock" "/tmp/.X11-unix/X${n}"
  Xvfb "$DISPLAY" -screen 0 "${XVFB_SCREEN:-1280x800x24}" -nolisten tcp >/tmp/xvfb.log 2>&1 &
  for _ in $(seq 50); do xdpyinfo >/dev/null 2>&1 && return 0; sleep 0.1; done
  die "Xvfb did not start: $(tail -n 3 /tmp/xvfb.log 2>/dev/null)"
}

# The prefix counts as made once PREFIX_READY exists, written after wineboot finished. A stop while it was being
# made can leave system.reg behind with the rest missing: without Steam in it nothing there is worth keeping, so it
# is made again. A prefix from before this marker that has Steam in it is taken as it is.
PREFIX_READY="$WINEPREFIX/.dsp-prefix-ready"
prefix_ready() {
  [[ -f "$PREFIX_READY" ]] && return 0
  [[ -f "$WINEPREFIX/system.reg" && -n "$(steam_exe)" ]] || return 1
  : >"$PREFIX_READY"
}
init_prefix() {
  prefix_ready && return 0
  if [[ -e "$WINEPREFIX/system.reg" ]]; then
    log "The Wine prefix at $WINEPREFIX was not finished (a stop while it was being made); making it again"
    rm -rf "${WINEPREFIX:?}"
  fi
  log "Creating Wine prefix at $WINEPREFIX"
  mkdir -p "$WINEPREFIX"
  # No Wine Mono or Gecko: neither Steam nor the game uses them, and their install prompt blocks headless.
  WINEDLLOVERRIDES="mscoree,mshtml=" wineboot --init >/tmp/wineboot.log 2>&1 || die "wineboot failed, see /tmp/wineboot.log"
  wineserver -w
  : >"$PREFIX_READY"
}

# The installer names it Steam.exe; Linux paths are case-sensitive.
steam_exe() { find "$STEAM_DIR" -maxdepth 1 -iname steam.exe 2>/dev/null | head -1; }

install_steam() {
  [[ -n "$(steam_exe)" ]] && return 0
  log "Installing the Steam client into the prefix"
  curl -fsSL -o /tmp/SteamSetup.exe https://cdn.cloudflare.steamstatic.com/client/installer/SteamSetup.exe \
    || setup_failed "Could not download the Steam installer. Check the internet connection, then start again."
  wine /tmp/SteamSetup.exe /S >/tmp/steamsetup.log 2>&1 || true
  wineserver -w || true
  [[ -n "$(steam_exe)" ]] || setup_failed "Steam did not install. Details: /tmp/steamsetup.log in the container. Start again to retry."
}

# Prints the logged-in Steam user id from the registry, 0x0 when nobody is logged in.
steam_user() {
  wine reg query 'HKCU\Software\Valve\Steam\ActiveProcess' /v ActiveUser 2>/dev/null \
    | tr -d '\r' | awk '/ActiveUser/ {print $3}'
}
steam_logged_in() { [[ "$(steam_user)" =~ ^0x0*[1-9a-f] ]]; }
# "Since this start" in one of Steam's logs. log_mark FILE prints "INODE:LINES" (0:0 for no file); log_since FILE MARK
# prints the lines written after the mark. Steam moves a big log to *.previous.txt at start: a new file, or one
# shorter than the mark, is read from its first line. Never fails, so it is safe under set -e.
log_mark() {
  if [[ -f "$1" ]]; then echo "$(stat -c %i "$1" 2>/dev/null || echo 0):$(wc -l <"$1" 2>/dev/null || echo 0)"; else echo 0:0; fi
}
log_since() {
  local file="$1" mark="${2:-0:0}" ino lines
  [[ -f "$file" ]] || return 0
  if [[ "$mark" == *:* ]]; then ino="${mark%%:*}"; lines="${mark#*:}"; else ino=""; lines="$mark"; fi
  [[ "$lines" =~ ^[0-9]+$ ]] || lines=0
  if [[ -n "$ino" && "$ino" != "$(stat -c %i "$file" 2>/dev/null)" ]] || (($(wc -l <"$file") < lines)); then lines=0; fi
  tail -n "+$((lines + 1))" "$file" 2>/dev/null || true
}
# Offline mode never sets that registry value, so there the sign is Steam's own login log reaching
# "Success" after this start. STEAM_LOG_MARK is the log's mark (log_mark) from before the start.
steam_ready() {
  if [[ "$(steam_offline_want)" == 1 ]]; then
    log_since "$STEAM_DIR/logs/steamui_login.txt" "${STEAM_LOG_MARK:-0:0}" | grep -q 'SetLoginState: Success'
  else
    steam_logged_in
  fi
}
# Steam's current sign-in state since this start, from the same log (e.g. Success, WaitingForCredentials); empty when none yet.
steam_login_state() {
  log_since "$STEAM_DIR/logs/steamui_login.txt" "${STEAM_LOG_MARK:-0:0}" | tr -d '\r' \
    | sed -n 's/.*SetLoginState: \([A-Za-z]*\).*/\1/p' | tail -n 1 || true
}
# Steam is showing its sign-in window: it has no usable saved sign-in.
steam_needs_login() { [[ "$(steam_login_state)" == WaitingForCredentials ]]; }
steam_running() { pgrep -ix 'steam\.exe' >/dev/null || pgrep -if '^([A-Z]:.*\\)?steam\.exe( |$)' >/dev/null; }

# Offline mode lets the account owner play on another machine while the server runs.
# Steam forgets the "skip warning" flag on every start, so this runs before each start.
# The file is never printed. The new text goes to a temporary file that then replaces the old one, so a full disk
# or a kill halfway leaves the old file (and the saved sign-in) as it was.
steam_set_offline() {
  local want="$1" file="$STEAM_DIR/config/loginusers.vdf"
  [[ -f "$file" ]] || return 0
  python - "$file" "$want" <<'PY'
import os, re, shutil, sys, pathlib
path, want = pathlib.Path(sys.argv[1]), sys.argv[2]
keys = {"WantsOfflineMode": want, "SkipOfflineModeWarning": want}
out, depth, seen = [], 0, set()
for line in path.read_text(errors="replace").splitlines():
    s = line.strip()
    if s == "{":
        depth += 1
    elif s == "}":
        if depth == 2:
            out += [f'\t\t"{k}"\t\t"{v}"' for k, v in keys.items() if k not in seen]
            seen = set()
        depth -= 1
    elif depth == 2:
        m = re.match(r'"(\w+)"\s+"', s)
        if m and m.group(1) in keys:
            seen.add(m.group(1))
            line = f'\t\t"{m.group(1)}"\t\t"{keys[m.group(1)]}"'
    out.append(line)
tmp = path.with_name(path.name + ".tmp")
try:
    tmp.write_text("\n".join(out) + "\n")
    shutil.copymode(path, tmp)
    os.replace(tmp, path)
except OSError as err:
    tmp.unlink(missing_ok=True)
    sys.exit(f"could not update Steam's offline setting: {err.strerror}")
PY
}

# Steam's sign-in page asks for Arial, which Wine does not ship, and then draws no text at all
# (empty labels and buttons). Wine's font replacement hands it Liberation Sans instead.
steam_fonts() {
  wine reg add 'HKCU\Software\Wine\Fonts\Replacements' /v Arial /t REG_SZ /d 'Liberation Sans' /f >/dev/null 2>&1 || true
}

# Progress of the setup, polled by the setup page (web/tracker.js draws it as a list of steps). One JSON line:
#   state       what happens now (see status_step); "failed" and "steam-stopped" when the setup stopped
#   detail      an optional short text such as "40% of 1.8 GB". Never an account name or id.
#   since       when this was written (seconds since 1970); the health check reads it
#   step        the step of the list the state belongs to; for "failed" and "steam-stopped" the step that was under way
#   step_since  when that step began, so the page can show how long it has taken so far
#   last        the last step this run goes through (LOGIN_LAST): save-sign-in for the steam-login mode
#   storage     "shfs" when this container's folders go through Unraid's user share layer (storage_check), else ""
#   storage_path  for shfs: the Appdata folder as a pool path (/mnt/cache/...), when it could be told; else ""
#   notices     a list of short ids (DSP_NOTICES, see notice_add); the page has the text for each. No free text.
#   world       the running world's id (DSP_WORLD; empty when worlds are off or before the first start)
#   switching   the world a switch goes to while it is under way (DSP_SWITCHING), else ""
#   switch_failed    why the last switch did not happen or was undone (DSP_SWITCH_FAILED), else ""
#   needs_attention  why no world runs and the server waits for another to be picked (DSP_NEEDS_ATTENTION), else ""
# Older pages read only state and detail; every state they knew keeps its name and meaning.
LOGIN_STATUS_FILE=/tmp/dsp-login/status.json
# status_step STATE: the step of the page's list for a state. Returns 1 for a state that is not a step of its own.
status_step() {
  case "$1" in
    wine-prefix) echo wine ;;
    steam-install) echo steam-install ;;
    starting) echo steam-start ;;
    waiting-for-sign-in) echo sign-in ;;
    saving|signed-in) echo save-sign-in ;;
    update-check|backup|waiting-for-nebula) echo update ;;
    game-download|game-move|game-update) echo game ;;
    mods) echo mods ;;
    server-starting|server-loading|rolled-back|switching|needs-attention|stopping|stopped) echo server-start ;;
    server-running) echo server-running ;;
    *) return 1 ;;
  esac
}
# status_text TEXT: TEXT fit for a JSON string: no quotes, backslashes or line breaks.
status_text() { local t="${1//[\"\\]/}"; t="${t//[$'\n\r\t']/ }"; printf '%s' "$t"; }
login_status() {
  local state="$1" detail="${2:-}" now step="" begun="" old="" notices="" id
  detail="$(status_text "$detail")"
  for id in ${DSP_NOTICES:-}; do [[ "$id" =~ ^[a-z-]+$ ]] && notices+="${notices:+,}\"$id\""; done
  now="$(date +%s)"
  mkdir -p "${LOGIN_STATUS_FILE%/*}"
  if [[ -z "${STATUS_ANEW:-}" && -f "$LOGIN_STATUS_FILE" ]]; then old="$(<"$LOGIN_STATUS_FILE")"; fi
  # A failure belongs to the step that was under way.
  step="$(status_step "$state")" || step="$(sed -n 's/.*"step":"\([a-z-]*\)".*/\1/p' <<<"$old")"
  if [[ -n "$step" && "$old" == *"\"step\":\"$step\""* ]]; then begun="$(sed -n 's/.*"step_since":\([0-9]*\).*/\1/p' <<<"$old")"; fi
  printf '{"state":"%s","detail":"%s","since":%s,"step":"%s","step_since":%s,"last":"%s","storage":"%s","storage_path":"%s","notices":[%s],"world":"%s","switching":"%s","switch_failed":"%s","needs_attention":"%s"}\n' \
    "$state" "$detail" "$now" "$step" "${begun:-$now}" "${LOGIN_LAST:-server-running}" "${DSP_STORAGE:-}" "$(status_text "${DSP_STORAGE_PATH:-}")" "$notices" \
    "$(status_text "${DSP_WORLD:-}")" "$(status_text "${DSP_SWITCHING:-}")" "$(status_text "${DSP_SWITCH_FAILED:-}")" \
    "$(status_text "${DSP_NEEDS_ATTENTION:-}")" >"$LOGIN_STATUS_FILE.tmp"
  mv -f "$LOGIN_STATUS_FILE.tmp" "$LOGIN_STATUS_FILE"
}
# login_status_anew STATE [DETAIL]: the same, but step_since starts now although the step stays. The file is never missing for it:
# the page and the health check may read it at any moment.
login_status_anew() { STATUS_ANEW=1 login_status "$@"; }
# notice_add ID: a note for the page (backup-space, steam-sign-in); its text lives in web/tracker.js.
notice_add() {
  [[ " ${DSP_NOTICES:-} " == *" $1 "* ]] || DSP_NOTICES="${DSP_NOTICES:+$DSP_NOTICES }$1"
  export DSP_NOTICES
}
# json_get KEY < JSON: one top-level field of a JSON object as text ("" when missing); for dsp-mods check.
json_get() {
  python -c 'import json, sys
try: v = json.load(sys.stdin).get(sys.argv[1], "")
except Exception: v = ""
print(str(v).lower() if isinstance(v, bool) else ("" if v is None else v))' "$1"
}
# --- Storage ---
# On Unraid a path under /mnt/user goes through its user share layer, a FUSE file system (shfs). The first start writes tens of thousands of small files (the Wine prefix and the Steam client),
# which is much slower through it: on one server about 23 minutes before the Steam window appeared, against about
# 1 minute on a test server writing to the pool directly (/mnt/cache/...).
# storage_shfs: the folders of this image (/appdata, /steam, /game, /mods, /data) that are mounted through shfs,
# one per line; nothing when none is. DSP_MOUNTINFO (default /proc/self/mountinfo) is only there for the tests.
storage_shfs() {
  local f="${DSP_MOUNTINFO:-/proc/self/mountinfo}"
  [[ -r "$f" ]] || return 0
  # mountinfo: field 5 is the mount point; after the lone "-" come the file system type and the source.
  awk '{ for (i = 7; i < NF; i++) if ($i == "-") {
           if ($(i + 1) == "fuse.shfs" && $5 ~ /^\/(appdata|steam|game|mods|data)(\/|$)/) print $5
           break } }' "$f" 2>/dev/null || true
}
# storage_pool_path: the folder mounted at /appdata, as a pool path (/mnt/cache/...): the same folder without the
# share layer when the share is kept on that pool only. From mountinfo's root field (the path inside /mnt/user);
# nothing when /appdata is not on shfs or the field is not a plain path.
storage_pool_path() {
  local f="${DSP_MOUNTINFO:-/proc/self/mountinfo}" root
  [[ -r "$f" ]] || return 0
  root="$(awk '{ for (i = 7; i < NF; i++) if ($i == "-") {
                   if ($(i + 1) == "fuse.shfs" && $5 == "/appdata") print $4
                   break } }' "$f" 2>/dev/null | head -n 1)" || true
  root="$(printf '%b' "$root")"   # mountinfo writes a space as \040
  [[ "$root" =~ ^/[^\"[:cntrl:]]+$ && "$root" != */ && "$root" != *..* ]] || return 0
  printf '/mnt/cache%s' "$root"
}
# storage_ram: the folders of this image (/appdata, /backups, /steam, /game, /mods, /data) whose mount is the host's
# memory (rootfs, tmpfs, ramfs), one per line. On Unraid that is a path under /mnt whose pool does not exist (the
# template's /mnt/cache/... on a server without a pool called cache): Docker then makes the folder in the RAM-based
# root file system, and the 17 GB of Steam and the game would fill the server's memory. entrypoint.sh stops on it.
storage_ram() {
  local f="${DSP_MOUNTINFO:-/proc/self/mountinfo}"
  [[ -r "$f" ]] || return 0
  awk '{ for (i = 7; i < NF; i++) if ($i == "-") {
           if ($(i + 1) ~ /^(rootfs|tmpfs|ramfs)$/ && $5 ~ /^\/(appdata|backups|steam|game|mods|data)(\/|$)/) print $5
           break } }' "$f" 2>/dev/null || true
}
# storage_note [POOL_PATH]: the advice of the log line; the setup page has the same words (web/tracker.js).
storage_note() {
  local to="the same folder under /mnt/cache instead of /mnt/user"
  [[ -z "${1:-}" ]] || to="$1"
  printf 'That works, but the first start is much slower there (about 23 min instead of about 1 min). To speed it up, set the Appdata path to %s (your pool'"'"'s name in place of cache), when the appdata share is kept on that pool only. It is the same folder, so nothing is lost or downloaded again.' "$to"
}
# storage_check: once per start. Sets DSP_STORAGE (shfs or empty) and DSP_STORAGE_PATH (storage_pool_path);
# login_status passes both on to the setup page. For shfs it logs one line. It is a note, not an error: everything works, only slower.
storage_check() {
  local paths
  paths="$(storage_shfs | tr '\n' ' ')"; paths="${paths% }"
  DSP_STORAGE=""; DSP_STORAGE_PATH=""
  if [[ -n "$paths" ]]; then
    DSP_STORAGE=shfs
    DSP_STORAGE_PATH="$(storage_pool_path)"
    log "Storage: ${paths// /, } is on an Unraid user share (/mnt/user, through shfs). $(storage_note "$DSP_STORAGE_PATH")"
  fi
  export DSP_STORAGE DSP_STORAGE_PATH
}

# Steam's sign-in window is on screen (its title depends on the language, its window class does not).
steam_window_up() { xdotool search --onlyvisible --classname steamwebhelper >/dev/null 2>&1; }

# wine_crash_quiet: a program that crashes in Wine ends, instead of staying behind a crash window. Wine starts its debugger
# (winedbg --auto) for a crash in native code, and that one shows a window and holds the dead program until somebody
# closes it, which nobody can here: the container would look alive for ever and no restart policy would act. With
# ShowCrashDialog at 0 the debugger still writes its report to the log, then the program ends.
# https://gitlab.winehq.org/wine/wine/-/blob/master/programs/winedbg/crashdlg.c
# Read from the registry's file first: a call of Wine takes a second or two, and after the first start it is there.
wine_crash_quiet() {
  if grep -iA 20 '^\[Software\\\\Wine\\\\WineDbg\]' "$WINEPREFIX/user.reg" 2>/dev/null | grep -qi '^"ShowCrashDialog"=dword:00000000'; then return 0; fi
  wine reg add 'HKCU\Software\Wine\WineDbg' /v ShowCrashDialog /t REG_DWORD /d 0 /f >/dev/null 2>&1 \
    || log "WARNING: Wine: could not turn off the crash window; a program that crashes may stay there until the container is restarted"
}

# --- Steam without its windows (the setting steam_close_windows, off by default)
# Steam draws its windows with a browser of its own (steamwebhelper.exe, several processes), also with -silent, where
# nobody ever sees them, and that takes about 2 GB of memory. With the setting on it is closed once the save has loaded.
# How, as seen with a running server: when the browser is ended, Steam starts it again within half a second. When that one
# start fails, Steam writes a line to steam-wine.log, does not try again, and goes on serving the game. So the browser's
# file loses its rights for that moment (chmod 0) and gets them back right away. No file is replaced or removed, and
# nothing of the sign-in is touched. The next start of Steam has its windows again, as a sign-in or an update needs them.
# A file left without rights would keep Steam from starting. They come back on every way out of steam_web_keeper, at
# every stop (steam_web_end), and before every start of Steam (start_steam), should all of it have been killed in between.
STEAM_WINE_LOG=/data/logs/steam-wine.log
STEAM_WEB_EVERY_S=60    # how often the running server looks
STEAM_WEB_AGE_S=30      # the browser is busy with its menus for its first 25 s
STEAM_WEB_TRY_S=15      # how long to wait for Steam's one new try (0.4 s when it was measured)
STEAM_WEB_STAYS_S=20    # gone this long: Steam does not try again
STEAM_WEB_REST_S=1800   # when Steam opens its windows again all the same: this long until the next try
STEAM_WEB_TRIES=3       # and never more often than this in one run of the server
steam_web_pid=""; steam_web_file=""; steam_web_mode=""; steam_web_nap_pid=""; steam_web_why=""
steam_close_windows_want() {
  local v="${DSP_CFG_STEAM_CLOSE_WINDOWS-${STEAM_CLOSE_WINDOWS:-off}}"
  case "${v,,}" in 1|on|true|yes) return 0 ;; *) return 1 ;; esac
}
# steam_web_rights: a browser file nobody may read gets its rights back. Ours is the only way it gets like that.
steam_web_rights() {
  find "$STEAM_DIR/bin/cef" -maxdepth 2 -type f -name steamwebhelper.exe ! -perm -400 -exec chmod 755 {} + 2>/dev/null || true
}
# steam_web_list: one line for each process of the browser: "PID main FILE" for the browser itself, "PID part FILE" for
# those it starts. FILE is below Steam's folder. Only a program that is steamwebhelper.exe in Steam's own browser folder
# counts, not a command line that just has the name in it. DSP_PROC is only there for the tests.
steam_web_list() {
  local d path dir kind arg
  local -a a
  for d in "${DSP_PROC:-/proc}"/[0-9]*; do
    a=()
    mapfile -d '' -t a 2>/dev/null <"$d/cmdline" || continue
    path="${a[0]:-}"; path="${path//\\//}"
    [[ "${path,,}" =~ ^[a-z]:/(.*/)?steam/bin/cef/[a-z0-9][a-z0-9._-]*/steamwebhelper\.exe$ ]] || continue
    kind=main
    for arg in "${a[@]:1}"; do if [[ "$arg" == *--type=* ]]; then kind=part; fi; done
    dir="${path%/*}"
    printf '%s %s bin/cef/%s/%s\n' "${d##*/}" "$kind" "${dir##*/}" "${path##*/}"
  done 2>/dev/null
  return 0
}
steam_web_count() { steam_web_list | awk -v k="$1" '$2 == k { n++ } END { print n + 0 }'; }
# steam_web_kill main|part: looked up again right here, so a number that now belongs to another program is not hit.
steam_web_kill() {
  local pid kind file
  # shellcheck disable=SC2034  # file is only there to take the rest of the line
  while read -r pid kind file; do
    if [[ "$kind" == "$1" ]]; then kill -KILL "$pid" 2>/dev/null || true; fi
  done < <(steam_web_list)
}
# steam_web_mb: the memory that is the browser's own, all its processes together, in MB.
steam_web_mb() {
  local pid kind file
  # shellcheck disable=SC2034
  while read -r pid kind file; do cat "/proc/$pid/status" 2>/dev/null || true; done < <(steam_web_list) \
    | awk '/^RssAnon:/ { kb += $2 } END { printf "%d", kb / 1024 }'
}
# Does Steam load or install an update of its own? It replaces the browser's files then. Its words are in steam-wine.log
# since this start; the folder package is where it puts what it has downloaded.
steam_updating() {
  local word
  word="$(log_since "$STEAM_WINE_LOG" "${STEAM_WINE_MARK:-0:0}" \
    | grep -aoE '(Downloading|Installing) update|Extracting package|Cleaning up|(Download|Update|Verification) complete' | tail -n 1)" || true
  [[ ! "$word" =~ ^(Downloading|Installing|Extracting|Cleaning) ]] || return 0
  [[ -n "$(find "$STEAM_DIR/package" -type f -mmin -2 2>/dev/null | head -n 1)" ]]
}
# steam_web_blocked: why Steam's windows have to stay for now; prints nothing when they may go.
steam_web_blocked() {
  local state flags
  state="$(steam_login_state)"; flags="$(app_state_flags)"
  if [[ "$state" != Success ]]; then echo "Steam does not say that it is signed in (${state:-no word about it})"
  elif pgrep -x x11vnc >/dev/null; then echo "the sign-in page is open"
  elif [[ -n "$flags" && "$flags" != 4 ]]; then echo "Steam is busy with the game's files"
  elif steam_updating; then echo "Steam is updating itself"
  fi
}
# A pause that a stop ends at once (a trap waits for a command in the foreground, but not for `wait`).
steam_web_nap() { sleep "$1" & steam_web_nap_pid=$!; wait "$steam_web_nap_pid" 2>/dev/null; steam_web_nap_pid=""; }
steam_web_give_back() {
  [[ -n "$steam_web_file" ]] || return 0
  chmod "$steam_web_mode" "$steam_web_file" 2>/dev/null
  steam_web_file=""
}
# steam_web_close FILE: closes the browser. 0: it is gone. 1: Steam has it open again. 2: not possible here, and
# steam_web_why says why.
steam_web_close() {
  local file="$STEAM_DIR/$1" mark end
  steam_web_why=""
  if [[ ! -f "$file" || -L "$file" || ! -r "$file" ]]; then steam_web_why="the file of its browser is not where it should be"; return 2; fi
  mark="$(log_mark "$STEAM_WINE_LOG")"
  steam_web_mode="$(stat -c %a "$file")" || { steam_web_why="the rights of its browser's file cannot be read"; return 2; }
  steam_web_file="$file"
  chmod 0 "$file" 2>/dev/null
  # Root may read everything, and some network folders keep no rights: Steam would just start the browser again.
  if [[ -r "$file" ]]; then
    steam_web_give_back
    steam_web_why="the rights of a file cannot be taken away in this Steam folder"
    return 2
  fi
  steam_web_kill main
  end=$((SECONDS + STEAM_WEB_TRY_S))
  until log_since "$STEAM_WINE_LOG" "$mark" | grep -aqF chrome_ipc_client.cpp; do
    ((SECONDS < end)) && steam_running || break
    steam_web_nap 0.2
  done
  # Its other processes end with it; one that hangs would keep its memory.
  if [[ "$(steam_web_count main)" == 0 ]]; then steam_web_kill part; fi
  steam_web_give_back
  end=$((SECONDS + STEAM_WEB_STAYS_S))
  while ((SECONDS < end)); do
    [[ "$(steam_web_count main)" == 0 ]] || return 1
    steam_web_nap 1
  done
  if ! steam_running; then steam_web_why="Steam itself has ended"; return 2; fi
}
# steam_web_keeper GAME_PID GAME_LOG (server.sh, in the background): closes Steam's windows once the save has loaded and
# everything looks as it should, and looks again every minute until the game ends. Whatever is not as expected leaves Steam
# alone, with one line in the log for each reason.
steam_web_keeper() {
  local game_pid="$1" game_log="$2" tries=0 closed="" rest=0 told="|" why pid kind file mains mb rc
  set +e
  trap 'kill "$steam_web_nap_pid" 2>/dev/null; steam_web_give_back; exit 0' TERM INT
  until grep -q '==== Game load completed ====' "$game_log" 2>/dev/null; do
    kill -0 "$game_pid" 2>/dev/null || return 0
    steam_web_nap 5
  done
  while kill -0 "$game_pid" 2>/dev/null; do
    why=""; mains="$(steam_web_count main)"
    if [[ "$mains" == 0 ]]; then
      if [[ -z "$closed" ]]; then why="its browser does not run"; fi
    elif [[ "$mains" != 1 ]]; then why="its browser runs more than once"
    elif [[ -n "$closed" ]]; then
      closed=""; rest=$((SECONDS + STEAM_WEB_REST_S))
      log "Steam: it opened its windows again by itself"
    elif ((tries >= STEAM_WEB_TRIES)); then
      log "Steam: its windows stay open now: it opened them again $tries times"
      return 0
    elif ((SECONDS >= rest)); then
      read -r pid kind file < <(steam_web_list | grep ' main ')
      if (($(ps -o etimes= -p "$pid" 2>/dev/null || echo 0) >= STEAM_WEB_AGE_S)); then
        why="$(steam_web_blocked)"
        if [[ -z "$why" ]]; then
          tries=$((tries + 1)); mb="$(steam_web_mb)"
          steam_web_close "$file"; rc=$?
          case "$rc" in
            0) closed=1
               log "Steam: its windows are closed; they used $(awk -v m="$mb" 'BEGIN { printf "%.1f", m / 1024 }') GB of memory. They come back when Steam starts again." ;;
            1) closed=1 ;;  # the next look says so, and waits before another try
            *) log "Steam: its windows stay as they are: $steam_web_why"; return 0 ;;
          esac
          continue
        fi
      fi
    fi
    if [[ -n "$why" && "$told" != *"|$why|"* ]]; then
      told+="$why|"
      log "Steam: its windows are left alone for now: $why"
    fi
    steam_web_nap "$STEAM_WEB_EVERY_S"
  done
}
# steam_web_end: ends the keeper, before anything else of a stop. 2 s at most: the stop's time is the game's.
steam_web_end() {
  [[ -n "$steam_web_pid" ]] || return 0
  kill "$steam_web_pid" 2>/dev/null || true
  for _ in $(seq 20); do kill -0 "$steam_web_pid" 2>/dev/null || break; sleep 0.1; done
  kill -KILL "$steam_web_pid" 2>/dev/null || true
  steam_web_pid=""
  steam_web_rights
}

start_steam() {
  steam_running && return 0
  wine_crash_quiet
  steam_web_rights
  wine reg add 'HKCU\Software\Valve\Steam\ActiveProcess' /v ActiveUser /t REG_DWORD /d 0 /f >/dev/null 2>&1 || true
  # Steam's autostart entry would make wineboot launch a second, broken copy.
  wine reg delete 'HKCU\Software\Microsoft\Windows\CurrentVersion\Run' /v Steam /f >/dev/null 2>&1 || true
  STEAM_LOG_MARK="$(log_mark "$STEAM_DIR/logs/steamui_login.txt")"
  STEAM_WINE_MARK="$(log_mark "$STEAM_WINE_LOG")"
  log "Starting Steam${*:+ ($*)}"
  (cd "$STEAM_DIR" && exec wine "$(basename "$(steam_exe)")" "$@" >>"$STEAM_WINE_LOG" 2>&1) &
}

# steam_shutdown [WAIT] [ASK]: asks Steam to close itself, so its files are written out properly, and waits up to
# WAIT seconds (default 60) for it to go; after that every Wine process is ended. The request has a time limit of
# its own, ASK seconds (default 30): a call that hangs must not hold up a stop (a trap only runs once the command
# in the foreground has ended).
steam_shutdown() {
  local wait="${1:-60}" ask="${2:-30}"
  steam_running || return 0
  (cd "$STEAM_DIR" && timeout "$ask" wine "$(basename "$(steam_exe)")" -shutdown >/dev/null 2>&1) || true
  for _ in $(seq $(((wait + 1) / 2))); do steam_running || return 0; sleep 2; done
  log "Steam did not close within $wait s; ending it"
  wineserver -k 2>/dev/null || true
}

# steam_wait_ready WAIT: waits until Steam has signed in. Returns 1 when WAIT seconds are over, or when Steam asks for a
# sign-in (steam_needs_login tells which): five checks in a row, so a state it only passes through does not count.
# Seconds in which Steam downloads an update of itself are not counted, for 15 minutes at most: closed in the middle of
# it on a slow line, it would begin anew and never get to the sign-in.
steam_wait_ready() {
  local waited=0 asking=0 updating=0
  while ((waited < $1)); do
    if steam_ready; then return 0; fi
    if steam_account_asked; then steam_account_restart; fi   # another Steam account, asked for on the page
    if steam_needs_login; then ((++asking < 5)) || return 1; else asking=0; fi
    if ((updating < 900)) && steam_downloading_itself; then updating=$((updating + 2)); else waited=$((waited + 2)); fi
    sleep 2
  done
  steam_ready
}
# steam_downloading_itself: Steam is downloading an update of its own client at this moment (it logs the progress several times a second).
steam_downloading_itself() {
  local file="${STEAM_WINE_LOG:-/data/logs/steam-wine.log}"
  (($(date +%s) - $(stat -c %Y "$file" 2>/dev/null || echo 0) < 15)) && grep -q 'Downloading update (' <<<"$(tail -n 5 "$file" 2>/dev/null)"
}
# steam_again ARG ...: closes a Steam that is stuck and starts it once more with the same arguments. Whatever is left in
# Wine after that is ended too: a crashed helper of Steam would be in the way of the new one.
steam_again() {
  steam_shutdown 20 15
  wineserver -k 2>/dev/null || true
  for _ in 1 2 3 4 5; do steam_running || break; sleep 2; done
  steam_set_offline "$(steam_offline_want)"  # Steam forgets it at every start
  start_steam "$@"
}

# --- Another Steam account (bin/dsp-steam, which also explains what is moved where) ---
# The WebUI or `dsp-steam switch` leaves a request in this file and signals server.sh. Whoever waits for Steam looks for it
# (steam_account_asked), closes Steam and starts server.sh again (steam_account_restart); the new run moves the sign-in
# before anything else starts (steam_account_apply), and then the first-run setup shows the sign-in page.
STEAM_REQUEST=/tmp/dsp-steam-request
# Only in server.sh: the steam-login mode has no script to start again, and is told by its arguments instead.
steam_account_asked() { [[ -f "$STEAM_REQUEST" ]] && declare -F restart_self >/dev/null; }
# As a start by hand (DSP_UNATTENDED and DSP_SIGNED_IN_AGAIN empty): somebody is at the page to sign in.
steam_account_restart() {
  # The view of Steam's window goes first, as after a sign-in: a page that has it open would look on while Steam runs with
  # the old account again. The sign-in page opens it again when somebody has to sign in.
  pkill -x x11vnc 2>/dev/null || true
  steam_shutdown
  log "Steam account: starting again to change it"
  save_next_run
  DSP_UNATTENDED="" DSP_SIGNED_IN_AGAIN="" DSP_RESTART=steam SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
    SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "${script_args[@]}"
}
# How far a change is ("waiting": somebody has to sign in), or nothing. See the top of bin/dsp-steam.
steam_account_phase() { [[ ! -d "$WINEPREFIX/.dsp-old-sign-in" ]] || dsp-steam phase; }
# steam_account_apply [switch|keep-old]: at every start, with Steam closed: finishes a change that a stop cut short, and carries
# out the request (or the one named). Wine writes its registry when it ends, so it has to be gone first, or it would
# put the old account's name back.
steam_account_apply() {
  local phase
  [[ -n "${1:-}" || -f "$STEAM_REQUEST" || -d "$WINEPREFIX/.dsp-old-sign-in" ]] || return 0
  [[ -d "$WINEPREFIX" ]] || return 0
  wineserver -k 2>/dev/null || true
  timeout 30 wineserver -w 2>/dev/null || true
  if ! dsp-steam apply "$@"; then
    rm -f "$STEAM_REQUEST"
    # Nothing has moved yet, or everything has: then Steam finds one whole sign-in, or none. Halfway it must not start.
    if ! phase="$(steam_account_phase)" || [[ -n "$phase" && "$phase" != waiting && "$phase" != signed ]]; then
      setup_failed "The change of the Steam account could not be finished. The log says why; often the disk is full. Make room, then start the container again. Nothing is lost."
    fi
    log "WARNING: Steam account: it was not changed (see the line above)"
  fi
}

# hold_then_exit CODE: waits STEAM_FAIL_HOLD seconds (default 300, 0 = none), then exits with CODE, so a restart
# policy does not loop fast. A stop request during the wait ends it at once.
hold_then_exit() {
  local code="$1" hold="${STEAM_FAIL_HOLD:-300}"
  [[ "$hold" =~ ^[0-9]+$ ]] || hold=300
  if ((hold > 0)); then
    sleep "$hold" &
    local pid=$!
    # shellcheck disable=SC2064  # the pid and the code are meant to be filled in now
    trap "kill $pid 2>/dev/null; exit $code" TERM INT
    # Another Steam account may be the way out of this: server.sh then starts again instead of ending. The signal ends the sleep,
    # so one that comes just before the wait below is not missed.
    # shellcheck disable=SC2064
    if declare -F restart_self >/dev/null; then trap "kill $pid 2>/dev/null || true" HUP; fi
    if steam_account_asked; then kill "$pid" 2>/dev/null || true; fi
    wait "$pid" || true
    if steam_account_asked; then steam_account_restart; fi
  fi
  exit "$code"
}
# The server cannot start until somebody signs in to Steam again. Prints one message, closes Steam, waits (see
# hold_then_exit), then exit 78.
steam_login_needed() {
  log "ERROR: $*" >&2
  # Only when the setup page is open (a setup ran at this start): it shows the message too.
  if [[ -n "${SETUP_PAGE_PID:-}" ]]; then login_status failed "$*"; fi
  steam_shutdown
  hold_then_exit 78
}
# The first-run setup cannot go on, or the start (the join password asked for cannot be used). One message (also on the
# setup page), Steam closed, the same wait, exit 1.
setup_failed() {
  log "ERROR: $*" >&2
  login_status failed "$*"
  steam_shutdown
  hold_then_exit 1
}

# --- Game files and version ---
# Steam's own folder for the app, where it downloads to (first-run setup moves the result to /game).
steam_game_dir() { echo "$STEAM_DIR/steamapps/common/Dyson Sphere Program"; }
app_manifest() { echo "$STEAM_DIR/steamapps/appmanifest_${DSP_APP_ID_DEFAULT}.acf"; }
game_present() { [[ -f "${1:-/game}/DSPGAME.exe" ]]; }
# The smallest app record Steam accepts. StateFlags 2 means "update required": a signed-in client that finds
# this at start downloads the app by itself, with no window and no click.
app_manifest_stub() {
  mkdir -p "$STEAM_DIR/steamapps/downloading"
  printf '"AppState"\n{\n\t"appid"\t\t"%s"\n\t"Universe"\t\t"1"\n\t"StateFlags"\t\t"2"\n\t"installdir"\t\t"Dyson Sphere Program"\n}\n' \
    "$DSP_APP_ID_DEFAULT" >"$(app_manifest)"
}
# StateFlags of the app record; 4 = fully installed. Empty when there is no record.
app_state_flags() {
  [[ -f "$(app_manifest)" ]] || return 0
  tr -d '\r' <"$(app_manifest)" | sed -n 's/^[[:space:]]*"StateFlags"[[:space:]]*"\([0-9]*\)".*/\1/p' | head -n 1
}
app_installed() { [[ "$(app_state_flags)" == 4 ]] && game_present "$(steam_game_dir)"; }
# Steam's download log since CONTENT_MARK (a log_mark), lines about our app only.
content_log_app() {
  log_since "$STEAM_DIR/logs/content_log.txt" "${CONTENT_MARK:-0:0}" | tr -d '\r' \
    | grep -F "AppID $DSP_APP_ID_DEFAULT " || true
}
# Steam says in that log that the account does not own the game. Nobody has seen the line with this game yet, so the words are
# a guess from what Steam says elsewhere ("No subscription", "No License"). When it says something else, the download
# just does not begin, and GAME_STALL ends the wait.
steam_not_owned() { content_log_app | grep -qiE 'no licen[sc]e|no subscription|not owned'; }
# game_progress USED_KB: one short text from the totals Steam logged when the download started
# ("update started : download 0/D, ..., stage 0/S") and the space the download folder uses so far.
# Empty until Steam has logged the totals.
game_progress() {
  local used_kb="${1:-0}" dl stage pct
  read -r dl stage <<<"$(game_totals)"
  ((${stage:-0} > 0)) || return 0
  pct=$((used_kb * 1024 * 100 / stage)); ((pct <= 99)) || pct=99
  echo "$pct% of $(bytes_gb "$dl") GB"
}
# game_totals: "D S" from that line: what Steam downloads (packed) and what it becomes on disk, in bytes.
game_totals() {
  content_log_app | sed -n 's|.* update started : download [0-9]*/\([0-9]*\),.* stage [0-9]*/\([0-9]*\).*|\1 \2|p' | tail -n 1
}
# game_speed USED_KB NOW_MS: how fast the game downloads. Steam logs no speed, so it is worked out from how the
# download folder grew over the last 15 seconds, as the packed bytes that came over the line (D/S of what was
# written). Sets SPEED_TEXT (" · 240 Mbps · about 40 s left"; empty until there are two readings). Keeps its readings
# in SPEED_KB and SPEED_MS, so it is called without a subshell. game_speed with no argument forgets them.
SPEED_KB=(); SPEED_MS=(); SPEED_TEXT=""
game_speed() {
  local used="${1:-}" now="${2:-0}" dl stage ms bps left n
  SPEED_TEXT=""
  n=${#SPEED_KB[@]}
  if [[ -z "$used" ]] || ((n > 0 && used < SPEED_KB[n - 1])); then SPEED_KB=(); SPEED_MS=(); fi
  [[ -n "$used" ]] || return 0
  SPEED_KB+=("$used"); SPEED_MS+=("$now")
  while ((${#SPEED_MS[@]} > 2 && now - SPEED_MS[1] >= 15000)); do SPEED_KB=("${SPEED_KB[@]:1}"); SPEED_MS=("${SPEED_MS[@]:1}"); done
  ms=$((now - SPEED_MS[0]))
  read -r dl stage <<<"$(game_totals)"
  ((${stage:-0} > 0 && ms >= 1000)) || return 0
  bps=$(((used - SPEED_KB[0]) * 1024 * 8 * 1000 / ms * (dl / 1000) / (stage / 1000 + 1)))
  SPEED_TEXT=" · $(speed_text "$bps")"
  ((bps > 0)) || return 0
  left=$(((stage - used * 1024) * (dl / 1000) / (stage / 1000 + 1) * 8 / bps))
  if ((left >= 5)); then SPEED_TEXT+=" · about $(left_text "$left") left"; fi
}
# speed_text BITS_PER_SECOND: "2.4 Gbps", "240 Mbps", "7.5 Mbps".
speed_text() { awk -v b="$1" 'BEGIN { m = b / 1e6; if (m >= 999.5) printf "%.1f Gbps", m / 1000; else if (m >= 9.95 || m == 0) printf "%.0f Mbps", m; else printf "%.1f Mbps", m }'; }
# left_text SECONDS: a rough time: "40 s" (in tens), "12 min", "1 h 20 min".
left_text() {
  local s="$1" m
  if ((s < 95)); then s=$(((s + 5) / 10 * 10)); echo "$((s < 10 ? 10 : s)) s"; return; fi
  m=$(((s + 30) / 60))
  if ((m < 60)); then echo "$m min"; else echo "$((m / 60)) h $((m % 60)) min"; fi
}
# bytes_text BYTES: "1.2 GB", "130 MB" or "40 kB", as dsp-backup writes sizes.
bytes_text() { awk -v b="$1" 'BEGIN { if (b >= 1e9) printf "%.1f GB", b / 1e9; else if (b >= 1e6) printf "%.0f MB", b / 1e6; else printf "%.0f kB", b / 1e3 }'; }
# load_text SAVE FILE BYTES: the save that loads now, in words: "golden-lantern (_lastexit_, 130 MB)". FILE is left out
# when it is empty or named like the save, the size when it is not known.
load_text() {
  local name="${1:-$2}" facts=""
  if [[ -n "$2" && "$2" != "$name" ]]; then facts="$2"; fi
  if [[ -n "${3:-}" ]]; then facts+="${facts:+, }$(bytes_text "$3")"; fi
  printf '%s' "$name${facts:+ ($facts)}"
}
# load_refused GAME_LOG PLAYER_LOG: why the game did not take the save it was to load; empty while it still loads or has loaded.
# The program stays up then, without a world, and refuses every player. Read from what the game writes to its own log
# (player.log), never from the time: a huge save takes many minutes. The game logs "Frame 1 Load Complete" when a load
# begins (the first one is the scene behind the menu), then, for a save it does not take, a reason or an error, and "Game loaded.
# Loading total time" without the "GameMain.Begin()" that comes before it in every good load.
load_refused() {
  grep -q 'Starting dedicated server, loading save' "$1" 2>/dev/null || return 0
  if grep -q '==== Game load completed ====' "$1" 2>/dev/null; then return 0; fi
  # 64 MB at most: a game that writes errors without end would keep this busy, and what matters is at the top.
  head -c 67108864 "$2" 2>/dev/null | tr -d '\r' | LC_ALL=C awk '
    /^Frame 1 Load Complete/ { loads++; why = ""; begun = 0; over = 0 }
    /^GameMain\.Begin\(\)/ { begun = 1 }
    /^Game loaded\. Loading total time/ { over = 1 }
    !over && !begun && why == "" && /^(Game save not exist|Invalid game save file|Incomplete game save|Game save is too old|[A-Za-z_.]*Exception:)/ { why = $0 }
    END { if (loads > 1 && over && !begun && why != "") print substr(why, 1, 200) }' || true
}
# load_last WORLD: the seconds the last good load of this save took, from when the game started; empty when that is not known.
LOAD_LAST="${DSP_LOAD_LAST:-/data/.last-load}"
load_last() {
  [[ -n "$1" && -f "$LOAD_LAST" ]] || return 0
  sed -n 's/^{"world":"'"$1"'","seconds":\([0-9]\{1,6\}\)}$/\1/p' "$LOAD_LAST" 2>/dev/null || true
}
bytes_gb() { awk -v b="$1" 'BEGIN { printf "%.1f", b / 1e9 }'; }
# What Steam is doing with the app right now, from the same log: Downloading, Verifying, Committing, ... or empty.
game_phase() {
  content_log_app | sed -n 's/.* App update changed : \(.*\)$/\1/p' | tail -n 1 \
    | awk -F, '{ for (i = NF; i > 0; i--) if ($i != "" && $i != "Running Update" && $i != "Staging") { print $i; exit } }'
}
# game_version DIR: the game's version, the newest entry of its own version list (Updates/Versions.txt,
# lines like "0.10.35.29659,False,2026-12-07"). Empty when the file is missing or has no such line.
game_version() {
  [[ -f "$1/Updates/Versions.txt" ]] || return 0
  tr -d '\r' <"$1/Updates/Versions.txt" | sed -n 's/^[^0-9]*\([0-9]\+\(\.[0-9]\+\)\{3\}\),.*/\1/p' | sort -V | tail -n 1
}
# nebula_version LOCKFILE: the Nebula version of a mod profile, from its profile.lock.
nebula_version() { { sed -n 's/^nebula-NebulaMultiplayerMod-\([0-9][0-9.]*\)$/\1/p' "$1" 2>/dev/null || true; } | head -n 1; }
# made_for STATEFILE NEBULA: the game build that Nebula version was made for, from the mod profile's state.json
# (written by dsp-mods build); empty when it is not known.
made_for() {
  python -c 'import json, sys
try: d = json.load(open(sys.argv[1]))
except Exception: d = {}
print(d.get("needs_game") or "" if d.get("nebula") == sys.argv[2] else "")' "$1" "$2" 2>/dev/null || true
}
# version_line GAME NEBULA [MADE_FOR]: one line for the log. Each Nebula release is made for exactly one game build
# (MADE_FOR, from the profile's state.json). Without it, the image's own tested pair (DSP_NEBULA_PIN + DSP_GAME_PIN)
# is the only guide. Returns 1 when the pair on disk is known not to match.
version_line() {
  local game="${1:-unknown}" nebula="${2:-unknown}" made="${3:-}" npin="${DSP_NEBULA_PIN:-}" gpin="${DSP_GAME_PIN:-}" tested=""
  [[ "$nebula" == "$npin" && "$game" == "$gpin" ]] && tested="; this image was tested with the same pair"
  if [[ -n "$made" ]]; then
    if [[ "$made" == "$game" ]]; then
      echo "Versions: game $game, Nebula $nebula (made for game $made: a matching pair$tested)"
    else
      echo "WARNING: game $game does not match Nebula $nebula, which is made for game $made. Nebula's own check follows in the log; see Updating in the README."
      return 1
    fi
  elif [[ -z "$npin" || -z "$gpin" || "$nebula" != "$npin" ]]; then
    echo "Versions: game $game, Nebula $nebula (not the pair this image was tested with; Nebula's own check follows in the log)"
  elif [[ "$game" == "$gpin" ]]; then
    echo "Versions: game $game, Nebula $nebula (made for game $gpin: a matching pair$tested)"
  else
    echo "WARNING: game $game does not match Nebula $nebula, which is made for game $gpin. Nebula's own check follows in the log; see Updating in the README."
    return 1
  fi
}
# game_adopt SRC DST: moves a complete game folder into DST. The exe goes last, so DST only counts as a game
# (game_present) when everything else has arrived; a move that was cut short is simply run again.
game_adopt() {
  local src="$1" dst="$2" entry name
  [[ -f "$src/DSPGAME.exe" ]] || return 1
  shopt -s nullglob dotglob
  for entry in "$src"/*; do
    name="${entry##*/}"
    [[ "$name" == DSPGAME.exe ]] && continue
    rm -rf "${dst:?}/$name"
    mv "$entry" "$dst/" || { shopt -u nullglob dotglob; return 1; }
  done
  shopt -u nullglob dotglob
  mv "$src/DSPGAME.exe" "$dst/"
}

# --- Worker threads (WORKERS) ---
# How many cpus a list like "0-3,8,10-11" names.
cpu_list_count() {
  local n=0 part lo hi; local -a parts
  IFS=, read -ra parts <<<"${1//[[:space:]]/}"
  for part in "${parts[@]}"; do
    [[ "$part" =~ ^([0-9]+)(-([0-9]+))?$ ]] || continue
    lo=$((10#${BASH_REMATCH[1]})); hi=$((10#${BASH_REMATCH[3]:-$lo}))
    ((hi >= lo)) && ((n += hi - lo + 1))
  done
  echo "$n"
}
# The container's cpu set as a list like "0-3,8-11": cgroup v2, then v1, else the cpus this script may run on.
cpus_set() {
  local root="${DSP_CGROUP_ROOT:-/sys/fs/cgroup}" f set=""
  for f in "$root/cpuset.cpus.effective" "$root/cpuset/cpuset.effective_cpus"; do
    if [[ -r "$f" ]]; then set="$(tr -d '[:space:]' <"$f")"; break; fi
  done
  # Not Cpus_allowed_list in /proc/self/status: it also names cpus that this machine does not have.
  [[ -n "$set" ]] || set="$(python -IS -c 'import os; print(*sorted(os.sched_getaffinity(0)), sep=",")' 2>/dev/null)" || true
  echo "$set"
}
# The cpus the host keeps isolated (isolcpus; Unraid: CPU Isolation), as such a list; usually none. Linux spreads no threads
# over them: whatever is started on one stays there, with all its threads.
cpus_isolated() {
  local list=""
  { list="$(tr -d '[:space:]' <"${DSP_CPU_SYS:-/sys/devices/system/cpu}/isolated")"; } 2>/dev/null || true
  [[ ! "$list" =~ ^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$ ]] || echo "$list"
}
# Cpus this container may use: the smaller of its cpu set and its cpu quota (rounded up). Cgroup v2, then v1.
cpus_allowed() {
  local root="${DSP_CGROUP_ROOT:-/sys/fs/cgroup}" set quota=0 q p
  set="$(cpu_list_count "$(cpus_set)")"
  ((set > 0)) || set="$(nproc)"
  if [[ -r "$root/cpu.max" ]]; then read -r q p <"$root/cpu.max" || true
  elif [[ -r "$root/cpu/cpu.cfs_quota_us" ]]; then q="$(<"$root/cpu/cpu.cfs_quota_us")"; p="$(<"$root/cpu/cpu.cfs_period_us")"
  fi
  if [[ "${q:-}" =~ ^[1-9][0-9]*$ && "${p:-}" =~ ^[1-9][0-9]*$ ]]; then quota=$(((q + p - 1) / p)); fi
  if ((quota > 0 && quota < set)); then echo "$quota"; else echo "$set"; fi
}
# Logical cpus of the host. Wine reports these to the game whatever the container's limits are.
cpus_host() {
  local f="${DSP_CPU_ONLINE:-/sys/devices/system/cpu/online}" n=0
  if [[ -r "$f" ]]; then n="$(cpu_list_count "$(<"$f")")"; fi
  ((n > 0)) || n="$(nproc --all)"
  echo "$n"
}
# cpus_pick WORKERS: for the setting "cpus:LIST" (CPU cores: Manual) the cpus of LIST this container may use, as "0,1,8,9",
# without those the host keeps isolated; cpus_pick WORKERS isolated: only those.
# Nothing when none of them is left, or the list is not one (cpu_list in dsp-backup has the same rules).
cpus_pick() {
  local list="${1#*:}" kind="${2:-}" part i; local -A want=() kinds=(); local -a parts out=()
  [[ ! "$list" =~ [0-9][[:space:]]+[0-9] ]] || return 0
  list="${list//[[:space:]]/}"
  [[ "$list" =~ ^[0-9]{1,4}(-[0-9]{1,4})?(,[0-9]{1,4}(-[0-9]{1,4})?)*$ ]] || return 0
  IFS=, read -ra parts <<<"$list"
  for part in "${parts[@]}"; do
    ((10#${part%-*} <= 10#${part#*-})) || return 0
    for ((i = 10#${part%-*}; i <= 10#${part#*-}; i++)); do want[$i]=1; done
  done
  IFS=, read -ra parts <<<"$(cpus_isolated)"
  for part in "${parts[@]}"; do
    for ((i = 10#${part%-*}; i <= 10#${part#*-}; i++)); do kinds[$i]=isolated; done
  done
  IFS=, read -ra parts <<<"$(cpus_set)"
  for part in "${parts[@]}"; do
    for ((i = 10#${part%-*}; i <= 10#${part#*-}; i++)); do
      if [[ -n "${want[$i]:-}" && "${kinds[$i]:-}" == "$kind" ]]; then out+=("$i"); fi
    done
  done
  (IFS=,; echo "${out[*]}")
}
# cpus_hold CPUS PID (in the background): keeps all Windows programs (their command line names an .exe: the game, Steam, Wine's
# own) and the wineserver on CPUS while the game (PID) runs. The game asks for all cpus for each of its threads when they
# start (SetThreadGroupAffinity), and Wine grants it whatever the process was started with; so do a few threads of Steam's
# (Mesa's shader cache). Not `taskset -a`: it stops at the first thread that ends while it goes through them.
cpus_hold() {
  exec python -IS -c 'import os, re, sys, time
cpus, every, game = {int(n) for n in sys.argv[1].split(",")}, float(sys.argv[2]), sys.argv[3]
proc = sys.argv[4]
windows = re.compile(rb"\.exe\b|^([^\0]*/)?wineserver", re.I)
while os.path.exists(f"{proc}/{game}"):
    for pid in filter(str.isdigit, os.listdir(proc)):
        try:
            with open(f"{proc}/{pid}/cmdline", "rb") as f:
                if pid != game and not windows.search(f.read()):
                    continue
            threads = os.listdir(f"{proc}/{pid}/task")
        except OSError:
            continue  # it has just ended
        for t in threads:
            try:
                os.sched_setaffinity(int(t), cpus)
            except OSError:
                pass  # so has this one
    time.sleep(every)' "$1" "${DSP_CPUS_HOLD_EVERY:-2}" "$2" "${DSP_PROC:-/proc}"
}
# workers_pick WORKERS ALLOWED_CPUS HOST_CPUS: prints the value for the game's "parallel thread count" option
# (0 = the game's own automatic count, 1 = no worker threads, N >= 2 = N workers), or "game" to change nothing.
# Returns 1 for a value it does not know.
#   auto: 3 or more cpus -> cpus minus 1 (the main thread needs one too); 2 cpus -> 2 (the game cannot run
#         exactly one worker); 1 cpu -> 1 (no workers).
#   cpus:LIST: the same rule, ALLOWED_CPUS being how many of LIST can be used (cpus_pick).
#   Never more than host cpus minus 1: the game drops a higher value and goes back to its automatic count.
workers_pick() {
  local want="${1,,}" cpus="$2" host="$3" n max
  case "$want" in
    game) echo game; return 0 ;;
    auto | cpus:*) if ((cpus >= 3)); then n=$((cpus - 1)); elif ((cpus == 2)); then n=2; else n=1; fi ;;
    *) [[ "$want" =~ ^[0-9]{1,3}$ ]] || return 1; n=$((10#$want)) ;;
  esac
  max=$((host > 1 ? host - 1 : 0))
  ((n <= max)) || n="$max"
  echo "$n"
}
# workers_describe VALUE HOST_CPUS: the same value in words, for the log.
workers_describe() {
  case "$1" in
    0) echo "the game's automatic count (host cpus minus 1 = $(($2 > 2 ? $2 - 1 : 0)))" ;;
    1) echo "no worker threads (main thread only)" ;;
    *) echo "$1 worker threads" ;;
  esac
}
# options_set_workers FILE VALUE: writes the thread count into the game's options.xml. The game reads it at every
# start (Gameplay/ParallelFramework/ParallelThreadCount). Returns 1 when the file is missing or is not XML.
options_set_workers() {
  [[ -f "$1" ]] || return 1
  python - "$1" "$2" <<'PY'
import os, sys, xml.etree.ElementTree as ET
path, value = sys.argv[1], sys.argv[2]
try:
    tree = ET.parse(path)
except ET.ParseError:
    sys.exit(1)
root = tree.getroot()
if root.tag != "Options":
    sys.exit(1)
def child(parent, tag):
    node = parent.find(tag)
    return node if node is not None else ET.SubElement(parent, tag)
frame = child(child(root, "Gameplay"), "ParallelFramework")
count = child(frame, "ParallelThreadCount")
# The game stops reading the whole file when this attribute is missing.
if (count.text or "").strip() == value and "enabled" in frame.attrib:
    sys.exit(0)
frame.attrib.setdefault("enabled", "1")
count.text = value
tree.write(path + ".tmp", encoding="unicode")
os.replace(path + ".tmp", path)
PY
}

screenshot() { import -display "$DISPLAY" -window root "$1" 2>/dev/null || true; }

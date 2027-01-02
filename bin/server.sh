#!/usr/bin/env bash
# Start the Nebula headless server.
#   /game   game files (DSPGAME.exe ...); read-only is fine once they are there
#   /mods   mod profile (BepInEx + plugins), copied over the game; /mods/user holds the user's own mods
#   /steam  Wine prefix with a signed-in Steam client
#   /data   this instance: staged game dir, saves, config, logs
#   /seed   optional, read-only: options.xml, Achievement, Property from an install that was started once
# Whatever is missing (Steam sign-in, game, mods) is set up first, with progress in the log and on the setup page:
# see firstrun.sh for that and for SETUP, NEBULA_VERSION and MODS.
# Environment: SAVE (name to load; empty: the newest complete save, see "The save to load" below),
#   NEW_GAME=1 (only when no save exists; NEW_GAME_FORCE=1 to override), SEED_OPTIONS=0 (do not write a starting
#   options.xml), STEAM_ARGS, STEAM_FAIL_HOLD (seconds to wait before exiting when Steam needs a new sign-in,
#   default 300; exit code 78), RESTORE (the name of a backup to restore once, before the game starts).
# Settings (the WebUI's Settings tab; data/settings.json, see dsp-backup's Settings): in mode server the WebUI's
#   values win and an environment variable only seeds a setting's first value (ENV_WINS=on: the variable wins, at
#   every start). settings_load (lib.sh) reads them at
#   each start into DSP_CFG_* shell variables, leaving the environment as it came in (the next seed reads it):
#   EXTRA_ARGS, WORKERS (the CPU cores: auto or cpus:LIST; game or a number from 1.1; see "CPU cores" below),
#   STEAM_OFFLINE (default 1), STEAM_CLOSE_WINDOWS (default off), STEAM_WAIT (seconds, default 180),
#   STOP_WAIT (default 90; read again at the stop),
#   AUTO_UPDATE (update.sh), NEBULA_VERSION and MODS (firstrun.sh). The keeper reads AUTO_UPDATE, UPDATE_CHECK_HOURS,
#   WORLD_LOAD_TIMEOUT_MIN and the backup settings itself; dsp-backup reads TRASH_DAYS. Other modes keep plain
#   environment behavior (the DSP_CFG_* variables are not set there).
# Worlds (dsp-backup world; on in mode server): saves/ holds one folder per world, the Save folder only the running
# one. SAVE names a world id (or a save in the Save folder, as in 1.0) and is applied once per value: later starts,
# update restarts too, carry on from the newest progress. A switch (SIGHUP to this script, from `dsp-backup world
# load` or the keeper) saves and stops the game, then starts this script again, which carries it out before Steam.
#   All of them are described in README.md and docs/how-it-works.md.
# Stop it with a grace period of at least 150 s (docker run --stop-timeout 150), or a save can be cut short:
# STOP_WAIT (90) for the save, then up to 45 s to close the game and Steam (end_game). How far each stop came is kept
# in data/.last-stop.json (stop_record); the next start reads it (dsp-stop judge) and says when play was lost.
# Save and stop (the WebUI, `dsp-stop save`: /tmp/dsp-save-stop and SIGHUP): the same stop, then this script waits with
# the game closed (stopped) until Start server (/tmp/dsp-start and SIGHUP), a save loaded "now", or the container's stop.
#
# Hooks, for an image built on this one: DSP_MODE (set by entrypoint.sh, default server) names a file
# /usr/local/lib/dsp-nebula-server/hooks/<mode>.sh, sourced here when it exists. It may
# change `setup` (auto or off), `update`, `backups` and `worlds` (on or off; on by default in mode server only:
# automatic updates, dsp-backup's keeper with save backups and RESTORE, and the worlds) and `WORKERS_DEFAULT`, and define hook_prepare (called once the instance is staged,
# before Steam starts; it may set its own TERM/INT trap) and hook_run (called once the game process runs; when it
# returns, the server goes on as usual). This image has no hook files.
set -euo pipefail
# A switch request (SIGHUP) may come at any time: noted here, acted on before Steam starts or once the game runs.
restart_for=""
trap 'restart_for=switch' HUP
# Starts this script again (exec), for a switch, an update, a rollback or a new sign-in. HUP is ignored and the pid
# file removed first, so a request that comes in between only stays in its file (the new run reads it at its
# start). `env --default-signal` gives HUP back its default for the new run: bash cannot trap a signal that was
# ignored when it started, so without it every later switch in this container run would be dropped.
restart_self() { trap '' HUP; rm -f /tmp/dsp-server.pid; export JOIN_PASSWORD COMMANDS_PASSWORD; exec env --default-signal=HUP /usr/local/bin/server.sh "$@"; }
script_args=("$@")
# A container can start with HUP ignored (Docker on Unraid hands that on at some starts), and then the trap above did not
# take: every restart, switch, roll back and Save and stop would be lost. So once more, with HUP at its default.
if [[ "$(trap -p HUP)" != *restart_for* && -z "${DSP_HUP_RESET:-}" ]]; then
  DSP_HUP_RESET=1 SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@"
fi
unset DSP_HUP_RESET
# save_next_run: before this script starts again. save-var noted SAVE's save as loaded; when it was not yet, the next run
# loads it, or the newest save would run in its place. Not when another one was asked for, nor when RESTORE was carried out in this
# run: its save goes first, and is the newest one then. Nor once it has loaded, or the play since then would be undone.
save_next_run() {
  if [[ -z "$save_stem" || -n "${restored:-}" || -f /data/.world-request.json ]]; then return 0; fi
  # Before load_started is set, the log is the last start's.
  if [[ -n "${load_started:-}" ]] && game_loaded; then return 0; fi
  rm -f /data/.save-applied
}
# A switch or a restart asked for (SIGHUP) before the game runs: this script starts again, which carries it out.
switch_early() {
  [[ "$restart_for" == switch ]] || return 0
  log "A switch or restart was requested; starting again to carry it out"
  save_next_run
  rm -f /data/.restart-request.json  # done with this; the next run may wait again before `multiplayer apply` drops it
  DSP_UNATTENDED=1 DSP_RESTART=switch SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" SETUP_WEB_PID="${SETUP_WEB_PID:-}" \
    restart_self "${script_args[@]}"
}
# The multiplayer passwords (ENV_WINS=on, see dsp-backup's Multiplayer) are only for the dsp-backup commands run
# through with_passwords and for this script's next run (restart_self): nothing else started from here, Steam, Wine,
# the game and the mods among them, gets them in its environment. (export of a variable that is not set does nothing.)
export -n JOIN_PASSWORD COMMANDS_PASSWORD
with_passwords() { ( export JOIN_PASSWORD COMMANDS_PASSWORD; exec "$@" ); }
# shellcheck source=lib.sh
source /usr/local/bin/lib.sh
# The last run of this script kept to the CPU threads ticked in the WebUI (see "CPU cores" below): all of them again. The
# wineserver too: after an expired Steam sign-in it may still be there, and it would go on for this run's Steam and game.
if [[ -n "${DSP_CPUS_PINNED:-}" ]]; then
  for pid in $$ $(pgrep -x wineserver); do
    taskset -acp "$(cat /sys/devices/system/cpu/online 2>/dev/null || echo 0-1023)" "$pid" >/dev/null 2>&1 || true
  done
  unset DSP_CPUS_PINNED
fi
mode="${DSP_MODE:-server}"
# Only this script's own restarts (below) hand the open setup page on.
[[ -n "${DSP_SIGNED_IN_AGAIN:-}${DSP_RESTART:-}" ]] || { SETUP_PAGE_PID=""; SETUP_WEB_PID=""; }
setup="${SETUP:-auto}"
if [[ "$mode" == server ]]; then update=on; backups=on; worlds=on; else update=off; backups=off; worlds=off; fi
WORKERS_DEFAULT=auto
hooks="/usr/local/lib/dsp-nebula-server/hooks/$mode.sh"
# shellcheck source=/dev/null
if [[ -f "$hooks" ]]; then source "$hooks"; fi
# Backups off for this mode: dsp-backup (and the keeper) read it, whatever the settings say.
if [[ "$backups" == off ]]; then export DSP_BACKUPS_OFF=1; else unset DSP_BACKUPS_OFF; fi

game=/data/game
docs="/data/docs/Dyson Sphere Program"
saves="$docs/Save"
mkdir -p /data/logs "$game" "$saves"
# Requests of the WebUI's Save and stop and Start server (bin/dsp-stop). One left from before this start is not carried
# out: the container was started, or the server restarted for something else at that moment.
save_stop_request=/tmp/dsp-save-stop
start_request=/tmp/dsp-start
if [[ -f "$save_stop_request" && -n "${DSP_RESTART:-}" ]]; then
  log "Stop: Save and stop was not carried out: the server was restarting already. Ask again once it runs."
fi
rm -f "$save_stop_request" "$start_request"
# The same for another Steam account (STEAM_REQUEST, bin/dsp-steam): carried out only by the restart it asked for.
[[ -n "${DSP_RESTART:-}${DSP_SIGNED_IN_AGAIN:-}" ]] || rm -f "$STEAM_REQUEST"

# needs_attention TEXT: no world can be loaded until somebody picks another one. Waits without using the cpu for a
# new request (SIGHUP: this script starts again and carries it out) or a stop; the WebUI shows TEXT meanwhile.
needs_attention() {
  local pid
  log "ERROR: $1"
  log "Saves: waiting. Load another save (WebUI, or \`dsp-backup world load <id> --now\` in the console), or stop the container."
  DSP_NEEDS_ATTENTION="$1"; export DSP_NEEDS_ATTENTION
  login_status needs-attention "$1"
  sleep infinity &
  pid=$!
  # `|| true`: after another signal the sleep is gone already, and a failed kill would end this script (set -e).
  # shellcheck disable=SC2064  # the pid is meant to be filled in now
  trap "kill $pid 2>/dev/null || true; exit 0" TERM INT
  # shellcheck disable=SC2064
  trap "restart_for=switch; kill $pid 2>/dev/null || true" HUP
  # A request that came before this trap (the trap at the top noted it) is not waited past: it would be lost.
  if [[ "${restart_for:-}" == switch ]]; then kill "$pid" 2>/dev/null || true; fi
  wait "$pid" 2>/dev/null || true
  if [[ "${restart_for:-}" == switch ]]; then
    # The wait may have taken hours: step_since starts anew, or the page and the health check count them to this start.
    DSP_NEEDS_ATTENTION=""; login_status_anew server-starting "Getting ready to start"
    DSP_NEEDS_ATTENTION="" DSP_UNATTENDED=1 DSP_RESTART=switch SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
      SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "${script_args[@]}"
  fi
  exit 1
}
# world_apply [--final]: carries out a pending switch (or restore) with the game stopped; see dsp-backup world apply.
# Sets DSP_WORLD (the running world) and DSP_SWITCH_FAILED for status.json and the keeper. --final (the last call
# before the game starts): a world that needed attention when the server stopped still does (no restart loop).
world_apply() {
  local out rc=0
  DSP_SWITCHING=""
  if [[ -f /data/.world-request.json ]]; then
    DSP_SWITCHING="$(json_get to </data/.world-request.json)"; export DSP_SWITCHING
    if [[ "$(json_get action </data/.world-request.json)" == restore ]]; then login_status switching "Restoring the backup"
    else login_status switching "Switching saves${DSP_SWITCHING:+ to $DSP_SWITCHING}"; fi
  fi
  out="$(dsp-backup world apply --json "$@")" || rc=$?
  DSP_SWITCHING=""
  DSP_WORLD="$(json_get active <<<"$out")"
  DSP_SWITCH_FAILED="$(json_get switch_failed <<<"$out")"
  export DSP_WORLD DSP_SWITCHING DSP_SWITCH_FAILED
  if ((rc == 3)); then needs_attention "$(json_get error <<<"$out")"; fi
  # Any other failure with the switch still to be done: the Save folder may be half switched, and the game would start a new one.
  if ((rc != 0)) && [[ -f /data/.world-request.json ]]; then needs_attention "the switch did not finish (exit $rc); the log says why"; fi
}
# Worlds, before anything else and with the game stopped: the folders, 1.0's saves as world main (nothing moves),
# the import folder, a pending switch (finished first: SAVE never replaces it), then SAVE once per value (a world id
# becomes a switch request, carried out at once).
save_stem=""
DSP_WORLD=""
# Settings (mode server): the WebUI's values win; a template variable only seeds the first value (dsp-backup
# settings); with ENV_WINS=on a variable with a value wins instead. They are read once here, before the setup, so the setup, the updates, Steam and the game use what the
# Settings tab says; --started keeps them as this run's, so the WebUI can say which changes wait for a restart.
if [[ "$mode" == server ]]; then
  with_passwords dsp-backup settings seed || log "WARNING: Settings: could not read or write data/settings.json"
  settings_load --started
fi
# The first 1.1 test builds had a PIN variable in the template. It is not read anymore, and the game, Steam and the mods get
# no copy of it.
if [[ -n "${WEBUI_PIN:-}" ]]; then
  log "WebUI: WEBUI_PIN in the template is no longer used; set the PIN in the WebUI (Settings, Access) and remove the variable"
fi
# 1.0 and the first 1.1 builds passed UPS to the game as -ups. Nebula sets it right after the game starts, but the
# game puts it back to 0 (its own 60) while it loads, so on a dedicated server it never held (docs/how-it-works.md,
# Settings, "Ticks per second"). It is not passed anymore; a UPS still set (an old template, Compose) gets this
# one line.
if [[ -n "${UPS:-}" ]]; then
  log "Settings: UPS=$UPS is ignored: Nebula's -ups does not hold on a dedicated server (the game always runs at 60 ticks per second)."
fi
unset WEBUI_PIN
# Another Steam account, or the old one again: with Steam closed and before anything starts it. Somebody is at the page then, so
# what follows is a start by hand, whatever restart carried the request here.
if [[ -f "$STEAM_REQUEST" ]]; then DSP_UNATTENDED=""; DSP_SIGNED_IN_AGAIN=""; fi
steam_account_apply
# A release that matters is out (bin/dsp-notice): said at every start.
if [[ "$mode" == server ]]; then dsp-notice log || true; fi
# What the last stop left behind, before any save moves: whether it was cut off, and how long its exit save took.
if [[ "$mode" == server && -f /data/.last-stop.json ]]; then dsp-stop judge || log "WARNING: Stop: could not read how the last stop ended"; fi
if [[ "$worlds" != off ]]; then
  printf '%s\n' "$$" >/tmp/dsp-server.pid
  dsp-backup world init >/dev/null || log "WARNING: Saves: could not set up the saves folder (see the line above)"
  if [[ -f /data/.world-request.json ]]; then world_apply; fi
  if [[ -z "${SAVE:-}" ]]; then
    rm -f /data/.save-applied
  else
    save_rc=0
    save_stem="$(dsp-backup world save-var "$SAVE")" || save_rc=$?
    ((save_rc != 2)) || die "Not starting: SAVE=$SAVE cannot be loaded (see the line above)"
  fi
  world_apply --final
  # The WebUI has a state to show from here on (the setup or the game's load replace it).
  login_status server-starting "Getting ready to start"
fi

start_display
# One log line, and a note on the setup page, when the folders are on an Unraid user share (slow first start).
# Once per start: this script's own restart after a new sign-in keeps DSP_STORAGE.
[[ -n "${DSP_SIGNED_IN_AGAIN:-}" ]] || storage_check
# shellcheck source=update.sh
source /usr/local/bin/update.sh
# A rollback that was cut short (the field undo) is finished even when SETUP was turned off since: the mods may be back and the
# game not, and an old Nebula does not load with a new game.
if [[ "$setup" == off || "$update" == off ]] && [[ -f "$UPDATE_PENDING" && -n "$(json_get undo <"$UPDATE_PENDING")" ]]; then
  if [[ -w "$GAME_DIR" ]]; then game_swap_recover "$GAME_DIR" "$(steam_game_dir)"; fi
  update_unfinished
fi
if [[ "$setup" != off ]]; then
  # A game update cut short (a stop, a full disk) is finished or undone first, whatever AUTO_UPDATE says now:
  # otherwise the first run would take a half-moved game for a missing one.
  if [[ -w "$GAME_DIR" ]]; then game_swap_recover "$GAME_DIR" "$(steam_game_dir)"; fi
  # shellcheck source=firstrun.sh
  source /usr/local/bin/firstrun.sh
  if [[ "$update" != off ]]; then update_unfinished; fi
  first_run
fi
if [[ "$setup" != off && "$update" != off ]] && updates_on; then
  trap 'log "Stop requested: closing Steam"; steam_shutdown; exit 0' TERM INT
  update_on_start
  trap - TERM INT
  # Also without the page: the health check then counts the 30 minutes of a start from here, not "updating" for good.
  login_status server-starting "Getting ready to start"
  # Asked for while it waited for a Nebula release, maybe for days: at once, before the backups and the mods are looked at.
  switch_early
elif [[ "$setup" == off || "$update" == off || "${mods_rebuilt:-false}" == true ]]; then
  rm -f "$UPDATE_PENDING"
fi
# An update is watched until it has loaded, over every restart. Only when another game or Nebula starts now it is over.
if [[ -f "$UPDATE_PENDING" ]] && ! update_pending_fits; then rm -f "$UPDATE_PENDING"; fi
game_present || die "No game in /game. Start with a writable /game and SETUP left on, and Steam downloads it."
[[ -d /mods/BepInEx/core ]] || die "No mods in /mods. Start with a writable /mods and SETUP left on, and they are downloaded."
init_prefix
[[ -n "$(steam_exe)" ]] || die "Steam is not installed in /steam. Start this container with SETUP left on (the default) and it is installed."
nebula_now="$(nebula_version /mods/profile.lock)"
log "$(version_line "$(game_version /game)" "$nebula_now" "$(made_for /mods/state.json "$nebula_now")" || true)"
# Backups: one line about them, a warning when the kept ones would not fit, and RESTORE (once per name).
restored=""
if [[ "$backups" != off ]]; then
  dsp-backup status || notice_add backup-space
  if [[ -z "${RESTORE:-}" ]]; then
    rm -f /data/.restored
  elif [[ "$(cat /data/.restored 2>/dev/null)" == "$RESTORE" ]]; then
    log "Backups: $RESTORE was restored at an earlier start; it is not restored again. Remove the RESTORE variable when you like."
  elif restored="$(DSP_AT_START=1 dsp-backup restore "$RESTORE")" && [[ -n "$restored" ]]; then
    printf '%s\n' "$RESTORE" >/data/.restored
  else
    restored=""
    log "WARNING: could not restore the backup $RESTORE (see the line above); starting as usual. \`dsp-backup list\` in the container's console lists the backups."
  fi
fi

# The save to load, chosen before Steam starts, so a save that cannot be loaded stops the start at once.
# `dsp-backup pick` reads the headers: an incomplete .dsv (an exit save cut short by a short stop time-out) is
# skipped with a log line, and the newest complete save is loaded by name (not the game's -load-latest, which would
# take the broken file). A SAVE that names an incomplete file stops the start instead of loading another save.
args=(-batchmode -nographics -nebula-server -logFile 'Z:\data\logs\player.log')
loaded_stem=""
if [[ -n "$restored" ]]; then args+=(-load "$restored"); loaded_stem="$restored"
elif [[ -n "$save_stem" ]]; then
  # SAVE named a save in the Save folder that was not loaded before (worlds: once per value, see above).
  args+=(-load "$save_stem"); loaded_stem="$save_stem"
elif [[ -n "${SAVE:-}" && "$worlds" == off ]]; then
  loaded_stem="$(dsp-backup pick "$SAVE")" || die "Not starting: SAVE=$SAVE cannot be loaded (see the line above)"
  args+=(-load "$loaded_stem")
elif [[ "${NEW_GAME:-0}" == 1 ]] && { [[ "${NEW_GAME_FORCE:-0}" == 1 ]] || ! compgen -G "$saves/*.dsv" >/dev/null; }; then
  args+=(-newgame-cfg)
elif compgen -G "$saves/*.dsv" >/dev/null; then
  loaded_stem="$(dsp-backup pick)" || die "Not starting: no save in $saves can be loaded (see the line above)"
  args+=(-load "$loaded_stem")
else log "No save yet: creating a new game from nebulaGameDescSettings.cfg"; args+=(-newgame-cfg)
fi
# After a stop that was cut off, the banner and one log line name the save that loads instead.
if [[ "$mode" == server && -f /data/.stop-state.json ]]; then
  chosen=""
  if [[ -n "$restored" ]]; then chosen=RESTORE; elif [[ -n "$save_stem" ]]; then chosen=SAVE
  elif [[ -z "$loaded_stem" ]] && compgen -G "$saves/*.dsv" >/dev/null; then chosen=NEW; fi  # NEW_GAME_FORCE
  dsp-stop loaded "$loaded_stem" "$chosen" || true
fi
read -ra extra <<<"${DSP_CFG_EXTRA_ARGS-${EXTRA_ARGS:-}}"; args+=("${extra[@]}")

# Stage: links to the read-only game files, real copies of everything that gets written.
find "$game" -maxdepth 1 -xtype l -delete
for entry in /game/*; do
  link="$game/$(basename "$entry")"
  [[ -e "$link" && ! -L "$link" ]] || ln -sfn "$entry" "$link"
done
# Loader and plugins mirror the profile exactly (a mod removed from the profile is removed here);
# config files are only added, never overwritten, so settings edited on the server survive.
rsync -a --exclude profile.lock --exclude '/BepInEx/config/' --exclude '/BepInEx/plugins/' \
      --exclude '/BepInEx/patchers/' --exclude '/BepInEx/core/' \
      --exclude /cache/ --exclude /user/ --exclude /managed.txt --exclude /.build/ --exclude /.previous/ \
      --exclude /state.json /mods/ "$game/"
for d in plugins patchers core; do
  if [[ -d "/mods/BepInEx/$d" ]]; then rsync -a --delete "/mods/BepInEx/$d/" "$game/BepInEx/$d/"; fi
done
if [[ -d /mods/BepInEx/config ]]; then rsync -a --ignore-existing /mods/BepInEx/config/ "$game/BepInEx/config/"; fi
# The user's own mods, added on top at every start (the mirror above has just removed the ones taken away).
if [[ -d /mods/user ]]; then dsp-mods user /mods/user "$game" /mods/profile.lock || log "WARNING: could not add the mods from /mods/user"; fi
# Nebula's settings saved in the WebUI before the first start (Settings > Multiplayer) go into nebula.cfg now, and
# the marks "applies at the next restart" and a pending restart are cleared: this start reads what the WebUI shows.
# With ENV_WINS=on so do the values of JOIN_PASSWORD, PLAYER_COMMANDS, COMMANDS_PASSWORD, AUTO_PAUSE and INVINCIBLE.
# Exit code 3: JOIN_PASSWORD (or its _FILE) asks for a join password and there is none, so the server would be open.
mp_rc=0
with_passwords dsp-backup multiplayer apply || mp_rc=$?
if ((mp_rc == 3)); then
  setup_failed "Not starting: the join password from JOIN_PASSWORD or JOIN_PASSWORD_FILE could not be used, and the server must not run without it. The log says why. Correct it, then start the container again."
elif ((mp_rc != 0)); then
  log "WARNING: Multiplayer: could not apply the settings to nebula.cfg (see the line above)"
fi
rm -f "$game/steam_appid.txt"
# The game looks for Steam's app id next to the exe when Steam did not launch it.
echo "$DSP_APP_ID_DEFAULT" >"$game/steam_appid.txt"

# Own documents folder, so saves and options live in /data and instances never share files.
rm -rf "$game/Configs"; mkdir -p "$game/Configs"
printf 'Z:/data/docs/' >"$game/Configs/path.txt"
# Nebula keeps its player key in the default Windows documents folder, whatever path.txt says: point that here too.
windocs="$WINEPREFIX/drive_c/users/$(id -un)/Documents"
mkdir -p "$windocs"
[[ -L "$windocs/Dyson Sphere Program" ]] || { rmdir "$windocs/Dyson Sphere Program" 2>/dev/null || true; ln -sfn "$docs" "$windocs/Dyson Sphere Program"; }
for item in options.xml Achievement Property; do
  [[ -e "$docs/$item" ]] && continue
  if [[ -e "/seed/$item" ]]; then cp -R "/seed/$item" "$docs/"; fi
done
# Without an options file the game shows a language choice nobody can click and never reaches the menu.
# Only the version number matters; the game fills in every other default and rewrites the file.
if [[ ! -e "$docs/options.xml" && "${SEED_OPTIONS:-1}" == 1 ]]; then
  printf '%s\n' '<Options><CurrentVersion><VersionNumber>6</VersionNumber></CurrentVersion><Gameplay><DataUploadToTheMilkyWay>2</DataUploadToTheMilkyWay></Gameplay><Miscellaneous><Language>1033</Language></Miscellaneous></Options>' >"$docs/options.xml"
fi

# CPU cores and worker threads. The game sizes its worker pool from the HOST's cpu count (minus 1), not from the cpus this
# container may use, which is too many threads for a limited container.
#   auto  cpus this container may use (smaller of cpu set and cpu quota) minus 1; with 2 cpus: 2; with 1 cpu: none
#   cpus:LIST  (the WebUI's Manual) only the cpus of LIST: this script moves onto them, so Steam, Wine, the game and the
#         keeper start there; cpus_hold puts the threads back that ask for all cpus (the game's do). Workers as for auto, of these cpus.
#         Never onto a cpu the host keeps isolated: everything would stay on that one, in the next run too, whatever it may use then.
#   game  (1.1) change nothing: options.xml keeps the value it has (0 there = the game's own count)
#   N     (1.1) 0 = the game's own count, 1 = no worker threads, 2 and up = that many (at most host cpus minus 1)
# The value goes into this instance's options.xml, which the game reads at start.
# A hook may change WORKERS_DEFAULT (see the top of this file).
workers="${DSP_CFG_WORKERS-${WORKERS:-}}"; workers="${workers:-$WORKERS_DEFAULT}"
cpus="$(cpus_allowed)"; host_cpus="$(cpus_host)"
allowed_cpus="$cpus"
pinned=""
if [[ "${workers,,}" == cpus:* ]]; then
  pinned="$(cpus_pick "$workers")"; isolated="$(cpus_pick "$workers" isolated)"
  if [[ -n "$pinned" ]] && taskset -cp "$pinned" $$ >/dev/null 2>&1; then
    export DSP_CPUS_PINNED=1
    picked="$(cpu_list_count "$pinned")"
    log "CPU cores: the game and Steam run on the $picked CPU thread$( ((picked == 1)) || echo s) chosen in the settings ($pinned)"
    if ((picked + $(cpu_list_count "$isolated") < $(cpu_list_count "${workers#*:}"))); then
      log "WARNING: CPU cores: this container may not use all of the chosen ones (${workers#*:}): its CPU pinning leaves some out, or this CPU does not have them"
    fi
    if ((picked < cpus)); then cpus="$picked"; fi
  else
    log "WARNING: CPU cores: this container may use none of the chosen CPU threads (${workers#*:}), so Auto applies. Choose again: Settings > Game > CPU cores (without the WebUI: WORKERS)"
    pinned=""; workers=auto
  fi
  if [[ -n "$isolated" ]]; then log "WARNING: CPU cores: isolated on the host, so left out: $isolated (Unraid: Settings > CPU Pinning > CPU Isolation)"; fi
fi
threads="$(workers_pick "$workers" "$cpus" "$host_cpus")" || die "WORKERS must be auto or a list of CPU threads such as cpus:0-3,8-11 (or game, or a number from 0 to 999), not '$workers'"
if [[ "$threads" == game ]]; then
  log "Workers: left to the game (worker threads: game; this container may use $allowed_cpus of $host_cpus host cpus)"
elif options_set_workers "$docs/options.xml" "$threads"; then
  log "Workers: $(workers_describe "$threads" "$host_cpus") (worker threads: $workers; this container may use $allowed_cpus of $host_cpus host cpus)"
else
  log "Workers: not set, there is no readable options.xml yet; the game uses its own count"
fi

# From here on Steam may run: a stop closes it properly. The traps further down replace this one once the game runs;
# a hook_prepare may replace it with its own.
trap 'log "Stop requested: closing Steam"; steam_shutdown 30 15; exit 0' TERM INT
if declare -F hook_prepare >/dev/null; then hook_prepare; fi

# A switch asked for while this start was getting ready: start again at once, which carries it out.
switch_early
# Offline mode and the wait for Steam: the settings (DSP_CFG_*, see the top), else the environment. steam_ready
# (lib.sh) reads the same value.
steam_offline="$(steam_offline_want)"
steam_wait="${DSP_CFG_STEAM_WAIT-${STEAM_WAIT:-180}}"
[[ "$steam_wait" =~ ^[0-9]{1,5}$ ]] || steam_wait=180
[[ -f "$STEAM_DIR/config/loginusers.vdf" ]] || steam_login_needed "Nobody has signed in to Steam yet. Start this container with SETUP left on (the default) and sign in on its setup page."
steam_set_offline "$steam_offline"
# Plain -silent only: the usual memory-saving switches saved nothing under Wine and broke the game's Steam check.
read -ra steam_args <<<"${STEAM_ARGS:--silent}"
login_status server-starting "Starting Steam"
start_steam "${steam_args[@]}"
log "Waiting for Steam ($([[ $steam_offline == 1 ]] && echo offline || echo online) mode)"
# Steam sometimes hangs at a start: after an update of itself, or when a helper of it crashed. The saved sign-in is fine
# then, and a second start gets through. Only once, and not when Steam asks for a sign-in: that needs a person.
if ! steam_wait_ready "$steam_wait" && ! steam_needs_login; then
  log "Steam did not finish signing in within $steam_wait s and does not ask for a sign-in either; closing it and starting it once more"
  # The time of the health check begins anew, or the second wait would be taken from the load of the save.
  login_status_anew server-starting "Starting Steam once more"
  steam_again "${steam_args[@]}"
  steam_wait_ready "$steam_wait" || true
fi
if ! steam_ready; then
  if steam_needs_login; then
    if [[ "$setup" != off && -z "${DSP_SIGNED_IN_AGAIN:-}" ]]; then
      # Back to the setup, once: it shows the sign-in page, then the server starts as usual.
      log "The saved Steam sign-in has expired."
      steam_shutdown
      : >"$SIGN_IN_MARK"
      save_next_run
      # The setup page, when it is open, stays open across the restart of this script (same process).
      DSP_SIGNED_IN_AGAIN=1 SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@"
    fi
    steam_login_needed "The saved Steam sign-in has expired. Start this container again with SETUP left on (the default) and sign in on its setup page."
  fi
  steam_login_needed "Steam did not finish signing in, twice, within $steam_wait s each time. Restart the container to try again. If that does not help, the saved sign-in may have expired. Details: /data/logs/steam-wine.log"
fi
sleep 5  # the login state flips slightly before Steam answers games

cd "$game"
export SteamAppId="$DSP_APP_ID_DEFAULT" SteamGameId="$DSP_APP_ID_DEFAULT"
export WINEDLLOVERRIDES="winhttp=n,b;mscoree,mshtml="
# The mod loader's log is emptied before the game starts (the mod loader writes it anew at every start anyway), so
# neither the output nor the setup page sees the last start's lines, and nothing the game writes is cut.
: >"$game/BepInEx/LogOutput.log"
# The game's own log as well: load_watch must not read the last start's.
: >/data/logs/player.log
# What loads now, for the log and the page. The keeper logs the other end ("is loaded", dsp-backup step_loaded).
if [[ -n "$loaded_stem" ]]; then
  size="$(stat -c %s "$saves/$loaded_stem.dsv" 2>/dev/null)" || size=""
  log "Saves: loading $(load_text "$DSP_WORLD" "$loaded_stem" "$size")..."
  loading="Loading the save $(load_text "${DSP_WORLD:-$loaded_stem}" "" "$size")"
else
  log "Saves: creating the new game${DSP_WORLD:+ $DSP_WORLD}..."
  loading="Creating the new game${DSP_WORLD:+ $DSP_WORLD}"
fi
load_started="$(date +%s)"
# Also without the setup page: the WebUI shows it, and the health check gives the load its 30 minutes from here (anew, or
# they would count from the start of Steam).
login_status_anew server-loading "$loading"
log "wine DSPGAME.exe ${args[*]}"
wine DSPGAME.exe "${args[@]}" >>/data/logs/game-wine.log 2>&1 &
game_pid=$!
hold_pid=""
if [[ -n "$pinned" ]]; then cpus_hold "$pinned" "$game_pid" & hold_pid=$!; fi
# Steam's windows, closed once the save has loaded (the setting, off by default; lib.sh says how).
if steam_close_windows_want; then steam_web_keeper "$game_pid" "$game/BepInEx/LogOutput.log" & steam_web_pid=$!; fi

# Show the mod loader's log on the container's output. Nebula writes the whole request of each player who joins, and its
# Authorization line holds the join password, only encoded: people copy this output into public questions. Written this way,
# and not with a pipe, tail_pid is the tail; sed ends with it.
tail -n +1 -F "$game/BepInEx/LogOutput.log" 2>/dev/null > >(LC_ALL=C sed -u 's/\(authorization:\).*/\1 (removed)/I') &
tail_pid=$!
# The setup page, when a setup ran at this start, follows the load and closes once the game is loaded.
follow_pid=""
if [[ -n "${SETUP_PAGE_PID:-}" ]] && declare -F setup_page_follow >/dev/null; then
  login_status server-loading "$loading"
  setup_page_follow "$game_pid" "$game/BepInEx/LogOutput.log" "$loading" &
  follow_pid=$!
fi
# shellcheck disable=SC2329  # called from end_game and the stop trap
follow_end() {
  if [[ -n "$follow_pid" ]] && kill -0 "$follow_pid" 2>/dev/null; then kill "$follow_pid" 2>/dev/null || true; setup_page_stop; fi
  follow_pid=""
}
# SIGUSR1 from the keeper: an update is ready and nobody is connected. SIGUSR2 from the update watch: the new
# Nebula does not load. SIGHUP (trapped at the top): a switch of worlds.
trap 'restart_for=update' USR1
trap 'restart_for=rollback' USR2
# The first load after an update is watched (update.sh): a Nebula that does not load is rolled back.
watch_pid=""
if [[ -f "$UPDATE_PENDING" ]]; then
  update_watch "$game_pid" "$game/BepInEx/LogOutput.log" "$$" &
  watch_pid=$!
fi
# game_loaded: the game of this start has loaded its save (its log is emptied before it starts).
# Up here, because load_watch runs in the background and knows only what is defined when it begins.
game_loaded() { grep -q '==== Game load completed ====' "$game/BepInEx/LogOutput.log" 2>/dev/null; }
# load_watch: runs beside the game until the save has loaded. Notes how long that took (update_hung compares with it). A save the
# game refused (load_refused, seen the same for 30 seconds) ends the game: it would stay up without a world, and this
# script goes on below as with every game that ended before it had loaded.
load_refused_file=/tmp/dsp-load-refused
rm -f "$load_refused_file"
load_watch() {
  local why seen=0
  while kill -0 "$game_pid" 2>/dev/null; do
    if game_loaded; then
      if [[ -n "$DSP_WORLD" ]]; then
        printf '{"world":"%s","seconds":%s}\n' "$DSP_WORLD" "$(($(date +%s) - load_started))" >"$LOAD_LAST.tmp" && mv -f "$LOAD_LAST.tmp" "$LOAD_LAST" || true
      fi
      return 0
    fi
    why="$(load_refused "$game/BepInEx/LogOutput.log" /data/logs/player.log)"
    if [[ -n "$why" ]]; then seen=$((seen + 1)); else seen=0; fi
    if ((seen > 6)); then
      log "Saves: ERROR: the game did not take the save ($why). It runs without a world now; ending it"
      printf '%s\n' "$why" >"$load_refused_file"
      kill -TERM "$game_pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$game_pid" 2>/dev/null || return 0; sleep 1; done
      kill -KILL "$game_pid" 2>/dev/null || true
      return 0
    fi
    sleep 5
  done
}
load_watch_pid=""
if [[ "$worlds" != off && -n "$loaded_stem" ]]; then load_watch & load_watch_pid=$!; fi
# The keeper (dsp-backup): backups while the game runs, the update check, the restart for an update. It is ended
# first at every stop, so the stop's time is the game's.
keeper_pid=""
# Updates while running: allowed in this mode with the setup on (the keeper then follows the settings' Automatic
# updates live, so turning them on in the WebUI needs no restart), else DSP_UPDATES_OFF=1.
keeper_auto=off
if [[ "$setup" != off && "$update" != off ]] && declare -F mods_spec >/dev/null; then
  if [[ "$mode" == server ]] || updates_on; then keeper_auto=on; fi
fi
if [[ "$backups" != off || "$keeper_auto" == on || "$worlds" != off ]]; then
  # Its backup and update settings come from dsp-backup's settings (re-read when the WebUI changes them);
  # DSP_BACKUPS_OFF (above) turns backups off for a mode without them, DSP_UPDATES_OFF the update check.
  DSP_SERVER_PID=$$ DSP_GAME_LOG="$game/BepInEx/LogOutput.log" DSP_LOADED_SAVE="$loaded_stem" \
    DSP_LOAD_STARTED="$load_started" \
    DSP_UPDATES_OFF="$([[ "$keeper_auto" == on ]] && echo 0 || echo 1)" \
    DSP_UPDATE_SPEC="$(if [[ "$keeper_auto" == on ]]; then mods_spec; fi)" \
    DSP_SAVES="$saves" dsp-backup keeper &
  keeper_pid=$!
fi
# shellcheck disable=SC2329  # called from end_game and the stop trap
keeper_end() {
  steam_web_end
  if [[ -n "$keeper_pid" ]]; then kill "$keeper_pid" 2>/dev/null || true; wait "$keeper_pid" 2>/dev/null || true; fi
  if [[ -n "$watch_pid" ]]; then kill "$watch_pid" 2>/dev/null || true; fi
  if [[ -n "$load_watch_pid" ]]; then kill "$load_watch_pid" 2>/dev/null || true; fi
  keeper_pid=""; watch_pid=""; load_watch_pid=""
}

# How far a stop came, in data/.last-stop.json (mode server only; the format is at the top of bin/dsp-stop): one small
# file, written beside and renamed, so a kill at any moment leaves a whole one. No sync: a kill does not lose what was
# written, and the stop's time is the game's.
#   stop_begin BY   the moment the stop was asked for (container, webui, switch, restore, restart, update), before
#                   anything else is done for it. Nothing is written when there is nothing to save: the save has not
#                   loaded, or the game had ended by itself.
#   stop_record STAGE   saving, saved, wait-over (Stop wait ran out) or failed (the game ended first).
stop_by=""          # who asked; set while a stop is under way
stop_docker=""      # a stop of the container was asked for
stop_requested=""
stop_stage=""       # the last stage written
stop_wait=""
# shellcheck disable=SC2329  # called from the stop trap and save_and_stop
stop_begin() {
  stop_by="$1"
  stop_requested="${EPOCHREALTIME/,/.}"; stop_stage=""; stop_wait=""
  if game_loaded && { [[ "$1" == webui ]] || kill -0 "$game_pid" 2>/dev/null; }; then stop_record saving; fi
}
# shellcheck disable=SC2329  # called from stop_begin and save_and_stop
stop_record() {
  local file=/data/.last-stop.json saved=""
  stop_stage="$1"
  [[ "$mode" == server ]] || return 0
  if [[ "$1" == saved ]]; then saved="$(stat -c ',"saved":%.3Y,"size":%s' "$saves/_lastexit_.dsv" 2>/dev/null)" || saved=""; fi
  { printf '{"v":1,"by":"%s","docker":%s,"requested":%s,"started":%s,"wait":%s,"stage":"%s"%s}\n' "$stop_by" \
      "$([[ -n "$stop_docker" ]] && echo true || echo false)" "$stop_requested" "${load_started:-0}" "${stop_wait:-null}" \
      "$1" "$saved" >"$file.tmp" && mv -f "$file.tmp" "$file"; } 2>/dev/null || true
}
# exit_save_whole MARKER: both files of the exit save are newer than MARKER, and the .dsv is whole.
# shellcheck disable=SC2329  # called from save_and_stop
exit_save_whole() {
  local dsv="$saves/_lastexit_.dsv"
  [[ "$dsv" -nt "$1" && "$saves/_lastexit_.server" -nt "$1" ]] && dsv_whole "$dsv"
}
# dsv_whole FILE: the length the game writes into the header last (offset 6) is the file's size (read_header in dsp-backup).
# shellcheck disable=SC2329  # called from exit_save_whole and autosave_now
dsv_whole() {
  local size length
  size="$(stat -c %s "$1" 2>/dev/null)" || return 1
  length="$(od -An -t u8 -j 6 -N 8 --endian=little "$1" 2>/dev/null)" || return 1
  [[ "$size" -gt 0 && "${length//[[:space:]]/}" == "$size" ]]
}
# An exit save must never run beside an autosave: BulletTime (a mod Nebula needs) writes autosaves in the background and does not
# hold back another save, and the game copies its buildings through one buffer (UnsafeIO.buf). Both files then come out
# with wrong buildings, whole by their size and without any error. So every stop waits for the autosave first.
# autosave_now: one is being written: its temporary files were changed in the last 20 s (older ones are left from a kill, or it is
# stuck and writes no more), or, after an error in the game, _autosave_errored.dsv is written over in place. From the files,
# not from the log: "Background Autosave start" and "end" get there up to 2 s late.
AUTOSAVE_QUIET_S=20
# shellcheck disable=SC2329  # called from autosave_wait
autosave_now() {
  local f now changed
  now="$(date +%s)"
  for f in "$saves"/_autosave_tmp.* "$saves/_autosave_errored.dsv"; do
    changed="$(stat -c %Y "$f" 2>/dev/null)" || continue
    ((now - changed < AUTOSAVE_QUIET_S && changed - now < AUTOSAVE_QUIET_S)) || continue
    if [[ "$f" == */_autosave_errored.dsv ]] && dsv_whole "$f"; then continue; fi
    return 0
  done
  return 1
}
# autosave_wait: until no autosave is being written; the seconds it took are in autosave_waited. A container stop has Docker's
# time-out over it, so it gives up 15 s before Stop wait is over; any other stop after 5 minutes. 1: it gave up.
# shellcheck disable=SC2329  # called from save_and_stop
autosave_wait() {
  local begun=$SECONDS limit said=""
  autosave_waited=0
  while kill -0 "$game_pid" 2>/dev/null; do
    # Looked at twice: the game makes the file a moment after an autosave has begun.
    if ! autosave_now; then sleep 0.5; autosave_now || break; fi
    limit=300
    if [[ -n "$stop_docker" ]]; then limit=$((stop_wait > 20 ? stop_wait - 15 : 5)); fi
    if [[ -z "$said" ]]; then said=1; log "Saves: an autosave is being written; the exit save waits until it is done"; fi
    autosave_waited=$((SECONDS - begun))
    ((autosave_waited < limit)) || return 1
    sleep 1
  done
  autosave_waited=$((SECONDS - begun))
  if [[ -n "$said" ]] && kill -0 "$game_pid" 2>/dev/null; then log "Saves: the autosave is done after $autosave_waited s"; fi
}
# Stop: Nebula saves to _lastexit_ on Ctrl+C, which Wine delivers for SIGINT. Wine can then hang in its
# console handler, so wait until both save files are newer than the stop request, whole, and no longer changing.
# Returns 0 when the exit save is whole.
# save_and_stop [WHY]: WHY ("before the switch to x") is for the log line. A game that had not loaded its save yet has
# nothing to save: it is asked to stop the same way, but the log says so, and it is not a failed save (0).
# A stop of the container that comes while this runs does not start it again (see stop).
# shellcheck disable=SC2329  # called from the traps below and from hooks
save_and_stop() {
  local marker=/data/.stop-request prev="" stable=0 sig loaded="" left
  if [[ -z "$stop_by" ]]; then stop_docker=1; stop_begin container; fi
  if game_loaded; then
    loaded=1
    log "Saves: saving ${DSP_WORLD:-the save} ${1:-before the stop}..."
    if [[ "$stop_by" == webui ]]; then log "Stop requested: asking the game to save"
    else log "Stop requested: asking the server to save and exit"; fi
  else
    log "Saves: ${DSP_WORLD:-the save} had not finished loading; nothing to save"
    log "Stop requested: asking the server to exit"
  fi
  stop_wait="$(stop_wait_now)"; stop_wait=$((10#$stop_wait)); left=$stop_wait
  # The game writes _lastexit_ over in place: a complete one is renamed to _lastexit_prev first (no copy, no time),
  # so a save cut short here cannot take the last good exit save with it. The next start skips an incomplete one.
  # Before the wait for an autosave: nothing slow may come between its last look and the exit save.
  dsp-backup keep-exit || true
  if [[ -n "$loaded" ]]; then
    if ! autosave_wait; then
      # No exit save rather than a broken one. The autosave itself, when it still ends in time, is as good as one.
      while ((autosave_waited < stop_wait)) && kill -0 "$game_pid" 2>/dev/null && autosave_now; do sleep 1; autosave_waited=$((autosave_waited + 1)); done
      log "WARNING: Stop: an autosave took too long ($autosave_waited s) for an exit save after it, and one beside it would come out broken. The server closes without an exit save; the newest complete save loads next time."
      if [[ "$stop_stage" == saving ]]; then stop_record wait-over; fi
      end_game
      return 1
    fi
    if [[ -n "$stop_docker" ]]; then left=$((stop_wait - autosave_waited)); ((left >= 15)) || left=$((stop_wait < 15 ? stop_wait : 15)); fi
  fi
  : >"$marker"
  kill -INT "$game_pid" 2>/dev/null || true
  for _ in $(seq "$left"); do
    kill -0 "$game_pid" 2>/dev/null || break
    if exit_save_whole "$marker"; then
      # Noted at once: from here on a kill (while the game or Steam closes) loses nothing.
      if [[ "$stop_stage" == saving ]]; then stop_record saved; fi
      sig="$(stat -c '%s:%Y' "$saves/_lastexit_.dsv" "$saves/_lastexit_.server" | tr '\n' '|')"
      if [[ "$sig" == "$prev" ]]; then ((++stable)); else stable=0; prev="$sig"; fi
      if ((stable >= 2)); then log "Shutdown save is complete"; break; fi
    fi
    sleep 1
  done
  if [[ "$stop_stage" == saving ]]; then
    if exit_save_whole "$marker"; then stop_record saved
    elif kill -0 "$game_pid" 2>/dev/null; then stop_record wait-over; log "Stop: Stop wait ($stop_wait s) ran out before the save was finished"
    else stop_record failed; fi
  fi
  end_game
  # The game may still have finished it while it was asked to close.
  if [[ "$stop_stage" == wait-over ]] && exit_save_whole "$marker"; then stop_record saved; fi
  # An autosave that began in the very moment of the request cannot be held back; then at least it is said.
  if [[ "$saves/_autosave_tmp.dsv" -nt "$marker" || "$saves/_autosave_0.dsv" -nt "$marker" ]]; then
    log "WARNING: Stop: an autosave began at the same moment as the exit save, so both may have wrong buildings. If something looks wrong after the next start, roll back to the last backup (WebUI, Backups)."
  fi
  [[ -z "$loaded" ]] || exit_save_whole "$marker"
}
# steam_refused: the game of this start wrote that Steam's check failed (its own words, in the log Unity keeps for it).
steam_refused() {
  local file=/data/logs/player.log
  (($(stat -c %Y "$file" 2>/dev/null || echo 0) >= ${load_started:-0})) && grep -qsF 'SteamAPI_Init() failed' "$file"
}
# stop_saving WHY: the page's text for the save of a stop.
stop_saving() { if game_loaded; then echo "Saving $1"; else echo "Stopping the load"; fi; }
# stop_wait_now: seconds to wait for the exit save. Read at the stop, so a change in the WebUI (Settings > Advanced)
# needs no restart; the value read at the start (or the environment) when the settings cannot be read in 5 s.
stop_wait_now() {
  local w=""
  if [[ "$mode" == server ]]; then w="$(timeout 5 dsp-backup settings get stop_wait 2>/dev/null)" || w=""; fi
  [[ "$w" =~ ^[0-9]{1,5}$ ]] || w="${DSP_CFG_STOP_WAIT-${STOP_WAIT:-90}}"
  [[ "$w" =~ ^[0-9]{1,5}$ ]] || w=90
  echo "$w"
}
# During a stop that starts the server again (switch, restart, update, rollback) the page shows what happens now:
# stop_state is the state it is shown under, stop_step TEXT the step. Empty: the container stops, status.json stays.
stop_state=""
stop_step() { if [[ -n "$stop_state" ]]; then login_status "$stop_state" "$1"; fi; }
# Ends the game, then closes Steam properly (its saved sign-in), then ends whatever Wine still runs. With STOP_WAIT
# at 90 the whole stop stays under 150 s: 90 (save) + 10 (game) + 15 (ask Steam) + 20 (Steam closing).
end_game() {
  keeper_end
  follow_end
  if kill -0 "$game_pid" 2>/dev/null; then log "Closing the game..."; stop_step "Closing the game"; fi
  kill -TERM "$game_pid" 2>/dev/null || true
  for _ in $(seq 10); do kill -0 "$game_pid" 2>/dev/null || break; sleep 1; done
  if steam_running; then log "Closing Steam..."; stop_step "Closing Steam"; fi
  steam_shutdown 20 15
  wineserver -k 2>/dev/null || true
  kill "$tail_pid" 2>/dev/null || true
  if [[ -n "$hold_pid" ]]; then kill "$hold_pid" 2>/dev/null || true; fi
}

# The game has loaded with a new Steam account: the old sign-in is not needed anymore and is deleted. Not before: an account
# that does not own the game signs in just as well, and then "Keep the old account" is the way back.
if [[ "$(steam_account_phase)" == signed ]]; then
  ( until game_loaded; do kill -0 "$game_pid" 2>/dev/null || exit 0; sleep 2; done; dsp-steam loaded ) &
fi

if declare -F hook_run >/dev/null; then hook_run; fi

# The container's stop. While a save is under way already (a second stop, or one that comes during Save and stop, a
# restart or a switch), that one goes on to its end, Steam closed properly too, and then the container ends (stop_end).
# shellcheck disable=SC2329  # called from the trap
stop() {
  stop_docker=1
  if [[ -n "$stop_by" ]]; then
    log "Stop requested: the server is saving and closing already"
    if [[ -n "$stop_stage" ]]; then stop_record "$stop_stage"; fi
    return 0
  fi
  stop_begin container
  keeper_end; follow_end; save_and_stop || true
  exit 0
}
# stop_end: after the save of Save and stop, a restart or a switch. Ends the container when its stop came meanwhile; one
# that comes from here on (just before the script starts again) ends it too, so the trap goes first.
stop_end() { trap 'log "Stop requested: not starting again"; exit 0' TERM INT; if [[ -n "$stop_docker" ]]; then log "Stop requested: not starting again"; exit 0; fi; }
trap stop TERM INT

# stopped TEXT: the end of Save and stop. The game and Steam are closed; the container stays, without using the cpu,
# until Start server, a save loaded "now" or another Steam account (then this script starts again), or a stop of the container (it ends at
# once, exit code 0; also when that came during the save: stop_end). Any other signal changes nothing. Nothing of it is
# kept: a restarted container starts the server.
stopped() {
  local pid
  stop_end
  login_status stopped "$1"
  log "Stop: $1. The container and the WebUI stay up: press Start server there, or stop the container now or later."
  while :; do
    sleep infinity &
    pid=$!
    # Every signal ends this sleep, so one that comes before the wait below is not missed. None is ignored: an ignored
    # signal stays ignored in the run after Start server (see restart_self). `|| true`: see needs_attention.
    # shellcheck disable=SC2064  # the pid is meant to be filled in now
    trap "kill $pid 2>/dev/null || true; log 'Stop requested: the server had stopped already'; exit 0" TERM INT
    # shellcheck disable=SC2064
    trap "kill $pid 2>/dev/null || true" HUP USR1 USR2
    if [[ -f "$start_request" ]] || { [[ -f /data/.world-request.json ]] && [[ "$(json_get when </data/.world-request.json)" == now ]]; } || steam_account_asked; then
      kill "$pid" 2>/dev/null || true
      return 0
    fi
    wait "$pid" 2>/dev/null || true
  done
}

# rollback_restart: the first load after an update failed. Back to the previous game and mods, then this script
# once more (a second failure ends as usual).
# shellcheck disable=SC2329  # called below
rollback_restart() {
  local msg
  msg="$(update_rollback "${rollback_why:-}")" || return 0
  log "$msg"
  # The page, when it was open for the update, shows what happened while the previous pair starts.
  if [[ -n "$page_was_open" ]] && declare -F setup_page_start >/dev/null; then setup_page_start; login_status rolled-back "$msg"; fi
  [[ -z "${DSP_ROLLED_BACK:-}" ]] || return 0
  save_next_run
  DSP_ROLLED_BACK=1 DSP_UNATTENDED=1 DSP_RESTART=rollback SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@"
}

page_was_open="${SETUP_PAGE_PID:-}"
rc=0
while [[ -z "$restart_for" ]]; do
  rc=0; wait "$game_pid" || rc=$?
  [[ -z "$restart_for" ]] || break
  kill -0 "$game_pid" 2>/dev/null || break
done
# Save and stop wins over an update or a switch that is waiting: both are carried out at the next start. Kept in its own
# variable: a HUP that comes right now sets restart_for again, and Save and stop would become a restart.
next_step="$restart_for"
if [[ -n "$next_step" && "$next_step" != rollback && -f "$save_stop_request" ]]; then
  next_step=save-stop
  rm -f "$STEAM_REQUEST"     # pressed in the same moment: it would start the server right after the stop
elif [[ -n "$next_step" && "$next_step" != rollback ]] && steam_account_asked; then next_step=steam-account; fi
case "$next_step" in
  save-stop)
    stop_begin webui
    # A Start server from before this stop (pressed twice at the last start) must not undo it.
    rm -f "$save_stop_request" "$start_request"
    stop_state=stopping; login_status_anew "$stop_state" "$(stop_saving "before the stop")"
    keeper_end
    if save_and_stop; then stop_text="Saved and stopped"; else stop_text="Stopped, but the game was not saved"; fi
    stopped "$stop_text"
    save_next_run     # only now: another save may have been picked while it was stopped, and that one goes first
    log "Starting the server again"
    # As a start of the container: somebody is at the page (a Steam sign-in may ask), and step_since starts anew.
    login_status_anew server-starting "Getting ready to start"
    DSP_UNATTENDED="" DSP_SIGNED_IN_AGAIN="" DSP_RESTART=start DSP_ROLLED_BACK="" SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
      SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@" ;;
  steam-account)
    # Another Steam account (or the old one again): the usual stop with its exit save, then this script again, which moves
    # the sign-in and shows the sign-in page. A switch or an update that waits is carried out by that start too.
    stop_begin restart
    keeper_end
    stop_state=server-starting; login_status_anew "$stop_state" "$(stop_saving "before the Steam account changes")"
    save_and_stop "before the Steam account changes" || log "WARNING: the save before the restart did not complete"
    stop_end
    DSP_ROLLED_BACK="" steam_account_restart ;;
  update)
    stop_begin update
    keeper_end
    stop_state=server-starting; login_status_anew "$stop_state" "$(stop_saving "before the update")"
    save_and_stop "before the update" || log "WARNING: the save before the restart did not complete"
    stop_end
    log "Restarting the server to apply the update"
    save_next_run
    DSP_UNATTENDED=1 DSP_RESTART=update DSP_ROLLED_BACK="" SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
      SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@" ;;
  switch)
    # A switch of worlds (or a restore over the running one): the usual stop with its exit save, then this script
    # again, which files this world away and moves the next one in before Steam starts (world_apply). With no
    # switch request it is a plain restart (the WebUI's restart for new settings, data/.restart-request.json).
    if [[ ! -f /data/.world-request.json ]]; then stop_begin restart
    elif [[ "$(json_get action </data/.world-request.json)" == restore ]]; then stop_begin restore
    else stop_begin switch; fi
    keeper_end
    DSP_SWITCHING=""
    if [[ -f /data/.world-request.json ]]; then DSP_SWITCHING="$(json_get to </data/.world-request.json)"; fi
    export DSP_SWITCHING
    if [[ ! -f /data/.world-request.json ]]; then
      stop_state=server-starting; login_status_anew "$stop_state" "$(stop_saving "before the restart")"
      save_and_stop "before the restart" || log "WARNING: the save before the restart did not complete"
      stop_end
      log "Restarting the server for the new settings"
      save_next_run
      DSP_UNATTENDED=1 DSP_RESTART=restart DSP_ROLLED_BACK="" SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
        SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@"
    fi
    stop_for=switch
    if [[ "$(json_get action </data/.world-request.json)" == restore ]]; then stop_for=restore; fi
    stop_state=switching; login_status_anew switching "$(stop_saving "before the $stop_for")"
    save_and_stop "before the $stop_for${DSP_SWITCHING:+ to $DSP_SWITCHING}" || log "Saves: the save before the switch did not complete; the newest complete save goes along"
    stop_end
    log "Restarting the server to switch saves"
    DSP_UNATTENDED=1 DSP_RESTART=switch DSP_ROLLED_BACK="" SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" \
      SETUP_WEB_PID="${SETUP_WEB_PID:-}" restart_self "$@" ;;
  rollback)
    log "Nebula did not load with this game; ending the game"
    stop_state=server-starting
    end_game
    rollback_restart "$@"
    exit 1 ;;
esac
log "Game process ended (exit $rc)"
# Before its save had loaded, the server goes on (a rollback, or back to the save before): the page follows that.
if ! game_loaded; then stop_state=server-starting; fi
end_game
# The game asks Steam first and ends when Steam refuses. Steam is signed in at this point, so most likely the account does not
# own the game. Neither an update nor the save is to blame, so nothing is rolled back.
if ! game_loaded && steam_refused; then
  if [[ -n "$page_was_open" ]] && declare -F setup_page_start >/dev/null; then setup_page_start; fi
  setup_failed "Steam did not let the game start. Most likely the Steam account that is signed in does not own Dyson Sphere Program. Use the account that owns it: \"Use another Steam account\" in the WebUI, or dsp-steam switch in the container's console."
fi
# Ended before it had loaded, on the first start after an update: roll back. Without Nebula's own words this may
# also be a one-off (memory), so the pair is tried again after 24 hours.
if [[ -f "$UPDATE_PENDING" ]]; then rollback_why=crash rollback_restart "$@"; fi
# Ended before its world had loaded, right after a switch: back to the world before (a restart), or, when there is
# none to go back to, wait for somebody to pick another one instead of a restart loop.
if [[ "$worlds" != off ]] && ! game_loaded; then
  fail_rc=0
  # A save the game refused is refused at every start: without a switch to go back from it needs attention, too.
  why="the game ended before it had loaded (exit $rc)"; refused=()
  if [[ -s "$load_refused_file" ]]; then why="the game refused it ($(<"$load_refused_file"))"; refused=(--refused); fi
  DSP_GAME_LOG="$game/BepInEx/LogOutput.log" dsp-backup world failed "$why" "${refused[@]}" || fail_rc=$?
  case "$fail_rc" in
    0) log "Saves: restarting to switch back"
       DSP_UNATTENDED=1 DSP_RESTART=switch SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" SETUP_WEB_PID="${SETUP_WEB_PID:-}" \
         restart_self "$@" ;;
    3) if ((${#refused[@]})); then needs_attention "The save ${DSP_WORLD:-} did not load: $why. It may be damaged. Restore a backup of it, or pick another save."; fi
       needs_attention "The save ${DSP_WORLD:-} did not load (exit $rc). Pick another save." ;;
  esac
fi
exit "$rc"

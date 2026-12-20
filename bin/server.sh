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
#   NEW_GAME=1 (only when no save exists; NEW_GAME_FORCE=1 to override), UPS,
#   EXTRA_ARGS, SEED_OPTIONS=0 (do not write a starting options.xml), STEAM_WAIT (seconds, default 180),
#   STEAM_OFFLINE (default 1), STEAM_ARGS, STOP_WAIT (default 90),
#   STEAM_FAIL_HOLD (seconds to wait before exiting when Steam needs a new sign-in, default 300; exit code 78),
#   WORKERS (simulation worker threads: auto, game or a number; see "Worker threads" below),
#   AUTO_UPDATE, UPDATE_CHECK_HOURS (update.sh), BACKUP_KEEP, BACKUP_EVERY, BACKUP_COMPRESSION (dsp-backup),
#   RESTORE (the name of a backup to restore once, before the game starts).
#   All of them are described in README.md and docs/how-it-works.md.
# Stop it with a grace period of at least 150 s (docker run --stop-timeout 150), or a save can be cut short:
# STOP_WAIT (90) for the save, then up to 45 s to close the game and Steam (end_game).
#
# Hooks, for an image built on this one: DSP_MODE (set by entrypoint.sh, default server) names a file
# /usr/local/lib/dsp-nebula-server/hooks/<mode>.sh, sourced here when it exists. It may
# change `setup` (auto or off), `update` and `backups` (on or off; on by default in mode server only: automatic
# updates, and dsp-backup's keeper with save backups and RESTORE) and `WORKERS_DEFAULT`, and define hook_prepare (called once the instance is staged,
# before Steam starts; it may set its own TERM/INT trap) and hook_run (called once the game process runs; when it
# returns, the server goes on as usual). This image has no hook files.
set -euo pipefail
# shellcheck source=lib.sh
source /usr/local/bin/lib.sh
mode="${DSP_MODE:-server}"
# Only this script's own restarts (below) hand the open setup page on.
[[ -n "${DSP_SIGNED_IN_AGAIN:-}${DSP_RESTART:-}" ]] || SETUP_PAGE_PID=""
setup="${SETUP:-auto}"
if [[ "$mode" == server ]]; then update=on; backups=on; else update=off; backups=off; fi
WORKERS_DEFAULT=auto
hooks="/usr/local/lib/dsp-nebula-server/hooks/$mode.sh"
# shellcheck source=/dev/null
if [[ -f "$hooks" ]]; then source "$hooks"; fi

game=/data/game
docs="/data/docs/Dyson Sphere Program"
saves="$docs/Save"
mkdir -p /data/logs "$game" "$saves"

start_display
# One log line, and a note on the setup page, when the folders are on an Unraid user share (slow first start).
# Once per start: this script's own restart after a new sign-in keeps DSP_STORAGE.
[[ -n "${DSP_SIGNED_IN_AGAIN:-}" ]] || storage_check
# shellcheck source=update.sh
source /usr/local/bin/update.sh
if [[ "$setup" != off ]]; then
  # A game update cut short (a stop, a full disk) is finished or undone first, whatever AUTO_UPDATE says now:
  # otherwise the first run would take a half-moved game for a missing one.
  if [[ -w "$GAME_DIR" ]]; then game_swap_recover "$GAME_DIR" "$(steam_game_dir)"; fi
  # shellcheck source=firstrun.sh
  source /usr/local/bin/firstrun.sh
  first_run
fi
if [[ "$setup" != off && "$update" != off ]] && updates_on; then
  trap 'log "Stop requested: closing Steam"; steam_shutdown; exit 0' TERM INT
  update_on_start
  trap - TERM INT
  # Also without the page: the health check then counts the 30 minutes of a start from here, not "updating" for good.
  login_status server-starting
else
  rm -f "$UPDATE_PENDING"
fi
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
    log "Backups: $RESTORE was restored at an earlier start; it is not restored again. Clear Restore backup (RESTORE) in the settings."
  elif restored="$(dsp-backup restore "$RESTORE")" && [[ -n "$restored" ]]; then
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
if [[ -n "$restored" ]]; then args+=(-load "$restored"); loading="Loading the restored save $restored"; loaded_stem="$restored"
elif [[ -n "${SAVE:-}" ]]; then
  loaded_stem="$(dsp-backup pick "$SAVE")" || die "Not starting: SAVE=$SAVE cannot be loaded (see the line above)"
  args+=(-load "$loaded_stem"); loading="Loading the save $loaded_stem"
elif [[ "${NEW_GAME:-0}" == 1 ]] && { [[ "${NEW_GAME_FORCE:-0}" == 1 ]] || ! compgen -G "$saves/*.dsv" >/dev/null; }; then
  args+=(-newgame-cfg); loading="Creating a new game"
elif compgen -G "$saves/*.dsv" >/dev/null; then
  loaded_stem="$(dsp-backup pick)" || die "Not starting: no save in $saves can be loaded (see the line above)"
  args+=(-load "$loaded_stem"); loading="Loading the save $loaded_stem"
else log "No save yet: creating a new game from nebulaGameDescSettings.cfg"; args+=(-newgame-cfg); loading="Creating a new game"
fi
[[ -n "${UPS:-}" ]] && args+=(-ups "$UPS")
read -ra extra <<<"${EXTRA_ARGS:-}"; args+=("${extra[@]}")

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

# Worker threads. The game sizes its worker pool from the HOST's cpu count (minus 1), not from the cpus this
# container may use, which is too many threads for a limited container.
#   auto  cpus this container may use (smaller of cpu set and cpu quota) minus 1; with 2 cpus: 2; with 1 cpu: none
#   game  change nothing: options.xml keeps the value it has (0 there = the game's own count)
#   N     0 = the game's own count, 1 = no worker threads, 2 and up = that many (at most host cpus minus 1)
# The value goes into this instance's options.xml, which the game reads at start.
# A hook may change WORKERS_DEFAULT (see the top of this file).
workers="${WORKERS:-$WORKERS_DEFAULT}"
cpus="$(cpus_allowed)"; host_cpus="$(cpus_host)"
threads="$(workers_pick "$workers" "$cpus" "$host_cpus")" || die "WORKERS must be auto, game or a number from 0 to 999, not '$workers'"
if [[ "$threads" == game ]]; then
  log "Workers: left to the game (WORKERS=game; this container may use $cpus of $host_cpus host cpus)"
elif options_set_workers "$docs/options.xml" "$threads"; then
  log "Workers: $(workers_describe "$threads" "$host_cpus") (WORKERS=$workers; this container may use $cpus of $host_cpus host cpus)"
else
  log "Workers: not set, there is no readable options.xml yet; the game uses its own count"
fi

# From here on Steam may run: a stop closes it properly. The traps further down replace this one once the game runs;
# a hook_prepare may replace it with its own.
trap 'log "Stop requested: closing Steam"; steam_shutdown 30 15; exit 0' TERM INT
if declare -F hook_prepare >/dev/null; then hook_prepare; fi

export STEAM_OFFLINE="${STEAM_OFFLINE:-1}"
[[ -f "$STEAM_DIR/config/loginusers.vdf" ]] || steam_login_needed "Nobody has signed in to Steam yet. Start this container with SETUP left on (the default) and sign in on its setup page."
steam_set_offline "$STEAM_OFFLINE"
# Plain -silent only: the usual memory-saving switches saved nothing under Wine and broke the game's Steam check.
read -ra steam_args <<<"${STEAM_ARGS:--silent}"
start_steam "${steam_args[@]}"
log "Waiting for Steam ($([[ $STEAM_OFFLINE == 1 ]] && echo offline || echo online) mode)"
asking=0
for ((i = 0; i < ${STEAM_WAIT:-180}; i += 2)); do
  steam_ready && break
  # Steam is asking for a sign-in. Five checks in a row, so a state it only passes through does not count.
  if steam_needs_login; then ((++asking < 5)) || break; else asking=0; fi
  sleep 2
done
if ! steam_ready; then
  if steam_needs_login; then
    if [[ "$setup" != off && -z "${DSP_SIGNED_IN_AGAIN:-}" ]]; then
      # Back to the setup, once: it shows the sign-in page, then the server starts as usual.
      log "The saved Steam sign-in has expired."
      steam_shutdown
      : >"$SIGN_IN_MARK"
      # The setup page, when it is open, stays open across the restart of this script (same process).
      DSP_SIGNED_IN_AGAIN=1 SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" exec /usr/local/bin/server.sh "$@"
    fi
    steam_login_needed "The saved Steam sign-in has expired. Start this container again with SETUP left on (the default) and sign in on its setup page."
  fi
  steam_login_needed "Steam did not finish signing in within ${STEAM_WAIT:-180} s. The saved sign-in may have expired. Details: /data/logs/steam-wine.log"
fi
sleep 5  # the login state flips slightly before Steam answers games

cd "$game"
export SteamAppId="$DSP_APP_ID_DEFAULT" SteamGameId="$DSP_APP_ID_DEFAULT"
export WINEDLLOVERRIDES="winhttp=n,b;mscoree,mshtml="
# The mod loader's log is emptied before the game starts (the mod loader writes it anew at every start anyway), so
# neither the output nor the setup page sees the last start's lines, and nothing the game writes is cut.
: >"$game/BepInEx/LogOutput.log"
log "wine DSPGAME.exe ${args[*]}"
wine DSPGAME.exe "${args[@]}" >>/data/logs/game-wine.log 2>&1 &
game_pid=$!

# Show the mod loader's log on the container's output.
tail -n +1 -F "$game/BepInEx/LogOutput.log" 2>/dev/null &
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
# Nebula does not load.
restart_for=""
trap 'restart_for=update' USR1
trap 'restart_for=rollback' USR2
# The first load after an update is watched (update.sh): a Nebula that does not load is rolled back.
watch_pid=""
if [[ -f "$UPDATE_PENDING" ]]; then
  update_watch "$game_pid" "$game/BepInEx/LogOutput.log" "$$" &
  watch_pid=$!
fi
# The keeper (dsp-backup): backups while the game runs, the update check, the restart for an update. It is ended
# first at every stop, so the stop's time is the game's.
keeper_pid=""
keeper_auto=off
if [[ "$setup" != off && "$update" != off ]] && updates_on && declare -F mods_spec >/dev/null; then keeper_auto=on; fi
if [[ "$backups" != off || "$keeper_auto" == on ]]; then
  keeper_keep="${BACKUP_KEEP:-12}"; [[ "$backups" != off ]] || keeper_keep=0
  DSP_SERVER_PID=$$ DSP_GAME_LOG="$game/BepInEx/LogOutput.log" DSP_LOADED_SAVE="$loaded_stem" BACKUP_KEEP="$keeper_keep" \
    AUTO_UPDATE="$keeper_auto" DSP_UPDATE_SPEC="$(if [[ "$keeper_auto" == on ]]; then mods_spec; fi)" \
    DSP_SAVES="$saves" dsp-backup keeper &
  keeper_pid=$!
fi
# shellcheck disable=SC2329  # called from end_game and the stop trap
keeper_end() {
  if [[ -n "$keeper_pid" ]]; then kill "$keeper_pid" 2>/dev/null || true; wait "$keeper_pid" 2>/dev/null || true; fi
  if [[ -n "$watch_pid" ]]; then kill "$watch_pid" 2>/dev/null || true; fi
  keeper_pid=""; watch_pid=""
}

# Stop: Nebula saves to _lastexit_ on Ctrl+C, which Wine delivers for SIGINT. Wine can then hang in its
# console handler, so wait until both save files are newer than the stop request and no longer changing.
# Returns 0 when both save files were written after the request.
# shellcheck disable=SC2329  # called from the traps below and from hooks
save_and_stop() {
  log "Stop requested: asking the server to save and exit"
  local marker=/data/.stop-request prev="" stable=0 sig
  # The game writes _lastexit_ over in place: a complete one is renamed to _lastexit_prev first (no copy, no time),
  # so a save cut short here cannot take the last good exit save with it. The next start skips an incomplete one.
  dsp-backup keep-exit || true
  : >"$marker"
  kill -INT "$game_pid" 2>/dev/null || true
  for _ in $(seq "${STOP_WAIT:-90}"); do
    kill -0 "$game_pid" 2>/dev/null || break
    if [[ "$saves/_lastexit_.dsv" -nt "$marker" && "$saves/_lastexit_.server" -nt "$marker" ]]; then
      sig="$(stat -c '%s:%Y' "$saves/_lastexit_.dsv" "$saves/_lastexit_.server" | tr '\n' '|')"
      if [[ "$sig" == "$prev" ]]; then ((++stable)); else stable=0; prev="$sig"; fi
      if ((stable >= 2)); then log "Shutdown save is complete"; break; fi
    fi
    sleep 1
  done
  end_game
  [[ "$saves/_lastexit_.dsv" -nt "$marker" && "$saves/_lastexit_.server" -nt "$marker" ]]
}
# Ends the game, then closes Steam properly (its saved sign-in), then ends whatever Wine still runs. With STOP_WAIT
# at 90 the whole stop stays under 150 s: 90 (save) + 10 (game) + 15 (ask Steam) + 20 (Steam closing).
end_game() {
  keeper_end
  follow_end
  kill -TERM "$game_pid" 2>/dev/null || true
  for _ in $(seq 10); do kill -0 "$game_pid" 2>/dev/null || break; sleep 1; done
  steam_shutdown 20 15
  wineserver -k 2>/dev/null || true
  kill "$tail_pid" 2>/dev/null || true
}

if declare -F hook_run >/dev/null; then hook_run; fi

# shellcheck disable=SC2329  # called from the trap
stop() { keeper_end; follow_end; save_and_stop || true; exit 0; }
trap stop TERM INT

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
  DSP_ROLLED_BACK=1 DSP_UNATTENDED=1 DSP_RESTART=rollback SETUP_PAGE_PID="${SETUP_PAGE_PID:-}" exec /usr/local/bin/server.sh "$@"
}

page_was_open="${SETUP_PAGE_PID:-}"
rc=0
while :; do
  rc=0; wait "$game_pid" || rc=$?
  [[ -z "$restart_for" ]] || break
  kill -0 "$game_pid" 2>/dev/null || break
done
case "$restart_for" in
  update)
    keeper_end
    save_and_stop || log "WARNING: the save before the restart did not complete"
    log "Restarting the server to apply the update"
    DSP_UNATTENDED=1 DSP_RESTART=update DSP_ROLLED_BACK="" exec /usr/local/bin/server.sh "$@" ;;
  rollback)
    log "Nebula did not load with this game; ending the game"
    end_game
    rollback_restart "$@"
    exit 1 ;;
esac
log "Game process ended (exit $rc)"
end_game
# Ended before it had loaded, on the first start after an update: roll back. Without Nebula's own words this may
# also be a one-off (memory), so the pair is tried again after 24 hours.
if [[ -f "$UPDATE_PENDING" ]]; then rollback_why=crash rollback_restart "$@"; fi
exit "$rc"

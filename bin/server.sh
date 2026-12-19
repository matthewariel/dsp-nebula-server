#!/usr/bin/env bash
# Start the Nebula headless server.
#   /game   game files (DSPGAME.exe ...); read-only is fine once they are there
#   /mods   mod profile (BepInEx + plugins), copied over the game; /mods/user holds the user's own mods
#   /steam  Wine prefix with a signed-in Steam client
#   /data   this instance: staged game dir, saves, config, logs
#   /seed   optional, read-only: options.xml, Achievement, Property from an install that was started once
# Whatever is missing (Steam sign-in, game, mods) is set up first, with progress in the log and on the setup page:
# see firstrun.sh for that and for SETUP, NEBULA_VERSION and MODS.
# Environment: SAVE (name to load), NEW_GAME=1 (only when no save exists; NEW_GAME_FORCE=1 to override), UPS,
#   EXTRA_ARGS, SEED_OPTIONS=0 (do not write a starting options.xml), STEAM_WAIT (seconds, default 180),
#   STEAM_OFFLINE (default 1), STEAM_ARGS, STOP_WAIT (default 90),
#   STEAM_FAIL_HOLD (seconds to wait before exiting when Steam needs a new sign-in, default 300; exit code 78),
#   WORKERS (simulation worker threads: auto, game or a number; see "Worker threads" below).
#   All of them are described in README.md and docs/how-it-works.md.
# Stop it with a grace period of at least 150 s (docker run --stop-timeout 150), or a save can be cut short:
# STOP_WAIT (90) for the save, then up to 45 s to close the game and Steam (end_game).
#
# Hooks, for an image built on this one: DSP_MODE (set by entrypoint.sh, default server) names a file
# /usr/local/lib/dsp-nebula-server/hooks/<mode>.sh, sourced here when it exists. It may
# change `setup` (auto or off) and `WORKERS_DEFAULT`, and define hook_prepare (called once the instance is staged,
# before Steam starts; it may set its own TERM/INT trap) and hook_run (called once the game process runs; when it
# returns, the server goes on as usual). This image has no hook files.
set -euo pipefail
# shellcheck source=lib.sh
source /usr/local/bin/lib.sh
mode="${DSP_MODE:-server}"
# Only this script's own restart (below) hands the open setup page on.
[[ -n "${DSP_SIGNED_IN_AGAIN:-}" ]] || SETUP_PAGE_PID=""
setup="${SETUP:-auto}"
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
if [[ "$setup" != off ]]; then
  # shellcheck source=firstrun.sh
  source /usr/local/bin/firstrun.sh
  first_run
fi
game_present || die "No game in /game. Start with a writable /game and SETUP left on, and Steam downloads it."
[[ -d /mods/BepInEx/core ]] || die "No mods in /mods. Start with a writable /mods and SETUP left on, and they are downloaded."
init_prefix
[[ -n "$(steam_exe)" ]] || die "Steam is not installed in /steam. Start this container with SETUP left on (the default) and it is installed."
log "$(version_line "$(game_version /game)" "$(nebula_version /mods/profile.lock)" || true)"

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
      --exclude /cache/ --exclude /user/ --exclude /managed.txt --exclude /.build/ /mods/ "$game/"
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

args=(-batchmode -nographics -nebula-server -logFile 'Z:\data\logs\player.log')
if [[ -n "${SAVE:-}" ]]; then args+=(-load "$SAVE"); loading="Loading the save $SAVE"
elif [[ "${NEW_GAME:-0}" == 1 ]] && { [[ "${NEW_GAME_FORCE:-0}" == 1 ]] || ! compgen -G "$saves/*.dsv" >/dev/null; }; then
  args+=(-newgame-cfg); loading="Creating a new game"
elif compgen -G "$saves/*.dsv" >/dev/null; then
  args+=(-load-latest)
  newest=""
  for f in "$saves"/*.dsv; do if [[ -z "$newest" || "$f" -nt "$newest" ]]; then newest="$f"; fi; done
  newest="${newest##*/}"; loading="Loading the save ${newest%.dsv}"
else log "No save yet: creating a new game from nebulaGameDescSettings.cfg"; args+=(-newgame-cfg); loading="Creating a new game"
fi
[[ -n "${UPS:-}" ]] && args+=(-ups "$UPS")
read -ra extra <<<"${EXTRA_ARGS:-}"; args+=("${extra[@]}")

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

# Stop: Nebula saves to _lastexit_ on Ctrl+C, which Wine delivers for SIGINT. Wine can then hang in its
# console handler, so wait until both save files are newer than the stop request and no longer changing.
# Returns 0 when both save files were written after the request.
# shellcheck disable=SC2329  # called from the traps below and from hooks
save_and_stop() {
  log "Stop requested: asking the server to save and exit"
  local marker=/data/.stop-request prev="" stable=0 sig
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
  follow_end
  kill -TERM "$game_pid" 2>/dev/null || true
  for _ in $(seq 10); do kill -0 "$game_pid" 2>/dev/null || break; sleep 1; done
  steam_shutdown 20 15
  wineserver -k 2>/dev/null || true
  kill "$tail_pid" 2>/dev/null || true
}

if declare -F hook_run >/dev/null; then hook_run; fi

# shellcheck disable=SC2329  # called from the trap
stop() { follow_end; save_and_stop || true; exit 0; }
trap stop TERM INT

rc=0; wait "$game_pid" || rc=$?
log "Game process ended (exit $rc)"
end_game
exit "$rc"

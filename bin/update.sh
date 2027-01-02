# shellcheck shell=bash
# Automatic updates, sourced by server.sh after firstrun.sh (and lib.sh). At every start, before the game starts:
#   1. A game swap that was cut short is finished or undone (game_swap_recover).
#   2. `dsp-mods check` looks up the newest Nebula (or NEBULA_VERSION) and the game build it was made for, and the
#      newest versions of the MODS named without a version, and says what to do (the decision table in
#      bin/dsp-mods, plan(); docs/how-it-works.md, Updates):
#        none, keep  start what is installed; one line says why when something newer is held back
#        mods        back up the save, rebuild the mods (the replaced profile is kept in /mods/.previous)
#        game        back up the save, let Steam download the game into its own folder; when it is exactly the build
#                    Nebula is made for, swap it into /game (the old one stays in /game/.previous), then as mods
#        wait        no Nebula works with this game yet: the game is not started; checked again every hour
#        offline     Thunderstore could not be reached: start what is installed
#   3. When the pair that starts is new or not known to load, its first load is watched (update_watch). When Nebula
#      says it is incompatible, or the game ends before it has loaded, the old game and mods come back by themselves
#      (update_rollback), the pair is remembered as bad (not tried again, or later: update_rollback), and server.sh starts once more.
#      Until that pair has loaded, UPDATE_PENDING stays, also when the container is restarted in between. A first load
#      that hangs (update_hung) is rolled back too: at once while it is watched, else at the next start (update_unfinished).
# While the server runs, dsp-backup's keeper checks every UPDATE_CHECK_HOURS and restarts the server for an update
# once nobody has been connected for 5 minutes (server.sh, SIGUSR1).
# Settings (Settings > Updates; the environment only seeds them, see server.sh): AUTO_UPDATE (on; off = never look),
#   UPDATE_CHECK_HOURS (6; 0 = only at a start; the keeper's). Environment:
#   DSP_UNATTENDED (set by server.sh's own restart: a Steam sign-in then drops a game update instead of waiting for
#   one), DSP_ROLLED_BACK (set after a rollback: no second one).
UPDATE_RECORD="${DSP_UPDATE_RECORD:-/data/.updates.json}"
UPDATE_PENDING="${DSP_UPDATE_PENDING:-/data/.update-pending}"
# The folders (other values only for the tests).
GAME_DIR="${DSP_GAME_DIR:-/game}"
MODS_DIR="${DSP_MODS_DIR:-/mods}"
PLAYER_LOG="${DSP_PLAYER_LOG:-/data/logs/player.log}"  # the game's own log
SWAP_JOURNAL=.swap.json
# A game update needs room for the download next to the game and the kept previous game.
GAME_UPDATE_FREE_KB=$((10 * 1000 * 1000))
UPDATE_WAIT_S="${UPDATE_WAIT_S:-3600}"
# Seconds without a new line in either log until a first load counts as hung that has not even begun to read the save. It gets
# there in about a minute, whatever the size of the save, but a slow or busy disk can take many times as long.
UPDATE_HUNG_S="${UPDATE_HUNG_S:-600}"

# The setting (DSP_CFG_AUTO_UPDATE, lib.sh settings_load), else AUTO_UPDATE: anything but off, 0, false or no is on.
updates_on() {
  local v="${DSP_CFG_AUTO_UPDATE-${AUTO_UPDATE:-on}}"
  v="${v,,}"
  [[ "$v" != off && "$v" != 0 && "$v" != false && "$v" != no ]]
}

# update_record EVENT ...: adds to /data/.updates.json.
#   bad GAME NEBULA [crash] [MODS] [RETRY_H]
#                            this pair did not load: never tried again when Nebula said so; "crash" (the game ended
#                            before it had loaded, which can also be a one-off) is tried again after 24 hours.
#                            MODS: the list of mods it did not load with, when that had changed (mods_held)
#                            RETRY_H: after a hang, the hours until the next try (update_retry_h)
#   good GAME NEBULA ["" MODS] this pair loaded. MODS: the list of mods in the settings, when they had not changed: the
#                            list it did not load with stays noted then (it was held back, and did not load now either)
#   steam WANTED HAD [WHY]   the game update to WANTED did not happen: Steam delivered build HAD, or WHY (no room,
#                            a sign-in needed, no download); not tried again for 24 hours on its own
#   clear-steam              forget the last steam try (a start of the container tries again at once)
update_record() {
  python - "$UPDATE_RECORD" "$@" <<'PY'
import json, os, sys, time
args = sys.argv[1:] + ["", "", "", "", ""]
path, event, a, b, why, mods, retry_h = args[:7]
try:
    data = json.load(open(path))
    if not isinstance(data, dict):
        data = {}
except Exception:
    data = {}
if event in ("bad", "good"):
    pairs = [p for p in data.get(event) or [] if isinstance(p, dict) and (p.get("game"), p.get("nebula")) != (a, b)]
    entry = {"game": a, "nebula": b, "at": int(time.time())}
    if why:
        entry["why"] = why
    if mods and event == "bad":
        entry["mods"] = mods
    if retry_h and event == "bad":
        entry["retry_h"] = int(retry_h)
    data[event] = (pairs + [entry])[-20:]
    other = "good" if event == "bad" else "bad"
    data[other] = [p for p in data.get(other) or [] if isinstance(p, dict) and ((p.get("game"), p.get("nebula")) != (a, b)
                   or event == "good" and mods and p.get("mods") == mods)]
elif event == "steam":
    data["steam"] = {"wanted": a, "had": b, "at": int(time.time())}
    if why:
        data["steam"]["why"] = why
elif event == "clear-steam":
    data.pop("steam", None)
open(path + ".tmp", "w").write(json.dumps(data) + "\n")
os.replace(path + ".tmp", path)
PY
}

# --- The game swap, with a journal (/game/.swap.json) so a stop at any point is finished or undone at the next start.
# States: swap-1 (moving the old game into .previous), swap-2 (moving the new one in), back-1 (moving the new game
# into .failed), back-2 (moving .previous back). The exe moves first out and last in, so /game only counts as a game
# (game_present) when it is complete.
journal_state() { sed -n 's/.*"state":"\([a-z0-9-]*\)".*/\1/p' "$1/$SWAP_JOURNAL" 2>/dev/null || true; }
journal_write() { printf '{"state":"%s","at":%s}\n' "$2" "$(date +%s)" >"$1/$SWAP_JOURNAL.tmp" && mv -f "$1/$SWAP_JOURNAL.tmp" "$1/$SWAP_JOURNAL"; }
# move_entries SRC DST: every entry of SRC without a dot in front into DST (the exe first).
move_entries() {
  local e
  [[ ! -e "$1/DSPGAME.exe" ]] || mv -f "$1/DSPGAME.exe" "$2/"
  for e in "$1"/*; do [[ -e "$e" ]] || continue; rm -rf "${2:?}/${e##*/}"; mv "$e" "$2/"; done
}
# game_swap NEW DST: puts the complete game folder NEW in place of DST's game; DST's game goes to DST/.previous.
game_swap() {
  local new="$1" dst="$2"
  game_present "$new" || return 1
  rm -rf "$dst/.previous" "$dst/.failed"
  journal_write "$dst" swap-1
  mkdir -p "$dst/.previous"
  move_entries "$dst" "$dst/.previous"
  journal_write "$dst" swap-2
  game_adopt "$new" "$dst" || return 1
  rm -f "$dst/$SWAP_JOURNAL"
}
# game_swap_back DST: the game in DST/.previous back in place; the current one is deleted.
game_swap_back() {
  local dst="$1"
  game_present "$dst/.previous" || return 1
  rm -rf "$dst/.failed"
  journal_write "$dst" back-1
  mkdir -p "$dst/.failed"
  move_entries "$dst" "$dst/.failed"
  journal_write "$dst" back-2
  game_adopt "$dst/.previous" "$dst" || return 1
  rm -rf "$dst/.failed" "$dst/.previous"
  rm -f "$dst/$SWAP_JOURNAL"
}
# game_swap_recover DST NEW: at start, finishes or undoes a swap that was cut short. NEW is Steam's folder.
game_swap_recover() {
  local dst="$1" new="$2" state
  state="$(journal_state "$dst")"
  [[ -n "$state" ]] || return 0
  case "$state" in
    swap-1)
      mkdir -p "$dst/.previous"; move_entries "$dst" "$dst/.previous"; journal_write "$dst" swap-2; state=swap-2 ;;
    back-1)
      mkdir -p "$dst/.failed"; move_entries "$dst" "$dst/.failed"; journal_write "$dst" back-2; state=back-2 ;;
  esac
  case "$state" in
    swap-2)
      if game_present "$new"; then
        log "Updates: finishing the game update that was cut short"
        if game_adopt "$new" "$dst"; then rm -f "$(app_manifest)"; fi
      fi
      # The new game's files are gone, or moving them failed (a full disk): back to the previous game, and the
      # half-moved download is dropped (Steam downloads it again at the next update).
      if ! game_present "$dst" && game_present "$dst/.previous"; then
        log "Updates: the new game could not be put in place; going back to the previous game"
        journal_write "$dst" back-1; mkdir -p "$dst/.failed"; move_entries "$dst" "$dst/.failed"
        journal_write "$dst" back-2; game_adopt "$dst/.previous" "$dst"; rm -rf "$dst/.failed" "$dst/.previous"
        rm -rf "$new"; rm -f "$(app_manifest)"
      fi ;;
    back-2)
      if game_present "$dst/.previous"; then game_adopt "$dst/.previous" "$dst"; fi
      rm -rf "$dst/.failed" "$dst/.previous" ;;
  esac
  rm -f "$dst/$SWAP_JOURNAL"
}

# --- The steps

# update_backup: a backup of the newest save before the game or the mods change (dsp-backup; nothing when off).
update_backup() {
  [[ "${backups:-on}" != off ]] || return 0
  login_status backup "Backing up the save before the update"
  dsp-backup now update || log "Updates: the backup before the update did not complete; going on (the save itself is untouched)"
}

# pair_bad GAME NEBULA: that pair is in the record as one that did not load.
pair_bad() {
  python - "$UPDATE_RECORD" "$1" "$2" <<'PY'
import json, sys
try:
    bad = json.load(open(sys.argv[1])).get("bad") or []
except Exception:
    bad = []
sys.exit(0 if any(isinstance(p, dict) and (p.get("game"), p.get("nebula")) == (sys.argv[2], sys.argv[3]) for p in bad) else 1)
PY
}
# update_retry_h GAME NEBULA MODS HUNG: prints the hours until a pair that hung is tried again. One hang can be a slow moment of
# the disk. But each try ends the running server for the 10 to 30 minutes until the hang is noticed, so a pair that hangs again
# waits 3 days, then 7 each time. HUNG not true (the game ended by itself): what the last hang set stays, else nothing is printed.
update_retry_h() {
  python - "$UPDATE_RECORD" "$@" <<'PY'
import json, sys
path, game, nebula, mods, hung = sys.argv[1:]
try:
    bad = json.load(open(path)).get("bad") or []
except Exception:
    bad = []
last = next((p.get("retry_h") or 0 for p in bad if isinstance(p, dict)
             and (p.get("game"), p.get("nebula"), p.get("mods") or "") == (game, nebula, mods)), 0)
if hung == "true":
    last = {0: 24, 24: 72}.get(last, 168)
print(last or "")
PY
}
# mods_held: the list of mods in the settings is one that did not load (after a crash or a hang only for a while, as in
# dsp-mods plan()).
# first_run then leaves the profile the rollback put back, or the server would never start again; plan() says when that
# list is tried once more, such as with a newer Nebula.
mods_held() {
  python - "$UPDATE_RECORD" "$(mods_spec)" <<'PY'
import json, sys, time
try:
    bad = json.load(open(sys.argv[1])).get("bad") or []
except Exception:
    bad = []
sys.exit(0 if any(isinstance(p, dict) and p.get("mods") == sys.argv[2]
                  and not (p.get("why") == "crash" and time.time() - p.get("at", 0) >= (p.get("retry_h") or 24) * 3600) for p in bad) else 1)
PY
}
# version_newer A B: build A is newer than build B.
version_newer() { [[ "$1" != "$2" && "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n 1)" == "$1" ]]; }

# update_game WANTED NEBULA: Steam downloads the newest game; it is swapped into /game when it is exactly WANTED, the
# build NEBULA is made for. Steam only offers its newest build: when that is newer than WANTED (a game hotfix Nebula
# has not caught up with yet), it is tried too, since players' own games have it already; the first load is watched
# and rolled back like any update, and a pair that did not load is not tried again.
# Returns 1 (nothing changed) when it is not, when Steam needs a sign-in on an unattended restart, or when there is no room.
update_game() {
  local want="$1" nebula="${2:-}" from lib got free why need
  from="$(game_version "$GAME_DIR")"; lib="$(steam_game_dir)"
  if [[ ! -w "$GAME_DIR" ]]; then log "Updates: the game folder is read-only, so the game cannot be updated; staying on game $from."; return 1; fi
  mkdir -p "$STEAM_DIR/steamapps"
  free="$(df -Pk "$STEAM_DIR/steamapps" 2>/dev/null | awk 'NR == 2 { print $4 }')"
  if [[ "${free:-0}" =~ ^[0-9]+$ ]] && ((free < GAME_UPDATE_FREE_KB)); then
    log "Updates: not enough free disk space to update the game (needs about 10 GB, has $(awk -v k="$free" 'BEGIN { printf "%.1f", k / 1e6 }') GB); staying on game $from."
    update_record steam "$want" "" "not enough free disk space"
    return 1
  fi
  setup_page_start
  log "Game: downloading the update with Steam (about 2 GB)"
  # Steam's folder must be empty, or Steam takes what is there as installed.
  if ! app_installed; then rm -rf "$lib"; fi
  if ! DETAIL_PREFIX="Update $from → $want: " game_download update; then
    if [[ " ${DSP_NOTICES:-} " == *" steam-sign-in "* ]]; then why="Steam needs a new sign-in"; else why="Steam did not download it"; fi
    update_record steam "$want" "" "$why"
    return 1
  fi
  got="$(game_version "$lib")"
  if [[ "$got" != "$want" && -n "$got" && -n "$nebula" ]] && version_newer "$got" "$want" && ! pair_bad "$got" "$nebula"; then
    log "Updates: Steam has game $got, newer than $want that Nebula $nebula is made for (players' games have it too). Trying it; if Nebula does not load with it, the server goes back to game $from by itself."
  elif [[ "$got" != "$want" ]]; then
    log "Updates: Nebula needs game $want, but Steam offers ${got:-an unknown build}. Staying on game $from; checking again later."
    update_record steam "$want" "${got:-unknown}"
    rm -rf "$lib"; rm -f "$(app_manifest)"
    return 1
  fi
  # Steam's folder and /game on two mounts: the move is a copy, which needs the new game's size free there.
  if [[ "$(stat -L -c %m "$lib" 2>/dev/null)" != "$(stat -L -c %m "$GAME_DIR" 2>/dev/null)" ]]; then
    need="$(du -sk "$lib" 2>/dev/null | cut -f1)"; need=$(( ${need:-0} + 500000 ))
    free="$(df -Pk "$GAME_DIR" 2>/dev/null | awk 'NR == 2 { print $4 }')"
    if [[ "${free:-0}" =~ ^[0-9]+$ ]] && ((free < need)); then
      log "Updates: not enough free disk space in the game folder to move the update in (needs about $(awk -v k="$need" 'BEGIN { printf "%.1f", k / 1e6 }') GB, has $(awk -v k="$free" 'BEGIN { printf "%.1f", k / 1e6 }') GB); staying on game $from."
      update_record steam "$want" "" "not enough free disk space"
      rm -rf "$lib"; rm -f "$(app_manifest)"
      return 1
    fi
  fi
  login_status game-move "Moving the update into place"
  if ! game_swap "$lib" "$GAME_DIR"; then
    log "Updates: could not move the new game into place; going back to game $from."
    game_swap_recover "$GAME_DIR" "$lib"
    update_record steam "$want" "" "the new game could not be moved into place"
    return 1
  fi
  rm -f "$(app_manifest)"; rmdir "$lib" 2>/dev/null || true
  log "Game: version $(game_version "$GAME_DIR") is in place (the previous one is kept in game/.previous)"
}

# update_mods: rebuilds the mod profile from the settings (the old one is kept in /mods/.previous).
update_mods() {
  local spec; spec="$(mods_spec)"
  login_status mods "Nebula and the other mods, from Thunderstore"
  # shellcheck disable=SC2086  # the spec is a list of package names
  dsp-mods build "$MODS_DIR" $spec || { log "Updates: could not download the new mods; keeping the ones that are there."; return 1; }
}

# update_pending GAME_CHANGED MODS_CHANGED GAME NEBULA: the first load of this pair is watched (server.sh).
update_pending() {
  printf '{"game_changed":%s,"mods_changed":%s,"game":"%s","nebula":"%s","from_game":"%s","from_nebula":"%s"}\n' \
    "$1" "$2" "$3" "$4" "${5:-}" "${6:-}" >"$UPDATE_PENDING"
}

# update_pending_fits: an update waits for its first load, and it is the pair of game and Nebula that is installed now.
update_pending_fits() {
  [[ -f "$UPDATE_PENDING" ]] || return 1
  local p; p="$(<"$UPDATE_PENDING")"
  [[ "$(json_get game <<<"$p")" == "$(game_version "$GAME_DIR")" && "$(json_get nebula <<<"$p")" == "$(nebula_version "$MODS_DIR/profile.lock")" ]]
}
# update_mark KEY VALUE: one more field in UPDATE_PENDING, and the list of mods it is about, which the settings may no
# longer have at the next start.
update_mark() {
  python - "$UPDATE_PENDING" "$1" "$2" "$(mods_spec)" <<'PY'
import json, os, sys
path, key, value, mods = sys.argv[1:]
data = json.load(open(path))
data[key] = value
data.setdefault("mods", mods)
with open(path + ".tmp", "w") as f:
    f.write(json.dumps(data) + "\n")
    f.flush()
    os.fsync(f.fileno())
os.replace(path + ".tmp", path)
PY
}
# update_hung: the first load after an update hangs. Judged by how far it came, because a slow disk or a huge save takes many
# minutes without anything being wrong:
#   - It has not begun to read the save, and neither log has had a new line for UPDATE_HUNG_S. After three times as long it counts
#     as hung whatever the logs do: a broken mod can write the same error for ever, and the health check gives up then, too.
#   - It reads the save, and takes three times as long as the last good load of the same save did (data/.last-load, load_watch),
#     and longer than the setting "Save load time-out". Without such a load nothing is said.
# Only when the update changed something: else there is nothing to go back to. A server stopped before that is not judged: its
# first load is watched again at the next start.
update_hung() {
  local p now took line at f last limit
  [[ -f "$UPDATE_PENDING" && -n "${load_started:-}" && -n "${game:-}" ]] || return 1
  p="$(<"$UPDATE_PENDING")"
  [[ "$p" == *'changed":true'* || "$p" == *'changed": true'* ]] || return 1
  now="$(date +%s)"; took=$((now - load_started))
  if ! grep -qE 'Starting dedicated server|Listening server on port' "$game/BepInEx/LogOutput.log" 2>/dev/null; then
    line="$load_started"
    for f in "$game/BepInEx/LogOutput.log" "$PLAYER_LOG"; do
      at="$(stat -c %Y "$f" 2>/dev/null)" || continue
      if ((at > line)); then line="$at"; fi
    done
    ((now - line >= UPDATE_HUNG_S || took >= 3 * UPDATE_HUNG_S)); return
  fi
  last="$(load_last "${DSP_WORLD:-}")"
  [[ -n "$last" ]] && ((took >= 300 && took >= 3 * last)) || return 1
  limit="$(timeout 5 dsp-backup settings get world_load_timeout_min 2>/dev/null)" || return 1
  [[ "$limit" =~ ^[0-9]{1,5}$ ]] && ((10#$limit > 0 && took >= 10#$limit * 60))
}
# update_unfinished: at a start, before the setup looks at the mods. Carries out the rollback of a load that hung, and
# finishes one that was cut short. Once: a rollback ends with UPDATE_PENDING gone.
update_unfinished() {
  [[ -f "$UPDATE_PENDING" ]] || return 0
  local p; p="$(<"$UPDATE_PENDING")"
  if [[ -z "$(json_get undo <<<"$p")" ]]; then
    [[ "$(json_get hung <<<"$p")" == true ]] && update_pending_fits || return 0
  fi
  log "$(update_rollback)"
  # shellcheck disable=SC2034  # read by server.sh's rollback_restart
  DSP_ROLLED_BACK=1
}

# update_on_start: the whole start-time step. Never stops the start on a network problem.
update_on_start() {
  local plan action text want game nebula from_game from_nebula game_changed mods_changed pid
  game_swap_recover "$GAME_DIR" "$(steam_game_dir)"
  if [[ ! -f "$MODS_DIR/managed.txt" ]]; then
    log "Updates: the mods were not put there by this server (no managed.txt), so nothing is updated."
    return 0
  fi
  # A start of the container (not the server's own restart) tries a game update that did not work again at once:
  # somebody may have just made room or wants to sign in again.
  if [[ -z "${DSP_UNATTENDED:-}" && -f "$UPDATE_RECORD" ]]; then update_record clear-steam || true; fi
  while :; do
    game="$(game_version "$GAME_DIR")"
    login_status update-check
    # shellcheck disable=SC2046  # the spec is a list of package names
    plan="$(dsp-mods check "$MODS_DIR" "$game" "$UPDATE_RECORD" $(mods_spec) 2>/tmp/dsp-update-check.err)" || true
    action="$(json_get action <<<"$plan")"; text="$(json_get text <<<"$plan")"
    if [[ -z "$action" ]]; then
      log "Updates: could not check ($(tail -n 1 /tmp/dsp-update-check.err 2>/dev/null | cut -c1-200)); starting with what is installed."
      return 0
    fi
    [[ "$action" == wait ]] || break
    setup_page_start
    login_status waiting-for-nebula "$text"
    log "$text"
    if [[ -n "${DSP_WAIT_ONCE:-}" ]]; then return 2; fi
    sleep "$UPDATE_WAIT_S" &
    pid=$!
    # A request (SIGHUP) ends the wait: server.sh starts again, which carries it out and reads the settings anew.
    # shellcheck disable=SC2064  # the pid is meant to be filled in now
    trap "restart_for=switch; kill $pid 2>/dev/null || true" HUP
    if [[ "${restart_for:-}" != switch ]]; then wait "$pid" || true; fi
    trap 'restart_for=switch' HUP
    if [[ "${restart_for:-}" == switch ]]; then kill "$pid" 2>/dev/null || true; return 0; fi
  done
  want="$(json_get needs_game <<<"$plan")"; nebula="$(json_get nebula <<<"$plan")"
  from_nebula="$(json_get from_nebula <<<"$plan")"; from_game="$game"
  # first_run built the mods anew for a changed list: watched and rolled back like an update.
  game_changed=false; mods_changed="${mods_rebuilt:-false}"
  log "$text"
  case "$action" in
    mods)
      update_backup
      if update_mods; then mods_changed=true; fi ;;
    game)
      update_backup
      if update_game "$want" "$nebula"; then
        game_changed=true
        game="$(game_version "$GAME_DIR")"
        # Built just now by first_run: a second time would put that profile in the place of the one to go back to.
        if [[ "$mods_changed" == true ]] || update_mods; then mods_changed=true; fi
      else
        nebula="$from_nebula"
      fi ;;
  esac
  if [[ "$game_changed" == true || "$mods_changed" == true ]]; then
    update_pending "$game_changed" "$mods_changed" "$game" "$(nebula_version "$MODS_DIR/profile.lock")" "$from_game" "$from_nebula"
  elif update_pending_fits; then
    :  # changed at an earlier start and not loaded since: still watched, with what it goes back to
  elif [[ "$(json_get watch <<<"$plan")" == true || "$action" == game ]]; then
    update_pending false false "$game" "$(nebula_version "$MODS_DIR/profile.lock")" "$game" "$from_nebula"
  fi
  return 0
}

# update_watch GAME_PID LOG SERVER_PID: run in the background by server.sh while an update's first load is pending.
# Nebula's own words for a failed patch end the watch with SIGUSR2 to the server script (which then rolls back);
# the load completing ends it as a success (update_loaded). So does a load that hangs, looked at every 30 seconds.
# A game that ends before any of these is server.sh's to see.
update_watch() {
  local pid="$1" log="$2" server="$3" n=0
  while kill -0 "$pid" 2>/dev/null; do
    # Nebula's failure first: the game goes on loading without Nebula, so both can be in the log by the next look.
    if grep -qE 'Nebula Multiplayer Mod is incompatible with game version|Unhandled exception occurred while patching the game' "$log" 2>/dev/null; then
      kill -USR2 "$server" 2>/dev/null || true
      return 0
    fi
    if grep -q '==== Game load completed ====' "$log" 2>/dev/null; then update_loaded; return 0; fi
    if ((++n % 10 == 0)) && update_hung; then
      log "Updates: the first load after the update hangs"
      update_mark hung true || true
      kill -USR2 "$server" 2>/dev/null || true
      return 0
    fi
    sleep 3
  done
}

# update_loaded: the watched pair loaded; it is remembered as good. When the mods had not changed, that says nothing
# about a list of mods that is held back (mods_held).
update_loaded() {
  [[ -f "$UPDATE_PENDING" ]] || return 0
  local p mods=""; p="$(<"$UPDATE_PENDING")"
  if [[ "$(json_get mods_changed <<<"$p")" != true ]]; then mods="$(mods_spec)"; fi
  update_record good "$(json_get game <<<"$p")" "$(json_get nebula <<<"$p")" "" "$mods"
  if [[ "$(json_get game_changed <<<"$p")" == true || "$(json_get mods_changed <<<"$p")" == true ]]; then
    log "Update done: game $(json_get game <<<"$p"), Nebula $(json_get nebula <<<"$p")"
  fi
  rm -f "$UPDATE_PENDING"
}

# update_rollback [crash]: the watched pair did not load. It is remembered as bad ("crash": the game ended before
# it had loaded, without Nebula's own words; tried again after 24 hours); what changed goes back to the previous
# game and mods. Prints the message (also for the page). A load that hung counts as a crash: it may have been the disk. Only
# the wait until the next try grows then (update_retry_h).
# The field undo is written first and says that the rollback has begun: cut short anywhere, the next start finishes it. The
# wait is noted before that, or a rollback that is carried out twice would count the same hang twice.
update_rollback() {
  [[ -f "$UPDATE_PENDING" ]] || return 1
  local p game nebula why mods="" retry_h again=""; p="$(<"$UPDATE_PENDING")"
  game="$(json_get game <<<"$p")"; nebula="$(json_get nebula <<<"$p")"
  if [[ "$(json_get mods_changed <<<"$p")" == true ]]; then mods="$(json_get mods <<<"$p")"; mods="${mods:-$(mods_spec)}"; fi
  why="$(json_get undo <<<"$p")"
  if [[ -z "$why" ]]; then
    why="${1:-words}"
    if [[ "$(json_get hung <<<"$p")" == true ]]; then why=crash; fi
    if [[ "$why" == crash ]]; then
      retry_h="$(update_retry_h "$game" "$nebula" "$mods" "$(json_get hung <<<"$p")")" || retry_h=""
      update_mark retry_h "$retry_h" || true
    fi
    update_mark undo "$why" || true
  else retry_h="$(json_get retry_h <<<"$p")"; fi
  if [[ "$why" == words ]]; then why=""; fi
  update_record bad "$game" "$nebula" "$why" "$mods" "${retry_h:-}"
  if [[ -n "$why" ]]; then
    case "${retry_h:-}" in 72) again="3 days" ;; 168) again="7 days" ;; *) again="24 hours" ;; esac
    again=" This may have been a one-off, so it is tried again after $again ($(date -d "+${retry_h:-24} hours" '+%Y-%m-%d %H:%M'))."
  fi
  if [[ -n "$mods" ]]; then dsp-mods rollback "$MODS_DIR" >&2 || true; fi
  if [[ "$(json_get game_changed <<<"$p")" == true ]]; then game_swap_back "$GAME_DIR" >&2 || true; fi
  rm -f "$UPDATE_PENDING"
  if [[ -n "$mods" && "$(json_get game_changed <<<"$p")" != true \
        && "$(nebula_version "$MODS_DIR/profile.lock")" == "$nebula" ]]; then
    echo "The server did not load with the changed mods (game $game, Nebula $nebula); went back to the mods from before.$again"
  elif [[ -n "$mods" || "$(json_get game_changed <<<"$p")" == true ]]; then
    echo "Nebula $nebula did not load with game $game; went back to game $(game_version "$GAME_DIR") with Nebula $(nebula_version "$MODS_DIR/profile.lock"). The next Nebula release is tried by itself.$again"
  else
    echo "Nebula $nebula did not load with game $game. The server waits for a Nebula release that supports it.$again"
  fi
}

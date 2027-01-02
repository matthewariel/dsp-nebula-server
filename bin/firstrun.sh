# shellcheck shell=bash
# First-run setup, sourced by server.sh and steam-login.sh (after lib.sh). In server mode it runs before the
# server whenever something is missing, and does nothing at all when everything is there:
#   1. Steam sign-in   no saved sign-in in /steam: the setup page shows the Steam window until somebody signs in
#   2. Game            no game in /game: the signed-in Steam client downloads it, then it is moved to /game
#   3. Mods            no mod profile in /mods: BepInEx, Nebula and its dependencies come from Thunderstore
# Keeping the game and the mods up to date afterwards is update.sh's part (AUTO_UPDATE).
# Environment: SETUP=off (never run this; missing parts are errors, as before), NEBULA_VERSION (a version; empty or
#   "latest": the newest), MODS (more Thunderstore packages, "Author-Name"
#   or "Author-Name-1.2.3", separated by spaces or commas); in mode server these two are settings (the WebUI wins,
#   read as DSP_CFG_NEBULA_VERSION and DSP_CFG_MODS: lib.sh, settings_load), GAME_STALL (seconds without any download progress
#   before giving up, default 600), LOGIN_URL (address of the setup page, only for the log), NOVNC_PORT.

# Left by the server when Steam asked for a sign-in again; the next first_run then opens the sign-in page.
SIGN_IN_MARK=/steam/.sign-in-needed
MODS_KEEP_NOTE=/mods/user/README.txt

# The view of the Steam window while somebody has to sign in: websockify on 127.0.0.1:6081 (DSP_VNC_WS) carries it
# to x11vnc, which listens on localhost only. The page itself is dsp-web on port NOVNC_PORT (6080), which relays
# /websockify to it only while a sign-in needs it. With the WebUI on (DSP_WEBUI=on, entrypoint.sh) dsp-web runs all
# the time already; otherwise (WEBUI=off, the steam-login mode, an added mode) it runs here as the setup page only
# (dsp-web --setup-only), and port NOVNC_PORT is closed again once the page is not needed, as in 1.0.
setup_page_start() {
  [[ -z "${SETUP_PAGE_PID:-}" ]] || return 0
  local ws="${DSP_VNC_WS:-127.0.0.1:6081}"
  websockify "${ws%:*}:${ws##*:}" localhost:5900 >/tmp/novnc.log 2>&1 &
  SETUP_PAGE_PID=$!
  SETUP_WEB_PID=""
  if [[ "${DSP_WEBUI:-}" != on ]]; then
    "${DSP_WEB_CMD:-/usr/local/bin/dsp-web}" --setup-only &
    SETUP_WEB_PID=$!
  fi
}
setup_page_stop() {
  vnc_stop
  if [[ -n "${SETUP_WEB_PID:-}" ]]; then kill "$SETUP_WEB_PID" 2>/dev/null || true; fi
  SETUP_WEB_PID=""
  [[ -n "${SETUP_PAGE_PID:-}" ]] || return 0
  kill "$SETUP_PAGE_PID" 2>/dev/null || true
  SETUP_PAGE_PID=""
}
# setup_page_follow GAME_PID LOG: run in the background by server.sh while the page is open. Shows the server as
# running once the game has loaded (LOG is BepInEx's LogOutput.log, emptied before the game starts), then closes
# the page. A game that ends before that is shown as a failed start. When the line never comes (another Nebula
# version may word it differently), 30 minutes after Nebula began to listen count as loaded. When Nebula has not
# even begun to listen 30 minutes after the start, the page says so (DETAIL is what it showed so far) and keeps
# following: the game may still load, and this ends with the game in any case.
# FOLLOW_LONG (seconds, default 1800) is only there for the tests.
setup_page_follow() {
  local pid="$1" log="$2" detail="${3:-}" listening="" begun=$SECONDS told=""
  until grep -q '==== Game load completed ====' "$log" 2>/dev/null; do
    if ! kill -0 "$pid" 2>/dev/null; then
      login_status failed "The server stopped while it was starting. The container log says why; often there is not enough memory."
      return 0
    fi
    if [[ -z "$listening" ]] && grep -q 'Listening server on port' "$log" 2>/dev/null; then listening=$SECONDS; fi
    if [[ -n "$listening" ]] && ((SECONDS - listening >= ${FOLLOW_LONG:-1800})); then break; fi
    if [[ -z "$listening$told" ]] && ((SECONDS - begun >= ${FOLLOW_LONG:-1800})); then
      told=1
      login_status server-loading "${detail:+$detail. }Still loading after $(( ${FOLLOW_LONG:-1800} / 60 )) minutes."
    fi
    sleep 3
  done
  login_status server-running
  sleep 10  # let the page pick the state up
  setup_page_stop
}
vnc_start() { pgrep -x x11vnc >/dev/null || x11vnc -display "$DISPLAY" -localhost -forever -shared -nopw -quiet -bg -o /tmp/x11vnc.log >/dev/null; }
vnc_stop() { pkill -x x11vnc 2>/dev/null || true; }
setup_where() { echo "${LOGIN_URL:-the WebUI of this container (port ${NOVNC_PORT:-6080} inside the container)}"; }

# steam_sign_in [STEAM ARGS]: shows Steam's own sign-in window on the page and waits until somebody has signed
# in, then lets Steam save the session and closes it. Installs the Steam client first when it is missing.
# shellcheck disable=SC2120  # steam-login.sh passes switches, the first-run setup passes none
steam_sign_in() {
  # The step comes first, so the page has something to show during the Wine calls below (status.json may not
  # exist yet, or still hold the server's last state after an expired sign-in).
  # The first start makes the Wine prefix and installs Steam; the page shows both as steps of their own.
  if ! prefix_ready; then login_status wine-prefix
  elif [[ -z "$(steam_exe)" ]]; then login_status steam-install
  else login_status starting
  fi
  vnc_start
  init_prefix
  if [[ -z "$(steam_exe)" ]]; then login_status steam-install; fi
  install_steam
  steam_fonts
  steam_set_offline 0
  login_status starting
  start_steam "$@"
  local state=starting gone=0
  until steam_logged_in && [[ -f "$STEAM_DIR/config/loginusers.vdf" ]]; do
    if steam_account_asked; then steam_account_restart; fi   # Keep the old account
    if [[ "$state" == starting ]] && steam_window_up; then state=waiting-for-sign-in; login_status "$state"; fi
    # Steam restarts itself while it updates, so only a longer absence counts as gone.
    if steam_running; then gone=0; elif ((++gone >= 20)); then
      # The page keeps this state (not "failed"): it shows the Steam window's last picture with its own text.
      login_status steam-stopped
      log "ERROR: Steam is no longer running and nobody signed in. Look at /data/logs/steam-wine.log, then start this container again." >&2
      hold_then_exit 1
    fi
    sleep 3
  done
  # Nobody needs the window anymore: close the view of it at once, before Steam saves (the page covers it).
  vnc_stop
  login_status saving
  log "Steam is signed in. Saving the session, about a minute."
  # In the background, so a stop request is handled at once (a trap waits for the command in the foreground).
  sleep 30 &
  wait $! || true
  steam_shutdown
  if steam_account_asked; then steam_account_restart; fi
  rm -f "$SIGN_IN_MARK"
  # When the old account waits for its way back: from here on a start goes on with the new one.
  if [[ -n "$(steam_account_phase)" ]]; then dsp-steam signed || log "WARNING: Steam account: the sign-in page opens once more at the next start"; fi
}

# For the log and the page, when Steam says so (steam_not_owned).
NOT_OWNED="Steam says that the account that is signed in does not own Dyson Sphere Program. Use the account that owns it: \"Use another Steam account\" in the WebUI, or dsp-steam switch in the container's console."
# game_download MODE: lets the signed-in Steam client download the game into its own library (steam_game_dir).
# The app record says "update required" (app_manifest_stub), so Steam downloads the newest public build by itself.
#   install  the first start: a sign-in Steam asks for opens the sign-in page; anything else is a setup failure
#   update   update.sh: the same, but an unattended start (DSP_UNATTENDED, a restart for an update) or a second
#            sign-in drops the update instead (return 1), and so does a stalled download. The setup page shows it
#            as "game-update" with DETAIL_PREFIX in front of the progress.
# Returns 0 once Steam reports the game installed, with Steam closed.
game_download() {
  local mode="${1:-install}" used sig prev="" quiet=0 asking=0 again=0 text step shown=- phase stall="${GAME_STALL:-600}"
  local state=game-download prefix="${DETAIL_PREFIX:-}"
  [[ "$mode" == update ]] && state=game-update
  [[ "$stall" =~ ^[0-9]+$ ]] || stall=600
  app_installed && return 0
  login_status "$state" "${prefix}Starting Steam"
  # A record that is already there belongs to a download that was cut short: Steam picks it up again. One that
  # says "installed" while Steam's folder has no game is left from a move that was cut short: start over.
  if [[ ! -f "$(app_manifest)" ]] || [[ "$(app_state_flags)" == 4 ]]; then app_manifest_stub; fi
  steam_set_offline 0
  # Read by content_log_app in lib.sh.
  CONTENT_MARK="$(log_mark "$STEAM_DIR/logs/content_log.txt")"; export CONTENT_MARK
  start_steam -silent
  until app_installed; do
    if steam_account_asked; then steam_account_restart; fi   # signed in with the wrong account
    if steam_not_owned; then
      [[ "$mode" == update ]] || setup_failed "$NOT_OWNED"
      log "Updates: $NOT_OWNED"
      steam_shutdown
      return 1
    fi
    if steam_needs_login; then
      # Five checks in a row, so a state Steam only passes through does not count.
      if ((++asking >= 5)); then
        if [[ "$mode" == update ]] && [[ -n "${DSP_UNATTENDED:-}" || "$again" == 1 ]]; then
          log "Updates: Steam needs a new sign-in before the game can be updated. Restart the container and open $(setup_where) to sign in."
          notice_add steam-sign-in
          steam_shutdown
          return 1
        fi
        ((again == 0)) || setup_failed "Steam asks for a sign-in again right after one. Details: /data/logs/steam-wine.log"
        again=1; asking=0
        log "Setup: the saved Steam sign-in has expired. Open $(setup_where) and sign in again."
        steam_shutdown
        steam_sign_in
        log "Game: downloading with Steam"
        login_status "$state" "${prefix}Starting Steam"
        steam_set_offline 0
        start_steam -silent
      fi
    else
      asking=0
    fi
    # Steam makes this folder only once a download begins; until then there is nothing to count.
    used="$(du -sk "$STEAM_DIR/steamapps/downloading" 2>/dev/null | cut -f1 || true)"
    phase="$(game_phase)"
    text="$(game_progress "${used:-0}")"
    if [[ "$phase" == Downloading && -n "$text" ]]; then game_speed "${used:-0}" "$(date +%s%3N)"; else game_speed; fi
    case "$phase" in
      ""|Downloading|Preallocating|Reconfiguring) text+="$SPEED_TEXT" ;;
      Verifying*) text="Checking the files" ;;
      Committing) text="Finishing" ;;
      *) text="${text:-$phase}" ;;
    esac
    login_status "$state" "${prefix}${text:-Starting Steam}"
    # One log line per 10 percent or new step, not one per check.
    step="${text%%[0-9]%*}"
    if [[ -n "$text" && "$step" != "$shown" ]]; then log "Game: $text"; shown="$step"; fi
    sig="${used:-0}:$(content_log_app | wc -l):$(steam_login_state)"
    if [[ "$sig" == "$prev" ]]; then quiet=$((quiet + 3)); else quiet=0; prev="$sig"; fi
    if ((quiet >= stall)); then
      [[ "$mode" == update ]] || setup_failed "Steam is not downloading the game. Check the internet connection, and that this Steam account owns the game. If it does not: \"Use another Steam account\" in the WebUI, or dsp-steam switch in the container's console."
      log "Updates: Steam is not downloading the game update; staying on the game that is installed."
      steam_shutdown
      return 1
    fi
    sleep 3
  done
  log "Game: download complete"
  steam_shutdown
}

# The first start: downloads the game, then moves it to /game and makes Steam forget it, so Steam can never
# update the server's copy by itself (update.sh does that, only to a build Nebula is made for).
game_install() {
  local lib; lib="$(steam_game_dir)"
  if ! app_installed; then
    log "Game: downloading with Steam (about 2 GB, 5 GB on disk)"
    game_download install
  fi
  login_status game-move "Moving the game into place"
  game_adopt "$lib" /game || setup_failed "Could not move the game from Steam's folder to /game. Is there enough free disk space?"
  rm -f "$(app_manifest)"
  rmdir "$lib" 2>/dev/null || true
  log "Game: version $(game_version /game) is in /game"
}

# What the mod profile should hold: Nebula (its dependencies, BepInEx among them, follow by themselves) plus MODS.
# Nebula without a version (NEBULA_VERSION empty or "latest") is the newest; with AUTO_UPDATE it stays the newest.
mods_spec() {
  local nebula="${DSP_CFG_NEBULA_VERSION-${NEBULA_VERSION:-}}" spec=nebula-NebulaMultiplayerMod extra
  [[ -z "$nebula" || "${nebula,,}" == latest ]] || spec+="-$nebula"
  extra="${DSP_CFG_MODS-${MODS:-}}"; read -ra extra <<<"${extra//,/ }"
  echo "$spec${extra[*]:+ ${extra[*]}}"
}
# spec_names SPEC...: the package names without versions ("Author-Name"), sorted, one line.
spec_names() {
  local s out=()
  for s in "$@"; do
    if [[ "$s" =~ ^(.+)-[0-9][A-Za-z0-9_.]*$ ]]; then out+=("${BASH_REMATCH[1]}"); else out+=("$s"); fi
  done
  printf '%s\n' "${out[@]}" | LC_ALL=C sort -u | paste -sd' '
}
# Build when there is no profile, or when ours (managed.txt holds what it was built from, or "incomplete" while a
# build is under way) no longer matches the settings: another list of packages, or a version given in the settings
# that the profile does not have. A package named without a version matches whatever version the profile has;
# moving it to the newest is the update's part (update.sh). A profile somebody else put there (no managed.txt) is
# never touched.
mods_needed() {
  local m="${DSP_MODS_DIR:-/mods}" managed s
  [[ -d "$m/BepInEx/core" ]] || return 0
  [[ -f "$m/managed.txt" && -w "$m" ]] || return 1
  managed="$(<"$m/managed.txt")"
  [[ "$managed" != incomplete ]] || return 0
  local -a want have
  read -ra want <<<"$(mods_spec)"; read -ra have <<<"$managed"
  [[ "$(spec_names "${want[@]}")" == "$(spec_names "${have[@]}")" ]] || return 0
  for s in "${want[@]}"; do
    if [[ "$s" =~ -[0-9][A-Za-z0-9_.]*$ ]] && ! grep -qxF -- "$s" "$m/profile.lock" 2>/dev/null; then return 0; fi
  done
  return 1
}
mods_install() {
  local spec; spec="$(mods_spec)"
  login_status mods
  # shellcheck disable=SC2086  # the spec is a list of package names
  if dsp-mods build /mods $spec; then
    # The mods from before are kept: the first load of the new ones is watched (update_on_start).
    if [[ -f /mods/.previous/managed.txt ]]; then mods_rebuilt=true; fi
    mkdir -p /mods/user
    [[ -e "$MODS_KEEP_NOTE" ]] || printf '%s\n' "Your own mods go in this folder: Thunderstore zip files as downloaded, plugin folders, or single .dll files." \
      "They are added at every server start. Players need the same mods." >"$MODS_KEEP_NOTE"
  elif [[ -d /mods/BepInEx/core && "$(cat /mods/managed.txt 2>/dev/null)" != incomplete ]]; then
    log "WARNING: could not rebuild the mods ($spec); keeping the ones that are there"
  else
    setup_failed "Could not download the mods from Thunderstore. Check the internet connection, then start again."
  fi
}

first_run() {
  local need_login=0 need_game=0 need_mods=0
  [[ -n "$(steam_exe)" && -f "$STEAM_DIR/config/loginusers.vdf" && ! -e "$SIGN_IN_MARK" ]] || need_login=1
  # The old account is set aside and nobody has signed in yet, also after a restart of the container.
  if [[ "$(steam_account_phase)" == waiting ]]; then
    need_login=1
    log "Steam account: waiting for a new sign-in. To go back to the old account: \"Keep the old account\" in the WebUI, or dsp-steam keep-old in the container's console."
  fi
  game_present || need_game=1
  if mods_needed; then
    if updates_on && mods_held; then
      log "Mods: the server did not load with the mods set now, so it starts with the ones from before. Change back" \
        "what you changed last (WebUI, Settings > Game > Extra mods, or Settings > Updates > Nebula version)."
    else need_mods=1; fi
  fi
  ((need_login + need_game + need_mods)) || return 0
  if ((need_game)) && [[ ! -w /game ]]; then die "No game in /game, and the folder is read-only, so Steam cannot download it there. Mount /game writable."; fi
  if ((need_mods)) && [[ ! -w /mods ]]; then die "No mods in /mods, and the folder is read-only, so they cannot be downloaded there. Mount /mods writable."; fi
  trap 'log "Stop requested: closing Steam"; steam_shutdown; exit 0' TERM INT
  if ((need_login + need_game)); then
    setup_page_start
    if ((need_login)); then
      log "Setup: open $(setup_where) and sign in to Steam (QR code or password)."
      steam_sign_in
    else
      log "Setup: progress is shown here and on $(setup_where)."
    fi
    if ((need_game)); then game_install; fi
  fi
  if ((need_mods)); then mods_install; fi
  # The page stays open while the server starts and loads; server.sh closes it once the game is loaded.
  if [[ -n "${SETUP_PAGE_PID:-}" ]]; then login_status server-starting; fi
  trap - TERM INT
  log "Setup: done"
}

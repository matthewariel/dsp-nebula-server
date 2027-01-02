#!/usr/bin/env bash
# One-time Steam sign-in on its own, for setups that keep it apart from the server. Shows the Steam
# window on a small setup page (noVNC next to instructions) so the account owner can scan the QR code or type the
# password and Steam Guard code themselves. The sign-in is remembered in the /steam volume.
# The server mode does the same by itself when no sign-in is saved: see firstrun.sh.
#   steam-login --another    sets the saved sign-in aside first, so another account can sign in
#   steam-login --keep-old   brings that one back and ends; possible until the server has run with the new account
# The server must not run at the same time: both use the same Steam folder.
set -euo pipefail
source /usr/local/bin/lib.sh
source /usr/local/bin/firstrun.sh
mkdir -p /data/logs
# The page lists the steps up to the saved sign-in only; this mode ends there.
LOGIN_LAST=save-sign-in
storage_check
login_status starting
case "${1:-}" in
  "") steam_account_apply ;;
  --another)
    # Once per change: a container that is started again after its sign-in would sign the new account out.
    steam_account_apply
    if [[ "$(steam_account_phase)" == signed ]]; then
      log "Steam account: a new account has signed in already. To choose again, go back with steam-login --keep-old first."
    else steam_account_apply switch; fi ;;
  --keep-old) steam_account_apply keep-old; log "Done. Start the server next."; exit 0 ;;
  *) die "steam-login knows --another and --keep-old, not '$1'" ;;
esac
start_display
# The page is up before Steam is, so a first run shows each step of the install (Wine, Steam) as it happens.
setup_page_start
log "Open $(setup_where) and sign in to Steam (QR code or password)."
# Steam closes itself (steam_shutdown), so the saved session is written out properly.
trap 'log "Stop requested: closing Steam"; steam_shutdown; exit 0' TERM INT
# shellcheck disable=SC2086  # STEAM_ARGS is a list of switches
steam_sign_in ${STEAM_ARGS:-}
login_status signed-in
log "Done. The sign-in is saved; this container now stops. Start the server next."
sleep 10  # let the page pick the state up

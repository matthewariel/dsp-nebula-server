#!/usr/bin/env bash
# One-time Steam sign-in on its own, for setups that keep it apart from the server. Shows the Steam
# window on a small setup page (noVNC next to instructions) so the account owner can scan the QR code or type the
# password and Steam Guard code themselves. The sign-in is remembered in the /steam volume.
# The server mode does the same by itself when no sign-in is saved: see firstrun.sh.
set -euo pipefail
source /usr/local/bin/lib.sh
source /usr/local/bin/firstrun.sh
mkdir -p /data/logs
# The page lists the steps up to the saved sign-in only; this mode ends there.
LOGIN_LAST=save-sign-in
storage_check
login_status starting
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

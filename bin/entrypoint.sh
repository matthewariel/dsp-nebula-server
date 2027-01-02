#!/usr/bin/env bash
# Modes: server (default) | steam-login | shell.
#   health is the image's HEALTHCHECK (Dockerfile), not a mode to start a container with.
# An image built on this one can add modes: an executable /usr/local/lib/dsp-nebula-server/modes/<name> is run for
# mode <name>, after the switch to PUID:PGID, with DSP_MODE=<name> and the container's arguments.
set -euo pipefail

# Health check, run by Docker as root next to whatever the container runs. Healthy when this container does not
# run the server (another mode), when the server listens on its port, or while the first-run setup is busy
# (signing in, downloading; the setup page shows how far it is). One short line for `docker inspect`.
if [[ "${1:-}" == health ]]; then
  [[ "$(cat /tmp/dsp-mode 2>/dev/null || echo server)" == server ]] || { echo "not a server container"; exit 0; }
  # The port the server logged at this start (Nebula's setting), else Nebula's default.
  port="$(grep -m1 -o 'Listening server on port [0-9]*' /data/game/BepInEx/LogOutput.log 2>/dev/null | grep -o '[0-9]*$' || true)"
  port="${port:-8469}"
  # A listening socket, looked up without connecting: a bare connect makes Nebula log an error with a stack trace.
  if [[ -n "$(ss -Hltn "sport = :$port" 2>/dev/null)" ]]; then echo "server listens on $port"; exit 0; fi
  status="$(cat /tmp/dsp-login/status.json 2>/dev/null || true)"
  state="$(sed -n 's/.*"state":"\([a-z-]*\)".*/\1/p' <<<"$status")"
  # When the step began, so a newer text during the same step does not extend the time it gets.
  since="$(sed -n 's/.*"step_since":\([0-9]*\).*/\1/p' <<<"$status")"
  [[ -n "$since" ]] || since="$(sed -n 's/.*"since":\([0-9]*\).*/\1/p' <<<"$status")"
  case "$state" in
    wine-prefix|steam-install|starting|waiting-for-sign-in|saving|game-download|game-move|mods) echo "first-run setup: $state"; exit 0 ;;
    update-check|backup|game-update) echo "updating: $state"; exit 0 ;;
    # On purpose: no Nebula supports this game build yet, and the log says so. Nothing to restart.
    waiting-for-nebula) echo "waiting for a Nebula release for this game build"; exit 0 ;;
    # The setup has just finished and the server is loading; the start period is long gone after a long setup.
    server-starting|server-loading|rolled-back) if (($(date +%s) - ${since:-0} < 1800)); then echo "server starting after setup"; exit 0; fi ;;
    # A switch of worlds: the stop's save, then the next world's load (large worlds take minutes).
    switching) if (($(date +%s) - ${since:-0} < 1800)); then echo "switching worlds"; exit 0; fi ;;
    # Save and stop (WebUI): the save, then the game stays stopped on purpose until Start server is pressed.
    stopping) if (($(date +%s) - ${since:-0} < 1800)); then echo "saving and stopping"; exit 0; fi ;;
    stopped) echo "the server was stopped from the WebUI"; exit 0 ;;
    # No world could be loaded; the server waits on purpose for another to be picked (WebUI, or dsp-backup world
    # load). Healthy, like waiting-for-nebula: a restart (an autoheal container) would only land here again and
    # interrupt the WebUI, where it is fixed.
    needs-attention) echo "needs attention: no world could be loaded; see the WebUI or the log"; exit 0 ;;
  esac
  echo "server does not listen on $port"
  exit 1
fi

# What this image can do: the built-in modes, plus any added ones (see the top).
modes_dir=/usr/local/lib/dsp-nebula-server/modes
modes="server steam-login shell"
for f in "$modes_dir"/*; do
  name="${f##*/}"
  if [[ -f "$f" && -x "$f" && "$name" =~ ^[a-z][a-z0-9-]*$ && " $modes " != *" $name "* ]]; then modes+=" $name"; fi
done
mode="${1:-server}"
case " $modes " in
  *" $mode "*) ;;
  *) echo "Unknown mode '$mode'. This image has: ${modes// /, }." >&2; exit 2 ;;
esac

# Started as root: make the mounted folders belong to the dsp user (PUID/PGID, e.g. 99/100 on Unraid),
# then run everything else without root.
if [[ "$(id -u)" == 0 ]]; then
  # Also when a form was left empty: a guess would hand every file to another user.
  if ! [[ "${PUID:-}" =~ ^[1-9][0-9]*$ && "${PGID:-}" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: PUID is '${PUID:-}' and PGID is '${PGID:-}'. Both must be numbers above 0: 99 and 100 on Unraid, elsewhere what \`id -u\` and \`id -g\` show. Correct them in the container's settings, then start it again." >&2
    exit 1
  fi
  # The server always writes to /data and /steam. Only a mount that is read-only by itself ends the start here. That root
  # may not write says nothing: on a network share (NFS with root_squash), or without the right DAC_OVERRIDE, only PUID may.
  if [[ "$mode" =~ ^(server|steam-login)$ ]]; then
    for d in /data /steam; do
      at="$d"
      if [[ -d /appdata ]] && ! mountpoint -q "$d"; then at=/appdata; if [[ -d "/appdata$d" ]]; then d="/appdata$d"; else d=/appdata; fi; fi
      [[ "$(findmnt -n -o OPTIONS --target "$d" 2>/dev/null)" =~ ^ro(,|$) ]] || continue
      echo "ERROR: The folder mounted at $at is read-only, and the server has to write there. Mount it writable (Unraid: Edit, then Edit beside the path, Access Mode: Read/Write), then start the container again." >&2
      exit 1
    done
  fi
  [[ "$(id -g dsp)" == "$PGID" ]] || groupmod -o -g "$PGID" dsp
  [[ "$(id -u dsp)" == "$PUID" ]] || usermod -o -u "$PUID" dsp
  chown "$PUID:$PGID" /home/dsp
  # One folder for everything: a volume at /appdata holds steam/, game/, mods/ and data/, and the usual four
  # paths become links into it. A path with a volume of its own stays as it is.
  if [[ -d /appdata ]]; then
    cd /
    for d in steam game mods data; do
      mkdir -p "/appdata/$d"
      if [[ -L "/$d" ]] || mountpoint -q "/$d"; then continue; fi
      rmdir "/$d" && ln -s "/appdata/$d" "/$d"
    done
    [[ "$(stat -c %u:%g /appdata)" == "$PUID:$PGID" ]] || chown "$PUID:$PGID" /appdata
    cd /data
  fi
  # Save backups: their own volume at /backups, else a folder next to the others (dsp-backup finds either).
  if [[ -d /appdata && ! -d /backups ]]; then mkdir -p /appdata/backups; fi
  for d in /data /steam /game /mods /appdata/backups; do
    [[ -d "$d" ]] || continue
    # Only when the folder itself has the wrong owner, so a large existing folder is not walked on every start.
    # Read-only folders (a game or mods mounted that way) are left alone.
    if [[ -w "$d/." && "$(stat -c %u:%g "$d/.")" != "$PUID:$PGID" ]]; then chown -R "$PUID:$PGID" "$d/."; fi
  done
  # A Backups volume may be a share with other files in it: only the folder itself is given to the user.
  if [[ -d /backups && -w /backups/. && "$(stat -c %u:%g /backups/.)" != "$PUID:$PGID" ]]; then chown "$PUID:$PGID" /backups/.; fi
  # Asked as the user the server runs as. The answer can be wrong on a network share, so this only warns.
  if [[ "$mode" =~ ^(server|steam-login)$ ]]; then
    for d in /data /steam; do
      setpriv --reuid "$PUID" --regid "$PGID" --init-groups test -w "$d/." || echo "WARNING: PUID $PUID and PGID $PGID may not write to $(readlink -f "$d"), and the server has to. If it does not start, give that folder to this user and group, or set PUID and PGID to its owner." >&2
    done
  fi
  # Written again below by the dsp user, whose id may differ from the last start's. The setup page's status is from
  # the last start too (a restarted container keeps /tmp): without this, the health check would read it. And a request
  # made in the first seconds would signal the number in dsp-server.pid, which this start's server has not claimed yet.
  rm -f /tmp/dsp-mode /tmp/dsp-login/status.json /tmp/dsp-web.pid /tmp/dsp-save-stop /tmp/dsp-start /tmp/dsp-steam-request /tmp/dsp-server.pid /tmp/dsp-load-refused
  rm -rf /tmp/dsp-web  # the WebUI's job files, made by the user of the last start
  exec setpriv --reuid "$PUID" --regid "$PGID" --init-groups "$0" "$@"
fi
if [[ -d /appdata && ! -L /data ]] && ! mountpoint -q /data; then echo "A volume at /appdata needs the container to start as root (it then runs as PUID:PGID). Remove the user setting, or mount /steam, /game, /mods and /data one by one." >&2; exit 1; fi
shift || true
# For the health check above.
printf '%s\n' "$mode" >/tmp/dsp-mode 2>/dev/null || true
# The server log the WebUI shows (Server tab): what log() writes in lib.sh, dsp-backup and dsp-web, also on the
# container's output. Kept small: moved to server.log.1 at a start past 1 MiB (and by dsp-backup past 4 MiB).
if [[ "$mode" == server ]]; then
  export DSP_LOG_FILE="${DSP_LOG_FILE:-/data/logs/server.log}"
  mkdir -p "${DSP_LOG_FILE%/*}" 2>/dev/null || true
  if [[ -f "$DSP_LOG_FILE" ]] && (($(stat -c %s "$DSP_LOG_FILE" 2>/dev/null || echo 0) > 1048576)); then
    mv -f "$DSP_LOG_FILE" "$DSP_LOG_FILE.1" 2>/dev/null || true
  fi
fi
# shellcheck source=lib.sh
source /usr/local/bin/lib.sh
if [[ "$mode" == server ]]; then log "Container started (image ${DSP_IMAGE_VERSION:-unknown})"; fi
# A folder in the host's memory (Unraid: a /mnt/<pool> path whose pool does not exist): stop before Steam and the
# game fill it. The shell mode still starts, to look around.
ram="$(storage_ram | tr '\n' ' ')"; ram="${ram% }"
if [[ -n "$ram" && "$mode" != shell ]]; then
  die "Storage: ${ram// /, } is in the server's memory (RAM), not on a disk. On Unraid this happens when the path names a pool that does not exist (/mnt/cache/... needs a pool called cache). Fix the pool's name in Appdata (and Backups), or use the default /mnt/user/appdata/dsp-nebula, then start again. Nothing was downloaded."
fi
# The server can run without backups, so this only warns. Without the line nobody would notice until one is needed.
if [[ "$mode" == server && -d /backups && ! -w /backups/. ]]; then
  log "WARNING: The folder mounted at /backups cannot be written to, so no backups of the saves can be made. Mount it writable (Unraid: Edit, then Edit beside the path, Access Mode: Read/Write) and let it belong to PUID $(id -u) and PGID $(id -g)."
fi
# The WebUI (bin/dsp-web, port 6080 in the container): on all the time in mode server unless WEBUI=off. It runs in a
# subshell that restarts it when it ends (5 s, after five quick ends 60 s); the subshell stays the same process
# across every restart of server.sh (exec), so the page stays up through updates, switches and "needs attention",
# and ends with the container. It ignores SIGHUP (server.sh's switch signal). Without it, the setup page appears
# only while a setup or sign-in needs it (dsp-web --setup-only, firstrun.sh), as in 1.0.
if [[ "$mode" == server && "${WEBUI:-on}" != [Oo][Ff][Ff] ]]; then
  export DSP_WEBUI=on
  ( trap '' HUP; n=0
    while :; do
      began=$SECONDS
      "${DSP_WEB_CMD:-/usr/local/bin/dsp-web}" || true
      if ((SECONDS - began > 60)); then n=0; fi
      n=$((n + 1)); sleep $((n < 6 ? 5 : 60))
    done ) &
fi
# Update notices (bin/dsp-notice): one small loop per container, also with WEBUI=off, that looks twice a day for an
# important release. Started here for the same reasons as the WebUI; it does nothing in a dev build or with the setting off.
# It gets no copy of the multiplayer passwords.
if [[ "$mode" == server ]]; then
  ( trap '' HUP; unset JOIN_PASSWORD COMMANDS_PASSWORD; exec nice -n 19 "${DSP_NOTICE_CMD:-/usr/local/bin/dsp-notice}" loop ) &
fi
case "$mode" in
  shell)       start_display; exec bash "$@" ;;
  # Steam gets no copy of the multiplayer passwords (server.sh does the same).
  steam-login) unset JOIN_PASSWORD COMMANDS_PASSWORD; exec /usr/local/bin/steam-login.sh "$@" ;;
  # DSP_MODE is set here, never taken from outside: server.sh reads it.
  server)      DSP_MODE=server exec /usr/local/bin/server.sh "$@" ;;
  *)           DSP_MODE="$mode" exec "$modes_dir/$mode" "$@" ;;
esac

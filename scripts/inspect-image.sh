#!/usr/bin/env bash
# Looks inside a built image without running it (docker create + export) and fails when something is in it that
# must never be: game files, a Steam client, Steam sign-in data, saves, or parts of images built on this one.
# Also checks the labels and prints the Wine version.
# Usage: scripts/inspect-image.sh IMAGE
set -euo pipefail
image="${1:?usage: scripts/inspect-image.sh IMAGE}"
tmp="$(mktemp -d)"; cid=""
cleanup() { if [[ -n "$cid" ]]; then docker rm "$cid" >/dev/null 2>&1 || true; fi; rm -rf "$tmp"; }
trap cleanup EXIT
fails=0
bad() { echo "FAIL: $*"; fails=$((fails + 1)); }

cid="$(docker create "$image")"
docker export "$cid" | tar -t >"$tmp/files" 2>/dev/null
echo "$(wc -l <"$tmp/files") paths in $image"

# Game files, Steam client, sign-in data and saves, by name, anywhere (case-insensitive).
grep -iE '(^|/)(DSPGAME(\.exe|_Data/)|steam\.exe$|steamclient(64)?\.dll$|steam_api(64)?\.dll$|loginusers\.vdf$|config\.vdf$|ssfn[0-9]+$|[^/]+\.dsv$|appmanifest_[0-9]+\.acf$)' \
  "$tmp/files" >"$tmp/hits" || true
if [[ -s "$tmp/hits" ]]; then bad "game, Steam or sign-in files:"; head -n 20 "$tmp/hits"; fi
# The folders the user's data goes into are empty in the image.
for d in game steam data mods; do
  n="$(grep -c "^$d/." "$tmp/files" || true)"
  ((n == 0)) || bad "/$d is not empty ($n entries)"
done
# Nothing that an image built on this one adds: no extra modes or hooks, no other top-level folders, no other
# programs in /usr/local/bin than ours.
grep -E '^usr/local/lib/dsp-nebula-server/.' "$tmp/files" >"$tmp/extra" || true
sed -n 's|^\([^/]*\)/.*|\1|p' "$tmp/files" | sort -u \
  | grep -v -x -E 'bin|boot|dev|etc|home|lib|lib64|mnt|opt|proc|root|run|sbin|srv|sys|tmp|usr|var|game|steam|data|mods' >>"$tmp/extra" || true
sed -n 's|^usr/local/bin/\(.\)|\1|p' "$tmp/files" \
  | grep -v -x -E 'entrypoint\.sh|lib\.sh|firstrun\.sh|update\.sh|server\.sh|steam-login\.sh|dsp-mods|dsp-notice|dsp-backup|dsp-steam|dsp-stop|dsp-web|websockify' >>"$tmp/extra" || true
if [[ -s "$tmp/extra" ]]; then bad "files this image does not put there:"; head -n 20 "$tmp/extra"; fi
# What must be there.
for f in usr/local/bin/entrypoint.sh usr/local/bin/server.sh usr/local/bin/update.sh usr/local/bin/dsp-mods usr/local/bin/dsp-notice usr/local/bin/dsp-backup usr/local/bin/dsp-steam usr/local/bin/dsp-stop usr/local/bin/dsp-web opt/dsp-login/index.html opt/dsp-login/app.js opt/dsp-login/views.js opt/dsp-login/tracker.js opt/dsp-login/fonts/inter.woff2 opt/dsp-login/fonts/inter-OFL.txt \
         usr/share/doc/dsp-nebula-server/LICENSE usr/share/doc/dsp-nebula-server/THIRD-PARTY-NOTICES.md \
         usr/share/doc/dsp-nebula-server/packages.txt; do
  grep -qx "$f" "$tmp/files" || bad "missing /$f"
done
# websockify's environment ships without pip (THIRD-PARTY-NOTICES.md says so).
grep -qx opt/websockify/bin/websockify "$tmp/files" || bad "missing /opt/websockify/bin/websockify"
if grep -qE '^opt/websockify/(bin/pip|lib/python[^/]+/site-packages/pip/)' "$tmp/files"; then bad "pip is still in /opt/websockify"; fi

label() { docker image inspect -f "{{index .Config.Labels \"$1\"}}" "$image"; }
for l in org.opencontainers.image.source org.opencontainers.image.version org.opencontainers.image.revision \
         org.opencontainers.image.licenses io.github.matthewariel.dsp-nebula-server.nebula io.github.matthewariel.dsp-nebula-server.game; do
  v="$(label "$l")"
  [[ -n "$v" && "$v" != "<no value>" ]] || bad "label $l is empty"
  printf '  %-52s %s\n' "$l" "$v"
done
[[ "$(label org.opencontainers.image.source)" == https://github.com/*/dsp-nebula-server ]] || bad "label source does not name the dsp-nebula-server repository"
[[ "$(docker image inspect -f '{{.Config.User}}' "$image")" == "" ]] || bad "the image must start as root (entrypoint.sh drops to PUID:PGID)"

docker cp "$cid:/usr/share/doc/dsp-nebula-server/packages.txt" "$tmp/packages.txt"
echo "  $(head -n 1 "$tmp/packages.txt")"
echo "  Wine: $(sed -n 's/^wine //p' "$tmp/packages.txt")"
if ((fails)); then echo "$fails problem(s) in $image"; exit 1; fi
echo "OK: $image"

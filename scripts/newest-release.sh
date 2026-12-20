#!/usr/bin/env bash
# Prints the newest release tag among the tags on stdin, one per line, compared by number. Two forms:
#   v<MAJOR>.<MINOR>.<PATCH>  the release tags, e.g. v1.0.0, v1.2.3 (SemVer, no pre-release or build suffix)
#   <nebula>-r<N>             the old tags (Nebula version, then the image's revision), e.g. 0.9.27-r2. They stay
#                             valid and are never moved, but no new ones are made.
# Every v-tag ranks above every old tag. Other tags are ignored. The release workflow moves "latest" (and 1, 1.0)
# only when the tag it builds is the newest, so a fix release for an older line never takes them back.
# Usage: git tag -l | scripts/newest-release.sh            the newest
#        git tag -l | scripts/newest-release.sh --sorted   all release tags, oldest first
set -euo pipefail
n='(0|[1-9][0-9]*)'
sorted() {
  { grep -E "^(v$n\.$n\.$n|[0-9]+\.[0-9]+\.[0-9]+-r[1-9][0-9]*)\$" || true; } \
    | sed -E -e 's/^v([0-9]+)\.([0-9]+)\.([0-9]+)$/1 \1 \2 \3 0 &/' \
             -e 's/^([0-9]+)\.([0-9]+)\.([0-9]+)-r([0-9]+)$/0 \1 \2 \3 \4 &/' \
    | sort -n -k1,1 -k2,2 -k3,3 -k4,4 -k5,5 | cut -d' ' -f6
}
case "${1:-}" in
  --sorted) sorted ;;
  "") sorted | tail -n 1 ;;
  *) echo "usage: $0 [--sorted]" >&2; exit 2 ;;
esac

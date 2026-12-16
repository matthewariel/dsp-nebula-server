#!/usr/bin/env bash
# Prints the newest release tag (<nebula>-r<N>, compared by number) among the tags on stdin, one per line.
# Other tags are ignored. The release workflow moves "latest" only when the tag it builds is the newest, so a
# fix release for an older Nebula never takes "latest" back.
# Usage: git tag -l | scripts/newest-release.sh
set -euo pipefail
grep -E '^[0-9]+\.[0-9]+\.[0-9]+-r[1-9][0-9]*$' \
  | sed -E 's/^([0-9]+)\.([0-9]+)\.([0-9]+)-r([0-9]+)$/\1 \2 \3 \4 &/' \
  | sort -n -k1,1 -k2,2 -k3,3 -k4,4 | tail -n 1 | cut -d' ' -f5

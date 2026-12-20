#!/usr/bin/env bash
# Prints the newest release tag among the tags on stdin, one per line. Two forms, compared by number:
#   <nebula>-r<N>        the older scheme (Nebula version, then the image's revision), e.g. 0.9.27-r2
#   <YYYY>.<MM>.<DD>[.N]  a date, for images whose Nebula comes at run time, e.g. 2026.12.20 or 2026.12.20.2
# A date ranks above every <nebula>-r<N> tag (its first number is the year). Other tags are ignored. The release
# workflow moves "latest" only when the tag it builds is the newest, so a fix release for an older one never takes
# "latest" back.
# Usage: git tag -l | scripts/newest-release.sh
set -euo pipefail
grep -E '^([0-9]+\.[0-9]+\.[0-9]+-r[1-9][0-9]*|[0-9]{4}\.[0-9]{2}\.[0-9]{2}(\.[1-9][0-9]*)?)$' \
  | sed -E -e 's/^([0-9]+)\.([0-9]+)\.([0-9]+)-r([0-9]+)$/\1 \2 \3 \4 &/' \
           -e 's/^([0-9]{4})\.([0-9]{2})\.([0-9]{2})$/\1 \2 \3 0 &/' \
           -e 's/^([0-9]{4})\.([0-9]{2})\.([0-9]{2})\.([0-9]+)$/\1 \2 \3 \4 &/' \
  | sort -n -k1,1 -k2,2 -k3,3 -k4,4 | tail -n 1 | cut -d' ' -f5

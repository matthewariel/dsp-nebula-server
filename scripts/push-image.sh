#!/usr/bin/env bash
# push-image.sh IMAGE:TAG: docker push, tried up to 5 times. ghcr.io now and then refuses an upload with "unknown blob"
# although nothing is wrong with the image; the next try sends only what is missing.
set -euo pipefail
for try in 1 2 3 4 5; do
  if docker push "$1"; then exit 0; fi
  [[ "$try" == 5 ]] && break
  echo "push of $1 failed (try $try of 5); again in $((try * 10)) s"
  sleep "$((try * ${PUSH_WAIT:-10}))"
done
echo "::error::could not push $1" >&2
exit 1

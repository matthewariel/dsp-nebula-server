#!/usr/bin/env bash
# Builds the image from this checkout.
# Usage: scripts/build.sh [TAG ...]
#   With no TAG: dsp-nebula-server:local. Each TAG is a full image name, e.g. ghcr.io/OWNER/dsp-nebula-server:0.9.27-r1.
# The labels get the commit (with "-dirty" when the files the build reads have changes that are not committed),
# the build time and IMAGE_VERSION (default: "dev"). The release workflow sets IMAGE_VERSION to the tag.
# Environment: IMAGE_VERSION, IMAGE_SOURCE (default https://github.com/matthewariel/dsp-nebula-server),
#   DOCKER_BUILD_ARGS (more arguments for docker build, split on spaces).
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tags=("$@"); ((${#tags[@]})) || tags=(dsp-nebula-server:local)

commit="unknown"
if git -C "$repo" rev-parse --git-dir >/dev/null 2>&1; then
  commit="$(git -C "$repo" rev-parse HEAD)"
  # Everything the build reads.
  if [[ -n "$(git -C "$repo" status --porcelain -- Dockerfile bin web LICENSE THIRD-PARTY-NOTICES.md)" ]]; then commit+=-dirty; fi
fi
args=(--build-arg "IMAGE_VERSION=${IMAGE_VERSION:-dev}" --build-arg "IMAGE_COMMIT=$commit"
      --build-arg "IMAGE_CREATED=$(date -u +%Y-%m-%dT%H:%M:%SZ)")
if [[ -n "${IMAGE_SOURCE:-}" ]]; then args+=(--build-arg "IMAGE_SOURCE=$IMAGE_SOURCE"); fi
read -ra extra <<<"${DOCKER_BUILD_ARGS:-}"
for t in "${tags[@]}"; do args+=(-t "$t"); done

echo "Building ${tags[*]} (commit $commit)"
docker build -f "$repo/Dockerfile" "${args[@]}" "${extra[@]}" "$repo"
echo "Built: $(docker image inspect -f '{{.Id}}' "${tags[0]}")"

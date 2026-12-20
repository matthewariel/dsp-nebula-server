#!/usr/bin/env bash
# Prints the notes of a GitHub release, in Markdown:
#   1. the game and Nebula versions it is for, from the Dockerfile's pins (DSP_GAME_VERSION, NEBULA_VERSION)
#   2. the Wine version in the image (when given; the release workflow reads it from scripts/inspect-image.sh)
#   3. the changes: the tag's own message when it is an annotated tag with one, otherwise the commit subjects since
#      the previous release tag (scripts/newest-release.sh --sorted), merges left out
# Usage: scripts/release-notes.sh TAG [WINE_VERSION]   (in a checkout with all tags; TAG may also be a commit or HEAD:
#   then the changes are those since the newest release it contains)
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"
tag="${1:?usage: $0 TAG [WINE_VERSION]}"; wine="${2:-}"
pin() { sed -n "s/^ARG $1=//p" Dockerfile | head -n 1; }
game="$(git show "$tag:Dockerfile" 2>/dev/null | sed -n 's/^ARG DSP_GAME_VERSION=//p' | head -n 1)"
nebula="$(git show "$tag:Dockerfile" 2>/dev/null | sed -n 's/^ARG NEBULA_VERSION=//p' | head -n 1)"
game="${game:-$(pin DSP_GAME_VERSION)}"; nebula="${nebula:-$(pin NEBULA_VERSION)}"
[[ -n "$game" && -n "$nebula" ]] || { echo "release-notes: no DSP_GAME_VERSION or NEBULA_VERSION in the Dockerfile" >&2; exit 1; }

echo "**For Dyson Sphere Program $game and Nebula $nebula** (tested together; the container keeps both up to date by itself)"
echo
if [[ -n "$wine" ]]; then echo "Wine $wine"; echo; fi
echo "## Changes"
echo
message=""
if [[ "$(git cat-file -t "refs/tags/$tag" 2>/dev/null)" == tag ]]; then
  # The annotated tag's message, without the subject line when that is just the tag name, and without a signature.
  message="$(git tag -l --format='%(contents:subject)%0a%(contents:body)' "$tag" \
    | sed -e '/^-----BEGIN PGP SIGNATURE-----$/,$d' -e '/^-----BEGIN SSH SIGNATURE-----$/,$d' \
    | sed -e "1{/^${tag//./\\.}\$/d}" | sed -e '/./,$!d')"
fi
if [[ -n "${message//[[:space:]]/}" ]]; then
  printf '%s\n' "$message"
else
  if [[ -n "$(printf '%s\n' "$tag" | scripts/newest-release.sh)" ]]; then
    # A release tag: the release before it.
    prev="$( { git tag -l | grep -vxF -- "$tag" || true; echo "$tag"; } | scripts/newest-release.sh --sorted \
      | { grep -B1 -xF -- "$tag" || true; } | head -n 1)"
    [[ "$prev" == "$tag" ]] && prev=""
  else
    # A commit, a branch or HEAD: the newest release it contains.
    prev="$(git tag -l --merged "$tag" | scripts/newest-release.sh)"
  fi
  if [[ -n "$prev" ]]; then
    echo "Since $prev:"; echo
    log="$(git log --no-merges --reverse --format='- %s' "$prev..$tag")"
    printf '%s\n' "${log:-- No changes to the repository since $prev (a rebuild).}"
  else
    git log --no-merges --reverse --format='- %s' "$tag"
  fi
fi

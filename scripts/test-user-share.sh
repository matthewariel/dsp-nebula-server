#!/usr/bin/env bash
# Backup scenarios (tests/torture_backup.py) with the dsp-backup of an image, on a file system that treats open files as an
# Unraid user share does. A user share is FUSE: a file that is deleted, or replaced by a rename, while somebody has it open stays in
# its folder under another name (.fuse_hidden...) until it is closed. bindfs, a small FUSE file system, does the same.
# For GitHub's machines: it needs sudo, Docker and, when bindfs is missing, apt.
# Usage: scripts/test-user-share.sh IMAGE [SECONDS]
set -euo pipefail
image="${1:?Usage: scripts/test-user-share.sh IMAGE [SECONDS]}"
seconds="${2:-60}"
cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v bindfs >/dev/null || { sudo apt-get update -qq; sudo apt-get install -y -qq bindfs; }
dir="$(mktemp -d)"
mkdir "$dir/disk" "$dir/share"
trap 'sudo umount "$dir/share" 2>/dev/null; sudo rm -rf "$dir"' EXIT
sudo bindfs -o allow_other "$dir/disk" "$dir/share"
sudo mkdir "$dir/share/t"
# Without this the scenarios would prove nothing new.
sudo python3 -I - "$dir/share/t" <<'PY'
import os, sys
path = os.path.join(sys.argv[1], "open.txt")
with open(path, "w"):
    os.unlink(path)
    if not any(n.startswith(".fuse_hidden") for n in os.listdir(sys.argv[1])):
        sys.exit("a file deleted while it is open is gone at once here: not like a user share")
PY
sudo chown 99:100 "$dir/share/t"
docker run --rm --init --network none --user 99:100 -v "$dir/share/t:/t" -v "$PWD/tests:/tool:ro" --entrypoint python3 "$image" \
  /tool/torture_backup.py --dir /t --dsp-backup /usr/local/bin/dsp-backup --seconds "$seconds" --jobs 4 || {
  echo "What was done in the scenarios that failed (a number runs again only on such a file system):"
  sudo find "$dir/disk/t" -name steps.txt -exec sh -c 'echo "=== $1"; cut -c1-400 "$1"' _ {} \;
  exit 1
}

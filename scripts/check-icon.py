#!/usr/bin/env python3
"""Checks an app icon for the Unraid template: a PNG (not animated), square, 256x256 or 512x512, under 200 KB.
Plain Python, no libraries: it reads the PNG's header and chunk names only.

Usage: python3 scripts/check-icon.py FILE.png
Prints "ok WxH, N KB" and exits 0, or prints why not and exits 1. scripts/set-icon.sh and tests/test-repo.sh use it.
"""
import struct
import sys

SIZES = (256, 512)
MAX_BYTES = 200 * 1024
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def problems(path):
    """(width, height, size, [what is wrong])."""
    try:
        data = open(path, "rb").read()
    except OSError as err:
        return 0, 0, 0, [f"cannot read {path}: {err.strerror or err}"]
    bad = []
    if not data.startswith(SIGNATURE) or len(data) < 33 or data[12:16] != b"IHDR":
        return 0, 0, len(data), ["not a PNG file"]
    width, height = struct.unpack(">II", data[16:24])
    kinds, pos = [], 8
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        kinds.append(kind)
        pos += 12 + n
    if b"IEND" not in kinds:
        bad.append("the PNG is cut short (no IEND)")
    if b"acTL" in kinds:
        bad.append("it is animated (APNG); use a still image")
    if width != height:
        bad.append(f"not square ({width}x{height})")
    elif width not in SIZES:
        bad.append(f"{width}x{height}; it must be 256x256 or 512x512 (scale it down first)")
    if len(data) >= MAX_BYTES:
        bad.append(f"{len(data) // 1024} KB; it must be under {MAX_BYTES // 1024} KB")
    return width, height, len(data), bad


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[3], file=sys.stderr)
        return 2
    w, h, size, bad = problems(argv[1])
    if bad:
        print(f"{argv[1]}: " + "; ".join(bad))
        return 1
    print(f"ok {w}x{h}, {(size + 1023) // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

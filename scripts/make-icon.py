#!/usr/bin/env python3
"""Draws the template icon, assets/icon.png: a star inside a tilted ring of panels, with three nodes on the ring
(the players). Original artwork made only by this script; no game art. Plain Python, no libraries needed.

Usage: python3 scripts/make-icon.py [OUT]   (default assets/icon.png next to this script's folder)
The pixels are the same on every run. This is the original icon and the fallback: a new picture may replace
assets/icon.png (scripts/set-icon.sh; see assets/ICON.md), and tests/test-repo.sh then no longer expects these pixels.
"""
import math
import struct
import sys
import zlib
from pathlib import Path

SIZE = 256          # output pixels
SS = 3              # samples per pixel along each axis (anti-aliasing)

BG_TOP = (16, 24, 48)
BG_BOTTOM = (6, 10, 24)
STAR_CORE = (255, 250, 230)
STAR_EDGE = (255, 176, 64)
GLOW = (255, 150, 40)
RING = (120, 200, 255)
RING_DARK = (40, 90, 150)
NODE = (255, 255, 255)

TILT = math.radians(-20)          # ring rotation in the picture plane
RING_A, RING_B = 0.40, 0.15       # ring half axes, in units of the icon size
RING_W = 0.035                    # ring band thickness
STAR_R = 0.13
CORNER = 0.18                     # rounded corner radius of the background
NODES = (math.radians(200), math.radians(320), math.radians(80))


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def over(dst, src, alpha):
    return mix(dst, src, alpha)


def in_rounded_square(x, y):
    """x, y in 0..1. True inside the background tile."""
    cx = min(max(x, CORNER), 1 - CORNER)
    cy = min(max(y, CORNER), 1 - CORNER)
    return (x - cx) ** 2 + (y - cy) ** 2 <= CORNER ** 2


def ring_coords(x, y):
    """Point relative to the centre, rotated into the ring's frame. Returns (u, v)."""
    dx, dy = x - 0.5, y - 0.5
    c, s = math.cos(-TILT), math.sin(-TILT)
    return dx * c - dy * s, dx * s + dy * c


def ring_hit(u, v):
    """(on the band, front half, angle) for a point in the ring's frame."""
    # Distance from the ellipse, approximated by scaling to a circle.
    r = math.hypot(u / RING_A, v / RING_B)
    ang = math.atan2(v / RING_B, u / RING_A)
    # Band thickness in ellipse units, larger where the ellipse is flat (looks like a band seen at an angle).
    w = RING_W / (RING_B + (RING_A - RING_B) * abs(math.sin(ang)))
    on = abs(r - 1.0) <= w
    front = v > 0
    return on, front, ang


def sample(x, y):
    if not in_rounded_square(x, y):
        return None
    col = mix(BG_TOP, BG_BOTTOM, y)
    # A few fixed background stars.
    for sx, sy, sr in ((0.18, 0.22, 0.008), (0.83, 0.17, 0.006), (0.74, 0.84, 0.007), (0.22, 0.78, 0.005),
                       (0.62, 0.12, 0.004), (0.90, 0.55, 0.005), (0.10, 0.50, 0.004)):
        if (x - sx) ** 2 + (y - sy) ** 2 <= sr ** 2:
            col = (200, 215, 255)
    d = math.hypot(x - 0.5, y - 0.5)
    # Glow around the star.
    col = over(col, GLOW, max(0.0, 1 - d / (STAR_R * 2.6)) ** 2 * 0.55)
    u, v = ring_coords(x, y)
    on, front, ang = ring_hit(u, v)
    # Back half of the ring first, behind the star.
    if on and not front:
        col = RING_DARK
    if d <= STAR_R:
        col = mix(STAR_CORE, STAR_EDGE, (d / STAR_R) ** 1.6)
    if on and front:
        # Panels: dark gaps at regular angles.
        seg = (ang / (2 * math.pi) * 24) % 1.0
        col = RING_DARK if seg < 0.12 else RING
    # Nodes on the ring.
    for a in NODES:
        nu, nv = RING_A * math.cos(a), RING_B * math.sin(a)
        if math.hypot(u - nu, v - nv) <= 0.028 and (nv > 0 or d > STAR_R):
            col = NODE
    return col


def render(size, ss):
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc = [0.0, 0.0, 0.0]
            cover = 0
            for j in range(ss):
                for i in range(ss):
                    c = sample((px + (i + 0.5) / ss) / size, (py + (j + 0.5) / ss) / size)
                    if c is not None:
                        cover += 1
                        for k in range(3):
                            acc[k] += c[k]
            if cover:
                row += bytes(int(round(acc[k] / cover)) for k in range(3))
                row.append(int(round(255 * cover / (ss * ss))))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return rows


def png(rows, size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "assets" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png(render(SIZE, SS), SIZE))
    print(f"wrote {out} ({SIZE}x{SIZE})")


if __name__ == "__main__":
    main()

from __future__ import annotations

import math
from pathlib import Path
import struct


def generate_icon(path: Path) -> Path:
    size = 32
    pixels = bytearray(size * size * 4)
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0

    for y in range(size):
        for x in range(size):
            dx = abs(x - cx) / 14.0
            dy = abs(y - cy) / 14.0
            dist = (dx**0.58 + dy**0.58) ** (1.0 / 0.58)

            r_bg = math.hypot(x - cx, y - cy) / 15.0
            bg_alpha = max(0.0, min(1.0, (1.0 - r_bg) * 10.0))

            t = max(0.0, min(1.0, (x + y) / (2.0 * (size - 1))))
            bg_r = int(26 * (1 - t) + 123 * t)
            bg_g = int(115 * (1 - t) + 63 * t)
            bg_b = int(232 * (1 - t) + 228 * t)

            star_alpha = max(0.0, min(1.0, (0.92 - dist) * 6.0))

            r = int(bg_r * (1.0 - star_alpha) + 255 * star_alpha)
            g = int(bg_g * (1.0 - star_alpha) + 255 * star_alpha)
            b = int(bg_b * (1.0 - star_alpha) + 255 * star_alpha)
            a = int(max(bg_alpha, star_alpha) * 255)

            row = size - 1 - y
            idx = (row * size + x) * 4
            pixels[idx : idx + 4] = bytes((b, g, r, a))

    and_mask = bytes(((size + 31) // 32) * 4 * size)
    bmp_header = struct.pack(
        "<IIIHHIIIIII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        len(pixels) + len(and_mask),
        0,
        0,
        0,
        0,
    )
    image_data = bmp_header + bytes(pixels) + and_mask

    icon_dir = struct.pack("<HHH", 0, 1, 1)
    icon_entry = struct.pack(
        "<BBBBHHII",
        size,
        size,
        0,
        0,
        1,
        32,
        len(image_data),
        6 + 16,
    )
    path.write_bytes(icon_dir + icon_entry + image_data)
    return path

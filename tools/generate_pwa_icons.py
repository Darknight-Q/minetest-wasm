import math
import struct
import sys
import zlib
from pathlib import Path


def _fill_polygon(pixels, points, color):
    height = len(pixels)
    width = len(pixels[0])
    for y in range(max(0, min(p[1] for p in points)), min(height, max(p[1] for p in points))):
        scan_y = y + 0.5
        intersections = []
        for index, (x1, y1) in enumerate(points):
            x2, y2 = points[(index + 1) % len(points)]
            if (y1 <= scan_y < y2) or (y2 <= scan_y < y1):
                intersections.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
        intersections.sort()
        for left, right in zip(intersections[::2], intersections[1::2]):
            for x in range(max(0, math.floor(left)), min(width, math.ceil(right))):
                pixels[y][x] = color


def _png_bytes(size):
    pixels = []
    for y in range(size):
        top = (24, 50, 86)
        bottom = (8, 18, 35)
        blend = y / max(1, size - 1)
        row = []
        for _ in range(size):
            row.append(
                tuple(round(top[i] * (1 - blend) + bottom[i] * blend) for i in range(3))
            )
        pixels.append(row)

    scale = size / 512
    polygons = (
        ([(256, 124), (392, 204), (256, 284), (120, 204)], (140, 222, 129)),
        ([(120, 204), (256, 284), (256, 426), (120, 346)], (57, 158, 95)),
        ([(392, 204), (256, 284), (256, 426), (392, 346)], (35, 112, 75)),
        ([(256, 164), (336, 211), (256, 258), (176, 211)], (198, 244, 151)),
    )
    for points, color in polygons:
        scaled = [(round(x * scale), round(y * scale)) for x, y in points]
        _fill_polygon(pixels, scaled, color)

    raw = b"".join(
        b"\x00" + bytes(channel for pixel in row for channel in pixel)
        for row in pixels
    )

    def chunk(name, data):
        body = name + data
        return (
            struct.pack(">I", len(data))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, size in (
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("apple-touch-icon.png", 180),
    ):
        (output_dir / name).write_bytes(_png_bytes(size))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: generate_pwa_icons.py OUTPUT_DIRECTORY")
    main(Path(sys.argv[1]))

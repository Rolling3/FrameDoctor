"""Draw the FrameDoctor icon and write assets/FrameDoctor.ico and assets/FrameDoctor.png.

Pure Python (zlib and struct only). The design, on a 256 grid: a dark rounded square; a thick
frame-time line that runs steady (green), spikes once (amber) and settles again (green), ending
in a dot, the frame on screen now. Each size is drawn from the same shapes with 4x4
supersampling, the later shape on top, and stored as a PNG inside the ICO.

    uv run python scripts/make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
GRID = 256.0
BACKGROUND = (15, 23, 32)
STEADY = (46, 242, 140)
SPIKE = (255, 176, 32)
SQUARE = (8, 248, 56)  # from, to and corner radius of the background square
STROKE = 22  # line width
STEADY_IN = [(34, 142), (88, 142)]
SPIKE_LINE = [(88, 142), (120, 50), (152, 206), (172, 142)]
STEADY_OUT = [(172, 142), (192, 142)]
DOT = (218, 142, 15)  # centre and radius
SAMPLES = 4


def _segment_distance(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _on_line(px: float, py: float, points: list[tuple[int, int]], half: float) -> bool:
    """Within ``half`` of the polyline: round caps and round joins, as the SVG draws them."""
    return any(_segment_distance(px, py, points[i], points[i + 1]) <= half for i in range(len(points) - 1))


def _in_square(px: float, py: float) -> bool:
    lo, hi, radius = SQUARE
    if not (lo <= px <= hi and lo <= py <= hi):
        return False
    cx = min(max(px, lo + radius), hi - radius)
    cy = min(max(py, lo + radius), hi - radius)
    return math.hypot(px - cx, py - cy) <= radius


def _colour(px: float, py: float, half: float, dot: float) -> tuple[int, int, int] | None:
    """The colour at a point of the 256 grid: the topmost shape that covers it, or None outside the icon."""
    if math.hypot(px - DOT[0], py - DOT[1]) <= dot:
        return STEADY
    if _on_line(px, py, STEADY_OUT, half):
        return STEADY
    if _on_line(px, py, SPIKE_LINE, half):
        return SPIKE
    if _on_line(px, py, STEADY_IN, half):
        return STEADY
    return BACKGROUND if _in_square(px, py) else None


def _pixel(x: int, y: int, size: int) -> tuple[int, int, int, int]:
    scale = GRID / size
    # At 16 px the line would be 1.4 px wide: keep it at least 1.6 px so it does not fade into the square.
    half = max(STROKE / 2, 0.8 * scale)
    dot = max(DOT[2], 1.1 * scale)
    r = g = b = a = 0
    for sy in range(SAMPLES):
        for sx in range(SAMPLES):
            colour = _colour((x + (sx + 0.5) / SAMPLES) * scale, (y + (sy + 0.5) / SAMPLES) * scale, half, dot)
            if colour is not None:
                r, g, b, a = r + colour[0], g + colour[1], b + colour[2], a + 1
    if a == 0:
        return (0, 0, 0, 0)
    return (round(r / a), round(g / a), round(b / a), round(255 * a / SAMPLES**2))


def png(size: int) -> bytes:
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            rows.extend(_pixel(x, y, size))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
            + chunk(b"IEND", b""))


def build_ico() -> bytes:
    images = [png(size) for size in SIZES]
    directory = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, image in zip(SIZES, images, strict=True):
        side = 0 if size == 256 else size  # 0 means 256 in an ICO directory entry
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    return directory + entries + b"".join(images)


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "assets" / "FrameDoctor.ico"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(build_ico())
    (out.parent / "FrameDoctor.png").write_bytes(png(256))
    print(f"wrote {out.name} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

"""The app icon ships every size Windows asks for (taskbar, Start search, Explorer, title bar)."""

from __future__ import annotations

import struct
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
WANTED = {16, 20, 24, 32, 40, 48, 64, 128, 256}  # 100 % to 250 % display scaling


def test_the_icon_holds_every_size_as_a_png_of_that_size() -> None:
    data = (ASSETS / "FrameDoctor.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1)
    sizes = set()
    for i in range(count):
        width, height, _, _, _, bits, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i: 22 + 16 * i])
        image = data[offset: offset + length]
        assert image[:8] == b"\x89PNG\r\n\x1a\n" and bits == 32
        png_width, png_height = struct.unpack(">II", image[16:24])
        assert png_width == png_height == (width or 256) == (height or 256)
        sizes.add(png_width)
    assert sizes == WANTED


def test_the_large_picture_matches_the_largest_icon_size() -> None:
    picture = (ASSETS / "FrameDoctor.png").read_bytes()
    assert struct.unpack(">II", picture[16:24]) == (256, 256)

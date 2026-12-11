"""The type Steam gives each installed app ("Game", "Application", "Tool", ...), read-only.

Steam keeps it in ``appcache\\appinfo.vdf``, a binary cache of the store's app
data. Versions 28 and 29 of the file are read; version 29 stores the key names
in a string table at the end of the file. Anything unexpected (another version,
a cut-off file, a value out of bounds) gives no answer rather than a guess, and
callers then keep the app in the list.

Layout of one app entry: app id (u32), size of the rest (u32), info state
(u32), last change time (u32), access token (u64), SHA-1 of the text form (20
bytes), change number (u32), SHA-1 of the binary form (20 bytes, version 28 and
later), then the app's key-values in binary form.
"""

from __future__ import annotations

import struct
from collections.abc import Collection
from pathlib import Path

MAGIC_28 = 0x07564428
MAGIC_29 = 0x07564429
MAX_APPINFO_BYTES = 256 * 1024 * 1024
ENTRY_HEADER = struct.Struct("<IIIIQ20sI20s")  # app id .. binary SHA-1
# Binary key-value types.
NESTED, STRING, INT32, FLOAT32, POINTER, WIDESTRING, COLOR, UINT64, END, INT64 = 0, 1, 2, 3, 4, 5, 6, 7, 8, 10
FIXED_SIZE = {INT32: 4, FLOAT32: 4, POINTER: 4, COLOR: 4, UINT64: 8, INT64: 8}
MAX_DEPTH = 32


class _Bad(ValueError):
    pass


class _Reader:
    def __init__(self, data: bytes, start: int, end: int, strings: list[str] | None) -> None:
        self.data, self.pos, self.end, self.strings = data, start, end, strings

    def byte(self) -> int:
        if self.pos >= self.end:
            raise _Bad("cut off")
        self.pos += 1
        return self.data[self.pos - 1]

    def cstring(self) -> str:
        stop = self.data.find(b"\x00", self.pos, self.end)
        if stop < 0:
            raise _Bad("unterminated text")
        text = self.data[self.pos:stop].decode("utf-8", errors="replace")
        self.pos = stop + 1
        return text

    def key(self) -> str:
        if self.strings is None:
            return self.cstring()
        if self.pos + 4 > self.end:
            raise _Bad("cut off")
        (index,) = struct.unpack_from("<I", self.data, self.pos)
        self.pos += 4
        if index >= len(self.strings):
            raise _Bad("key outside the string table")
        return self.strings[index]

    def skip(self, count: int) -> None:
        if self.pos + count > self.end:
            raise _Bad("cut off")
        self.pos += count


def _find(reader: _Reader, path: tuple[str, ...], depth: int = 0) -> str | None:
    """The text value at ``path`` (lower-case names) in the map at the reader's position; the
    reader ends after that map. An empty path only skips the map."""
    if depth > MAX_DEPTH:
        raise _Bad("nested too deep")
    found: str | None = None
    while True:
        kind = reader.byte()
        if kind == END:
            return found
        name = reader.key().lower()
        if kind == NESTED:
            follow = len(path) > 1 and name == path[0]
            inner = _find(reader, path[1:] if follow else (), depth + 1)
            if follow and inner is not None:
                found = inner
        elif kind == STRING:
            value = reader.cstring()
            if len(path) == 1 and name == path[0]:
                found = value
        elif kind == WIDESTRING:
            raise _Bad("wide text is not expected")
        elif kind in FIXED_SIZE:
            reader.skip(FIXED_SIZE[kind])
        else:
            raise _Bad(f"unknown value type {kind}")


def _string_table(data: bytes, offset: int) -> list[str]:
    if not 16 <= offset <= len(data) - 4:
        raise _Bad("string table outside the file")
    (count,) = struct.unpack_from("<I", data, offset)
    strings, pos = [], offset + 4
    for _ in range(count):
        stop = data.find(b"\x00", pos)
        if stop < 0:
            raise _Bad("string table cut off")
        strings.append(data[pos:stop].decode("utf-8", errors="replace"))
        pos = stop + 1
    return strings


def app_types(data: bytes, app_ids: Collection[int]) -> dict[int, str]:
    """App id -> type ("game", "application", ...; lower case) for the wanted apps found in ``data``."""
    if len(data) < 8:
        return {}
    magic, _universe = struct.unpack_from("<II", data, 0)
    if magic == MAGIC_29:
        (table,) = struct.unpack_from("<q", data, 8)
        strings: list[str] | None = _string_table(data, table)
        pos, end = 16, table
    elif magic == MAGIC_28:
        strings, pos, end = None, 8, len(data)
    else:
        return {}
    wanted, types = set(app_ids), {}
    while pos + 8 <= end:
        app_id, size = struct.unpack_from("<II", data, pos)
        if app_id == 0:
            break
        body_end = pos + 8 + size
        if size < ENTRY_HEADER.size - 8 or body_end > end:
            raise _Bad("entry outside the file")
        if app_id in wanted:
            reader = _Reader(data, pos + ENTRY_HEADER.size, body_end, strings)
            if reader.byte() == NESTED and reader.key().lower() == "appinfo":
                value = _find(reader, ("common", "type"))
                if value:
                    types[app_id] = value.strip().lower()
        pos = body_end
    return types


def read_app_types(steam_root: Path, app_ids: Collection[int]) -> dict[int, str]:
    """Types of the given apps from Steam's cache; empty when the cache cannot be read."""
    path = steam_root / "appcache" / "appinfo.vdf"
    try:
        if path.stat().st_size > MAX_APPINFO_BYTES:
            return {}
        return app_types(path.read_bytes(), app_ids)
    except (OSError, _Bad, struct.error):
        return {}

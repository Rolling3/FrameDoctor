"""The process-list walker never reads outside the buffer the kernel filled."""

from __future__ import annotations

import ctypes

import pytest

from framedoctor.infrastructure.windows.process_snapshot import _SystemProcessInformation, walk

ENTRY = ctypes.sizeof(_SystemProcessInformation)


def buffer_with(names: list[str], next_offsets: list[int] | None = None) -> ctypes.Array[ctypes.c_char]:
    """Entries back to back, each followed by its UTF-16 name."""
    slot = ENTRY + 64
    buffer = ctypes.create_string_buffer(slot * len(names))
    base = ctypes.addressof(buffer)
    for index, name in enumerate(names):
        info = _SystemProcessInformation.from_address(base + index * slot)
        info.UniqueProcessId = 100 + index
        encoded = name.encode("utf-16-le")
        ctypes.memmove(base + index * slot + ENTRY, encoded, len(encoded))
        info.ImageName.Buffer = base + index * slot + ENTRY
        info.ImageName.Length = len(encoded)
        if next_offsets is not None:
            info.NextEntryOffset = next_offsets[index]
        else:
            info.NextEntryOffset = slot if index + 1 < len(names) else 0
    return buffer


def test_entries_and_names_are_read() -> None:
    found = walk(buffer_with(["game.exe", "steam.exe"]))
    assert [(p.pid, p.name) for p in found] == [(100, "game.exe"), (101, "steam.exe")]


def test_a_name_with_a_lone_surrogate_becomes_a_replacement_character() -> None:
    buffer = buffer_with(["gameXX.exe"])
    info = _SystemProcessInformation.from_address(ctypes.addressof(buffer))
    odd = ("ga" + chr(0xDC00) + "me.exe").encode("utf-16-le", "surrogatepass")
    ctypes.memmove(info.ImageName.Buffer, odd, len(odd))
    info.ImageName.Length = len(odd)
    name = walk(buffer)[0].name
    assert name == "ga" + chr(0xFFFD) + "me.exe"
    name.encode("utf-8")  # must not raise


def test_an_offset_past_the_end_is_refused() -> None:
    with pytest.raises(OSError, match="outside the buffer"):
        walk(buffer_with(["game.exe"], next_offsets=[ENTRY + 64]))


def test_overlapping_entries_are_refused() -> None:
    with pytest.raises(OSError, match="overlap"):
        walk(buffer_with(["game.exe", "x.exe"], next_offsets=[8, 0]))


def test_a_name_outside_the_buffer_is_refused() -> None:
    buffer = buffer_with(["game.exe"])
    info = _SystemProcessInformation.from_address(ctypes.addressof(buffer))
    info.ImageName.Buffer = ctypes.addressof(buffer) + len(buffer) - 2
    with pytest.raises(OSError, match="name lies outside"):
        walk(buffer)

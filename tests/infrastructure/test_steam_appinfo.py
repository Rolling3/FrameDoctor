"""Steam's app cache: the type of each installed app, or no answer when the cache is not as expected."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from framedoctor.infrastructure.games import steam_appinfo
from tests.infrastructure.test_catalog import appinfo_v29


def appinfo_v28(entries: dict[int, str]) -> bytes:
    body = b""
    for app_id, kind in entries.items():
        kv = (b"\x00appinfo\x00" + b"\x00common\x00" + b"\x07size\x00" + struct.pack("<Q", 5)
              + b"\x01type\x00" + kind.encode() + b"\x00\x08\x08\x08")
        rest = struct.pack("<IIQ20sI20s", 0, 0, 0, b"\x00" * 20, 0, b"\x00" * 20) + kv
        body += struct.pack("<II", app_id, len(rest)) + rest
    return struct.pack("<II", steam_appinfo.MAGIC_28, 1) + body + struct.pack("<I", 0)


@pytest.mark.parametrize("build", [appinfo_v28, appinfo_v29])
def test_types_are_read_for_the_wanted_apps(build) -> None:  # type: ignore[no-untyped-def]
    data = build({10: "Game", 20: "Application", 30: "Tool"})
    assert steam_appinfo.app_types(data, [10, 20, 99]) == {10: "game", 20: "application"}


def test_another_version_gives_no_answer() -> None:
    data = appinfo_v29({10: "Game"})
    assert steam_appinfo.app_types(struct.pack("<I", 0x07564427) + data[4:], [10]) == {}


@pytest.mark.parametrize("cut", [20, 40, 60, 90])
def test_a_cut_off_cache_gives_no_answer(tmp_path: Path, cut: int) -> None:
    data = appinfo_v29({10: "Game", 20: "Application"})
    (tmp_path / "appcache").mkdir()
    (tmp_path / "appcache" / "appinfo.vdf").write_bytes(data[:cut])
    assert steam_appinfo.read_app_types(tmp_path, [10, 20]) in ({}, {10: "game"})


def test_an_entry_larger_than_the_file_gives_no_answer(tmp_path: Path) -> None:
    data = bytearray(appinfo_v29({10: "Game"}))
    struct.pack_into("<I", data, 20, 10_000_000)  # the first entry's size
    (tmp_path / "appcache").mkdir()
    (tmp_path / "appcache" / "appinfo.vdf").write_bytes(bytes(data))
    assert steam_appinfo.read_app_types(tmp_path, [10]) == {}


def test_a_key_outside_the_string_table_gives_no_answer(tmp_path: Path) -> None:
    data = bytearray(appinfo_v29({10: "Game"}))
    struct.pack_into("<I", data, 16 + 8 + 60 + 1, 999)  # the "appinfo" key index of the first entry
    (tmp_path / "appcache").mkdir()
    (tmp_path / "appcache" / "appinfo.vdf").write_bytes(bytes(data))
    assert steam_appinfo.read_app_types(tmp_path, [10]) == {}


def test_a_missing_cache_gives_no_answer(tmp_path: Path) -> None:
    assert steam_appinfo.read_app_types(tmp_path, [10]) == {}


def test_deep_nesting_is_refused() -> None:
    nested = b"".join(b"\x00x\x00" for _ in range(steam_appinfo.MAX_DEPTH + 5))
    reader = steam_appinfo._Reader(nested + b"\x08" * 40, 0, len(nested) + 40, None)
    with pytest.raises(steam_appinfo._Bad):
        steam_appinfo._find(reader, ("x",))

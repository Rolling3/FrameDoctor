"""The registry as Windows holds it: a key of the test's own below HKEY_CURRENT_USER\\Software, removed after."""

from __future__ import annotations

import ctypes
import struct
import sys
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from ctypes import wintypes

import pytest

from framedoctor.application.apply_ports import KeyLocation, sha256
from framedoctor.domain.profiles.generic import PREFS_BASE
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.formats.prefs import REG_BINARY, REG_DWORD, djb2, read_settings
from framedoctor.infrastructure.prefs_store import UnityPrefsStore
from framedoctor.infrastructure.windows.registry_values import key_parts, open_key

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the registry exists on Windows only")


def name(setting: str) -> str:
    return f"{setting}_h{djb2(setting)}"


def set_raw(path: str, value_name: str, kind: int, data: bytes) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        advapi = ctypes.WinDLL("advapi32")  # type: ignore[attr-defined]
        advapi.RegSetValueExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                          ctypes.c_void_p, wintypes.DWORD]
        buffer = ctypes.create_string_buffer(data, len(data))
        assert advapi.RegSetValueExW(wintypes.HKEY(key.handle), value_name, 0, kind, buffer, len(data)) == 0


@pytest.fixture
def game_key() -> Iterator[str]:
    """"<company>\\<product>" of a key made for this test; it and its company key are deleted afterwards."""
    import winreg

    company = f"FrameDoctor Test {uuid.uuid4().hex[:12]}"
    relative = f"{company}\\Prefs"
    path = f"Software\\{relative}"
    winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS).Close()
    try:
        set_raw(path, name("Quality"), REG_DWORD, struct.pack("<i", -3))
        set_raw(path, name("Volume"), REG_DWORD, struct.pack("<d", struct.unpack("<f", struct.pack("<f", 0.565))[0]))
        set_raw(path, name("VSync"), REG_BINARY, b"True\x00")
        set_raw(path, name("Blob"), REG_BINARY, b"x" * 5000 + b"\x00")
        set_raw(path, "", 1, "game\x00".encode("utf-16-le"))  # the key's (Default) value, REG_SZ
        yield relative
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, f"Software\\{company}")


def test_values_are_read_with_their_full_size(game_key: str) -> None:
    with open_key(f"Software\\{game_key}") as key:
        assert key.subkeys() == 0
        assert abs((datetime.now(timezone.utc) - key.modified()).total_seconds()) < 300  # written just now
        raw = {v.name: v for v in key.values()}
        assert key.value(name("Volume")) == (REG_DWORD, raw[name("Volume")].data)
        assert key.value("missing") is None
    assert len(raw[name("Volume")].data or b"") == 8  # winreg would give back four bytes
    assert raw[name("Blob")].data is None and raw[name("Blob")].size == 5001


def test_the_store_reads_and_writes_a_key_as_unity_keeps_it(game_key: str) -> None:
    store = UnityPrefsStore()
    location = store.resolve(PREFS_BASE, game_key)
    assert location == KeyLocation(PREFS_BASE, game_key) and not store.is_read_only(location)
    before = store.read(location)
    assert read_settings(before)[0] == {"Quality": "-3", "Volume": "0.565", "VSync": "True", "Blob": "(5001 bytes)"}
    after = SettingsEditor().edit(before, "reg", {"Quality": "2", "Volume": "0.75", "VSync": "False"})
    store.write_atomic(location, after, frozenset({sha256(before)}))
    assert store.read(location) == after
    with open_key(f"Software\\{game_key}") as key:
        assert key.value(name("Volume")) == (REG_DWORD, struct.pack("<d", 0.75))  # still eight bytes
        assert key.value(name("Quality")) == (REG_DWORD, struct.pack("<i", 2))
        assert key.value(name("VSync")) == (REG_BINARY, b"False\x00")
        assert key.value(name("Blob")) == (REG_BINARY, b"x" * 5000 + b"\x00")  # never touched
        assert key.value("") == (1, "game\x00".encode("utf-16-le"))  # nor is the key's (Default) value
    store.write_atomic(location, before, frozenset({sha256(after)}))  # and back, as an undo does
    assert store.read(location) == before


def test_a_missing_key_is_not_created() -> None:
    import winreg

    relative = f"FrameDoctor Test {uuid.uuid4().hex[:12]}\\Prefs"
    assert UnityPrefsStore().resolve(PREFS_BASE, relative) is None
    with pytest.raises(FileNotFoundError):
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\{relative.split(chr(92))[0]}")


@pytest.mark.parametrize("path", ["Software", "System\\x", "Software\\a\\b\\c", "Software\\\\b", "..\\x"])
def test_only_keys_below_software_are_reached(path: str) -> None:
    with pytest.raises(ValueError):
        key_parts(path)

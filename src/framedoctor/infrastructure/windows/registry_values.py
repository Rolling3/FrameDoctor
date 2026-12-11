"""The values of a key below ``HKEY_CURRENT_USER\\Software``, read and set as raw bytes.

``winreg`` gives a ``REG_DWORD`` back as a number from its first four bytes,
which loses the second half of the 8-byte values Unity writes, so values are
read and set through advapi32 directly. Only keys below the current user's
``Software`` key are reached, always in the 64-bit view; a key is never created
or deleted, a value is only set when it is already there, and a key that is a
registry link (or sits below one) is never opened, so a value is set where its
key's name says. One open key serves the check and every write of a change.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime, timedelta, timezone

from framedoctor.infrastructure.formats.prefs import RawValue, carried

KEY_QUERY_VALUE = 0x0001
KEY_SET_VALUE = 0x0002
KEY_WOW64_64KEY = 0x0100
REG_OPTION_OPEN_LINK = 0x0008
REG_LINK = 6
ERROR_SUCCESS = 0
ERROR_FILE_NOT_FOUND = 2
ERROR_MORE_DATA = 234
ERROR_NO_MORE_ITEMS = 259
_LINK_VALUE = "SymbolicLinkValue"
_RETRIES = 3  # times the values are listed again when one grew while they were listed
_MAX_PARTS = 3  # Software\<company>\<product>
_FILETIME_START = datetime(1601, 1, 1, tzinfo=timezone.utc)


class RegistryLinkError(OSError):
    """A key on the way is a registry link: where it leads is not the key its name says."""


def _api() -> ctypes.WinDLL:  # type: ignore[name-defined]
    if sys.platform != "win32":
        raise OSError("the registry exists on Windows only")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    advapi.RegOpenKeyExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.HKEY)]
    advapi.RegCloseKey.argtypes = [wintypes.HKEY]
    advapi.RegQueryInfoKeyW.argtypes = [wintypes.HKEY, wintypes.LPWSTR, wintypes.LPDWORD, wintypes.LPDWORD,
                                        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
                                        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD, ctypes.c_void_p]
    advapi.RegEnumValueW.argtypes = [wintypes.HKEY, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD,
                                     wintypes.LPDWORD, wintypes.LPDWORD, ctypes.c_void_p, wintypes.LPDWORD]
    advapi.RegQueryValueExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.LPDWORD, wintypes.LPDWORD,
                                        ctypes.c_void_p, wintypes.LPDWORD]
    advapi.RegSetValueExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD]
    for name in ("RegOpenKeyExW", "RegCloseKey", "RegQueryInfoKeyW", "RegEnumValueW", "RegQueryValueExW",
                 "RegSetValueExW"):
        getattr(advapi, name).restype = wintypes.LONG
    return advapi


def _check(code: int) -> None:
    if code != ERROR_SUCCESS:
        raise ctypes.WinError(code)  # type: ignore[attr-defined]


def key_parts(path: str) -> list[str]:
    """The keys on the way to ``path`` ("Software\\<company>\\<product>"); ValueError for any other path."""
    parts = path.split("\\")
    if not 2 <= len(parts) <= _MAX_PARTS or parts[0] != "Software" or any(not part for part in parts):
        raise ValueError("only keys below HKEY_CURRENT_USER\\Software are reached")
    return parts


class OpenKey:
    """A key opened by ``open_key``: its values, one value, and setting one that is already there."""

    def __init__(self, api: ctypes.WinDLL, handle: wintypes.HKEY) -> None:  # type: ignore[name-defined]
        self._api = api
        self._handle = handle

    def _info(self) -> tuple[int, int, int, int, int]:
        """(subkeys, values, longest value name, longest value data, last write as a FILETIME)."""
        subkeys, count, name_max, data_max = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
        written = wintypes.FILETIME()
        _check(self._api.RegQueryInfoKeyW(self._handle, None, None, None, ctypes.byref(subkeys), None, None,
                                          ctypes.byref(count), ctypes.byref(name_max), ctypes.byref(data_max),
                                          None, ctypes.byref(written)))
        return (subkeys.value, count.value, name_max.value, data_max.value,
                (written.dwHighDateTime << 32) | written.dwLowDateTime)

    def subkeys(self) -> int:
        return self._info()[0]

    def modified(self) -> datetime:
        """When a value of the key was last written."""
        return (_FILETIME_START + timedelta(microseconds=self._info()[4] // 10)).astimezone()

    def values(self) -> list[RawValue]:
        for _ in range(_RETRIES):
            found = self._all_values()
            if found is not None:
                return found
        raise OSError("the registry values kept changing while they were read")

    def _all_values(self) -> list[RawValue] | None:
        """Every value; None when one grew while they were listed (list them again)."""
        _, _, name_max, data_max, _ = self._info()
        name_buffer = ctypes.create_unicode_buffer(name_max + 1)
        data_buffer = ctypes.create_string_buffer(max(data_max, 1))
        found: list[RawValue] = []
        index = 0
        while True:
            name_size = wintypes.DWORD(name_max + 1)
            data_size = wintypes.DWORD(max(data_max, 1))
            kind = wintypes.DWORD()
            code = self._api.RegEnumValueW(self._handle, index, name_buffer, ctypes.byref(name_size), None,
                                           ctypes.byref(kind), data_buffer, ctypes.byref(data_size))
            if code == ERROR_NO_MORE_ITEMS:
                return found
            if code == ERROR_MORE_DATA:
                return None
            _check(code)
            found.append(carried(name_buffer[:name_size.value], kind.value, data_buffer.raw[:data_size.value]))
            index += 1

    def value(self, name: str) -> tuple[int, bytes] | None:
        """(type, data) of ``name``, or None when it is not there."""
        for _ in range(_RETRIES):
            kind, size = wintypes.DWORD(), wintypes.DWORD()
            code = self._api.RegQueryValueExW(self._handle, name, None, ctypes.byref(kind), None, ctypes.byref(size))
            if code == ERROR_FILE_NOT_FOUND:
                return None
            _check(code)
            buffer = ctypes.create_string_buffer(max(size.value, 1))
            got = wintypes.DWORD(size.value)
            code = self._api.RegQueryValueExW(self._handle, name, None, ctypes.byref(kind), buffer,
                                              ctypes.byref(got))
            if code == ERROR_MORE_DATA:
                continue  # it grew between the two calls
            if code == ERROR_FILE_NOT_FOUND:
                return None
            _check(code)
            return kind.value, buffer.raw[:got.value]
        raise OSError("the registry value kept changing while it was read")

    def set_value(self, name: str, kind: int, data: bytes) -> None:
        buffer = ctypes.create_string_buffer(bytes(data), max(len(data), 1))
        _check(self._api.RegSetValueExW(self._handle, name, 0, kind, buffer, len(data)))


def _is_link(api: ctypes.WinDLL, parent: wintypes.HKEY, name: str) -> bool:  # type: ignore[name-defined]
    """``name`` below ``parent``, opened as itself, holds a link target."""
    handle = wintypes.HKEY()
    _check(api.RegOpenKeyExW(parent, name, REG_OPTION_OPEN_LINK, KEY_QUERY_VALUE | KEY_WOW64_64KEY,
                             ctypes.byref(handle)))
    try:
        kind, size = wintypes.DWORD(), wintypes.DWORD()
        code = api.RegQueryValueExW(handle, _LINK_VALUE, None, ctypes.byref(kind), None, ctypes.byref(size))
        if code == ERROR_FILE_NOT_FOUND:
            return False
        _check(code)
        return kind.value == REG_LINK
    finally:
        api.RegCloseKey(handle)


@contextmanager
def open_key(path: str, write: bool = False) -> Iterator[OpenKey]:
    """The key at ``path`` below HKEY_CURRENT_USER, each key on the way checked not to be a link.
    FileNotFoundError when it is not there, PermissionError when this user may not open it so."""
    import winreg

    parts = key_parts(path)
    api = _api()
    access = KEY_QUERY_VALUE | (KEY_SET_VALUE if write else 0) | KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, parts[0], 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as root:
        parent = wintypes.HKEY(root.handle)
        opened: list[wintypes.HKEY] = []
        try:
            for index, part in enumerate(parts[1:], start=1):
                if _is_link(api, parent, part):
                    raise RegistryLinkError(f"a registry key on the way is a link (level {index} below Software)")
                handle = wintypes.HKEY()
                last = index == len(parts) - 1
                _check(api.RegOpenKeyExW(parent, part, 0, access if last else KEY_QUERY_VALUE | KEY_WOW64_64KEY,
                                         ctypes.byref(handle)))
                opened.append(handle)
                parent = handle
            yield OpenKey(api, opened[-1])
        finally:
            for handle in opened:
                api.RegCloseKey(handle)

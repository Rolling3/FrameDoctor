"""A Unity game's PlayerPrefs as a settings store: found, read, checked and written the way a settings file is.

The bytes of a key are the canonical form of its values (``formats.prefs``), so
the change log, the hash checks and the edits work on a key as they do on a
file. A key is not swapped in one step as a file is: each value that differs is
set on its own, all through one open key, so:

1. the values are read again and must still be what the change was planned
   against (one of the expected hashes), or nothing is written;
2. the new bytes must hold the same values with the same types: nothing is
   added, removed or retyped, and a value carried only by its hash is never set;
3. right before a value is set it is read again, and must still hold what step 1
   read;
4. when a set fails, the values already set are put back. One that cannot be
   put back is named in a ChangedDuringWriteError with ``left_in_file``, so the
   change is never logged as one that was not made.

What Windows cannot give is a check and a write in one step: another program
writing the same value between step 3 and the set loses its value. The game and
its launcher are closed during every write, so only another program writing a
closed game's key could, and the time between the two is a few microseconds.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Protocol

from framedoctor.application.apply_ports import MAX_SETTINGS_BYTES, KeyLocation, Location, sha256
from framedoctor.application.errors import ChangedDuringWriteError
from framedoctor.domain.profiles.generic import PREFS_BASE, safe_prefs_relative
from framedoctor.infrastructure.formats.prefs import (
    MAX_INLINE,
    REG_BINARY,
    REG_DWORD,
    PrefsError,
    RawValue,
    deserialize,
    serialize,
    setting_name,
)
from framedoctor.infrastructure.settings_files import KnownFolderFiles


class RegistryKey(Protocol):
    def subkeys(self) -> int: ...

    def modified(self) -> datetime: ...

    def values(self) -> list[RawValue]: ...

    def value(self, name: str) -> tuple[int, bytes] | None: ...

    def set_value(self, name: str, kind: int, data: bytes) -> None: ...


Opener = Callable[[str, bool], AbstractContextManager[RegistryKey]]


def _default_opener(path: str, write: bool) -> AbstractContextManager[RegistryKey]:
    from framedoctor.infrastructure.windows.registry_values import open_key

    return open_key(path, write)


def key_path(relative: str) -> str:
    return f"Software\\{relative}"


def _shown(name: str) -> str:
    return setting_name(name) or name


class UnityPrefsStore:
    """Unity games' own keys below HKEY_CURRENT_USER\\Software ("<company>\\<product>")."""

    def __init__(self, opener: Opener | None = None) -> None:
        self._open = opener or _default_opener

    def resolve(self, base: str, relative: str) -> KeyLocation | None:
        """The key, when it is there, is a game's own key by its name, and has no keys below it (a game's
        PlayerPrefs key has none); None for anything else."""
        if base != PREFS_BASE or not safe_prefs_relative(relative):
            return None
        try:
            with self._open(key_path(relative), False) as key:
                if key.subkeys():
                    return None
        except (OSError, ValueError):  # not there, a link on the way, or not this user's to open
            return None
        return KeyLocation(base, relative)

    def read(self, location: Location) -> bytes:
        relative = _relative(location)
        with self._open(key_path(relative), False) as key:
            values = key.values()
        try:
            data = serialize(values)
        except PrefsError as exc:
            raise OSError(f"the registry key holds {exc}") from exc
        if len(data) > MAX_SETTINGS_BYTES:
            raise OSError("the registry key is larger than expected for a game's settings")
        return data

    def modified(self, location: Location) -> datetime | None:
        """When the game last saved a value of the key; None when that cannot be read."""
        try:
            with self._open(key_path(_relative(location)), False) as key:
                return key.modified()
        except OSError:
            return None

    def is_read_only(self, location: Location) -> bool:
        try:
            with self._open(key_path(_relative(location)), True):
                return False
        except PermissionError:
            return True

    def write_atomic(self, location: Location, data: bytes, expected: frozenset[str] | None) -> None:
        try:
            target = deserialize(data)
        except PrefsError as exc:
            raise OSError(f"the values to write are not a registry key's values ({exc}); nothing was written") from exc
        with self._open(key_path(_relative(location)), True) as key:
            held = key.values()
            if expected is not None and sha256(serialize(held)) not in expected:
                raise ChangedDuringWriteError(
                    "another program changed the registry key; nothing of this change is in it")
            _write(key, _differences(held, target))


def _relative(location: Location) -> str:
    if not isinstance(location, KeyLocation) or location.base != PREFS_BASE:
        raise OSError("not a Unity game's registry key")
    return location.relative


def _differences(held: list[RawValue], target: list[RawValue]) -> list[tuple[RawValue, RawValue]]:
    """(old, new) of every value whose data differs; OSError when the new values are not the same values."""
    by_name = {value.name: value for value in held}
    if len(target) != len(held) or {value.name for value in target} != set(by_name):
        raise OSError("the values to write are not the registry key's values; nothing was written")
    changes: list[tuple[RawValue, RawValue]] = []
    for new in target:
        old = by_name[new.name]
        if (old.kind, old.data, old.digest, old.size) == (new.kind, new.data, new.digest, new.size):
            continue
        if (old.kind != new.kind or old.kind not in (REG_DWORD, REG_BINARY) or old.data is None
                or new.data is None or len(new.data) > MAX_INLINE
                or (old.kind == REG_DWORD and len(new.data) != len(old.data))):
            raise OSError(f"{_shown(new.name)} cannot be written as it is; nothing was written")
        changes.append((old, new))
    return changes


def _write(key: RegistryKey, changes: Iterable[tuple[RawValue, RawValue]]) -> None:
    done: list[tuple[RawValue, RawValue]] = []
    for old, new in changes:
        assert old.data is not None and new.data is not None
        try:
            now = key.value(old.name)
            if now != (old.kind, old.data):
                left = _put_back(key, done)
                raise ChangedDuringWriteError(
                    f"another program changed {_shown(old.name)} while the change was written; "
                    + _after(left), left_in_file=bool(left))
            key.set_value(old.name, new.kind, new.data)
        except ChangedDuringWriteError:
            raise
        except OSError as exc:
            left = _put_back(key, done)
            if left:
                raise ChangedDuringWriteError(f"setting {_shown(old.name)} failed ({exc.strerror or exc}); "
                                              + _after(left), left_in_file=True) from exc
            raise
        done.append((old, new))


def _put_back(key: RegistryKey, done: list[tuple[RawValue, RawValue]]) -> list[str]:
    """Put the values this write set back, newest first; the names of those that still hold its value."""
    left: list[str] = []
    for old, new in reversed(done):
        assert old.data is not None and new.data is not None
        try:
            if key.value(old.name) == (new.kind, new.data):  # anything else is another program's: it is kept
                key.set_value(old.name, old.kind, old.data)
        except OSError:
            left.append(_shown(old.name))
    return left


def _after(left: list[str]) -> str:
    if not left:
        return "the values already set were put back, and nothing of this change is in the key"
    return (f"{', '.join(left)} could not be put back and may hold the new value; "
            "check these settings in the game's menu")


class SettingsStores:
    """Where a change is written: files below the user's known folders, and Unity games' registry keys."""

    def __init__(self, files: KnownFolderFiles | None = None, prefs: UnityPrefsStore | None = None) -> None:
        self._files = files if files is not None else KnownFolderFiles()
        self._prefs = prefs if prefs is not None else UnityPrefsStore()

    def resolve(self, base: str, relative: str) -> Location | None:
        if base == PREFS_BASE:
            return self._prefs.resolve(base, relative)
        return self._files.resolve(base, relative)

    def read(self, path: Location) -> bytes:
        if isinstance(path, KeyLocation):
            return self._prefs.read(path)
        return self._files.read(path)

    def write_atomic(self, path: Location, data: bytes, expected: frozenset[str] | None) -> None:
        if isinstance(path, KeyLocation):
            self._prefs.write_atomic(path, data, expected)
        else:
            self._files.write_atomic(path, data, expected)

    def is_read_only(self, path: Location) -> bool:
        if isinstance(path, KeyLocation):
            return self._prefs.is_read_only(path)
        assert isinstance(path, Path)
        return self._files.is_read_only(path)

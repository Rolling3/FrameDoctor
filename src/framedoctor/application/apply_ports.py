"""Ports and records of the settings-change use cases (apply, verify, the change log)."""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from contextlib import AbstractContextManager
from typing import Protocol

from framedoctor.domain.tweaks import Tweak

# The most a settings file may hold: bigger files are not read, so bytes this big are never written.
MAX_SETTINGS_BYTES = 4 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class KeyLocation:
    """A settings store that is a key of named values rather than a file (a Unity game's PlayerPrefs in the
    registry): ``base`` names the store and ``relative`` the key in it. Its bytes are the store's own canonical
    form of the values, so it is read, hashed, edited and compared the way a file is."""

    base: str
    relative: str


# Where settings are kept: a file, or a key of values.
Location = Path | KeyLocation


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    change_id: str
    game_id: str
    file_id: str
    base: str  # known-folder id; no absolute path is stored
    relative: str
    original_sha256: str
    tweaks: tuple[Tweak, ...]
    created_at: str
    state: str  # pending, applied, restored_after_failed_write, aborted_*
    applied_sha256: str | None = None
    note: str = ""
    # For a file kept per Steam account (STEAM_ID64 in ``relative``): the SteamID64
    # of the file this apply wrote, so verify acts on that same file
    # whichever account signs in later. Kept in the private change log under data/ only;
    # it is never printed.
    account: str = ""


class SettingsFiles(Protocol):
    def resolve(self, base: str, relative: str) -> Location | None: ...

    def read(self, path: Location) -> bytes: ...

    def write_atomic(self, path: Location, data: bytes, expected: frozenset[str] | None) -> None:
        """Replace the file with ``data`` in one step, but only over bytes whose SHA-256 is in ``expected``,
        judged at the moment of the swap (None: over any bytes). Anything else in the file then, a save
        another program made after the last check included, is left in the file and ChangedDuringWriteError
        is raised. OSError when the file cannot be written.

        A key of values cannot be swapped in one step: its store sets the values that differ one by one, checks
        each right before it is set, and puts back what it set when a later one fails. OSError means nothing of
        the change is in the key; ChangedDuringWriteError with ``left_in_file`` names values that may still
        hold it."""
        ...

    def is_read_only(self, path: Location) -> bool: ...


class SettingsEditor(Protocol):
    def read_values(self, raw: bytes, fmt: str) -> dict[str, str]: ...

    def edit(self, raw: bytes, fmt: str, changes: dict[str, str], added: Collection[str] = ()) -> bytes: ...


class ChangeLog(Protocol):
    """The record of each change FrameDoctor made: values and hashes, never a copy of a file."""

    def create(self, record: ChangeRecord) -> ChangeRecord: ...  # assigns the change id

    def update(self, record: ChangeRecord) -> None: ...

    def records(self, game_id: str) -> list[ChangeRecord]: ...  # newest first

    # Held while a game's files and records change, so two windows never change one game at once.
    def exclusive(self, game_id: str) -> AbstractContextManager[None]: ...


class RunningProcesses(Protocol):
    def running(self, names: tuple[str, ...]) -> list[str]: ...


class WriteGuard(Protocol):
    def blocked_reason(self, path: Location) -> str | None: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass(frozen=True, slots=True)
class ApplyServices:
    files: SettingsFiles
    editor: SettingsEditor
    changes: ChangeLog
    processes: RunningProcesses
    guard: WriteGuard
    clock: Clock


@dataclass(frozen=True, slots=True)
class ApplyResult:
    records: tuple[ChangeRecord, ...]


@dataclass(frozen=True, slots=True)
class VerifyCheck:
    file_id: str
    key: str
    applied: str
    original: str
    current: str | None
    status: str  # kept, reverted, changed, missing


@dataclass(frozen=True, slots=True)
class VerifyResult:
    checks: tuple[VerifyCheck, ...]
    file_changed_since_apply: bool
    records: tuple[ChangeRecord, ...] = field(default=())

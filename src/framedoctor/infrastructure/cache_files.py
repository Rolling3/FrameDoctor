"""The files FrameDoctor can rebuild or does not need again, and how to clear them.

Only these exact things are ever removed:

- ``data/scans``: files named ``<8 digits>-<6 digits>-<id>.json`` (a saved scan);
- ``data/sessions``: folders named ``<8 digits>-<6 digits>`` (with an optional ``-N``) that hold nothing but
  the files a capture writes, and leftovers of atomic writes of those files; a folder with any other
  file is left alone;
- leftovers of atomic writes beside the saved scans (``.<name>.<random>.tmp``);
- ``%TEMP%\\framedoctor-presentmon-*`` folders (the copy of PresentMon a capture made), removed under the
  single-capture lock so a running measurement is never disturbed.

A session folder, a capture file or a leftover touched within the last few minutes (``RECENT_S``) is also
left alone: a capture holds the lock only while PresentMon runs, and reads and writes its files after.

Never touched: the change log, the measurement numbers, the list of added games, preferences, tools,
lock files, and anything else in these folders. A symbolic link or a junction is never followed and never
removed: the entry is skipped, and so is every folder that holds one. Nothing is deleted with a recursive
call: each file and folder is checked, then removed one by one.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from framedoctor.application.errors import CaptureError
from framedoctor.infrastructure.atomic_file import TEMP_NAME
from framedoctor.infrastructure.presentmon.runner import PRIVATE_PREFIX, single_capture_lock
from framedoctor.infrastructure.session_store import CAPTURE_FILES

SCAN_FILE = re.compile(r"[0-9]{8}-[0-9]{6}-[A-Za-z0-9_.-]{1,80}\.json", re.ASCII)
SESSION_FOLDER = re.compile(r"[0-9]{8}-[0-9]{6}(?:-[0-9]{1,4})?", re.ASCII)
BUSY_MESSAGE = "a measurement is running; clear the cache after it ends"
CLEARING_MESSAGE = "the cache is already being cleared"
CLEAR_LOCK_NAME = "framedoctor-clear-cache.lock"
# A capture holds the lock only while PresentMon runs; its folder exists before and its files are still read and
# written after. Anything touched more recently than this is left for the next clearing.
RECENT_S = 300.0


@dataclass(frozen=True, slots=True)
class CacheContents:
    """(how many, bytes) of each kind of file that clearing would remove."""

    scans: tuple[int, int] = (0, 0)  # saved scan results
    sessions: tuple[int, int] = (0, 0)  # full measurement recordings
    temp: tuple[int, int] = (0, 0)  # leftovers of interrupted writes and of captures

    @property
    def count(self) -> int:
        return self.scans[0] + self.sessions[0] + self.temp[0]

    @property
    def size(self) -> int:
        return self.scans[1] + self.sessions[1] + self.temp[1]


@dataclass(frozen=True, slots=True)
class ClearResult:
    removed_bytes: int
    failed: int  # items that could not be removed (in use, or the system refused)


@dataclass(slots=True)
class _Item:
    kind: str  # "scans", "sessions" or "temp"
    files: list[tuple[Path, int]] = field(default_factory=list)  # every file in it, with its size
    folders: list[Path] = field(default_factory=list)  # its folders, deepest first, the item's own last
    aged: bool = False  # only listed because nothing in it was touched recently: checked again before removal

    @property
    def size(self) -> int:
        return sum(size for _, size in self.files)


def _plain(path: Path, folder: bool) -> os.stat_result | None:
    """The entry's own status when it is a real file (or a real folder), else None: a link of either kind,
    a junction or any other reparse point, a missing entry and the wrong kind of entry all answer None."""
    try:
        status = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return status if (stat.S_ISDIR if folder else stat.S_ISREG)(status.st_mode) else None


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return list(it)
    except OSError:
        return []


def _real_folder(path: Path) -> bool:
    return _plain(path, True) is not None


def _is_leftover(name: str, targets: re.Pattern[str] | frozenset[str]) -> bool:
    match = TEMP_NAME.fullmatch(name)
    if match is None:
        return False
    target = match.group("target")
    return target in targets if isinstance(targets, frozenset) else targets.fullmatch(target) is not None


def _recent(status: os.stat_result) -> bool:
    """Touched within the last RECENT_S seconds, or dated up to that far ahead (a clock a little off).
    A date much further ahead (a clock that was set back) is not recent."""
    return abs(time.time() - status.st_mtime) < RECENT_S


def _scan_items(scans: Path) -> list[_Item]:
    items = []
    for entry in _entries(scans):
        path = Path(entry.path)
        status = _plain(path, False)
        if status is None:
            continue
        if SCAN_FILE.fullmatch(entry.name):
            items.append(_Item("scans", [(path, status.st_size)]))
        elif _is_leftover(entry.name, SCAN_FILE) and not _recent(status):
            items.append(_Item("temp", [(path, status.st_size)], aged=True))
    return items


def _session_item(folder: Path) -> _Item | None:
    """The folder with its files, or None when it holds anything a capture does not write."""
    files: list[tuple[Path, int]] = []
    own = _plain(folder, True)
    if own is None or _recent(own):
        return None  # a capture may still be writing into it
    for entry in _entries(folder):
        path = Path(entry.path)
        status = _plain(path, False)
        if status is None:
            return None  # a folder, a link or a device: not ours
        if entry.name in CAPTURE_FILES or _is_leftover(entry.name, CAPTURE_FILES):
            if _recent(status):
                return None
            files.append((path, status.st_size))
        else:
            return None
    return _Item("sessions", files, [folder], aged=True)


def _session_items(sessions: Path) -> list[_Item]:
    items = []
    for entry in _entries(sessions):
        path = Path(entry.path)
        if SESSION_FOLDER.fullmatch(entry.name) and _real_folder(path):
            item = _session_item(path)
            if item is not None:
                items.append(item)
    return items


def _tree(folder: Path) -> _Item | None:
    """A folder with everything below it, or None when any entry in it is a link or not a plain file/folder."""
    item = _Item("temp", [], [])
    pending = [folder]
    while pending:
        current = pending.pop()
        item.folders.append(current)
        for entry in _entries(current):
            path = Path(entry.path)
            if (status := _plain(path, False)) is not None:
                item.files.append((path, status.st_size))
            elif _plain(path, True) is not None:
                pending.append(path)
            else:
                return None
    item.folders.reverse()  # every folder before the one that holds it: the item's own folder is last
    return item


def _temp_items(temp_dir: Path) -> list[_Item]:
    items = []
    for entry in _entries(temp_dir):
        path = Path(entry.path)
        if entry.name.startswith(PRIVATE_PREFIX) and _real_folder(path):
            item = _tree(path)
            if item is not None:
                items.append(item)
    return items


def _plan(home: Path, temp_dir: Path) -> list[_Item]:
    data = home / "data"
    items: list[_Item] = []
    if _real_folder(data):
        if _real_folder(scans := data / "scans"):
            items += _scan_items(scans)
        if _real_folder(sessions := data / "sessions"):
            items += _session_items(sessions)
    return items + _temp_items(temp_dir)


def cache_contents(home: Path, temp_dir: Path | None = None) -> CacheContents:
    """What clearing would remove, counted without changing anything."""
    count = {"scans": 0, "sessions": 0, "temp": 0}
    size = dict(count)
    for item in _plan(home, temp_dir or Path(tempfile.gettempdir())):
        count[item.kind] += 1
        size[item.kind] += item.size
    return CacheContents((count["scans"], size["scans"]), (count["sessions"], size["sessions"]),
                         (count["temp"], size["temp"]))


def _touched_since_listed(item: _Item) -> bool:
    for path in (*(path for path, _ in item.files), *item.folders):
        try:
            status = os.lstat(path)
        except OSError:
            continue  # already gone: the removal below reports it
        if _recent(status):
            return True
    return False


def _remove(item: _Item) -> tuple[int, bool]:
    """Remove one item file by file: (bytes removed, whether all of it went). Every entry is checked
    again just before it is removed, so one that turned into a link meanwhile is left where it is."""
    if item.aged and _touched_since_listed(item):
        return 0, True  # a capture wrote into it after it was listed: left for the next clearing
    removed, whole = 0, True
    for path, size in item.files:
        if _plain(path, False) is None:
            whole = False
            continue
        try:
            os.unlink(path)
            removed += size
        except OSError:
            whole = False
    for folder in item.folders:
        if _plain(folder, True) is None:
            whole = False
            continue
        try:
            os.rmdir(folder)  # fails while anything is left inside
        except OSError:
            whole = False
    return removed, whole


def clear_cache(home: Path, temp_dir: Path | None = None,
                capture_lock: Callable[[], AbstractContextManager[None]] = single_capture_lock) -> ClearResult:
    """Remove what ``cache_contents`` lists. While a capture runs it removes nothing and raises CaptureError."""
    with ExitStack() as stack:
        try:
            stack.enter_context(single_capture_lock((temp_dir or Path(tempfile.gettempdir())) / CLEAR_LOCK_NAME))
        except CaptureError as exc:
            raise CaptureError(CLEARING_MESSAGE) from exc
        try:
            stack.enter_context(capture_lock())
        except CaptureError as exc:
            raise CaptureError(BUSY_MESSAGE) from exc
        removed_bytes, failed = 0, 0
        for item in _plan(home, temp_dir or Path(tempfile.gettempdir())):
            removed, whole = _remove(item)
            removed_bytes += removed
            failed += 0 if whole else 1
    return ClearResult(removed_bytes, failed)

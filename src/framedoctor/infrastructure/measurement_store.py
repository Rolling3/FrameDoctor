"""The numbers of every measurement, kept so a later one can be compared with them.

    <root>/measurements/<game>.json   a JSON list, oldest first, at most MAX_ENTRIES

Only the summary of each measurement is kept here, never frames; the full
recording is a session folder, which the cache cleaner may delete without
losing a comparison.
"""

from __future__ import annotations

import json
import math
import stat
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from framedoctor.application.errors import WriteBlockedError
from framedoctor.domain.measurements import Measurement, utc_time
from framedoctor.infrastructure.atomic_file import write_text_atomic
from framedoctor.infrastructure.change_log import SAFE_ID
from framedoctor.infrastructure.file_lock import exclusive

SUFFIX = ".json"
LOCK = ".lock"  # a file without the list suffix, so it never reads as a game
MAX_ENTRIES = 200
MAX_FILE_BYTES = 1024 * 1024
READ_ATTEMPTS = 5
READ_BACKOFF_S = 0.05
_NUMBERS = ("duration_s", "avg_fps", "low_1pct_fps")
EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
_FIELDS = {"game_id", "started_at", "frame_count", "session", *_NUMBERS}


def _number_ok(value: object) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value)) and value >= 0  # float() overflows on a huge int
    except OverflowError:
        return False


def _when(measurement: Measurement) -> datetime:
    return utc_time(measurement.started_at) or EARLIEST


def _entry_from(data: object, game_id: str) -> Measurement:
    """A measurement exactly as ``add`` writes it, or ValueError."""
    if not isinstance(data, dict) or set(data) != _FIELDS:
        raise ValueError("entry has the wrong shape")
    if data["game_id"] != game_id or not isinstance(data["started_at"], str) or utc_time(data["started_at"]) is None:
        raise ValueError("entry names another game or has no time")
    session = data["session"]
    if not isinstance(session, str) or not SAFE_ID.fullmatch(session):
        raise ValueError("entry has an unsafe session name")
    count = data["frame_count"]
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise ValueError("entry has a damaged frame count")
    if not all(_number_ok(data[k]) for k in _NUMBERS):
        raise ValueError("entry has damaged numbers")
    return Measurement(game_id, data["started_at"], float(data["duration_s"]), float(data["avg_fps"]),
                       float(data["low_1pct_fps"]), count, session)


def _read_with_retry(path: Path) -> str | None:
    """The text of the file, or None when it is not a regular file within the size cap.

    Another process (a virus scanner, a second window) can hold the file for a few milliseconds; the read is
    retried briefly before the error is given up."""
    for attempt in range(READ_ATTEMPTS):
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
                return None
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == READ_ATTEMPTS - 1:
                raise
            time.sleep(READ_BACKOFF_S * (attempt + 1))
    raise AssertionError("unreachable")  # pragma: no cover


class FileMeasurementStore:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root / "measurements"

    def _path(self, game_id: str) -> Path:
        if not SAFE_ID.fullmatch(game_id) or game_id in {".", ".."}:
            raise ValueError(f"invalid game id {game_id!r}")
        return self.root / (game_id + SUFFIX)

    def _read(self, path: Path, game_id: str) -> list[Measurement]:
        """The readable entries of the file, oldest first. No file, a damaged one or an oversized one is an empty
        list; a file that exists but cannot be read right now raises OSError."""
        try:
            text = _read_with_retry(path)
            data = json.loads(text) if text is not None else None
        except (FileNotFoundError, ValueError, RecursionError):
            return []
        if not isinstance(data, list):
            return []
        found: list[Measurement] = []
        for item in data:
            try:
                found.append(_entry_from(item, game_id))
            except ValueError:
                continue
        found.sort(key=_when)
        return found

    def history(self, game_id: str) -> list[Measurement]:
        """The readable measurements of a game, oldest first. A damaged entry is skipped; a damaged or
        oversized file reads as empty (and is replaced by the next ``add``); a file that cannot be read at the
        moment reads as empty too, but ``add`` then refuses to write over it."""
        try:
            return self._read(self._path(game_id), game_id)
        except OSError:
            return []

    def add(self, measurement: Measurement) -> None:
        path = self._path(measurement.game_id)
        with exclusive(self.root / LOCK, "the measurements"):
            try:
                earlier = self._read(path, measurement.game_id)
            except OSError as exc:  # said without the path, as every message of a write is
                raise WriteBlockedError(f"the earlier measurements cannot be read ({type(exc).__name__}: "
                                        f"{exc.strerror or 'no reason given'}); nothing was changed") from None
            kept = sorted([*earlier, measurement], key=_when)[-MAX_ENTRIES:]  # the newest by time, not by arrival
            write_text_atomic(path, json.dumps([asdict(m) for m in kept], ensure_ascii=False, indent=2) + "\n")

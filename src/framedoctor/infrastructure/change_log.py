"""The change log: one small record for each change FrameDoctor makes to a settings file.

    <root>/changes/<game>/<change_id>.json   hashes, tweaks (old and new values), state

No copy of any file is kept. A record is how Verify finds what was applied and how the
window notices that a game put its old values back.

Locations are stored as a known-folder id plus a relative path, so no record
holds an absolute path or the user name.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import AbstractContextManager
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from framedoctor.application.apply_ports import ChangeRecord
from framedoctor.domain.profiles import ACCOUNT_FORMS
from framedoctor.domain.tweaks import Tweak
from framedoctor.infrastructure.atomic_file import remove_quietly, write_text_atomic
from framedoctor.infrastructure.file_lock import exclusive

SUFFIX = ".json"
LOCK = ".lock"  # a file without the record suffix, so the scan for records passes over it
SAFE_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}")
MAX_RECORD_BYTES = 1024 * 1024
MAX_SAME_SECOND = 1000
READ_ATTEMPTS = 5
READ_BACKOFF_S = 0.05

_TEXT_FIELDS = ("change_id", "game_id", "file_id", "base", "relative", "original_sha256", "created_at", "state",
                "note", "account")
_OPTIONAL_FIELDS = {"note", "account"}  # records written before these fields existed lack them


def _account_ok(account: str) -> bool:
    """No account, or one in the form of a per-account file's placeholder (SteamID64, Ubisoft profile, Riot)."""
    return account == "" or any(form.fullmatch(account) for form in ACCOUNT_FORMS.values())


_TWEAK_FIELDS = ("file_id", "key", "expected", "value", "menu_label")
_TWEAK_FLAG = "added"  # records written before settings could be added lack it


def _tweak_shape_ok(t: object) -> bool:
    if not isinstance(t, dict) or set(t) - {_TWEAK_FLAG} != set(_TWEAK_FIELDS):
        return False
    return all(isinstance(t[k], str) for k in _TWEAK_FIELDS) and isinstance(t.get(_TWEAK_FLAG, False), bool)


def _record_from(data: object) -> ChangeRecord:
    """A record exactly as ``update`` writes it, or ValueError."""
    if not isinstance(data, dict):
        raise ValueError("record is not a JSON object")
    fields = dict(data)
    tweaks = fields.pop("tweaks", None)
    if not isinstance(tweaks, list) or not all(_tweak_shape_ok(t) for t in tweaks):
        raise ValueError("record has damaged tweaks")
    if not tweaks:  # FrameDoctor never records a file it does not change
        raise ValueError("record has no tweaks")
    for name in _TEXT_FIELDS:
        optional = name in _OPTIONAL_FIELDS and name not in fields
        if not optional and not isinstance(fields.get(name), str):
            raise ValueError(f"record field {name} is missing or not text")
    if not _account_ok(fields.get("account", "")):
        raise ValueError("record has a damaged account")
    if not isinstance(fields.get("applied_sha256"), str | None):
        raise ValueError("record has a damaged applied_sha256")
    _utc_time(fields["created_at"])  # a record that cannot be put in time order is damaged
    try:
        return ChangeRecord(tweaks=tuple(Tweak(**t) for t in tweaks), **fields)
    except TypeError as exc:  # unknown or missing field names
        raise ValueError(f"record does not match the format: {exc}") from exc


def _base_id(record: ChangeRecord) -> str:
    # "2026-01-02T03:04:05+03:00" -> "20260102T030405": the offset is not part of the id.
    stamp = re.sub(r"[^0-9T]", "", record.created_at.split("+")[0].rsplit("Z", 1)[0])[:15]
    return f"{stamp}-{record.file_id}"


def _utc_time(text: str) -> datetime:
    """The record time in UTC without an offset, or ValueError.

    A time that parses can still have no UTC equivalent at the ends of the
    range (9999-12-31T23:59:59-05:00), which raises OverflowError.
    """
    try:
        when = datetime.fromisoformat(text)
        return when.astimezone(timezone.utc).replace(tzinfo=None) if when.tzinfo is not None else when
    except OverflowError as exc:
        raise ValueError(f"record time {text!r} is out of range") from exc


def _order_key(record: ChangeRecord) -> tuple[datetime, int]:
    """Real time first, then the order of creation within the same second.

    The time string carries the local UTC offset, which changes when the clocks
    go back, so strings do not sort in time order; the id suffix "-10" would
    also sort before "-9" as text.
    """
    when = _utc_time(record.created_at)
    base = _base_id(record)
    suffix = record.change_id[len(base) + 1:] if record.change_id.startswith(base + "-") else ""
    return when, int(suffix) if suffix.isascii() and suffix.isdigit() else 1


def _read_text_retrying(path: Path) -> str:
    """The file's text; a read refused while another window is replacing the file is retried briefly."""
    for attempt in range(READ_ATTEMPTS):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == READ_ATTEMPTS - 1:
                raise
            time.sleep(READ_BACKOFF_S * (attempt + 1))
    raise AssertionError("unreachable")


def _record_text(record: ChangeRecord) -> str:
    return json.dumps(asdict(record), ensure_ascii=False, indent=2) + "\n"


def _writable(record: ChangeRecord) -> ChangeRecord:
    """The record as it can be read back, or ValueError: what ``records`` would skip is never written.

    A note that would take the record past the size limit is cut to fit.
    """
    excess = len(_record_text(record).encode("utf-8", errors="replace")) - MAX_RECORD_BYTES
    if excess > 0:
        record = replace(record, note=record.note[:max(len(record.note) - excess, 0)])  # a character is 1 byte or more
    _record_from(json.loads(_record_text(record)))
    if len(_record_text(record).encode("utf-8", errors="replace")) > MAX_RECORD_BYTES:
        raise ValueError("record is too large")
    return record


class FileChangeLog:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root / "changes"

    def _path(self, game_id: str, change_id: str) -> Path:
        if not SAFE_ID.fullmatch(change_id) or change_id in {".", ".."}:
            raise ValueError(f"invalid change id {change_id!r}")
        return self._game_folder(game_id) / (change_id + SUFFIX)

    def create(self, record: ChangeRecord) -> ChangeRecord:
        game_dir = self._game_folder(record.game_id)
        game_dir.mkdir(parents=True, exist_ok=True)
        # A new record is never older than one already made (the clock may have been set back), and within one
        # instant its number is above every other record's, whichever file or UTC offset they carry.
        keyed = self._keyed(record.game_id)
        if keyed:
            latest = max(keyed, key=lambda item: item[0])
            if _utc_time(record.created_at) < latest[0][0]:
                record = replace(record, created_at=latest[1].created_at)
        when = _utc_time(record.created_at)
        first = 1 + max((number for (at, number), _ in keyed if at == when), default=0)
        base = _base_id(record)
        for attempt in range(first, MAX_SAME_SECOND):
            change_id = base if attempt == 1 else f"{base}-{attempt}"
            path = self._path(record.game_id, change_id)
            try:
                with open(path, "x"):  # the name is reserved: two writers never share an id
                    pass
            except FileExistsError:
                continue
            break
        else:
            raise RuntimeError("too many changes with the same time stamp")
        try:
            created = _writable(replace(record, change_id=change_id))
            self.update(created)
        except BaseException:
            remove_quietly(path)  # an empty reserved name is skipped when records are read, but not left behind
            raise
        return created

    def update(self, record: ChangeRecord) -> None:
        path = self._path(record.game_id, record.change_id)
        write_text_atomic(path, json.dumps(asdict(record), ensure_ascii=False, indent=2) + "\n")

    def records(self, game_id: str) -> list[ChangeRecord]:
        """Every readable record of a game, newest first.

        A damaged record (wrong shape, wrong types, too large, or naming an id
        or game other than its own) is skipped, never guessed, so it cannot
        hide the others or point a later update at another record.
        """
        return [record for _, record in sorted(self._keyed(game_id), key=lambda item: item[0], reverse=True)]

    def _keyed(self, game_id: str) -> list[tuple[tuple[datetime, int], ChangeRecord]]:
        game_dir = self._game_folder(game_id)
        found: list[tuple[tuple[datetime, int], ChangeRecord]] = []
        for path in game_dir.iterdir() if game_dir.is_dir() else []:
            if not path.name.endswith(SUFFIX):
                continue
            try:
                if not path.is_file() or path.stat().st_size > MAX_RECORD_BYTES:
                    continue
                record = _record_from(json.loads(_read_text_retrying(path)))
                key = _order_key(record)
            except (OSError, ValueError, RecursionError):
                continue
            if record.change_id + SUFFIX == path.name and record.game_id == game_id:
                found.append((key, record))
        return found

    def exclusive(self, game_id: str) -> AbstractContextManager[None]:
        return exclusive(self._game_folder(game_id) / LOCK, "the settings of this game")

    def _game_folder(self, game_id: str) -> Path:
        if not SAFE_ID.fullmatch(game_id) or game_id in {".", ".."}:
            raise ValueError(f"invalid game id {game_id!r}")
        return self.root / game_id

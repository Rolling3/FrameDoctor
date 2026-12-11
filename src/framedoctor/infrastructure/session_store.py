"""Capture sessions on disk: ``<root>/sessions/<timestamp>/`` with the raw CSV
and ``summary.json``."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from framedoctor.domain.timeline import Timeline
from framedoctor.infrastructure.atomic_file import TEMP_NAME, remove_quietly, write_text_atomic
from framedoctor.infrastructure.privacy import redact_text
from framedoctor.infrastructure.timeline_codec import write_timeline

SUMMARY_NAME = "summary.json"
TIMELINE_NAME = "timeline.jsonl"
FRAMES_NAME = "frames.csv"
REPORT_NAME = "report.html"
CAPTURE_FILES = frozenset({FRAMES_NAME, TIMELINE_NAME, SUMMARY_NAME, REPORT_NAME})  # what a capture writes


def _redacted(value: Any) -> Any:
    """Every text inside ``value`` with the profile path and user name masked."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {key: _redacted(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_redacted(item) for item in value]
    return value


def _is_leftover_of_capture_file(name: str) -> bool:
    """A temporary file an atomic write of a capture file left: ``.<capture file>.<8 random characters>.tmp``."""
    match = TEMP_NAME.fullmatch(name)
    return match is not None and match.group("target") in CAPTURE_FILES


class FileSessionStore:
    def __init__(self, root: Path) -> None:
        self.sessions_root = root / "sessions"

    def create_session_dir(self, started_at: datetime) -> Path:
        self.sessions_root.mkdir(parents=True, exist_ok=True)
        base = started_at.strftime("%Y%m%d-%H%M%S")
        for attempt in range(1, 1000):
            name = base if attempt == 1 else f"{base}-{attempt}"
            path = self.sessions_root / name
            try:
                path.mkdir()
            except FileExistsError:
                continue
            return path
        raise RuntimeError(f"too many sessions named {base}")

    def write_summary(self, session_dir: Path, summary: Mapping[str, Any]) -> Path:
        path = session_dir / SUMMARY_NAME
        # Notes can quote OS error text; a session folder may be shared, so no user name is saved.
        text = json.dumps(_redacted(summary), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        write_text_atomic(path, text)
        return path


    def write_timeline(self, session_dir: Path, timeline: Timeline) -> Path:
        path = session_dir / TIMELINE_NAME
        write_timeline(path, timeline)
        return path

    def discard_if_empty(self, session_dir: Path) -> None:
        """Remove a session folder that a failed capture left empty. Never
        removes a folder that holds any file."""
        try:
            session_dir.rmdir()  # only succeeds when the folder is empty
        except OSError:
            pass

    def discard(self, session_dir: Path) -> None:
        """Remove a session a stopped capture started: the files a capture writes, then the folder.

        Any other file in the folder stays, and so does the folder."""
        if session_dir.parent != self.sessions_root or session_dir.is_symlink() or session_dir.is_junction():
            return
        try:
            names = list(session_dir.iterdir())
        except OSError:
            return
        for path in names:
            if path.name in CAPTURE_FILES or _is_leftover_of_capture_file(path.name):
                if path.is_file() and not path.is_symlink():
                    remove_quietly(path)
        self.discard_if_empty(session_dir)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now().astimezone().replace(microsecond=0)

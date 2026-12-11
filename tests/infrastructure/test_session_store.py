from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import pytest

from framedoctor.infrastructure.atomic_file import temp_beside, write_text_atomic
from framedoctor.infrastructure.session_store import FileSessionStore


def test_a_failure_to_open_the_temp_file_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from framedoctor.infrastructure import atomic_file

    target = tmp_path / "settings.cfg"
    target.write_text("old\n", encoding="utf-8")

    def no_handles(fd: int, mode: str) -> object:
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(atomic_file.os, "fdopen", no_handles)
    with pytest.raises(OSError, match="Too many open files"):
        write_text_atomic(target, "new\n")
    assert target.read_text(encoding="utf-8") == "old\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.cfg"]


def test_session_dirs_are_unique_per_timestamp(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    when = datetime(2026, 5, 6, 7, 8, 9)
    first = store.create_session_dir(when)
    second = store.create_session_dir(when)
    assert first.name == "20260506-070809"
    assert second.name == "20260506-070809-2"
    assert first.parent == tmp_path / "sessions"


def test_summary_is_utf8_json_without_bom(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session_dir = store.create_session_dir(datetime(2026, 1, 1))
    path = store.write_summary(session_dir, {"note": "تجربة", "fps": 300.0})
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw
    assert json.loads(raw.decode("utf-8")) == {"note": "تجربة", "fps": 300.0}


def test_summary_refuses_nan(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session_dir = store.create_session_dir(datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        store.write_summary(session_dir, {"fps": math.nan})
    assert not (session_dir / "summary.json").exists()


def test_atomic_write_replaces_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "a" / "file.txt"
    write_text_atomic(target, "one\n")
    write_text_atomic(target, "two\n")
    assert target.read_bytes() == b"two\n"
    assert [p.name for p in target.parent.iterdir()] == ["file.txt"]


def test_discard_removes_only_empty_session_folders(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    empty = store.create_session_dir(datetime(2026, 1, 1))
    kept = store.create_session_dir(datetime(2026, 1, 2))
    (kept / "frames.csv").write_text("x", encoding="utf-8")
    store.discard_if_empty(empty)
    store.discard_if_empty(kept)
    assert not empty.exists()
    assert (kept / "frames.csv").exists()


def test_discard_removes_the_files_a_capture_writes_and_then_the_folder(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session = store.create_session_dir(datetime(2026, 1, 1))
    for name in ("frames.csv", "timeline.jsonl", "summary.json", "report.html"):
        (session / name).write_text("x", encoding="utf-8")
    temp_beside(session / "summary.json", b"x")  # what an interrupted atomic write leaves
    store.discard(session)
    assert not session.exists()


def test_discard_leaves_a_folder_with_any_other_file(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session = store.create_session_dir(datetime(2026, 1, 1))
    (session / "frames.csv").write_text("x", encoding="utf-8")
    (session / "notes.txt").write_text("mine", encoding="utf-8")
    store.discard(session)
    assert [p.name for p in session.iterdir()] == ["notes.txt"]


def test_discard_never_leaves_the_sessions_folder(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    store.create_session_dir(datetime(2026, 1, 1))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "frames.csv").write_text("x", encoding="utf-8")
    store.discard(elsewhere)
    assert (elsewhere / "frames.csv").exists()


def test_discard_keeps_a_temp_file_that_is_not_a_capture_files_leftover(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session = store.create_session_dir(datetime(2026, 1, 1))
    (session / "frames.csv").write_text("x", encoding="utf-8")
    (session / ".my-notes.tmp").write_text("mine", encoding="utf-8")
    store.discard(session)
    assert [p.name for p in session.iterdir()] == [".my-notes.tmp"]


def test_discard_removes_only_temp_files_shaped_like_an_atomic_write_of_a_capture_file(tmp_path: Path) -> None:
    store = FileSessionStore(tmp_path)
    session = store.create_session_dir(datetime(2026, 1, 1))
    (session / "frames.csv").write_text("x", encoding="utf-8")
    (session / ".frames.csv.ab12cd_9.tmp").write_text("left by a write", encoding="utf-8")
    (session / ".frames.csv.my-notes.tmp").write_text("mine", encoding="utf-8")
    (session / ".summary.json.backup.tmp").write_text("mine", encoding="utf-8")
    store.discard(session)
    assert sorted(p.name for p in session.iterdir()) == [".frames.csv.my-notes.tmp", ".summary.json.backup.tmp"]

"""Change records are read back from a folder any program of the user can write, so each one is checked
before it is used, and one damaged record never stops Verify, the alert or the changes list."""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from pathlib import Path

import pytest

from framedoctor.application.apply_ports import ChangeRecord, sha256
from framedoctor.application.errors import BusyError
from framedoctor.domain.tweaks import Tweak
from framedoctor.infrastructure.change_log import FileChangeLog

ORIGINAL = b'"VideoConfig"\n{\n\t"setting.csm_coverage"\t\t"1"\n}\n'
TWEAK = Tweak("videoconfig", "setting.csm_coverage", expected="1", value="0", menu_label="Shadows")


def make_record(created_at: str = "2026-01-02T03:04:05+03:00", file_id: str = "videoconfig") -> ChangeRecord:
    return ChangeRecord(
        change_id="", game_id="apex", file_id=file_id, base="saved_games",
        relative="Respawn\\Apex\\local\\videoconfig.txt", original_sha256=sha256(ORIGINAL),
        tweaks=(TWEAK,), created_at=created_at, state="applied", applied_sha256="ab" * 32,
    )


def log_with_one(tmp_path: Path) -> tuple[FileChangeLog, ChangeRecord]:
    log = FileChangeLog(tmp_path / "data")
    return log, log.create(make_record())


def write_record(log: FileChangeLog, name: str, content: str) -> None:
    path = log.root / "apex" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_a_record_is_one_small_file_named_by_time_and_file(tmp_path: Path) -> None:
    log, created = log_with_one(tmp_path)
    assert created.change_id == "20260102T030405-videoconfig"
    assert [p.name for p in (log.root / "apex").iterdir()] == ["20260102T030405-videoconfig.json"]
    assert log.records("apex") == [created]
    assert not (tmp_path / "data" / "backups").exists()  # nothing of a file is copied anywhere


def test_an_update_replaces_the_record_in_place(tmp_path: Path) -> None:
    from dataclasses import replace

    log, created = log_with_one(tmp_path)
    log.update(replace(created, state="aborted_file_changed", note="x"))
    assert [(r.state, r.note) for r in log.records("apex")] == [("aborted_file_changed", "x")]
    assert len(list((log.root / "apex").iterdir())) == 1


def test_two_changes_in_the_same_second_get_different_ids(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    ids = [log.create(make_record()).change_id for _ in range(3)]
    assert ids == ["20260102T030405-videoconfig", "20260102T030405-videoconfig-2", "20260102T030405-videoconfig-3"]


def test_two_writers_never_share_an_id(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    made: list[str] = []
    gate = threading.Barrier(8, timeout=10)

    def writer() -> None:
        gate.wait()
        made.append(log.create(make_record()).change_id)

    threads = [threading.Thread(target=writer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(set(made)) == 8 == len(log.records("apex"))


def test_a_name_another_run_reserved_is_skipped_and_an_unfinished_reservation_is_not_a_record(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    reserved = log.root / "apex" / "20260102T030405-videoconfig.json"
    reserved.parent.mkdir(parents=True)
    reserved.write_text("", encoding="utf-8")  # reserved by a run that stopped before writing the record
    assert log.create(make_record()).change_id == "20260102T030405-videoconfig-2"
    assert [r.change_id for r in log.records("apex")] == ["20260102T030405-videoconfig-2"]


def test_a_record_that_cannot_be_written_leaves_no_reserved_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = FileChangeLog(tmp_path / "data")

    def cannot_write(path: Path, text: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("framedoctor.infrastructure.change_log.write_text_atomic", cannot_write)
    with pytest.raises(OSError):
        log.create(make_record())
    assert list((log.root / "apex").iterdir()) == []


@pytest.mark.parametrize(
    "content",
    [
        "null",
        '"text"',
        "5",
        "true",
        "[1, 2]",
        "[" * 100000 + "]" * 100000,
        '{"change_id": 5}',
        "not json",
    ],
)
def test_a_damaged_record_is_skipped_and_the_others_still_load(tmp_path: Path, content: str) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "damaged", content)
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_fields_of_the_wrong_type_make_a_record_damaged(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "other", json.dumps(asdict(good) | {"change_id": "other", "created_at": 5}))
    write_record(log, "third", json.dumps(asdict(good) | {"change_id": "third", "tweaks": [{"file_id": 1}]}))
    write_record(log, "fourth", json.dumps(asdict(good) | {"change_id": "fourth", "applied_sha256": ["x"]}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_a_record_that_names_another_file_or_game_is_not_trusted(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "copy", json.dumps(asdict(good)))  # says it is good.change_id but lives in "copy.json"
    write_record(log, "moved", json.dumps(asdict(good) | {"change_id": "moved", "game_id": "cs2"}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_an_oversized_record_is_skipped(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "big", json.dumps(asdict(good) | {"change_id": "big", "note": "x" * (2 * 1024 * 1024)}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_records_follow_real_time_when_the_utc_offset_changes(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    # 05:30 UTC, then 06:10 UTC after the clocks went back: the later record has the smaller local time.
    older = log.create(make_record("2026-11-01T01:30:00-04:00"))
    newer = log.create(make_record("2026-11-01T01:10:00-05:00"))
    assert [r.change_id for r in log.records("apex")] == [newer.change_id, older.change_id]


def test_many_changes_in_one_second_keep_their_creation_order(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    created = [log.create(make_record()).change_id for _ in range(12)]
    assert created[9].endswith("-10")
    assert [r.change_id for r in log.records("apex")] == list(reversed(created))


def test_a_record_with_an_unreadable_time_is_skipped(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "bad", json.dumps(asdict(good) | {"change_id": "bad", "created_at": "yesterday"}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


@pytest.mark.parametrize("created_at", ["9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"])
def test_a_record_whose_time_has_no_utc_equivalent_is_skipped(tmp_path: Path, created_at: str) -> None:
    # Both parse, but converting them to UTC leaves the range datetime can hold (OverflowError).
    log, good = log_with_one(tmp_path)
    write_record(log, "edge", json.dumps(asdict(good) | {"change_id": "edge", "created_at": created_at}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_a_record_without_tweaks_is_damaged(tmp_path: Path) -> None:
    # FrameDoctor never records a file it does not change; with no tweaks Verify would have nothing to check.
    log, good = log_with_one(tmp_path)
    write_record(log, "empty", json.dumps(asdict(good) | {"change_id": "empty", "tweaks": []}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_a_record_with_an_account_that_is_not_an_account_id_is_damaged(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    write_record(log, "acct", json.dumps(asdict(good) | {"change_id": "acct", "account": "..\\x"}))
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


@pytest.mark.parametrize("game_id", [".", "..", "", "a/b", "a\\b", "C:x", "x" * 200])
def test_a_game_id_that_could_leave_the_folder_is_refused(tmp_path: Path, game_id: str) -> None:
    log = FileChangeLog(tmp_path / "data")
    with pytest.raises(ValueError):
        log.records(game_id)


@pytest.mark.parametrize("change_id", [".", "..", "", "a/b", "a\\b", "C:x", "x" * 200])
def test_an_update_cannot_name_a_file_outside_the_game_folder(tmp_path: Path, change_id: str) -> None:
    from dataclasses import replace

    log, good = log_with_one(tmp_path)
    with pytest.raises(ValueError):
        log.update(replace(good, change_id=change_id))
    assert [p.name for p in tmp_path.rglob("*.json")] == [good.change_id + ".json"]


def test_records_of_other_games_and_leftovers_are_not_listed(tmp_path: Path) -> None:
    log, good = log_with_one(tmp_path)
    assert log.records("cs2") == []  # no folder for that game
    (log.root / "apex" / ".tmp-leftover.json.tmp").write_text("x", encoding="utf-8")
    assert [r.change_id for r in log.records("apex")] == [good.change_id]


def test_the_per_game_lock_keeps_a_second_holder_out(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    held, release = threading.Event(), threading.Event()

    def other_window() -> None:
        with log.exclusive("apex"):
            held.set()
            release.wait(10)

    worker = threading.Thread(target=other_window)
    worker.start()
    try:
        assert held.wait(10)
        from framedoctor.infrastructure.file_lock import exclusive

        with pytest.raises(BusyError, match="the settings of this game"), exclusive(
                log.root / "apex" / ".lock", "the settings of this game", wait=0.2):
            pass
    finally:
        release.set()
        worker.join(10)
    with log.exclusive("apex"):  # free again, and the lock file is not taken for a record
        assert log.records("apex") == []


def test_a_record_that_is_busy_for_a_moment_is_still_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log, created = log_with_one(tmp_path)
    real = Path.read_text
    refused = [2]  # another window is replacing the file: the first reads are refused

    def busy(self: Path, *args: object, **kwargs: object) -> str:
        if self.suffix == ".json" and refused[0] > 0:
            refused[0] -= 1
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", busy)
    monkeypatch.setattr("framedoctor.infrastructure.change_log.time.sleep", lambda _s: None)
    assert log.records("apex") == [created]



def test_records_of_one_instant_written_under_two_utc_offsets_keep_their_creation_order(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    first = log.create(make_record("2026-03-29T07:00:00+00:00"))
    second = log.create(make_record("2026-03-29T10:00:00+03:00"))  # the same instant, another offset
    assert [r.change_id for r in log.records("apex")] == [second.change_id, first.change_id]


def test_records_of_different_files_made_in_one_second_keep_their_creation_order(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    created = [log.create(make_record(file_id=name)).change_id for name in ("aaa", "zzz", "mmm")]
    assert [r.change_id for r in log.records("apex")] == list(reversed(created))


def test_a_change_made_after_the_clock_was_set_back_is_still_the_newest(tmp_path: Path) -> None:
    log = FileChangeLog(tmp_path / "data")
    before = log.create(make_record("2026-03-29T10:00:00+03:00"))
    after = log.create(make_record("2026-03-29T09:00:00+03:00"))  # the clock was corrected by an hour
    assert [r.change_id for r in log.records("apex")] == [after.change_id, before.change_id]


def test_a_note_that_would_push_the_record_past_the_size_limit_is_shortened(tmp_path: Path) -> None:
    from dataclasses import replace

    log = FileChangeLog(tmp_path / "data")
    created = log.create(replace(make_record(), note="\u0639" * 600_000))
    assert log.records("apex") == [created]


def test_a_record_that_would_not_be_listed_is_refused_when_it_is_written(tmp_path: Path) -> None:
    from dataclasses import replace

    log = FileChangeLog(tmp_path / "data")
    with pytest.raises(ValueError):
        log.create(replace(make_record(), tweaks=()))
    with pytest.raises(ValueError):
        log.create(replace(make_record(), account="7656119800000000x"))
    assert not list((log.root / "apex").glob("*.json"))

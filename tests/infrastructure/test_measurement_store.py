"""The kept measurement numbers: validated on read, capped, written atomically."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from framedoctor.application.errors import WriteBlockedError
from framedoctor.domain.measurements import Measurement
from framedoctor.infrastructure.measurement_store import MAX_ENTRIES, FileMeasurementStore


def m(day: int, avg: float = 100.0, game: str = "apex", session: str = "20260101-000000") -> Measurement:
    return Measurement(game, f"2026-01-{day:02d}T20:00:00+03:00", 60.0, avg, 55.5, 6000, session)


def entry(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {"game_id": "apex", "started_at": "2026-01-01T20:00:00+03:00", "duration_s": 60.0,
                               "avg_fps": 100.0, "low_1pct_fps": 55.5, "frame_count": 6000,
                               "session": "20260101-000000"}
    data.update(changes)
    return data


def file_of(tmp_path: Path, game: str = "apex") -> Path:
    return tmp_path / "measurements" / f"{game}.json"


def test_measurements_come_back_oldest_first(tmp_path: Path) -> None:
    store = FileMeasurementStore(tmp_path)
    assert store.history("apex") == []
    for measurement in (m(1), m(3), m(2)):
        store.add(measurement)
    assert [x.started_at[:10] for x in store.history("apex")] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    assert store.history("thefinals") == []


def test_games_do_not_mix(tmp_path: Path) -> None:
    store = FileMeasurementStore(tmp_path)
    store.add(m(1))
    store.add(m(1, game="thefinals"))
    assert [x.game_id for x in store.history("apex")] == ["apex"]
    assert file_of(tmp_path, "thefinals").is_file()


def test_the_file_is_utf8_json_without_a_bom_and_leaves_no_temp_file(tmp_path: Path) -> None:
    store = FileMeasurementStore(tmp_path)
    store.add(m(1))
    raw = file_of(tmp_path).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r\n" not in raw
    assert json.loads(raw.decode("utf-8"))[0]["avg_fps"] == 100.0
    assert sorted(p.name for p in (tmp_path / "measurements").iterdir()) == [".lock", "apex.json"]


def test_only_the_newest_entries_are_kept(tmp_path: Path) -> None:
    store = FileMeasurementStore(tmp_path)
    items = [Measurement("apex", f"2026-01-01T{h:02d}:{mi:02d}:00+00:00", 60.0, float(100 + h * 60 + mi), 50.0, 1,
                         "s1") for h in range(4) for mi in range(60)]
    file_of(tmp_path).parent.mkdir(parents=True)
    file_of(tmp_path).write_text(json.dumps([entry(started_at=i.started_at, avg_fps=i.avg_fps) for i in items[:-1]]),
                                 encoding="utf-8")
    assert len(store.history("apex")) == len(items) - 1 == 239
    store.add(items[-1])
    kept = store.history("apex")
    assert len(kept) == MAX_ENTRIES == 200
    assert kept[-1].avg_fps == items[-1].avg_fps and kept[0].avg_fps == items[-200].avg_fps  # the oldest were dropped


@pytest.mark.parametrize(
    "bad",
    [
        entry(game_id="thefinals"),  # names another game
        entry(started_at="yesterday"),
        entry(started_at=5),
        entry(avg_fps="fast"),
        entry(avg_fps=True),
        entry(avg_fps=-1),
        entry(low_1pct_fps=float("inf")),
        entry(avg_fps=10**400),  # too large for a float
        entry(duration_s=10**400),
        entry(frame_count=1.5),
        entry(frame_count=True),
        entry(frame_count=-3),
        entry(session="..\\..\\evil"),
        entry(session=""),
        {k: v for k, v in entry().items() if k != "session"},  # a field missing
        {**entry(), "extra": 1},  # a field too many
        "text",
        5,
        None,
    ],
)
def test_a_damaged_entry_is_skipped_and_the_others_are_read(tmp_path: Path, bad: object) -> None:
    path = file_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([entry(avg_fps=111.0), bad, entry(avg_fps=222.0)]).replace("Infinity", "1e999"),
                    encoding="utf-8")
    assert [x.avg_fps for x in FileMeasurementStore(tmp_path).history("apex")] == [111.0, 222.0]


@pytest.mark.parametrize("content", ["", "{", "[1, 2", '{"a": 1}', "null", "[" * 100000])
def test_a_damaged_file_reads_as_empty_and_is_replaced_by_the_next_add(tmp_path: Path, content: str) -> None:
    path = file_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    store = FileMeasurementStore(tmp_path)
    assert store.history("apex") == []
    assert path.read_text(encoding="utf-8") == content  # reading changes nothing
    store.add(m(1))
    assert [x.avg_fps for x in store.history("apex")] == [100.0]


def test_a_file_over_the_size_cap_reads_as_empty(tmp_path: Path) -> None:
    path = file_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([entry()]) + " " * (1024 * 1024), encoding="utf-8")
    assert FileMeasurementStore(tmp_path).history("apex") == []


def test_a_binary_file_reads_as_empty(tmp_path: Path) -> None:
    path = file_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00\x01")
    assert FileMeasurementStore(tmp_path).history("apex") == []


@pytest.mark.parametrize("game_id", ["", "..", ".", "a/b", "a\\b", "x" * 81, "con:"])
def test_an_unsafe_game_id_is_refused(tmp_path: Path, game_id: str) -> None:
    store = FileMeasurementStore(tmp_path)
    with pytest.raises(ValueError):
        store.history(game_id)
    with pytest.raises(ValueError):
        store.add(m(1, game=game_id))
    assert not (tmp_path / "measurements").exists() or not list((tmp_path / "measurements").glob("*.json"))


def _busy_for(monkeypatch: pytest.MonkeyPatch, target: Path, times: int) -> None:
    """The file reads as 'in use by another process' for the first ``times`` reads."""
    real = Path.read_text
    state = {"left": times}

    def flaky(self: Path, *args: object, **kwargs: object) -> str:
        if self == target and state["left"] > 0:
            state["left"] -= 1
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", flaky)


def test_an_add_refuses_to_write_when_the_file_cannot_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = FileMeasurementStore(tmp_path)
    for day in range(1, 21):
        store.add(m(day))
    before = file_of(tmp_path).read_bytes()
    _busy_for(monkeypatch, file_of(tmp_path), 1000)
    with pytest.raises(WriteBlockedError):
        store.add(m(25))
    assert file_of(tmp_path).read_bytes() == before  # the history was not replaced by the one new entry


def test_a_file_that_is_busy_for_a_moment_still_reads_in_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = FileMeasurementStore(tmp_path)
    for day in range(1, 21):
        store.add(m(day))
    _busy_for(monkeypatch, file_of(tmp_path), 1)
    assert len(store.history("apex")) == 20


def test_an_add_while_the_file_is_busy_for_a_moment_keeps_the_earlier_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileMeasurementStore(tmp_path)
    for day in range(1, 21):
        store.add(m(day))
    _busy_for(monkeypatch, file_of(tmp_path), 1)
    store.add(m(25))
    assert len(store.history("apex")) == 21




def test_a_measurement_older_than_a_full_history_does_not_push_out_a_newer_one(tmp_path: Path) -> None:
    store = FileMeasurementStore(tmp_path)
    file_of(tmp_path).parent.mkdir(parents=True)
    stored = [entry(started_at=f"2026-02-{1 + i // 24:02d}T{i % 24:02d}:00:00+00:00", avg_fps=float(i))
              for i in range(MAX_ENTRIES)]
    file_of(tmp_path).write_text(json.dumps(stored), encoding="utf-8")
    store.add(m(1, avg=777.0))  # the clock was set back: older than every stored entry
    kept = store.history("apex")
    assert len(kept) == MAX_ENTRIES
    assert [x.avg_fps for x in kept] == [float(i) for i in range(MAX_ENTRIES)]

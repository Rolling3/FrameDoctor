"""The measurement use case with fakes: one capture, numbers kept, compared with an earlier measurement."""

from __future__ import annotations

import threading
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from framedoctor.application.apply_ports import ChangeRecord
from framedoctor.application.capture import CaptureServices
from framedoctor.application.errors import CaptureCancelledError, NotMeasurableError, TargetNotRunningError
from framedoctor.application.measure import MeasureServices, measure_game, target_of
from framedoctor.application.ports import CaptureTarget, ToolRun
from framedoctor.domain.measurements import Measurement
from framedoctor.domain.profiles import APEX

from ..domain.frames_factory import frames_from_times, steady
from .test_capture import FakeProcesses, FakeReader, FakeSampler, FakeStore, FakeTool

START = datetime(2026, 3, 10, 20, 0, 0, tzinfo=timezone(timedelta(hours=3)))


class Clock:
    def __init__(self, now: datetime = START) -> None:
        self.at = now

    def now(self) -> datetime:
        return self.at


class History:
    def __init__(self, items: list[Measurement] | None = None) -> None:
        self.items = list(items or [])

    def add(self, measurement: Measurement) -> None:
        self.items.append(measurement)

    def history(self, game_id: str) -> list[Measurement]:
        return [m for m in self.items if m.game_id == game_id]


@dataclass
class Log:
    items: list[ChangeRecord] = field(default_factory=list)
    broken: bool = False

    def create(self, record: ChangeRecord) -> ChangeRecord:
        raise AssertionError("measuring never writes the change log")

    def update(self, record: ChangeRecord) -> None:
        raise AssertionError("measuring never writes the change log")

    def records(self, game_id: str) -> list[ChangeRecord]:
        if self.broken:
            raise OSError("unreadable")
        return list(self.items)

    def exclusive(self, game_id: str) -> Any:
        return nullcontext()


def applied(created_at: str, state: str = "applied") -> ChangeRecord:
    return ChangeRecord(change_id="x", game_id="apex", file_id="videoconfig", base="b", relative="r",
                        original_sha256="a" * 64, tweaks=(), created_at=created_at, state=state)


def earlier(day: int, avg: float = 100.0) -> Measurement:
    return Measurement("apex", f"2026-03-{day:02d}T20:00:00+03:00", 60.0, avg, 50.0, 6000, "20260101-000000")


def services(tmp_path: Path, *, history: History | None = None, log: Log | None = None, tool: Any = None,
             frames: Any = None, sampler: Any = None, clock: Clock | None = None,
             store: FakeStore | None = None) -> MeasureServices:
    capture = CaptureServices(tool or FakeTool(), FakeReader(frames or frames_from_times(steady(50, 60.0))),
                              store or FakeStore(tmp_path), clock or Clock(), FakeProcesses(), sampler)
    return MeasureServices(capture, history or History(), log or Log())


def test_a_measurement_keeps_the_numbers_of_the_capture(tmp_path: Path) -> None:
    history, tool = History(), FakeTool()
    result = measure_game(APEX, services(tmp_path, history=history, tool=tool), 60.0)
    m = result.measurement
    assert (m.game_id, m.avg_fps, m.frame_count) == ("apex", pytest.approx(50.0), 3000)
    assert m.duration_s == pytest.approx(60.0)
    assert m.low_1pct_fps == pytest.approx(50.0)
    assert m.started_at == "2026-03-10T20:00:00+03:00"
    assert m.session == "20260310-200000"  # the session folder the full recording went to
    assert history.items == [m]
    assert (result.baseline, result.basis) == (None, "first")
    assert tool.calls[0][0] == CaptureTarget(process_name="r5apex_dx12.exe", other_names=("r5apex.exe",))
    assert tool.calls[0][1] == 60.0


def test_the_target_is_every_executable_the_profile_names() -> None:
    target = target_of(APEX)
    assert target.process_names == APEX.capture_names


def test_a_game_without_a_known_executable_cannot_be_measured(tmp_path: Path) -> None:
    nameless = replace(APEX, capture_names=())
    tool = FakeTool()
    with pytest.raises(NotMeasurableError):
        measure_game(nameless, services(tmp_path, tool=tool))
    assert tool.calls == []


def test_the_previous_measurement_is_the_baseline_when_nothing_was_changed(tmp_path: Path) -> None:
    old, newer = earlier(1, 90.0), earlier(5, 95.0)
    result = measure_game(APEX, services(tmp_path, history=History([old, newer])))
    assert (result.baseline, result.basis) == (newer, "previous")


def test_the_measurement_before_the_last_applied_change_is_the_baseline(tmp_path: Path) -> None:
    before, after = earlier(1, 90.0), earlier(8, 95.0)
    log = Log([applied("2026-03-07T12:00:00+03:00"), applied("2026-03-03T12:00:00+03:00")])
    result = measure_game(APEX, services(tmp_path, history=History([before, after]), log=log))
    assert (result.baseline, result.basis) == (before, "before_change")


def test_only_applied_changes_count_as_a_change(tmp_path: Path) -> None:
    old, newer = earlier(1, 90.0), earlier(8, 95.0)
    log = Log([applied("2026-03-09T12:00:00+03:00", state="pending"), applied("2026-03-02T12:00:00+03:00")])
    result = measure_game(APEX, services(tmp_path, history=History([old, newer]), log=log))
    assert (result.baseline, result.basis) == (old, "before_change")  # the pending record is passed over


def test_a_change_log_that_cannot_be_read_does_not_lose_the_measurement(tmp_path: Path) -> None:
    history = History([earlier(1)])
    result = measure_game(APEX, services(tmp_path, history=history, log=Log(broken=True)))
    assert result.basis == "previous" and len(history.items) == 2


def test_only_warning_notes_are_passed_on(tmp_path: Path) -> None:
    result = measure_game(APEX, services(tmp_path, frames=frames_from_times(steady(100, 3))), 60.0)
    assert result.notes == ("warning: frames cover 3.0 s of the 60 s requested",)  # not "tool note" or "parser note"
    assert result.measurement.duration_s == pytest.approx(3.0)


def test_a_run_cut_short_is_shown_but_never_kept_as_a_baseline(tmp_path: Path) -> None:
    history = History([earlier(1)])
    short = measure_game(APEX, services(tmp_path, history=history, frames=frames_from_times(steady(300, 3))), 60.0)
    assert short.notes and len(history.items) == 1
    full = measure_game(APEX, services(tmp_path, history=history, clock=Clock(START + timedelta(hours=1))), 60.0)
    assert full.baseline == earlier(1) and len(history.items) == 2


def test_no_sensors_are_sampled(tmp_path: Path) -> None:
    events: list[str] = []
    measure_game(APEX, services(tmp_path, sampler=FakeSampler(events)))
    assert events == []


def test_a_stopped_measurement_keeps_nothing(tmp_path: Path) -> None:
    stop = threading.Event()

    class Stopped(FakeTool):
        def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path, stop: Any = None) -> ToolRun:
            assert stop is not None
            raise CaptureCancelledError("stopped")

    history, store = History(), FakeStore(tmp_path)
    with pytest.raises(CaptureCancelledError):
        measure_game(APEX, services(tmp_path, history=history, tool=Stopped(), store=store), 60.0, stop)
    assert history.items == [] and list(tmp_path.iterdir()) == []


def test_the_stop_event_reaches_the_tool(tmp_path: Path) -> None:
    seen: list[Any] = []

    class Watching(FakeTool):
        def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path, stop: Any = None) -> ToolRun:
            seen.append(stop)
            return super().capture(target, duration_s, csv_path, stop)

    stop = threading.Event()
    measure_game(APEX, services(tmp_path, tool=Watching()), 60.0, stop)
    assert seen == [stop]


def test_a_game_that_is_not_running_is_reported_and_keeps_nothing(tmp_path: Path) -> None:
    history = History()
    svc = services(tmp_path, history=history)
    svc = replace(svc, capture=replace(svc.capture, processes=FakeProcesses(running=False)))
    with pytest.raises(TargetNotRunningError):
        measure_game(APEX, svc)
    assert history.items == []


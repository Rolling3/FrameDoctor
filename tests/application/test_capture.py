from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from framedoctor.application.analysis import MachineFacts
from framedoctor.application.capture import CaptureServices, analyse_capture_file, capture_session
from framedoctor.domain.diagnosis import Cause, Confidence
from framedoctor.application.errors import CaptureCancelledError, CaptureError, TargetNotRunningError
from framedoctor.application.ports import CaptureTarget, ParsedCapture, RunningProcess, ToolRun
from framedoctor.domain.frames import FrameSample
from framedoctor.domain.timeline import SensorSample, Timeline

from ..domain.frames_factory import frames_from_times, steady

FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5)


class FakeClock:
    def now(self) -> datetime:
        return FIXED_NOW


class FakeTool:
    def __init__(self) -> None:
        self.calls: list[tuple[CaptureTarget, float, Path]] = []

    def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path,
                stop: Any = None) -> ToolRun:
        self.calls.append((target, duration_s, csv_path))
        return ToolRun(csv_path, "FakeMon", "9.9", ("tool note",))


class FakeReader:
    def __init__(self, frames: list[FrameSample]) -> None:
        self.frames = tuple(frames)

    def read(self, csv_path: Path, target: CaptureTarget | None) -> ParsedCapture:
        return ParsedCapture("game.exe", 1234, self.frames, ("parser note",))


class FakeProcesses:
    def __init__(self, running: bool = True) -> None:
        self.running = running

    def find(self, target: CaptureTarget) -> list[RunningProcess]:
        return [RunningProcess(1234, "game.exe")] if self.running else []


class FakeStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.summaries: list[Mapping[str, Any]] = []
        self.timelines: list[Timeline] = []

    def create_session_dir(self, started_at: datetime) -> Path:
        path = self.root / started_at.strftime("%Y%m%d-%H%M%S")
        path.mkdir()
        return path

    def write_summary(self, session_dir: Path, summary: Mapping[str, Any]) -> Path:
        self.summaries.append(summary)
        return session_dir / "summary.json"

    def write_timeline(self, session_dir: Path, timeline: Timeline) -> Path:
        self.timelines.append(timeline)
        return session_dir / "timeline.jsonl"

    def discard_if_empty(self, session_dir: Path) -> None:
        if not any(session_dir.iterdir()):
            session_dir.rmdir()

    def discard(self, session_dir: Path) -> None:
        for path in session_dir.iterdir():
            path.unlink()
        session_dir.rmdir()


def test_capture_session_runs_tool_parses_and_summarises(tmp_path: Path) -> None:
    times = steady(300, 2.5) + [9.0] + steady(300, 2.5)
    tool, store = FakeTool(), FakeStore(tmp_path)
    report = capture_session(
        CaptureTarget(process_name="game.exe"), 5,
        CaptureServices(tool, FakeReader(frames_from_times(times)), store, FakeClock(), FakeProcesses()),
    )
    assert tool.calls[0][1] == 5
    assert tool.calls[0][2] == tmp_path / "20260102-030405" / "frames.csv"
    assert report.session.source == "FakeMon 9.9"
    assert report.session.notes == ("tool note", "parser note")
    assert len(report.analysis.spikes) == 1
    assert report.analysis.stats.frame_count == len(times)
    summary = store.summaries[0]
    assert summary["process"] == {"name": "game.exe", "pid": 1234}
    assert summary["started_at"] == "2026-01-02T03:04:05"
    assert summary["spikes"][0]["peak_frame_time_ms"] == 9.0
    assert "p99" in summary["stats"]["percentiles_ms"]


@pytest.mark.parametrize("seconds", [0, 4.9, 3601])
def test_capture_duration_is_validated(tmp_path: Path, seconds: float) -> None:
    with pytest.raises(ValueError):
        capture_session(
            CaptureTarget(process_name="game.exe"), seconds,
            CaptureServices(FakeTool(), FakeReader([]), FakeStore(tmp_path), FakeClock(), FakeProcesses()),
        )


def test_empty_capture_is_an_explained_error(tmp_path: Path) -> None:
    with pytest.raises(CaptureError, match="foreground"):
        capture_session(
            CaptureTarget(process_name="game.exe"), 10,
            CaptureServices(FakeTool(), FakeReader([]), FakeStore(tmp_path), FakeClock(), FakeProcesses()),
        )


def test_analyse_existing_file_does_not_need_the_tool(tmp_path: Path) -> None:
    report = analyse_capture_file(
        tmp_path / "x.csv", FakeReader(frames_from_times(steady(144, 3))), FakeClock()
    )
    assert report.analysis.stats.avg_fps == pytest.approx(144.0)
    assert report.summary_path is None


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"process_name": "a.exe", "process_id": 1}, {"process_name": " "}, {"process_id": 0}],
)
def test_capture_target_requires_exactly_one_valid_selector(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        CaptureTarget(**kwargs)


def test_capture_refuses_when_target_is_not_running(tmp_path: Path) -> None:
    tool = FakeTool()
    with pytest.raises(TargetNotRunningError):
        capture_session(
            CaptureTarget(process_name="game.exe"), 10,
            CaptureServices(tool, FakeReader([]), FakeStore(tmp_path), FakeClock(), FakeProcesses(running=False)),
        )
    assert tool.calls == []


def test_failed_capture_leaves_no_empty_session_folder(tmp_path: Path) -> None:
    class FailingTool(FakeTool):
        def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path,
                stop: Any = None) -> ToolRun:
            raise CaptureError("boom")

    with pytest.raises(CaptureError):
        capture_session(
            CaptureTarget(process_name="game.exe"), 10,
            CaptureServices(FailingTool(), FakeReader([]), FakeStore(tmp_path), FakeClock(), FakeProcesses()),
        )
    assert list(tmp_path.iterdir()) == []


class FakeSampler:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def start(self) -> None:
        self.events.append("start")

    def stop(self) -> Timeline:
        self.events.append("stop")
        sample = SensorSample(1.0, 0.25, (10.0, 90.0), 40.0, 1000.0, 9000.0, 20000.0)
        return Timeline((sample,), 0.25, ("limit",))


class RecordingTool(FakeTool):
    def __init__(self, events: list[str], fail: bool = False) -> None:
        super().__init__()
        self.events = events
        self.fail = fail

    def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path,
                stop: Any = None) -> ToolRun:
        self.events.append("capture")
        if self.fail:
            raise CaptureError("boom")
        return super().capture(target, duration_s, csv_path, stop)


def test_sampler_runs_around_the_capture_and_timeline_is_saved(tmp_path: Path) -> None:
    events: list[str] = []
    store = FakeStore(tmp_path)
    services = CaptureServices(
        RecordingTool(events), FakeReader(frames_from_times(steady(300, 3))), store, FakeClock(),
        FakeProcesses(), FakeSampler(events),
    )
    report = capture_session(CaptureTarget(process_name="game.exe"), 10, services)
    assert events == ["start", "capture", "stop"]
    assert report.timeline is not None and len(store.timelines) == 1
    assert store.summaries[0]["timeline"]["cpu_max_core_pct_max"] == 90.0


def test_sampler_is_stopped_when_the_capture_fails(tmp_path: Path) -> None:
    events: list[str] = []
    services = CaptureServices(
        RecordingTool(events, fail=True), FakeReader([]), FakeStore(tmp_path), FakeClock(),
        FakeProcesses(), FakeSampler(events),
    )
    with pytest.raises(CaptureError):
        capture_session(CaptureTarget(process_name="game.exe"), 10, services)
    assert events == ["start", "capture", "stop"]
    assert list(tmp_path.iterdir()) == []


def test_capture_shorter_than_requested_is_flagged(tmp_path: Path) -> None:
    services = CaptureServices(
        FakeTool(), FakeReader(frames_from_times(steady(300, 3))), FakeStore(tmp_path), FakeClock(),
        FakeProcesses(),
    )
    report = capture_session(CaptureTarget(process_name="game.exe"), 60, services)
    assert "warning: frames cover 3.0 s of the 60 s requested" in report.session.notes


def test_summary_carries_the_diagnosis_with_arabic_text(tmp_path: Path) -> None:
    from ..domain.diagnosis_factory import chain, run

    frames = chain(run(1500, 1000 / 300, cpu=2.2, gpu=2.0), run(1, 12.0, cpu=11.6, gpu=2.0),
                   run(1500, 1000 / 300, cpu=2.2, gpu=2.0))
    store = FakeStore(tmp_path)
    services = CaptureServices(FakeTool(), FakeReader(frames), store, FakeClock(), FakeProcesses())
    report = capture_session(CaptureTarget(process_name="game.exe"), 10, services)
    assert report.analysis.diagnosis.counts == {Cause.CPU_BOUND: 1}
    diagnosis = store.summaries[0]["diagnosis"]
    assert diagnosis["counts"] == {"cpu_bound": 1}
    event = diagnosis["events"][0]
    assert event["kind"] == "spike"
    assert event["start_s"] == pytest.approx(5.0, abs=0.02)  # relative to the first frame
    assert event["primary"]["cause"] == "cpu_bound"
    assert event["primary"]["confidence"] == "high"
    assert "المعالج" in event["primary"]["ar"]["title"]
    assert event["primary"]["evidence"]["cpu_busy_growth_ms"] == pytest.approx(9.4)


def test_machine_facts_reach_the_diagnosis(tmp_path: Path) -> None:
    from ..domain.diagnosis_factory import chain, run

    frames = chain(run(900, 1000 / 300, cpu=2.2, gpu=2.0), run(300, 4.0, cpu=2.2, gpu=3.9),
                   run(900, 1000 / 300, cpu=2.2, gpu=2.0))
    services = CaptureServices(
        FakeTool(), FakeReader(frames), FakeStore(tmp_path), FakeClock(), FakeProcesses(),
        facts=MachineFacts(hags_enabled=True, refresh_hz=300.0),
    )
    report = capture_session(CaptureTarget(process_name="game.exe"), 7, services)
    primary = report.analysis.diagnosis.diagnoses[0].primary
    assert primary.cause is Cause.GPU_BOUND
    assert primary.confidence is Confidence.MEDIUM  # HAGS on, no sensor cross-check


def test_summary_records_which_processes_were_framedoctor_itself(tmp_path: Path) -> None:
    store = FakeStore(tmp_path)
    frames = frames_from_times(steady(300, 2.5), start_s=10.0)
    facts = MachineFacts(hags_enabled=None, refresh_hz=None, tool_pids=frozenset({4321, 77}))
    capture_session(CaptureTarget(process_name="game.exe"), 5,
                    CaptureServices(FakeTool(), FakeReader(frames), store, FakeClock(), FakeProcesses(), facts=facts))
    assert store.summaries[0]["machine"]["tool_pids"] == [77, 4321]


def test_summary_times_all_share_one_origin(tmp_path: Path) -> None:
    times = steady(300, 2.5) + [9.0] + steady(300, 2.5)
    store = FakeStore(tmp_path)
    frames = frames_from_times(times, start_s=51234.5)  # QPC seconds since boot
    capture_session(CaptureTarget(process_name="game.exe"), 5,
                    CaptureServices(FakeTool(), FakeReader(frames), store, FakeClock(), FakeProcesses()))
    summary = store.summaries[0]
    assert summary["clock_origin_s"] == pytest.approx(51234.5)
    assert summary["spikes"][0]["start_s"] == pytest.approx(2.5, abs=0.01)
    assert summary["spikes"][0]["start_s"] == pytest.approx(summary["diagnosis"]["events"][0]["start_s"])
    assert "start_t_s" not in summary["spikes"][0]


def test_a_failing_sampler_stop_never_hides_the_capture_error(tmp_path: Path) -> None:
    class BrokenStop(FakeSampler):
        def stop(self) -> Timeline:
            raise RuntimeError("nvml shutdown failed")

    events: list[str] = []
    services = CaptureServices(
        RecordingTool(events, fail=True), FakeReader([]), FakeStore(tmp_path), FakeClock(),
        FakeProcesses(), BrokenStop(events),
    )
    with pytest.raises(CaptureError, match="boom"):
        capture_session(CaptureTarget(process_name="game.exe"), 10, services)


def test_the_stop_request_reaches_the_capture_tool(tmp_path: Path) -> None:
    seen: list[Any] = []

    class Watching(FakeTool):
        def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path, stop: Any = None) -> ToolRun:
            seen.append(stop)
            return super().capture(target, duration_s, csv_path, stop)

    stop = object()
    services = CaptureServices(Watching(), FakeReader(frames_from_times(steady(300, 3))), FakeStore(tmp_path),
                               FakeClock(), FakeProcesses())
    capture_session(CaptureTarget(process_name="game.exe"), 10, services, stop=stop)  # type: ignore[arg-type]
    assert seen == [stop]


def test_a_stopped_capture_removes_its_session_folder_and_keeps_nothing(tmp_path: Path) -> None:
    events: list[str] = []

    class Stopped(FakeTool):
        def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path, stop: Any = None) -> ToolRun:
            csv_path.write_text("partial", encoding="utf-8")  # whatever was written before the stop
            raise CaptureCancelledError("stopped")

    store = FakeStore(tmp_path)
    services = CaptureServices(Stopped(), FakeReader([]), store, FakeClock(), FakeProcesses(), FakeSampler(events))
    with pytest.raises(CaptureCancelledError):
        capture_session(CaptureTarget(process_name="game.exe"), 10, services)
    assert list(tmp_path.iterdir()) == []
    assert store.summaries == [] and store.timelines == []
    assert events == ["start", "stop"]  # the sampler is stopped as for any other failure

"""Use cases: capture a game session, or analyse an existing capture file."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from framedoctor.application.analysis import AnalysisConfig, FrameAnalysis, MachineFacts, analyse_frames
from framedoctor.application.errors import CaptureCancelledError, TargetNotRunningError
from framedoctor.application.ports import (
    CaptureTarget,
    Clock,
    FrameCaptureTool,
    FrameCsvReader,
    ProcessInspector,
    SensorSampler,
    SessionStore,
    StopSignal,
)
from framedoctor.application.summary import build_summary
from framedoctor.domain.frames import CaptureSession, FrameSample
from framedoctor.domain.timeline import Timeline

MIN_DURATION_S = 5.0
MAX_DURATION_S = 3600.0


@dataclass(frozen=True, slots=True)
class CaptureReport:
    session: CaptureSession
    analysis: FrameAnalysis
    config: AnalysisConfig
    csv_path: Path
    summary_path: Path | None
    timeline: Timeline | None = None


@dataclass(frozen=True, slots=True)
class CaptureServices:
    tool: FrameCaptureTool
    reader: FrameCsvReader
    store: SessionStore
    clock: Clock
    processes: ProcessInspector
    sampler: SensorSampler | None = None
    facts: MachineFacts = MachineFacts()


def check_capture_length(duration_s: float) -> None:
    """A capture length FrameDoctor records, checked before anything else so a wrong one is named first."""
    if not MIN_DURATION_S <= duration_s <= MAX_DURATION_S:
        raise ValueError(f"duration must be within {MIN_DURATION_S:g}..{MAX_DURATION_S:g} seconds")


def check_sample_length(duration_s: float, period_s: float | None = None) -> None:
    """A sensor recording that can take at least one sample: a length FrameDoctor records and, when given, a
    sampling period no longer than it."""
    if not 1.0 <= duration_s <= MAX_DURATION_S:
        raise ValueError(f"duration must be within 1..{MAX_DURATION_S:g} seconds")
    if period_s is not None and not 0 < period_s <= duration_s:
        raise ValueError("the sampling period must be more than 0 s and no longer than the recording")


def capture_session(
    target: CaptureTarget,
    duration_s: float,
    services: CaptureServices,
    config: AnalysisConfig | None = None,
    stop: StopSignal | None = None,
) -> CaptureReport:
    """Capture, analyse and keep one session. ``stop`` ends the capture early: nothing is kept then."""
    check_capture_length(duration_s)
    config = config or AnalysisConfig()
    if not services.processes.find(target):
        raise TargetNotRunningError(f"{target.describe()} is not running")
    started_at = services.clock.now()
    store = services.store
    session_dir = store.create_session_dir(started_at)
    timeline: Timeline | None = None
    sensor_notes: list[str] = []
    try:
        if services.sampler is not None:
            services.sampler.start()
        try:
            run = services.tool.capture(target, duration_s, session_dir / "frames.csv", stop)
        finally:
            if services.sampler is not None:
                # A sensor problem must never replace the capture's own error.
                try:
                    timeline = services.sampler.stop()
                except Exception as exc:
                    sensor_notes.append(f"warning: sensor timeline lost: {exc}")
        parsed = services.reader.read(run.csv_path, target)
    except CaptureCancelledError:
        store.discard(session_dir)  # a stopped capture leaves no session behind
        raise
    except BaseException:
        store.discard_if_empty(session_dir)
        raise
    if timeline is not None and not timeline.samples:
        sensor_notes.append("warning: the sensor timeline has no samples; see its limitations")
    session = CaptureSession(
        process_name=parsed.process_name,
        process_id=parsed.process_id,
        started_at=started_at,
        frames=parsed.frames,
        source=f"{run.tool_name} {run.tool_version}",
        notes=run.messages + parsed.notes + _short_capture_note(parsed.frames, duration_s) + tuple(sensor_notes),
    )
    if timeline is not None:
        store.write_timeline(session_dir, timeline)  # keep the raw data even if analysis fails
    analysis = analyse_frames(session, config, timeline, services.facts)
    summary_path = store.write_summary(session_dir, build_summary(session, analysis, config, timeline, services.facts))
    return CaptureReport(session, analysis, config, run.csv_path, summary_path, timeline)


SHORT_CAPTURE_FRACTION = 0.9


def _short_capture_note(frames: tuple[FrameSample, ...], requested_s: float) -> tuple[str, ...]:
    """Say so when frames cover clearly less time than was requested (the game
    exited, lost focus, or the capture was stopped early)."""
    if not frames:
        return ()
    covered = frames[-1].t_s - frames[0].start_t_s
    if covered >= SHORT_CAPTURE_FRACTION * requested_s:
        return ()
    return (f"warning: frames cover {covered:.1f} s of the {requested_s:g} s requested",)


def analyse_capture_file(
    csv_path: Path,
    reader: FrameCsvReader,
    clock: Clock,
    target: CaptureTarget | None = None,
    config: AnalysisConfig | None = None,
    timeline: Timeline | None = None,
    facts: MachineFacts | None = None,
    notes: tuple[str, ...] = (),
) -> CaptureReport:
    """Analyse an existing capture CSV (and its timeline, if any) without running the tool."""
    config = config or AnalysisConfig()
    parsed = reader.read(csv_path, target)
    session = CaptureSession(
        process_name=parsed.process_name,
        process_id=parsed.process_id,
        started_at=clock.now(),
        frames=parsed.frames,
        source=f"file {csv_path.name}",
        notes=notes + parsed.notes,
    )
    analysis = analyse_frames(session, config, timeline, facts)
    return CaptureReport(session, analysis, config, csv_path, None, timeline)


def record_timeline(sampler: SensorSampler, duration_s: float, wait: Callable[[float], None]) -> Timeline:
    """Sensor-only recording, for checking the sampler without a frame capture."""
    check_sample_length(duration_s)
    sampler.start()
    try:
        wait(duration_s)
    finally:
        timeline = sampler.stop()
    return timeline

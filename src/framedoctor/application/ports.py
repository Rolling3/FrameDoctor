"""Ports: what the use cases need from the outside world.

The infrastructure layer provides the implementations; tests provide fakes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from framedoctor.domain.frames import FrameSample
from framedoctor.domain.measurements import Measurement
from framedoctor.domain.timeline import Timeline


@dataclass(frozen=True, slots=True)
class CaptureTarget:
    """Which process to capture. Exactly one of name or pid is set.

    ``other_names`` adds further executable names that count as the same
    target, for games that start under one of several builds.
    """

    process_name: str | None = None
    process_id: int | None = None
    other_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.process_name is None) == (self.process_id is None):
            raise ValueError("set exactly one of process_name or process_id")
        if self.process_name is not None and not self.process_name.strip():
            raise ValueError("process_name must not be empty")
        if self.process_id is not None and self.process_id <= 0:
            raise ValueError("process_id must be positive")
        if self.other_names and self.process_name is None:
            raise ValueError("other_names needs a process_name")
        if any(not name.strip() for name in self.other_names):
            raise ValueError("process names must not be empty")

    @property
    def process_names(self) -> tuple[str, ...]:
        return (self.process_name, *self.other_names) if self.process_name is not None else ()

    def describe(self) -> str:
        if self.process_name is None:
            return f"pid {self.process_id}"
        return " or ".join(self.process_names)


@dataclass(frozen=True, slots=True)
class ToolRun:
    """Result of running the external frame capture tool."""

    csv_path: Path
    tool_name: str
    tool_version: str
    messages: tuple[str, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class ParsedCapture:
    """Frames of the chosen swap chain plus what the parser noticed."""

    process_name: str
    process_id: int | None
    frames: tuple[FrameSample, ...]
    notes: tuple[str, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class RunningProcess:
    pid: int
    name: str


class ProcessInspector(Protocol):
    def find(self, target: CaptureTarget) -> list[RunningProcess]: ...


class StopSignal(Protocol):
    """Something that says "stop now" (a threading.Event)."""

    def is_set(self) -> bool: ...


class FrameCaptureTool(Protocol):
    def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path,
                stop: StopSignal | None = None) -> ToolRun:
        """Capture for ``duration_s``; raises CaptureCancelledError when ``stop`` is set first."""
        ...


class FrameCsvReader(Protocol):
    def read(self, csv_path: Path, target: CaptureTarget | None) -> ParsedCapture: ...


class SensorSampler(Protocol):
    """Records a sensor timeline on the capture clock between start and stop."""

    def start(self) -> None: ...

    def stop(self) -> Timeline: ...


class SessionStore(Protocol):
    def create_session_dir(self, started_at: datetime) -> Path: ...

    def write_summary(self, session_dir: Path, summary: Mapping[str, Any]) -> Path: ...

    def write_timeline(self, session_dir: Path, timeline: Timeline) -> Path: ...

    def discard_if_empty(self, session_dir: Path) -> None: ...

    def discard(self, session_dir: Path) -> None: ...


class MeasurementHistory(Protocol):
    """The measurements kept for each game."""

    def add(self, measurement: Measurement) -> None: ...

    def history(self, game_id: str) -> list[Measurement]: ...  # oldest first


class Clock(Protocol):
    def now(self) -> datetime: ...

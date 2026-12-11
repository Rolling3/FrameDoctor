"""Frame samples and capture sessions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class FrameSample:
    """One presented frame of the target swap chain.

    ``t_s`` is the time of the present call in seconds on the capture clock
    (QueryPerformanceCounter based), and ``frame_time_ms`` the time since the
    previous present of the same swap chain. Optional fields are ``None`` when
    the capture tool does not report them.
    """

    t_s: float
    frame_time_ms: float
    displayed_time_ms: float | None = None
    gpu_busy_ms: float | None = None
    gpu_wait_ms: float | None = None
    cpu_busy_ms: float | None = None
    cpu_wait_ms: float | None = None
    display_latency_ms: float | None = None
    present_mode: str | None = None
    allows_tearing: bool | None = None
    sync_interval: int | None = None
    dropped: bool | None = None

    @property
    def start_t_s(self) -> float:
        """Start of the interval this frame occupies (the previous present)."""
        return self.t_s - self.frame_time_ms / 1000.0


@dataclass(frozen=True, slots=True)
class CaptureSession:
    process_name: str
    process_id: int | None
    started_at: datetime
    frames: tuple[FrameSample, ...]
    source: str
    notes: tuple[str, ...] = field(default=())

    def frame_times_ms(self) -> list[float]:
        return [f.frame_time_ms for f in self.frames]


def require_time_ordered(frames: Sequence[FrameSample]) -> None:
    """Raise ``ValueError`` unless present timestamps never go backwards."""
    for prev, cur in zip(frames, frames[1:]):
        if cur.t_s < prev.t_s:
            raise ValueError(f"frames are not time ordered: {cur.t_s} after {prev.t_s}")

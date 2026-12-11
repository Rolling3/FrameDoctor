"""Sustained FPS dip detection.

Spikes catch single slow frames (stutter). A fight that drags 300 FPS down to
270 for a second never doubles the frame time, so it needs its own detector.

For every frame, the FPS over a window of ``window_s`` seconds centred on it is
computed as frame count / summed frame time. A frame is a dip frame when that
windowed FPS is below ``reference_fps * (1 - drop_fraction)``. The reference is
the median windowed FPS of the whole capture unless a target is given. Dip
frames closer than ``merge_gap_s`` form one dip, and dips shorter than
``min_duration_s`` are dropped. Only frames whose whole window lies inside the
capture are evaluated.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from framedoctor.domain.frames import FrameSample, require_time_ordered
from framedoctor.domain.validation import require_finite


@dataclass(frozen=True, slots=True)
class DipConfig:
    window_s: float = 0.5
    drop_fraction: float = 0.05
    min_duration_s: float = 0.25
    merge_gap_s: float = 0.1
    reference_fps: float | None = None

    def __post_init__(self) -> None:
        require_finite(window_s=self.window_s, drop_fraction=self.drop_fraction,
                       min_duration_s=self.min_duration_s, merge_gap_s=self.merge_gap_s,
                       reference_fps=self.reference_fps)
        if not self.window_s > 0.0:
            raise ValueError("window_s must be positive")
        if not 0.0 < self.drop_fraction < 1.0:
            raise ValueError("drop_fraction must be within (0, 1)")
        if not self.min_duration_s >= 0.0:
            raise ValueError("min_duration_s must not be negative")
        if not self.merge_gap_s >= 0.0:
            raise ValueError("merge_gap_s must not be negative")
        if self.reference_fps is not None and not self.reference_fps > 0.0:
            raise ValueError("reference_fps must be positive")


@dataclass(frozen=True, slots=True)
class Dip:
    start_index: int
    end_index: int  # inclusive
    start_t_s: float
    end_t_s: float
    min_fps: float  # lowest windowed FPS inside the dip
    mean_fps: float  # frame count / summed frame time of the dip frames
    reference_fps: float

    @property
    def duration_s(self) -> float:
        return self.end_t_s - self.start_t_s


def windowed_fps(frames: Sequence[FrameSample], window_s: float) -> list[float | None]:
    """Centred-window FPS per frame; ``None`` where the window leaves the capture."""
    result: list[float | None] = [None] * len(frames)
    if not frames:
        return result
    half = window_s / 2.0
    capture_start = frames[0].start_t_s
    capture_end = frames[-1].t_s
    lo = hi = 0  # window is frames[lo:hi]
    total_ms = 0.0
    for i, frame in enumerate(frames):
        while hi < len(frames) and frames[hi].t_s <= frame.t_s + half:
            total_ms += frames[hi].frame_time_ms
            hi += 1
        while lo < hi and frames[lo].t_s <= frame.t_s - half:
            total_ms -= frames[lo].frame_time_ms
            lo += 1
        inside = frame.t_s - half >= capture_start and frame.t_s + half <= capture_end
        if inside and hi > lo and total_ms > 0.0:
            result[i] = (hi - lo) * 1000.0 / total_ms
    return result


def detect_dips(frames: Sequence[FrameSample], config: DipConfig | None = None) -> list[Dip]:
    config = config or DipConfig()
    require_time_ordered(frames)
    fps = windowed_fps(frames, config.window_s)
    valid = [v for v in fps if v is not None]
    if not valid:
        return []
    reference = config.reference_fps or statistics.median(valid)
    limit = reference * (1.0 - config.drop_fraction)

    groups: list[list[int]] = []
    for i, value in enumerate(fps):
        if value is None or value >= limit:
            continue
        if groups and frames[i].start_t_s - frames[groups[-1][-1]].t_s <= config.merge_gap_s:
            groups[-1].append(i)
        else:
            groups.append([i])

    dips: list[Dip] = []
    for group in groups:
        first, last = group[0], group[-1]
        start_t, end_t = frames[first].start_t_s, frames[last].t_s
        if end_t - start_t < config.min_duration_s:
            continue
        span = frames[first : last + 1]
        dips.append(
            Dip(
                start_index=first,
                end_index=last,
                start_t_s=start_t,
                end_t_s=end_t,
                min_fps=min(v for v in (fps[j] for j in group) if v is not None),
                mean_fps=len(span) * 1000.0 / math.fsum(f.frame_time_ms for f in span),
                reference_fps=reference,
            )
        )
    return dips

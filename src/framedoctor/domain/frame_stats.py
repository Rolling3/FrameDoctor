"""Summary statistics over a sequence of frame times.

Definitions used throughout the project:

- Average FPS = frame count / total captured time. It is not the mean of the
  per-frame FPS values, which overweights fast frames.
- 1% low / 0.1% low ("low average") = 1000 / mean of the slowest 1% / 0.1% of
  frame times. At least one frame is always included.
- P99 FPS = 1000 / 99th percentile frame time (a single cut point, the other
  common "1% low" definition). Both are reported so either convention can be
  compared with other tools.
- Percentiles use linear interpolation between closest ranks (the same as the
  default method of numpy.percentile).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

DEFAULT_PERCENTILES: tuple[float, ...] = (1.0, 5.0, 50.0, 90.0, 95.0, 99.0, 99.9)


@dataclass(frozen=True, slots=True)
class FrameStats:
    frame_count: int
    duration_s: float
    avg_fps: float
    low_1pct_fps: float
    low_01pct_fps: float
    p99_fps: float
    max_frame_time_ms: float
    percentiles_ms: Mapping[float, float]


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """Percentile ``p`` (0-100) of already sorted values, linear interpolation."""
    if not sorted_values:
        raise ValueError("percentile of an empty sequence")
    if not 0.0 <= p <= 100.0:  # also rejects NaN
        raise ValueError(f"percentile must be within 0..100, got {p}")
    rank = (len(sorted_values) - 1) * p / 100.0
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return float(sorted_values[lower])
    weight = rank - lower
    return float(sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight)


# A real frame lasts between a nanosecond and a day. Outside that range the
# derived FPS values overflow to infinity (denormal times) or the sums overflow.
MIN_FRAME_TIME_MS = 1e-6
MAX_FRAME_TIME_MS = 86_400_000.0


def is_frame_time(value: float) -> bool:
    return MIN_FRAME_TIME_MS <= value <= MAX_FRAME_TIME_MS  # also false for NaN


def low_average_fps(frame_times_ms: Iterable[float], fraction: float) -> float:
    """1000 / mean of the slowest ``fraction`` of frames (at least one frame)."""
    if not 0.0 < fraction <= 1.0:
        raise ValueError(f"fraction must be within (0, 1], got {fraction}")
    ordered = sorted(frame_times_ms, reverse=True)
    if not ordered:
        raise ValueError("no frames")
    count = max(1, math.ceil(len(ordered) * fraction - 1e-9))
    worst = ordered[:count]
    return 1000.0 / (math.fsum(worst) / len(worst))


def compute_frame_stats(
    frame_times_ms: Sequence[float],
    percentiles: Iterable[float] = DEFAULT_PERCENTILES,
) -> FrameStats:
    if not frame_times_ms:
        raise ValueError("no frames")
    for value in frame_times_ms:
        if not is_frame_time(value):
            raise ValueError(
                f"frame times must be between {MIN_FRAME_TIME_MS:g} and {MAX_FRAME_TIME_MS:g} ms, got {value}"
            )
    ordered = sorted(frame_times_ms)
    total_ms = math.fsum(ordered)
    return FrameStats(
        frame_count=len(ordered),
        duration_s=total_ms / 1000.0,
        avg_fps=len(ordered) * 1000.0 / total_ms,
        low_1pct_fps=low_average_fps(ordered, 0.01),
        low_01pct_fps=low_average_fps(ordered, 0.001),
        p99_fps=1000.0 / percentile(ordered, 99.0),
        max_frame_time_ms=ordered[-1],
        percentiles_ms={float(p): percentile(ordered, p) for p in percentiles},
    )

"""Frame-time spike detection.

A frame is a spike frame when its frame time is greater than
``threshold_ratio`` times the median frame time of the frames presented during
the ``window_s`` seconds before the frame started (its previous present).
Spike frames that are adjacent or closer than ``merge_gap_s`` form one spike
event.

The baseline is time based, not frame-count based, so the same settings work at
60 and at 300 FPS. Frames before the window holds ``min_window_frames`` frames
are never reported, because there is no trustworthy baseline yet.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass

from framedoctor.domain.frames import FrameSample, require_time_ordered
from framedoctor.domain.validation import require_finite


@dataclass(frozen=True, slots=True)
class SpikeConfig:
    threshold_ratio: float = 2.0
    window_s: float = 1.0
    min_window_frames: int = 10
    merge_gap_s: float = 0.05

    def __post_init__(self) -> None:
        require_finite(threshold_ratio=self.threshold_ratio, window_s=self.window_s,
                       merge_gap_s=self.merge_gap_s)
        if not self.threshold_ratio > 1.0:
            raise ValueError("threshold_ratio must be greater than 1")
        if not self.window_s > 0.0:
            raise ValueError("window_s must be positive")
        if self.min_window_frames < 1:
            raise ValueError("min_window_frames must be at least 1")
        if not self.merge_gap_s >= 0.0:
            raise ValueError("merge_gap_s must not be negative")


@dataclass(frozen=True, slots=True)
class Spike:
    start_index: int
    end_index: int  # inclusive
    start_t_s: float
    end_t_s: float
    peak_frame_time_ms: float
    baseline_ms: float  # rolling median at the peak frame
    frame_count: int

    @property
    def ratio(self) -> float:
        return self.peak_frame_time_ms / self.baseline_ms


@dataclass(frozen=True, slots=True)
class _SpikeFrame:
    index: int
    frame_time_ms: float
    baseline_ms: float


def _median(sorted_values: list[float]) -> float:
    n = len(sorted_values)
    mid = n // 2
    if n % 2:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / 2.0


def _spike_frames(frames: Sequence[FrameSample], config: SpikeConfig) -> list[_SpikeFrame]:
    window: list[float] = []  # sorted frame times of the preceding window
    left = 0
    found: list[_SpikeFrame] = []
    for i, frame in enumerate(frames):
        # The baseline is the window before the previous present (the start of
        # this frame), so a long freeze keeps the frames that came before it.
        while left < i and frames[left].t_s < frame.start_t_s - config.window_s:
            old = frames[left].frame_time_ms
            del window[bisect.bisect_left(window, old)]
            left += 1
        if len(window) >= config.min_window_frames:
            baseline = _median(window)
            if frame.frame_time_ms > config.threshold_ratio * baseline:
                found.append(_SpikeFrame(i, frame.frame_time_ms, baseline))
        bisect.insort(window, frame.frame_time_ms)
    return found


def _to_event(frames: Sequence[FrameSample], group: list[_SpikeFrame]) -> Spike:
    peak = max(group, key=lambda s: s.frame_time_ms)
    first, last = group[0].index, group[-1].index
    return Spike(
        start_index=first,
        end_index=last,
        start_t_s=frames[first].start_t_s,
        end_t_s=frames[last].t_s,
        peak_frame_time_ms=peak.frame_time_ms,
        baseline_ms=peak.baseline_ms,
        frame_count=len(group),
    )


def detect_spikes(frames: Sequence[FrameSample], config: SpikeConfig | None = None) -> list[Spike]:
    config = config or SpikeConfig()
    require_time_ordered(frames)
    groups: list[list[_SpikeFrame]] = []
    for spike_frame in _spike_frames(frames, config):
        if groups:
            prev = groups[-1][-1]
            adjacent = spike_frame.index == prev.index + 1
            gap = frames[spike_frame.index].start_t_s - frames[prev.index].t_s
            if adjacent or gap <= config.merge_gap_s:
                groups[-1].append(spike_frame)
                continue
        groups.append([spike_frame])
    return [_to_event(frames, group) for group in groups]

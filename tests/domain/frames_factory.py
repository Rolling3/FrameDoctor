"""Helpers that build synthetic frame sequences for domain tests."""

from __future__ import annotations

from collections.abc import Iterable

from framedoctor.domain.frames import FrameSample


def frames_from_times(frame_times_ms: Iterable[float], start_s: float = 0.0) -> list[FrameSample]:
    """Frames whose present timestamps are the running sum of the frame times."""
    frames: list[FrameSample] = []
    t = start_s
    for ft in frame_times_ms:
        t += ft / 1000.0
        frames.append(FrameSample(t_s=t, frame_time_ms=ft))
    return frames


def steady(fps: float, seconds: float) -> list[float]:
    return [1000.0 / fps] * round(fps * seconds)

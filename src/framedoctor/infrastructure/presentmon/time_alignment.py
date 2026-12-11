"""Choose which timestamp column of a PresentMon CSV marks each frame.

A file can hold several timestamp columns (present time, CPU start time) in
different units, and a frame's interval can start or end at its stamp. The
right choice is the one whose deltas agree with the frame times.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from framedoctor.application.errors import CaptureFormatError
from framedoctor.infrastructure.presentmon.csv_layout import TimeUnit

# Deltas of the chosen column must agree with frame times this closely
# (median absolute difference) for the column to be trusted.
MAX_TIME_RESIDUAL_MS = 0.5
TIE_MARGIN_MS = 0.01
# A column may miss this share of stamps (NA rows); those frames are dropped, not the capture.
MAX_MISSING_FRACTION = 0.01


@dataclass(frozen=True, slots=True)
class TimeChoice:
    column: str
    scale_to_s: float
    starts_frame: bool  # True: the frame interval starts at the timestamp
    residual_ms: float  # median absolute mismatch
    mean_residual_ms: float

    @property
    def trustworthy(self) -> bool:
        return self.residual_ms <= MAX_TIME_RESIDUAL_MS


def _scale(unit: TimeUnit, qpc_frequency: Callable[[], int]) -> float:
    if unit is TimeUnit.QPC_TICKS:
        return 1.0 / qpc_frequency()
    if unit is TimeUnit.MILLISECONDS:
        return 1e-3
    return 1.0


def choose_time_column(
    candidates: Sequence[tuple[str, tuple[TimeUnit, ...]]],
    values: Mapping[str, Sequence[float | None]],
    frame_times_ms: Sequence[float],
    qpc_frequency: Callable[[], int],
) -> TimeChoice:
    """Pick the column, its unit, and whether frames start or end at the stamp.

    Within one column the unit and the alignment are chosen by the mean
    mismatch, because only the mean notices that a stutter frame lands one row
    off when the alignment is wrong. Between columns, the first trustworthy one
    in candidate order wins (present time before CPU start time): one glitched
    stamp must not hand the capture to a column with another meaning.
    """
    per_column = [c for c in (_best_for(column, units, values[column], frame_times_ms, qpc_frequency)
                              for column, units in candidates) if c is not None]
    if not per_column:
        raise CaptureFormatError("no complete timestamp column in the capture file")
    trusted = [c for c in per_column if c.trustworthy]
    if trusted:
        return trusted[0]
    return min(per_column, key=lambda c: c.mean_residual_ms)


def _best_for(
    column: str,
    units: tuple[TimeUnit, ...],
    stamps: Sequence[float | None],
    frame_times_ms: Sequence[float],
    qpc_frequency: Callable[[], int],
) -> TimeChoice | None:
    # Rows are compared in time order, not file order: a few presents written
    # out of order must not decide the alignment.
    # Stable sort on the stamp alone: rows sharing a stamp keep their file order.
    present = sorted(((v, f) for v, f in zip(stamps, frame_times_ms) if v is not None), key=lambda p: p[0])
    if len(present) < 3 or len(stamps) - len(present) > MAX_MISSING_FRACTION * len(stamps):
        return None
    best: TimeChoice | None = None
    for unit in units:
        scale = _scale(unit, qpc_frequency)
        secs = [v * scale for v, _ in present]
        times = [f for _, f in present]
        for starts in (False, True):
            own = times if starts else times[1:]
            errors = [abs((b - a) * 1000.0 - f) for a, b, f in zip(secs, secs[1:], own)]
            # The median judges whether the column is trustworthy at all; the mean picks the alignment.
            choice = TimeChoice(column, scale, starts, statistics.median(errors), statistics.fmean(errors))
            if best is None or choice.mean_residual_ms < best.mean_residual_ms - TIE_MARGIN_MS:
                best = choice
    return best

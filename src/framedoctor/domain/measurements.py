"""One timed measurement of a game's frame rate, and how it compares with an earlier one.

Pure: the comparison picks which earlier measurement to show and how far the
numbers moved. Where measurements are kept is the infrastructure's business.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

CLEAR_CHANGE_PCT = 2.0  # both numbers moving less than this is run-to-run noise, not a difference


@dataclass(frozen=True, slots=True)
class Measurement:
    game_id: str
    started_at: str  # ISO time with the UTC offset
    duration_s: float
    avg_fps: float
    low_1pct_fps: float
    frame_count: int
    session: str  # the folder name of the full recording


def utc_time(text: str) -> datetime | None:
    """The time in UTC (a time without an offset counts as UTC), or None when it is not a time."""
    try:
        when = datetime.fromisoformat(text)
        return when.astimezone(timezone.utc) if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def baseline(history: Sequence[Measurement], latest: Measurement,
             last_change_at: str | None) -> tuple[Measurement | None, str]:
    """The measurement to compare ``latest`` with, and why: "before_change", "previous" or "first".

    When settings were changed and ``latest`` was taken after that, the newest measurement from before the
    change is the fair comparison. Otherwise it is the newest measurement before ``latest``.
    """
    now = utc_time(latest.started_at)
    if now is None:
        return None, "first"
    earlier = [(when, m) for m in history if m is not latest and (when := utc_time(m.started_at)) is not None
               and when < now]
    earlier.sort(key=lambda pair: pair[0])
    changed = utc_time(last_change_at) if last_change_at else None
    if changed is not None and changed < now:
        before = [m for when, m in earlier if when < changed]
        if before:
            return before[-1], "before_change"
    if earlier:
        return earlier[-1][1], "previous"
    return None, "first"


def change_pct(before: float, after: float) -> float:
    """How far ``after`` is from ``before`` in percent (positive: higher). ``before`` must be above zero."""
    if before <= 0:
        raise ValueError("the earlier number must be above zero")
    return (after - before) / before * 100.0


def is_clear(avg_change_pct: float, low_change_pct: float) -> bool:
    """False when both changes are under CLEAR_CHANGE_PCT: the two measurements are not clearly different."""
    limit = CLEAR_CHANGE_PCT - 1e-9  # a change of exactly 2% divides to a hair under it in floating point
    return abs(avg_change_pct) >= limit or abs(low_change_pct) >= limit

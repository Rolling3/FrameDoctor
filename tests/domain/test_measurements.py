"""Which earlier measurement a new one is compared with, and how big the difference is."""

from __future__ import annotations

import pytest

from framedoctor.domain.measurements import (
    CLEAR_CHANGE_PCT,
    Measurement,
    baseline,
    change_pct,
    is_clear,
    utc_time,
)


def m(started_at: str, avg: float = 100.0, low: float = 60.0) -> Measurement:
    return Measurement("apex", started_at, 60.0, avg, low, 6000, "20260101-000000")


def test_the_first_measurement_has_nothing_to_compare_with() -> None:
    latest = m("2026-01-05T20:00:00+00:00")
    assert baseline([latest], latest, None) == (None, "first")
    assert baseline([], latest, "2026-01-01T00:00:00+00:00") == (None, "first")


def test_without_a_change_the_previous_measurement_is_used() -> None:
    old, newer = m("2026-01-01T20:00:00+00:00"), m("2026-01-03T20:00:00+00:00")
    latest = m("2026-01-05T20:00:00+00:00")
    assert baseline([old, newer, latest], latest, None) == (newer, "previous")


def test_after_a_change_the_newest_measurement_from_before_it_is_used() -> None:
    before_a, before_b = m("2026-01-01T20:00:00+00:00"), m("2026-01-02T20:00:00+00:00")
    after = m("2026-01-04T20:00:00+00:00")
    latest = m("2026-01-05T20:00:00+00:00")
    history = [before_a, before_b, after, latest]
    assert baseline(history, latest, "2026-01-03T00:00:00+00:00") == (before_b, "before_change")


def test_a_change_after_the_latest_measurement_does_not_count() -> None:
    old = m("2026-01-01T20:00:00+00:00")
    latest = m("2026-01-05T20:00:00+00:00")
    assert baseline([old, latest], latest, "2026-01-09T00:00:00+00:00") == (old, "previous")


def test_a_change_with_no_measurement_before_it_falls_back_to_the_previous_one() -> None:
    after = m("2026-01-04T20:00:00+00:00")
    latest = m("2026-01-05T20:00:00+00:00")
    assert baseline([after, latest], latest, "2026-01-03T00:00:00+00:00") == (after, "previous")


def test_times_are_compared_in_utc_not_as_text() -> None:
    # 23:30 at +03:00 is 20:30 UTC: earlier than the change at 21:00 UTC although the text sorts later.
    early = m("2026-01-02T23:30:00+03:00")
    latest = m("2026-01-05T08:00:00+00:00")
    assert baseline([early, latest], latest, "2026-01-02T21:00:00+00:00") == (early, "before_change")
    late = m("2026-01-02T23:30:00-03:00")  # 02:30 UTC the next day: after the change
    assert baseline([late, latest], latest, "2026-01-02T21:00:00+00:00") == (late, "previous")


def test_an_unreadable_time_is_skipped_not_guessed() -> None:
    broken, good = m("not a time"), m("2026-01-01T20:00:00+00:00")
    latest = m("2026-01-05T20:00:00+00:00")
    assert baseline([broken, good, latest], latest, "also not a time") == (good, "previous")
    assert baseline([good], m("not a time"), None) == (None, "first")


def test_the_latest_measurement_is_never_its_own_baseline() -> None:
    latest = m("2026-01-05T20:00:00+00:00")
    twin = m("2026-01-05T20:00:00+00:00")  # same time: not "before"
    assert baseline([twin, latest], latest, None) == (None, "first")


def test_a_time_without_an_offset_counts_as_utc() -> None:
    assert utc_time("2026-01-01T00:00:00") == utc_time("2026-01-01T00:00:00+00:00")
    assert utc_time("junk") is None
    assert utc_time("9999-12-31T23:59:59-05:00") is None  # no UTC equivalent


def test_change_is_a_percentage_of_the_earlier_number() -> None:
    assert change_pct(100, 112.3) == pytest.approx(12.3)
    assert change_pct(80, 60) == pytest.approx(-25.0)
    with pytest.raises(ValueError):
        change_pct(0, 10)


def test_two_small_changes_are_not_a_clear_difference() -> None:
    assert CLEAR_CHANGE_PCT == 2.0
    assert not is_clear(1.9, -1.9)
    assert not is_clear(0.0, 0.0)
    assert is_clear(2.0, 0.0)
    assert is_clear(0.5, -2.5)


@pytest.mark.parametrize(("before", "after"), [(50.1, 51.102), (50.4, 49.392)])
def test_a_change_of_exactly_two_percent_is_clear_even_when_the_division_is_a_hair_under(before: float, after: float) -> None:
    assert is_clear(change_pct(before, after), 0.0)
    assert is_clear(0.0, change_pct(before, after))

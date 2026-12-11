"""Before/after comparison: a change counts only when the runs say so."""

from __future__ import annotations

import pytest

from framedoctor.domain.comparison import METRICS, Verdict, compare_runs, run_metrics
from framedoctor.domain.frame_stats import compute_frame_stats


def stats_for(fps: float, slow_ms: float | None = None, frames: int = 600):
    times = [1000.0 / fps] * frames
    if slow_ms is not None:
        times[300] = slow_ms
    return compute_frame_stats(times)


def metric(result, key: str):
    return next(m for m in result.metrics if m.metric.key == key)


def test_every_after_run_beating_every_before_run_is_better() -> None:
    before = [run_metrics(stats_for(f), spikes=3) for f in (200, 205, 198)]
    after = [run_metrics(stats_for(f), spikes=1) for f in (230, 228, 235)]
    result = compare_runs(before, after)
    avg = metric(result, "avg_fps")
    assert avg.verdict is Verdict.BETTER
    assert avg.change_pct == pytest.approx((231.0 - 201.0) / 201.0 * 100, rel=1e-3)
    assert metric(result, "spikes").verdict is Verdict.BETTER  # fewer is better


def test_overlapping_runs_are_unclear_even_when_the_mean_moves() -> None:
    before = [run_metrics(stats_for(f), spikes=0) for f in (200, 240, 210)]
    after = [run_metrics(stats_for(f), spikes=0) for f in (230, 205, 236)]
    assert metric(compare_runs(before, after), "avg_fps").verdict is Verdict.UNCLEAR


def test_a_change_below_the_noise_floor_is_unclear() -> None:
    before = [run_metrics(stats_for(f), spikes=0) for f in (200.0, 200.5, 200.2)]
    after = [run_metrics(stats_for(f), spikes=0) for f in (201.0, 201.2, 201.4)]
    assert metric(compare_runs(before, after), "avg_fps").verdict is Verdict.UNCLEAR


def test_lower_frame_times_are_better_and_worse_runs_are_worse() -> None:
    before = [run_metrics(stats_for(300), spikes=0) for _ in range(3)]
    after = [run_metrics(stats_for(200), spikes=0) for _ in range(3)]
    result = compare_runs(before, after)
    assert metric(result, "avg_fps").verdict is Verdict.WORSE
    assert metric(result, "p99_ms").verdict is Verdict.WORSE


def test_one_run_on_a_side_gives_a_direction_but_no_verdict() -> None:
    result = compare_runs([run_metrics(stats_for(200), spikes=0)], [run_metrics(stats_for(300), spikes=0)])
    avg = metric(result, "avg_fps")
    assert avg.verdict is Verdict.SINGLE_RUN and avg.change_pct > 0
    assert result.repeat_advice


def test_zero_before_values_do_not_divide_by_zero() -> None:
    result = compare_runs([run_metrics(stats_for(200), spikes=0)] * 2, [run_metrics(stats_for(200), spikes=4)] * 2)
    spikes = metric(result, "spikes")
    assert spikes.change_pct is None and spikes.verdict is Verdict.WORSE


def test_metrics_cover_the_headline_numbers() -> None:
    assert [m.key for m in METRICS] == ["avg_fps", "low_1pct_fps", "low_01pct_fps", "p99_ms", "max_ms", "spikes"]


def test_comparing_nothing_is_refused() -> None:
    with pytest.raises(ValueError):
        compare_runs([], [run_metrics(stats_for(200), spikes=0)])

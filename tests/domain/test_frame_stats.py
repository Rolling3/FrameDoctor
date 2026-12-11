from __future__ import annotations

import math

import pytest

from framedoctor.domain.frame_stats import compute_frame_stats, low_average_fps, percentile


def test_percentile_uses_linear_interpolation() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert percentile(values, 0) == 1.0
    assert percentile(values, 100) == 4.0
    assert percentile(values, 50) == pytest.approx(2.5)
    assert percentile(values, 25) == pytest.approx(1.75)


def test_percentile_of_single_value() -> None:
    assert percentile([7.0], 99.9) == 7.0


@pytest.mark.parametrize("p", [-0.1, 100.1, math.nan])
def test_percentile_rejects_out_of_range(p: float) -> None:
    with pytest.raises(ValueError):
        percentile([1.0, 2.0], p)


def test_percentile_rejects_empty() -> None:
    with pytest.raises(ValueError):
        percentile([], 50)


def test_average_fps_is_frames_over_total_time_not_mean_of_instant_fps() -> None:
    # 1 frame of 10 ms and 1 frame of 30 ms: 2 frames in 40 ms -> 50 FPS.
    # The mean of instant FPS (100 and 33.3) would wrongly give 66.7.
    stats = compute_frame_stats([10.0, 30.0])
    assert stats.avg_fps == pytest.approx(50.0)
    assert stats.duration_s == pytest.approx(0.040)
    assert stats.frame_count == 2


def test_low_average_uses_slowest_fraction_of_frames() -> None:
    # 99 frames at 2 ms and 1 frame at 20 ms: the slowest 1% is that one frame.
    frame_times = [2.0] * 99 + [20.0]
    assert low_average_fps(frame_times, 0.01) == pytest.approx(50.0)
    # The slowest 10% = the 20 ms frame and nine 2 ms frames: mean 3.8 ms.
    assert low_average_fps(frame_times, 0.10) == pytest.approx(1000.0 / 3.8)


def test_low_average_takes_at_least_one_frame() -> None:
    assert low_average_fps([4.0, 5.0, 10.0], 0.001) == pytest.approx(100.0)


def test_frame_stats_on_steady_300_fps() -> None:
    stats = compute_frame_stats([1000.0 / 300.0] * 3000)
    assert stats.avg_fps == pytest.approx(300.0)
    assert stats.low_1pct_fps == pytest.approx(300.0)
    assert stats.low_01pct_fps == pytest.approx(300.0)
    assert stats.p99_fps == pytest.approx(300.0)
    assert stats.max_frame_time_ms == pytest.approx(1000.0 / 300.0)


def test_frame_stats_lows_and_percentiles_with_stutter() -> None:
    frame_times = [3.0] * 990 + [12.0] * 10
    stats = compute_frame_stats(frame_times)
    assert stats.low_1pct_fps == pytest.approx(1000.0 / 12.0)
    assert stats.percentiles_ms[50.0] == pytest.approx(3.0)
    assert stats.percentiles_ms[99.9] == pytest.approx(12.0)
    assert stats.max_frame_time_ms == 12.0
    assert stats.p99_fps == pytest.approx(1000.0 / percentile(sorted(frame_times), 99.0))


@pytest.mark.parametrize("frame_times", [[5e-324] * 3, [1e-12] * 3, [1e308, 1e308], [1e9, 3.0]])
def test_frame_times_outside_any_real_frame_are_refused(frame_times: list[float]) -> None:
    with pytest.raises(ValueError, match="frame times"):
        compute_frame_stats(frame_times)


def test_extreme_but_real_frame_times_give_finite_stats() -> None:
    for frame_times in ([1e-6] * 3, [86_400_000.0] * 3, [1e-6, 86_400_000.0]):
        stats = compute_frame_stats(frame_times)
        values = [stats.avg_fps, stats.low_1pct_fps, stats.low_01pct_fps, stats.p99_fps, stats.duration_s]
        assert all(math.isfinite(v) and v > 0 for v in values)


def test_frame_stats_rejects_empty_and_non_positive() -> None:
    with pytest.raises(ValueError):
        compute_frame_stats([])
    with pytest.raises(ValueError):
        compute_frame_stats([3.0, 0.0])
    with pytest.raises(ValueError):
        compute_frame_stats([3.0, math.inf])

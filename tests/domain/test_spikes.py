from __future__ import annotations

import math

import pytest

from framedoctor.domain.frames import FrameSample
from framedoctor.domain.spikes import SpikeConfig, detect_spikes

from .frames_factory import frames_from_times, steady


def test_steady_frames_have_no_spikes() -> None:
    assert detect_spikes(frames_from_times(steady(300, 3))) == []


def test_single_long_frame_is_one_spike_with_baseline_and_ratio() -> None:
    times = steady(300, 1) + [8.0] + steady(300, 1)
    spikes = detect_spikes(frames_from_times(times))
    assert len(spikes) == 1
    spike = spikes[0]
    assert spike.peak_frame_time_ms == 8.0
    assert spike.baseline_ms == pytest.approx(1000.0 / 300.0)
    assert spike.ratio == pytest.approx(8.0 / (1000.0 / 300.0))
    assert spike.frame_count == 1
    assert spike.start_index == spike.end_index == 300
    # The spike interval covers the slow frame itself: it ends at its present time.
    assert spike.end_t_s - spike.start_t_s == pytest.approx(0.008)


def test_frame_exactly_at_threshold_is_not_a_spike() -> None:
    base = 4.0
    times = [base] * 300 + [2.0 * base] + [base] * 10
    assert detect_spikes(frames_from_times(times)) == []


def test_no_spike_reported_before_the_baseline_window_has_enough_frames() -> None:
    times = [4.0] * 5 + [40.0] + [4.0] * 300
    assert detect_spikes(frames_from_times(times), SpikeConfig(min_window_frames=10)) == []


def test_consecutive_slow_frames_merge_into_one_event() -> None:
    times = steady(250, 1) + [12.0, 15.0, 11.0] + steady(250, 1)
    spikes = detect_spikes(frames_from_times(times))
    assert len(spikes) == 1
    assert spikes[0].frame_count == 3
    assert spikes[0].peak_frame_time_ms == 15.0


def test_spikes_far_apart_are_separate_events() -> None:
    times = steady(250, 1) + [12.0] + steady(250, 1) + [14.0] + steady(250, 1)
    spikes = detect_spikes(frames_from_times(times))
    assert [s.peak_frame_time_ms for s in spikes] == [12.0, 14.0]


def test_threshold_ratio_is_configurable() -> None:
    times = steady(200, 1) + [8.0] + steady(200, 1)  # 1.6x a 5 ms baseline
    assert detect_spikes(frames_from_times(times)) == []
    assert len(detect_spikes(frames_from_times(times), SpikeConfig(threshold_ratio=1.5))) == 1


def test_baseline_follows_a_sustained_change_in_frame_time() -> None:
    # After a sustained move from 3 ms to 7 ms frames, the rolling median adapts
    # and the new level stops counting as a spike within one window.
    times = [3.0] * 600 + [7.0] * 600
    spikes = detect_spikes(frames_from_times(times), SpikeConfig(window_s=1.0))
    assert spikes, "the start of the change is a spike"
    assert all(s.end_t_s < 1.8 + 1.0 for s in spikes)


def test_unsorted_frames_are_rejected() -> None:
    frames = [FrameSample(t_s=1.0, frame_time_ms=3.0), FrameSample(t_s=0.5, frame_time_ms=3.0)]
    with pytest.raises(ValueError):
        detect_spikes(frames)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"threshold_ratio": 1.0},
        {"window_s": 0.0},
        {"min_window_frames": 0},
        {"merge_gap_s": -1.0},
    ],
)
def test_invalid_config_is_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        SpikeConfig(**kwargs)


@pytest.mark.parametrize(("fps", "hitch_ms"), [(300, 2000.0), (300, 500.0), (60, 850.0)])
def test_hitch_longer_than_the_window_is_still_a_spike(fps: int, hitch_ms: float) -> None:
    # The baseline is the window before the previous present, so a long freeze
    # does not push every earlier frame out of its own baseline.
    times = steady(fps, 2) + [hitch_ms] + steady(fps, 2)
    spikes = detect_spikes(frames_from_times(times))
    assert [s.peak_frame_time_ms for s in spikes] == [hitch_ms]
    assert spikes[0].baseline_ms == pytest.approx(1000.0 / fps)


@pytest.mark.parametrize(
    "kwargs",
    [{"threshold_ratio": math.inf}, {"window_s": math.inf}, {"merge_gap_s": math.nan}],
)
def test_non_finite_config_is_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        SpikeConfig(**kwargs)

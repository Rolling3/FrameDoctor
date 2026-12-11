from __future__ import annotations

import math

import pytest

from framedoctor.domain.dips import DipConfig, detect_dips

from .frames_factory import frames_from_times, steady


def test_steady_frames_have_no_dips() -> None:
    assert detect_dips(frames_from_times(steady(300, 5))) == []


def test_sustained_drop_from_300_to_270_fps_is_one_dip() -> None:
    times = steady(300, 3) + steady(270, 1) + steady(300, 3)
    dips = detect_dips(frames_from_times(times), DipConfig(window_s=0.25, drop_fraction=0.05))
    assert len(dips) == 1
    dip = dips[0]
    assert dip.reference_fps == pytest.approx(300.0)
    assert dip.min_fps == pytest.approx(270.0, rel=0.01)
    assert dip.duration_s == pytest.approx(1.0, abs=0.3)
    assert 2.6 < dip.start_t_s < 3.4


def test_short_drop_below_minimum_duration_is_ignored() -> None:
    times = steady(300, 3) + steady(250, 0.05) + steady(300, 3)
    dips = detect_dips(frames_from_times(times), DipConfig(window_s=0.05, min_duration_s=0.25))
    assert dips == []


def test_reference_fps_can_be_a_target() -> None:
    # Steady 280 FPS has no dip against its own median, but is a dip against a 300 target.
    frames = frames_from_times(steady(280, 3))
    assert detect_dips(frames) == []
    dips = detect_dips(frames, DipConfig(reference_fps=300.0, drop_fraction=0.05))
    assert len(dips) == 1
    assert dips[0].reference_fps == 300.0


def test_capture_shorter_than_window_has_no_dips() -> None:
    assert detect_dips(frames_from_times(steady(300, 0.1)), DipConfig(window_s=0.5)) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"window_s": 0.0},
        {"drop_fraction": 0.0},
        {"drop_fraction": 1.0},
        {"min_duration_s": -0.1},
        {"reference_fps": 0.0},
    ],
)
def test_invalid_config_is_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        DipConfig(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [{"reference_fps": math.inf}, {"window_s": math.inf}, {"min_duration_s": math.nan}, {"merge_gap_s": math.inf}],
)
def test_non_finite_config_is_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        DipConfig(**kwargs)

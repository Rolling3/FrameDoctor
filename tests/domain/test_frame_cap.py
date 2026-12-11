from __future__ import annotations

import random

from framedoctor.domain.diagnosis import CapKind, Confidence, detect_frame_cap

from .diagnosis_factory import run


def test_limiter_is_detected_from_steady_pacing_and_cpu_waiting() -> None:
    frames = run(1500, 1000 / 300, cpu=1.4, gpu=1.6)  # CPU waits ~1.9 ms every frame
    cap = detect_frame_cap(frames)
    assert cap is not None
    assert cap.kind is CapKind.LIMITER
    assert abs(cap.fps - 300) < 1
    assert cap.confidence is Confidence.HIGH


def test_vsync_cap_uses_the_refresh_rate() -> None:
    frames = run(700, 1000 / 144, cpu=2.0, gpu=3.0, sync=1)
    cap = detect_frame_cap(frames, refresh_hz=144)
    assert cap is not None and cap.kind is CapKind.VSYNC
    assert abs(cap.fps - 144) < 0.5


def test_uncapped_cpu_bound_scene_is_not_a_cap() -> None:
    rng = random.Random(1)
    frames = []
    for chunk in range(30):
        ft = 3.4 + rng.random() * 1.5
        frames += run(30, ft, cpu=ft * 0.97, gpu=ft * 0.5, start_s=frames[-1].t_s if frames else 0.0)
    assert detect_frame_cap(frames) is None


def test_steady_gpu_bound_scene_is_not_a_cap() -> None:
    # Perfectly even frames, but the GPU is busy the whole time: that is a GPU limit.
    frames = run(1500, 1000 / 200, cpu=2.0, gpu=4.9)
    assert detect_frame_cap(frames) is None


def test_too_few_frames_gives_no_verdict() -> None:
    assert detect_frame_cap(run(20, 1000 / 300, cpu=1.0, gpu=1.0)) is None

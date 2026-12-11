"""Mechanism of a spike: which part of the slowest frame grew, measured
against the frames just before it."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from framedoctor.domain.diagnosis.baseline import SessionBaseline
from framedoctor.domain.diagnosis.config import DiagnosisConfig, DiagnosisContext
from framedoctor.domain.diagnosis.frame_cap import CapKind, FrameCap
from framedoctor.domain.diagnosis.model import Cause, Caveat, Confidence, Evidence, EventWindow, Verdict
from framedoctor.domain.frames import FrameSample

LOCAL_WINDOW_S = 1.0
LOCAL_MIN_FRAMES = 10

_COMPONENTS = (
    ("gpu_busy_ms", "gpu_busy_growth_ms", Cause.GPU_BOUND),
    ("cpu_busy_ms", "cpu_busy_growth_ms", Cause.CPU_BOUND),
)


@dataclass(frozen=True, slots=True)
class _Local:
    frame_ms: float
    medians: dict[str, float | None]


def _median_of(frames: Sequence[FrameSample], attr: str) -> float | None:
    values = [getattr(f, attr) for f in frames if getattr(f, attr) is not None]
    return statistics.median(values) if values else None


def _local_baseline(
    all_frames: Sequence[FrameSample], event: EventWindow, session: SessionBaseline
) -> _Local:
    """Frames in the second before the spike; the session values when there are too few."""
    before = [
        f for f in all_frames[max(0, event.start_index - 2000) : event.start_index]
        if f.t_s >= event.start_t_s - LOCAL_WINDOW_S
    ]
    if len(before) >= LOCAL_MIN_FRAMES:
        frame_ms = statistics.median(f.frame_time_ms for f in before)
        medians = {a: _median_of(before, a) for a in ("gpu_busy_ms", "cpu_busy_ms", "cpu_wait_ms")}
    else:
        frame_ms = session.frame_ms
        medians = {"gpu_busy_ms": session.gpu_busy_ms, "cpu_busy_ms": session.cpu_busy_ms,
                   "cpu_wait_ms": session.cpu_wait_ms}
    return _Local(frame_ms, medians)


def _refresh_evidence(peak: FrameSample, context: DiagnosisContext, config: DiagnosisConfig) -> list[Evidence]:
    if not (context.refresh_hz and peak.sync_interval and peak.sync_interval >= 1):
        return []
    multiple = peak.frame_time_ms / (1000.0 / context.refresh_hz)
    if round(multiple) >= 2 and abs(multiple - round(multiple)) <= config.refresh_tolerance:
        return [Evidence("refresh_hz", context.refresh_hz), Evidence("refresh_multiple", float(round(multiple)))]
    return []


def spike_mechanism(
    all_frames: Sequence[FrameSample],
    event: EventWindow,
    session: SessionBaseline,
    context: DiagnosisContext,
    config: DiagnosisConfig,
    frame_cap: FrameCap | None,
) -> Verdict:
    frames = all_frames[event.start_index : event.end_index + 1]
    peak = max(frames, key=lambda f: f.frame_time_ms)
    local = _local_baseline(all_frames, event, session)
    extra = peak.frame_time_ms - local.frame_ms
    evidence = [Evidence("frame_time_ms", peak.frame_time_ms), Evidence("baseline_frame_time_ms", local.frame_ms)]
    refresh = _refresh_evidence(peak, context, config)

    growth: dict[str, float] = {}
    for attr, key in (("gpu_busy_ms", "gpu_busy_growth_ms"), ("cpu_busy_ms", "cpu_busy_growth_ms"),
                      ("cpu_wait_ms", "cpu_wait_growth_ms")):
        value, base = getattr(peak, attr), local.medians.get(attr)
        if value is not None and base is not None:
            growth[key] = value - base
            evidence.append(Evidence(key, value - base))
    if not growth:
        return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence + refresh), caveats=(Caveat.NO_TIMING_DATA,))
    if extra <= 0:
        return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence + refresh))

    needed = config.attribution_share * extra
    # Pipelined stages overlap, so more than one side can pass: the largest growth wins.
    candidates = [(growth[key], cause) for _, key, cause in _COMPONENTS if growth.get(key, -1.0) >= needed]
    if candidates:
        _, cause = max(candidates, key=lambda c: c[0])
        if cause is Cause.GPU_BOUND:
            confidence = Confidence.HIGH if context.hags_enabled is False else Confidence.MEDIUM
            caveats: tuple[Caveat, ...] = () if context.hags_enabled is False else (
                (Caveat.HAGS_INFLATES_GPU_BUSY,) if context.hags_enabled else (Caveat.HAGS_STATE_UNKNOWN,)
            )
            return Verdict(cause, confidence, tuple(evidence + refresh), caveats=caveats)
        return Verdict(cause, Confidence.HIGH, tuple(evidence + refresh))

    waited = growth.get("cpu_wait_growth_ms", 0.0) >= needed
    if refresh:
        # Neither side did more work, and the frame landed on a later refresh: a missed vblank.
        vsynced = frame_cap is not None and frame_cap.kind is CapKind.VSYNC
        return Verdict(Cause.FRAME_CAP, Confidence.HIGH if vsynced else Confidence.MEDIUM, tuple(evidence + refresh))
    if waited:
        evidence.append(Evidence("cpu_waited", "yes"))
    return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence))

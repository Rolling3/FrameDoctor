"""Combine mechanism and root causes into one diagnosis per event.

The mechanism (where the frame time went) comes from PresentMon's per-frame
timing. A root cause from the sensor timeline becomes the primary answer only
when it fits that mechanism and is stronger than it, or when the timing could
not say anything. "Unknown" is a valid answer.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace

from framedoctor.domain.diagnosis.baseline import SessionBaseline
from framedoctor.domain.diagnosis.config import DiagnosisConfig, DiagnosisContext
from framedoctor.domain.diagnosis.frame_cap import FrameCap, detect_frame_cap
from framedoctor.domain.diagnosis.mechanism import event_mechanism
from framedoctor.domain.diagnosis.model import Cause, Caveat, Confidence, Diagnosis, EventWindow, Verdict
from framedoctor.domain.diagnosis.root_causes import (
    background_process,
    gpu_clock_drop,
    memory_pressure,
    vram_near_full,
)
from framedoctor.domain.dips import Dip
from framedoctor.domain.frames import FrameSample, require_time_ordered
from framedoctor.domain.spikes import Spike
from framedoctor.domain.timeline import SensorSample, Timeline

# Which mechanisms each root cause can explain. A cap or a missed refresh is
# never explained by a sensor reading, and a GPU clock drop needs GPU-side timing.
FITS: dict[Cause, frozenset[Cause]] = {
    Cause.GPU_CLOCK_DROP: frozenset({Cause.GPU_BOUND}),
    Cause.BACKGROUND_PROCESS: frozenset({Cause.CPU_BOUND, Cause.UNKNOWN}),
    Cause.VRAM_NEAR_FULL: frozenset({Cause.GPU_BOUND, Cause.CPU_BOUND, Cause.UNKNOWN}),
    Cause.MEMORY_PRESSURE: frozenset({Cause.GPU_BOUND, Cause.CPU_BOUND, Cause.UNKNOWN}),
}
# Frames and sensors share the QPC clock; only the sampler thread's scheduling
# jitter separates them.
ALIGNMENT_EPSILON_S = 0.02
_DETECT = object()  # diagnose_event detects the session cap itself unless given


@dataclass(frozen=True, slots=True)
class SessionDiagnosis:
    frame_cap: FrameCap | None
    diagnoses: tuple[Diagnosis, ...]
    counts: dict[Cause, int]


def _samples_for(event: EventWindow, timeline: Timeline | None) -> list[SensorSample]:
    if timeline is None:
        return []
    return timeline.overlapping(event.start_t_s - ALIGNMENT_EPSILON_S, event.end_t_s + ALIGNMENT_EPSILON_S)


def _outweighs(root: Verdict, mechanism: Verdict) -> bool:
    if mechanism.cause is Cause.UNKNOWN:
        return root.confidence >= Confidence.MEDIUM
    return root.confidence > mechanism.confidence or root.confidence is Confidence.HIGH


def _choose(mechanism: Verdict, roots: Sequence[Verdict]) -> tuple[Verdict, tuple[Verdict, ...]]:
    fitting = sorted((r for r in roots if mechanism.cause in FITS[r.cause]), key=lambda v: v.confidence, reverse=True)
    misfits = [
        replace(r, confidence=r.confidence.lowered(), caveats=(*r.caveats, Caveat.INCONSISTENT_WITH_TIMING))
        for r in roots
        if mechanism.cause not in FITS[r.cause]
    ]
    if fitting and _outweighs(fitting[0], mechanism):
        return fitting[0], (mechanism, *fitting[1:], *misfits)
    return mechanism, (*fitting, *misfits)


def diagnose_event(
    frames: Sequence[FrameSample],
    event: EventWindow,
    timeline: Timeline | None,
    context: DiagnosisContext,
    config: DiagnosisConfig | None = None,
    baseline: SessionBaseline | None = None,
    frame_cap: FrameCap | None | object = _DETECT,
) -> Diagnosis:
    config = config or DiagnosisConfig()
    if frame_cap is _DETECT:
        frame_cap = detect_frame_cap(frames, context.refresh_hz)
    assert frame_cap is None or isinstance(frame_cap, FrameCap)
    baseline = baseline or SessionBaseline.build(frames, timeline, config.loaded_gpu_util_pct, context.tool_pids)
    samples = _samples_for(event, timeline)
    period = timeline.period_s if timeline is not None else 0.0
    mechanism = event_mechanism(frames, event, samples, baseline, context, config, frame_cap)
    roots = [
        verdict
        for verdict in (
            memory_pressure(event, samples, baseline, config),
            vram_near_full(event, samples, baseline, config),
            gpu_clock_drop(event, samples, baseline, config, period),
            background_process(event, samples, baseline, context, config, period),
        )
        if verdict is not None
    ]
    primary, others = _choose(mechanism, roots)
    return Diagnosis(event=event, primary=primary, others=others)


def diagnose_session(
    frames: Sequence[FrameSample],
    spikes: Sequence[Spike],
    dips: Sequence[Dip],
    timeline: Timeline | None,
    context: DiagnosisContext,
    config: DiagnosisConfig | None = None,
) -> SessionDiagnosis:
    require_time_ordered(frames)
    config = config or DiagnosisConfig()
    baseline = SessionBaseline.build(frames, timeline, config.loaded_gpu_util_pct, context.tool_pids)
    frame_cap = detect_frame_cap(frames, context.refresh_hz)
    events = [EventWindow.from_spike(s) for s in spikes] + [EventWindow.from_dip(d) for d in dips]
    events.sort(key=lambda e: e.start_t_s)
    diagnoses = tuple(
        diagnose_event(frames, e, timeline, context, config, baseline, frame_cap) for e in events
    )
    counts = Counter(d.primary.cause for d in diagnoses)
    return SessionDiagnosis(frame_cap=frame_cap, diagnoses=diagnoses, counts=dict(counts))

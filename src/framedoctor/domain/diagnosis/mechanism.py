"""Where the frame time of an event went: CPU, GPU, a cap / sync wait, or
unknown. Uses PresentMon's per-frame CPU and GPU timing first and the sensor
timeline only to cross-check it. Spikes are handled in ``spike_mechanism``."""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from framedoctor.domain.diagnosis.baseline import SessionBaseline
from framedoctor.domain.diagnosis.config import DiagnosisConfig, DiagnosisContext
from framedoctor.domain.diagnosis.frame_cap import FrameCap
from framedoctor.domain.diagnosis.model import Cause, Caveat, Confidence, Evidence, EventWindow, Verdict
from framedoctor.domain.diagnosis.spike_mechanism import spike_mechanism
from framedoctor.domain.frames import FrameSample
from framedoctor.domain.timeline import SensorSample


def _ratio(frames: Sequence[FrameSample], attr: str, minus_ms: float = 0.0) -> float | None:
    shares = [
        max(0.0, getattr(f, attr) - minus_ms) / f.frame_time_ms
        for f in frames
        if getattr(f, attr) is not None
    ]
    return statistics.median(shares) if shares else None


def _nvml_util(samples: Sequence[SensorSample]) -> float | None:
    values = [s.gpu.utilization_pct for s in samples if s.gpu and s.gpu.utilization_pct is not None]
    return statistics.median(values) if values else None


def _max_core(samples: Sequence[SensorSample]) -> float | None:
    return statistics.median([s.cpu_max_core_pct for s in samples]) if samples else None


def _hags_caveats(context: DiagnosisContext) -> tuple[Caveat, ...]:
    if context.hags_enabled:
        return (Caveat.HAGS_INFLATES_GPU_BUSY,)
    if context.hags_enabled is None:
        return (Caveat.HAGS_STATE_UNKNOWN,)
    return ()


def sustained_mechanism(
    frames: Sequence[FrameSample],
    samples: Sequence[SensorSample],
    context: DiagnosisContext,
    config: DiagnosisConfig,
    frame_cap: FrameCap | None,
) -> Verdict:
    """Mechanism of a dip: many frames, compared by busy ratios."""
    ft = statistics.median(f.frame_time_ms for f in frames)
    gpu_raw = _ratio(frames, "gpu_busy_ms")
    margin = config.hags_margin_ms if context.hags_enabled else 0.0
    gpu_adj = _ratio(frames, "gpu_busy_ms", margin)
    cpu = _ratio(frames, "cpu_busy_ms")
    wait = _ratio(frames, "cpu_wait_ms")
    util = _nvml_util(samples)
    core = _max_core(samples)
    evidence = [Evidence("frame_time_ms", ft)]
    for key, value in (("gpu_busy_ratio", gpu_raw), ("cpu_busy_ratio", cpu), ("cpu_wait_ratio", wait),
                       ("nvml_gpu_util_pct", util), ("max_core_pct", core)):
        if value is not None:
            evidence.append(Evidence(key, value))

    if gpu_raw is not None and gpu_raw >= config.gpu_bound_ratio:
        assert gpu_adj is not None
        gpu_caveats = list(_hags_caveats(context))
        evidence.append(Evidence("gpu_bound_threshold", config.gpu_bound_ratio))
        if context.hags_enabled:
            evidence += [Evidence("hags", "on"), Evidence("gpu_busy_ratio_hags_adjusted", gpu_adj)]
            confidence = Confidence.MEDIUM if gpu_adj >= config.gpu_bound_ratio else Confidence.LOW
        elif context.hags_enabled is False:
            confidence = Confidence.HIGH
        else:
            confidence = Confidence.MEDIUM
        if util is None:
            gpu_caveats.append(Caveat.NOT_CROSS_CHECKED)
        elif util >= config.nvml_busy_pct:
            confidence = confidence.raised()  # NVML agrees the GPU was busy
        elif util < config.nvml_not_busy_pct:
            confidence = confidence.lowered()
            gpu_caveats.append(Caveat.CONTRADICTED_BY_NVML)
        return Verdict(Cause.GPU_BOUND, confidence, tuple(evidence), caveats=tuple(gpu_caveats))

    if cpu is not None and cpu >= config.cpu_bound_ratio:
        cpu_caveats: list[Caveat] = []
        if not samples:
            confidence = Confidence.MEDIUM
            cpu_caveats.append(Caveat.NOT_CROSS_CHECKED)
        elif util is not None and util >= 95.0:
            confidence = Confidence.LOW
            cpu_caveats.append(Caveat.CONTRADICTED_BY_NVML)
        elif (core is not None and core >= config.core_saturated_pct) or (
            util is not None and util < config.nvml_not_busy_pct
        ):
            confidence = Confidence.HIGH
        else:
            confidence = Confidence.MEDIUM
        return Verdict(Cause.CPU_BOUND, confidence, tuple(evidence), caveats=tuple(cpu_caveats))

    if wait is not None and wait >= config.cpu_wait_ratio:
        evidence.append(Evidence("cpu_waited", "yes"))
        event_fps = 1000.0 / ft
        if frame_cap is not None and abs(event_fps - frame_cap.fps) <= config.cap_match_fraction * frame_cap.fps:
            evidence.append(Evidence("cap_fps", frame_cap.fps))
            return Verdict(Cause.FRAME_CAP, Confidence.MEDIUM, tuple(evidence))
        return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence))

    if gpu_raw is None and cpu is None:
        # No PresentMon timing columns: sensors alone can only hint.
        if util is not None and util >= 95.0:
            return Verdict(Cause.GPU_BOUND, Confidence.LOW, tuple(evidence), caveats=(Caveat.NO_TIMING_DATA,))
        if core is not None and core >= 95.0 and (util is None or util < 80.0):
            return Verdict(Cause.CPU_BOUND, Confidence.LOW, tuple(evidence), caveats=(Caveat.NO_TIMING_DATA,))
        return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence), caveats=(Caveat.NO_TIMING_DATA,))
    return Verdict(Cause.UNKNOWN, Confidence.LOW, tuple(evidence))


def event_mechanism(
    all_frames: Sequence[FrameSample],
    event: EventWindow,
    samples: Sequence[SensorSample],
    baseline: SessionBaseline,
    context: DiagnosisContext,
    config: DiagnosisConfig,
    frame_cap: FrameCap | None,
) -> Verdict:
    if event.kind == "spike":
        return spike_mechanism(all_frames, event, baseline, context, config, frame_cap)
    frames = all_frames[event.start_index : event.end_index + 1]
    return sustained_mechanism(frames, samples, context, config, frame_cap)

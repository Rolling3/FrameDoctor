"""Why an event happened, from sensor samples that overlap it in time.

These are correlations on a 250 ms grid, not proof. Each rule compares the
event with the session's own baseline, so a condition that holds the whole
session (VRAM used as a cache, a steady background load) is not reported as the
cause of one event.
"""

from __future__ import annotations

from collections.abc import Sequence

from framedoctor.domain.diagnosis.baseline import SessionBaseline, canonical, process_cpu_by_name
from framedoctor.domain.diagnosis.config import DiagnosisConfig, DiagnosisContext
from framedoctor.domain.diagnosis.model import Cause, Caveat, Confidence, Evidence, EventWindow, Verdict
from framedoctor.domain.timeline import SensorSample

# NVML clocks event reason bits that mean the GPU is held back.
SW_POWER_CAP = 0x4
HW_SLOWDOWN = 0x8
SW_THERMAL = 0x20
HW_THERMAL = 0x40
HW_POWER_BRAKE = 0x80
THROTTLE_NAMES = {
    SW_POWER_CAP: "power limit",
    HW_SLOWDOWN: "hardware slowdown",
    SW_THERMAL: "thermal (driver)",
    HW_THERMAL: "thermal (hardware)",
    HW_POWER_BRAKE: "power brake",
}
HARD_THROTTLE = HW_SLOWDOWN | SW_THERMAL | HW_THERMAL | HW_POWER_BRAKE
NO_REASON = "none reported"


def _coarse(event: EventWindow, period_s: float) -> tuple[Caveat, ...]:
    return (Caveat.SENSOR_COARSER_THAN_EVENT,) if event.duration_s < period_s else ()


def background_process(
    event: EventWindow,
    samples: Sequence[SensorSample],
    baseline: SessionBaseline,
    context: DiagnosisContext,
    config: DiagnosisConfig,
    period_s: float,
) -> Verdict | None:
    game = canonical(context.game_process)

    def counted(key: str) -> bool:
        if key in {game, "system idle process", ""}:
            return False
        return not any(key.startswith(prefix) for prefix in context.tool_name_prefixes)

    peaks: dict[str, float] = {}
    faults: dict[str, float] = {}
    names: dict[str, str] = {}
    for sample in samples:
        # Every instance of a program is summed, the same way the baseline is.
        for key, cpu in process_cpu_by_name(sample, context.tool_pids).items():
            if counted(key):
                peaks[key] = max(peaks.get(key, 0.0), cpu)
        sample_faults: dict[str, float] = {}
        for p in sample.top_processes:
            key = canonical(p.name)
            if p.pid not in context.tool_pids and counted(key):
                names.setdefault(key, p.name)
                sample_faults[key] = sample_faults.get(key, 0.0) + p.hard_faults_per_s
        for key, value in sample_faults.items():
            faults[key] = max(faults.get(key, 0.0), value)
    best: tuple[float, str, float, float] | None = None
    for key, cpu in peaks.items():
        usual = baseline.process_cpu_pct.get(key, 0.0)
        jumped = cpu >= config.background_jump_factor * max(usual, config.background_floor_pct)
        if cpu >= config.background_cpu_pct and jumped and (best is None or cpu - usual > best[0]):
            best = (cpu - usual, key, cpu, usual)
    if best is None:
        return None
    _, key, cpu, usual = best
    confidence = Confidence.MEDIUM if cpu >= config.background_strong_cpu_pct else Confidence.LOW
    evidence = [Evidence("process_cpu_pct", cpu), Evidence("process_baseline_cpu_pct", usual)]
    if faults.get(key):
        evidence.append(Evidence("process_hard_faults_per_s", faults[key]))
    return Verdict(
        Cause.BACKGROUND_PROCESS,
        confidence,
        tuple(evidence),
        subject=names.get(key, key),
        caveats=(Caveat.CORRELATION_ONLY, *_coarse(event, period_s)),
    )


def vram_near_full(
    event: EventWindow, samples: Sequence[SensorSample], baseline: SessionBaseline, config: DiagnosisConfig
) -> Verdict | None:
    readings = [s.gpu for s in samples if s.gpu and s.gpu.vram_used_fraction is not None]
    if not readings:
        return None
    fullest = max(readings, key=lambda g: g.vram_used_fraction or 0.0)
    fraction = fullest.vram_used_fraction or 0.0
    if fraction < config.vram_full_fraction:
        return None
    # Near full for the whole session is a standing condition (many games fill
    # VRAM as a cache), not something that explains this one event.
    persistent = baseline.vram_fraction is not None and baseline.vram_fraction >= config.vram_full_fraction
    return Verdict(
        Cause.VRAM_NEAR_FULL,
        Confidence.LOW if persistent else Confidence.MEDIUM,
        (
            Evidence("vram_used_mb", fullest.vram_used_mb or 0.0),
            Evidence("vram_total_mb", fullest.vram_total_mb or 0.0),
            Evidence("vram_used_fraction", fraction),
        ),
        caveats=(Caveat.VRAM_INCLUDES_OTHER_APPS, Caveat.CORRELATION_ONLY),
    )


def gpu_clock_drop(
    event: EventWindow,
    samples: Sequence[SensorSample],
    baseline: SessionBaseline,
    config: DiagnosisConfig,
    period_s: float,
) -> Verdict | None:
    loaded = [
        s.gpu
        for s in samples
        if s.gpu
        and s.gpu.graphics_clock_mhz is not None
        and s.gpu.utilization_pct is not None
        and s.gpu.utilization_pct >= config.loaded_gpu_util_pct
    ]
    if not loaded:
        return None
    lowest = min(g.graphics_clock_mhz for g in loaded if g.graphics_clock_mhz is not None)
    reasons = 0
    for g in loaded:
        reasons |= g.clock_event_reasons or 0
    throttle = reasons & (SW_POWER_CAP | HARD_THROTTLE)
    reference = baseline.loaded_clock_mhz
    dropped = reference is not None and lowest < config.clock_drop_fraction * reference
    if dropped and reasons & HARD_THROTTLE:
        confidence = Confidence.HIGH
    elif dropped:  # a power limit at full load is normal, so the drop alone is a medium sign
        confidence = Confidence.MEDIUM
    elif reasons & HARD_THROTTLE:
        confidence = Confidence.LOW  # the driver reports throttling, but the clock held
    else:
        return None
    names = ", ".join(name for bit, name in THROTTLE_NAMES.items() if throttle & bit) or NO_REASON
    evidence = [Evidence("graphics_clock_mhz", lowest), Evidence("throttle_reasons", names)]
    if reference is not None:
        evidence.insert(1, Evidence("baseline_clock_mhz", reference))
    return Verdict(Cause.GPU_CLOCK_DROP, confidence, tuple(evidence), caveats=_coarse(event, period_s))


def memory_pressure(
    event: EventWindow,
    samples: Sequence[SensorSample],
    baseline: SessionBaseline,
    config: DiagnosisConfig,
) -> Verdict | None:
    if not samples:
        return None
    commit = max(s.commit_used_fraction for s in samples)
    ram = min(s.ram_available_mb for s in samples)
    faults = max((s.system_hard_faults_per_s or 0.0) for s in samples)
    paging = faults >= config.hard_faults_high_per_s and faults >= config.hard_faults_jump_factor * max(
        baseline.hard_faults_per_s, 1.0
    )
    tight = commit >= config.commit_pressure_fraction or ram <= config.ram_low_mb
    near = commit >= config.commit_pressure_fraction - 0.1 or ram <= 2 * config.ram_low_mb
    if paging and tight:
        confidence = Confidence.HIGH
    elif paging and near:
        confidence = Confidence.MEDIUM
    elif paging or tight:
        # Hard faults alone also come from normal file reads (level loading), and
        # memory near the limit without paging is a risk, not a cause.
        confidence = Confidence.LOW
    else:
        return None
    evidence = [
        Evidence("commit_fraction", commit),
        Evidence("ram_available_mb", ram),
        Evidence("hard_faults_per_s", faults),
    ]
    if paging:
        evidence.append(Evidence("paging", "yes"))
    return Verdict(
        Cause.MEMORY_PRESSURE,
        confidence,
        tuple(evidence),
        caveats=() if confidence is Confidence.HIGH else (Caveat.CORRELATION_ONLY,),
    )

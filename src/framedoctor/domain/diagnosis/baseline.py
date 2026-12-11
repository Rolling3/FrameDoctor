"""Session-wide reference values that events are compared against."""

from __future__ import annotations

import statistics
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field

from framedoctor.domain.frames import FrameSample
from framedoctor.domain.timeline import SensorSample, Timeline


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def frame_median(frames: Sequence[FrameSample], get: Callable[[FrameSample], float | None]) -> float | None:
    return _median([v for v in (get(f) for f in frames) if v is not None])


def canonical(name: str) -> str:
    stem = name.strip().rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return stem.lower()


def process_cpu_by_name(sample: SensorSample, excluded_pids: Collection[int] = ()) -> dict[str, float]:
    """CPU of one sample per program: every instance of a name is summed."""
    totals: dict[str, float] = {}
    for p in sample.top_processes:
        if p.pid in excluded_pids:
            continue
        key = canonical(p.name)
        totals[key] = totals.get(key, 0.0) + p.cpu_pct
    return totals


@dataclass(frozen=True, slots=True)
class SessionBaseline:
    frame_ms: float
    cpu_busy_ms: float | None
    gpu_busy_ms: float | None
    cpu_wait_ms: float | None
    loaded_clock_mhz: float | None = None
    vram_fraction: float | None = None
    hard_faults_per_s: float = 0.0
    process_cpu_pct: dict[str, float] = field(default_factory=dict)  # canonical name -> median

    @classmethod
    def build(
        cls,
        frames: Sequence[FrameSample],
        timeline: Timeline | None,
        loaded_util_pct: float,
        excluded_pids: Collection[int] = (),
    ) -> SessionBaseline:
        frame_ms = frame_median(frames, lambda f: f.frame_time_ms) or 0.0
        cpu = frame_median(frames, lambda f: f.cpu_busy_ms)
        gpu = frame_median(frames, lambda f: f.gpu_busy_ms)
        wait = frame_median(frames, lambda f: f.cpu_wait_ms)
        if timeline is None or not timeline.samples:
            return cls(frame_ms=frame_ms, cpu_busy_ms=cpu, gpu_busy_ms=gpu, cpu_wait_ms=wait)
        samples = timeline.samples
        return cls(
            frame_ms=frame_ms,
            cpu_busy_ms=cpu,
            gpu_busy_ms=gpu,
            cpu_wait_ms=wait,
            loaded_clock_mhz=_loaded_clock(samples, loaded_util_pct),
            vram_fraction=_median(
                [s.gpu.vram_used_fraction for s in samples if s.gpu and s.gpu.vram_used_fraction is not None]
            ),
            hard_faults_per_s=_median(
                [s.system_hard_faults_per_s for s in samples if s.system_hard_faults_per_s is not None]
            )
            or 0.0,
            process_cpu_pct=_process_medians(samples, excluded_pids),
        )


def _loaded_clock(samples: Sequence[SensorSample], loaded_util_pct: float) -> float | None:
    readings = [s.gpu for s in samples if s.gpu is not None and s.gpu.graphics_clock_mhz is not None]
    loaded = [
        g.graphics_clock_mhz
        for g in readings
        if g.utilization_pct is not None and g.utilization_pct >= loaded_util_pct
    ]
    pool = loaded or [g.graphics_clock_mhz for g in readings]
    return _median([c for c in pool if c is not None])


def _process_medians(samples: Sequence[SensorSample], excluded_pids: Collection[int]) -> dict[str, float]:
    """Median CPU of every program over all samples (absent from a sample = 0)."""
    per_sample = [process_cpu_by_name(s, excluded_pids) for s in samples]
    names = {name for totals in per_sample for name in totals}
    return {name: statistics.median(t.get(name, 0.0) for t in per_sample) for name in names}

"""Builders for diagnosis tests: frames with PresentMon timing columns and
sensor samples on the same clock."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from framedoctor.domain.frames import FrameSample
from framedoctor.domain.timeline import GpuReading, ProcessActivity, SensorSample, Timeline

CORES = 16


def run(
    count: int,
    ft: float,
    cpu: float | None = None,
    gpu: float | None = None,
    wait: float | None = None,
    sync: int = 0,
    start_s: float = 0.0,
) -> list[FrameSample]:
    """``count`` frames of ``ft`` ms each, starting at ``start_s``."""
    frames = []
    t = start_s
    for _ in range(count):
        t += ft / 1000.0
        frames.append(
            FrameSample(
                t_s=t, frame_time_ms=ft, cpu_busy_ms=cpu, gpu_busy_ms=gpu,
                cpu_wait_ms=wait if wait is not None else (ft - cpu if cpu is not None else None),
                sync_interval=sync,
            )
        )
    return frames


def chain(*parts: Sequence[FrameSample]) -> list[FrameSample]:
    """Concatenate runs, shifting each so time keeps increasing."""
    out: list[FrameSample] = []
    offset = 0.0
    for part in parts:
        base = part[0].start_t_s if part else 0.0
        for f in part:
            out.append(
                FrameSample(
                    t_s=f.t_s - base + offset, frame_time_ms=f.frame_time_ms, cpu_busy_ms=f.cpu_busy_ms,
                    gpu_busy_ms=f.gpu_busy_ms, cpu_wait_ms=f.cpu_wait_ms, sync_interval=f.sync_interval,
                )
            )
        if out:
            offset = out[-1].t_s
    return out


def proc(name: str, cpu: float, faults: float = 0.0, pid: int | None = None) -> ProcessActivity:
    return ProcessActivity(pid or abs(hash(name)) % 50000 + 100, name, cpu, faults, 200.0)


def sample(
    t: float,
    *,
    period: float = 0.25,
    max_core: float = 60.0,
    util: float | None = 70.0,
    clock: float = 2700.0,
    vram: float = 4000.0,
    vram_total: float = 8188.0,
    reasons: int | None = 0,
    procs: Iterable[ProcessActivity] = (),
    commit: float = 0.5,
    faults: float = 0.0,
    ram_available_mb: float = 16000.0,
) -> SensorSample:
    cores = (max_core,) + (20.0,) * (CORES - 1)
    gpu = GpuReading(
        utilization_pct=util, graphics_clock_mhz=clock, max_graphics_clock_mhz=3105.0,
        vram_used_mb=vram, vram_total_mb=vram_total, clock_event_reasons=reasons,
        temperature_c=65.0, power_w=120.0, power_limit_w=160.0,
    )
    return SensorSample(
        t_s=t, interval_s=period, cpu_per_core_pct=cores, ram_used_pct=50.0,
        ram_available_mb=ram_available_mb, commit_used_mb=commit * 37000.0, commit_limit_mb=37000.0,
        gpu=gpu, top_processes=tuple(procs), system_hard_faults_per_s=faults,
    )


def timeline(samples: Iterable[SensorSample], period: float = 0.25) -> Timeline:
    return Timeline(tuple(samples), period)


def steady_timeline(end_s: float, period: float = 0.25, **kw: object) -> list[SensorSample]:
    count = int(end_s / period) + 1
    return [sample(round((i + 1) * period, 6), period=period, **kw) for i in range(count)]  # type: ignore[arg-type]

"""Sensor timeline recorded next to a frame capture, on the same clock."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class GpuReading:
    """One NVML reading. ``None`` means the driver does not report the value."""

    utilization_pct: float | None = None
    memory_controller_pct: float | None = None
    temperature_c: float | None = None
    graphics_clock_mhz: float | None = None
    memory_clock_mhz: float | None = None
    max_graphics_clock_mhz: float | None = None
    vram_used_mb: float | None = None
    vram_total_mb: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    pstate: int | None = None
    clock_event_reasons: int | None = None  # NVML clocks event reasons bitmask

    @property
    def vram_used_fraction(self) -> float | None:
        if self.vram_used_mb is None or not self.vram_total_mb:
            return None
        return self.vram_used_mb / self.vram_total_mb


@dataclass(frozen=True, slots=True)
class ProcessActivity:
    pid: int
    name: str
    cpu_pct: float  # percent of one logical core over the interval; can exceed 100
    hard_faults_per_s: float
    private_mb: float


@dataclass(frozen=True, slots=True)
class SensorSample:
    """Counters over the interval ``(t_s - interval_s, t_s]`` on the capture clock."""

    t_s: float
    interval_s: float
    cpu_per_core_pct: tuple[float, ...]
    ram_used_pct: float
    ram_available_mb: float
    commit_used_mb: float
    commit_limit_mb: float
    gpu: GpuReading | None = None
    top_processes: tuple[ProcessActivity, ...] = ()
    system_hard_faults_per_s: float | None = None

    @property
    def start_t_s(self) -> float:
        return self.t_s - self.interval_s

    @property
    def cpu_total_pct(self) -> float:
        cores = self.cpu_per_core_pct
        return sum(cores) / len(cores) if cores else 0.0

    @property
    def cpu_max_core_pct(self) -> float:
        return max(self.cpu_per_core_pct, default=0.0)

    @property
    def commit_used_fraction(self) -> float:
        return self.commit_used_mb / self.commit_limit_mb if self.commit_limit_mb else 0.0


@dataclass(frozen=True, slots=True)
class Timeline:
    samples: tuple[SensorSample, ...]
    period_s: float
    limitations: tuple[str, ...] = field(default=())

    def overlapping(self, start_t_s: float, end_t_s: float) -> list[SensorSample]:
        """Samples whose interval intersects ``[start_t_s, end_t_s]``."""
        return [s for s in self.samples if s.start_t_s <= end_t_s and s.t_s >= start_t_s]

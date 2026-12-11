"""Thresholds and context for the diagnosis rules. Every threshold is a
configurable starting point, not a law."""

from __future__ import annotations

from dataclasses import dataclass, field, fields

from framedoctor.domain.validation import require_finite


@dataclass(frozen=True, slots=True)
class DiagnosisConfig:
    # RTSS calls a frame "limited by GPU" at GPU busy / frame time >= 0.75.
    gpu_bound_ratio: float = 0.75
    cpu_bound_ratio: float = 0.8
    cpu_wait_ratio: float = 0.5
    # Share of a spike's extra frame time a component must explain to be blamed.
    attribution_share: float = 0.6
    # PresentMon: with HAGS, GPU busy can read about 0.5 ms too long.
    hags_margin_ms: float = 0.5
    nvml_busy_pct: float = 90.0
    nvml_not_busy_pct: float = 85.0
    core_saturated_pct: float = 90.0
    vram_full_fraction: float = 0.95
    clock_drop_fraction: float = 0.85
    loaded_gpu_util_pct: float = 50.0
    background_cpu_pct: float = 50.0  # half a logical core
    background_strong_cpu_pct: float = 100.0  # a full logical core
    background_jump_factor: float = 3.0
    background_floor_pct: float = 5.0
    commit_pressure_fraction: float = 0.90
    ram_low_mb: float = 1024.0
    hard_faults_high_per_s: float = 300.0
    hard_faults_jump_factor: float = 5.0
    refresh_tolerance: float = 0.08  # of one refresh interval
    cap_match_fraction: float = 0.03

    def __post_init__(self) -> None:
        require_finite(**{f.name: getattr(self, f.name) for f in fields(self)})
        for f in fields(self):
            if getattr(self, f.name) < 0:
                raise ValueError(f"{f.name} must not be negative")
        if not 0 < self.gpu_bound_ratio <= 1 or not 0 < self.cpu_bound_ratio <= 1:
            raise ValueError("busy ratios must be within (0, 1]")


@dataclass(frozen=True, slots=True)
class DiagnosisContext:
    game_process: str
    hags_enabled: bool | None = None  # None: not known
    refresh_hz: float | None = None
    tool_pids: frozenset[int] = field(default=frozenset())
    # Processes that belong to the measurement itself; never blamed as background.
    tool_name_prefixes: tuple[str, ...] = ("presentmon",)

"""Diagnosis vocabulary: causes, confidence, evidence and verdicts."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum

from framedoctor.domain.dips import Dip
from framedoctor.domain.spikes import Spike


class Cause(Enum):
    FRAME_CAP = "frame_cap"  # frame cap / sync limited
    CPU_BOUND = "cpu_bound"
    GPU_BOUND = "gpu_bound"
    VRAM_NEAR_FULL = "vram_near_full"
    GPU_CLOCK_DROP = "gpu_clock_drop"  # thermal or power
    BACKGROUND_PROCESS = "background_process"
    MEMORY_PRESSURE = "memory_pressure"  # RAM / commit / paging
    UNKNOWN = "unknown"


# Where the frame time went (from PresentMon timing) ...
MECHANISMS = frozenset({Cause.FRAME_CAP, Cause.CPU_BOUND, Cause.GPU_BOUND, Cause.UNKNOWN})
# ... and why (from the sensor timeline, correlated in time).
ROOT_CAUSES = frozenset(
    {Cause.VRAM_NEAR_FULL, Cause.GPU_CLOCK_DROP, Cause.BACKGROUND_PROCESS, Cause.MEMORY_PRESSURE}
)


class Confidence(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    def lowered(self) -> Confidence:
        return Confidence(max(Confidence.LOW, self - 1))

    def raised(self) -> Confidence:
        return Confidence(min(Confidence.HIGH, self + 1))


class Caveat(Enum):
    HAGS_INFLATES_GPU_BUSY = "hags_inflates_gpu_busy"
    HAGS_STATE_UNKNOWN = "hags_state_unknown"
    NOT_CROSS_CHECKED = "not_cross_checked"
    CONTRADICTED_BY_NVML = "contradicted_by_nvml"
    CORRELATION_ONLY = "correlation_only"
    SENSOR_COARSER_THAN_EVENT = "sensor_coarser_than_event"
    INCONSISTENT_WITH_TIMING = "inconsistent_with_timing"
    VRAM_INCLUDES_OTHER_APPS = "vram_includes_other_apps"
    NO_TIMING_DATA = "no_timing_data"


@dataclass(frozen=True, slots=True)
class Evidence:
    key: str
    value: float | str


@dataclass(frozen=True, slots=True)
class Verdict:
    cause: Cause
    confidence: Confidence
    evidence: tuple[Evidence, ...] = ()
    subject: str | None = None  # e.g. the background process name
    caveats: tuple[Caveat, ...] = ()

    def value(self, key: str) -> float | str | None:
        for item in self.evidence:
            if item.key == key:
                return item.value
        return None


@dataclass(frozen=True, slots=True)
class EventWindow:
    """A spike or a dip, as the diagnosis sees it."""

    kind: str  # "spike" or "dip"
    start_index: int
    end_index: int  # inclusive
    start_t_s: float
    end_t_s: float

    @classmethod
    def from_spike(cls, spike: Spike) -> EventWindow:
        return cls("spike", spike.start_index, spike.end_index, spike.start_t_s, spike.end_t_s)

    @classmethod
    def from_dip(cls, dip: Dip) -> EventWindow:
        return cls("dip", dip.start_index, dip.end_index, dip.start_t_s, dip.end_t_s)

    @property
    def duration_s(self) -> float:
        return self.end_t_s - self.start_t_s


@dataclass(frozen=True, slots=True)
class Diagnosis:
    event: EventWindow
    primary: Verdict
    others: tuple[Verdict, ...] = field(default=())

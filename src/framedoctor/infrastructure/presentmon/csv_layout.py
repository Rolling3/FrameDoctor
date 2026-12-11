"""Column layouts of PresentMon CSV files.

PresentMon has shipped three layouts, and the README does not always match the
code, so the reader keys on the header line only:

- v1 metrics (``--v1_metrics`` or PresentMon 1.x): ``msBetweenPresents``,
  ``TimeInSeconds``, ``Dropped`` ...
- v2 metrics (``--v2_metrics`` or PresentMon 2.0-2.3): ``FrameTime``,
  ``CPUStartTime``, ``GPUBusy``, ``DisplayedTime`` ...
- current default (2.6): ``MsBetweenPresents``, ``TimeInMs`` / ``TimeInQPC``,
  ``CPUStartTimeInMs`` / ``CPUStartQPC``, ``MsGPUBusy`` ...

Values may be ``NA`` when a metric does not apply (for example frames that were
never displayed).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class TimeUnit(Enum):
    QPC_TICKS = "qpc"
    MILLISECONDS = "ms"
    SECONDS = "s"


# field -> header names, most specific first
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "application": ("Application",),
    "process_id": ("ProcessID",),
    "swap_chain": ("SwapChainAddress",),
    "frame_time": ("MsBetweenPresents", "msBetweenPresents", "FrameTime"),
    "displayed_time": ("MsBetweenDisplayChange", "msBetweenDisplayChange", "DisplayedTime"),
    "until_displayed": ("MsUntilDisplayed", "msUntilDisplayed"),
    "display_latency": ("DisplayLatency",),
    "gpu_busy": ("MsGPUBusy", "GPUBusy", "msGPUActive"),
    "gpu_wait": ("MsGPUWait", "GPUWait"),
    "cpu_busy": ("MsCPUBusy", "CPUBusy"),
    "cpu_wait": ("MsCPUWait", "CPUWait"),
    "present_mode": ("PresentMode",),
    "allows_tearing": ("AllowsTearing",),
    "sync_interval": ("SyncInterval",),
    "dropped": ("Dropped",),
}

REQUIRED_FIELDS = ("application", "process_id", "swap_chain", "frame_time")

# Timestamp columns and their units. A file can hold several; the reader picks
# the one whose deltas agree with the frame times.
TIME_COLUMNS: tuple[tuple[str, tuple[TimeUnit, ...]], ...] = (
    ("TimeInQPC", (TimeUnit.QPC_TICKS,)),
    ("TimeInMs", (TimeUnit.MILLISECONDS,)),
    # Plain seconds in v1 files; PresentMon 2.6 with --qpc_time_ms writes
    # milliseconds under this same name, so both units are tried.
    ("TimeInSeconds", (TimeUnit.SECONDS, TimeUnit.MILLISECONDS)),
    ("CPUStartQPC", (TimeUnit.QPC_TICKS,)),
    ("CPUStartTimeInMs", (TimeUnit.MILLISECONDS,)),
    ("CPUStartQPCTimeInMs", (TimeUnit.MILLISECONDS,)),
    ("CPUStartQPCTime", (TimeUnit.MILLISECONDS,)),
    ("CPUStartTime", (TimeUnit.MILLISECONDS,)),
)


class LayoutName(Enum):
    V1 = "PresentMon v1 metrics"
    V2 = "PresentMon v2 metrics"
    CURRENT = "PresentMon 2.6 default"


@dataclass(frozen=True, slots=True)
class CsvLayout:
    name: LayoutName
    columns: dict[str, str]  # field -> header name present in this file
    time_columns: tuple[tuple[str, tuple[TimeUnit, ...]], ...]


def detect_layout(header: Sequence[str]) -> CsvLayout:
    """Map the fields we use to the header of this file.

    Raises ``ValueError`` naming the missing columns when the file is not a
    PresentMon frame CSV this version understands.
    """
    present = [h.strip() for h in header]
    lookup = set(present)
    columns: dict[str, str] = {}
    for field, names in FIELD_ALIASES.items():
        for name in names:
            if name in lookup:
                columns[field] = name
                break
    missing = [f for f in REQUIRED_FIELDS if f not in columns]
    times = tuple((name, units) for name, units in TIME_COLUMNS if name in lookup)
    if missing or not times:
        wanted = [FIELD_ALIASES[f][0] for f in missing] + ([] if times else ["a time column"])
        raise ValueError(f"not a PresentMon frame CSV: missing {', '.join(wanted)}")
    if columns["frame_time"] == "msBetweenPresents":
        name = LayoutName.V1
    elif columns["frame_time"] == "FrameTime":
        name = LayoutName.V2
    else:
        name = LayoutName.CURRENT
    return CsvLayout(name=name, columns=columns, time_columns=times)

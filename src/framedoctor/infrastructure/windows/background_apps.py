"""Sample the programs running in the background (no handle to any process).

Two process snapshots a moment apart give every program's CPU use; each is one
system call, so no process is opened, suspended or changed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Collection

import psutil

from framedoctor.domain.background import BackgroundApp, heavy_apps
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters, snapshot

# FrameDoctor itself (the window and the command-line build) and the capture tool (PresentMon-<version>-x64.exe)
# are never listed.
OWN_NAMES = ("framedoctor", "presentmon")


def sample_background(interval_s: float = 2.0, snapshot_fn: Callable[[], list[ProcessCounters]] = snapshot,
                      sleep: Callable[[float], None] = time.sleep, cpus: int | None = None,
                      excluded: Collection[str] = ()) -> list[BackgroundApp]:
    """The programs taking a noticeable part of the CPU or memory over ``interval_s`` seconds; ``excluded``
    names the programs to leave out (the chosen game and its launcher)."""
    first = snapshot_fn()
    started = time.monotonic()
    sleep(interval_s)
    second = snapshot_fn()
    # The sleep can return late (a suspended or starved machine): divide by the time that really passed. It never
    # counts for less than the interval asked for, so a sleep that returns early cannot inflate the percent.
    elapsed = max(interval_s, time.monotonic() - started)
    count = cpus or psutil.cpu_count(logical=True) or 1
    return heavy_apps(first, second, elapsed, count, excluded, own_pid=os.getpid(),
                      excluded_prefixes=OWN_NAMES)

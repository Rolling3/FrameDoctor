"""Which programs running in the background take enough CPU or memory to be worth closing before a game.

Pure: it compares two process snapshots taken a moment apart. Reading the
snapshots is the infrastructure's business, and nothing here (or anywhere)
closes or changes a process; the player decides.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from framedoctor.domain.diagnosis.baseline import canonical

CPU_PCT_MIN = 3.0  # of the whole machine
CPU_PCT_EPSILON = 1e-9  # exactly the minimum can come out a rounding error below it
MEMORY_MB_MIN = 800.0
MAX_APPS = 8
MB = 1024 * 1024
SYSTEM_PIDS = (0, 4)  # System Idle Process and System

# Processes that must not be closed: anti-cheat, security, and Windows itself. The anti-cheat and security programs
# come in several builds (EasyAntiCheat_EOS, SecurityHealthSystray), so they are matched by the start of the name.
PROTECTED_PREFIXES = (
    "vgc", "vgtray", "easyanticheat", "beservice", "battleye", "faceit", "ricochet",
    "msmpeng", "nissrv", "mpdefendercoreservice", "securityhealth", "smartscreen",
    "searchindexer", "tiworker", "trustedinstaller",
)
# Windows itself, matched by the whole name: a short word such as "system" or "dwm" must not hide every program
# that merely starts with it. The last group is the desktop: closing one takes the taskbar, the start menu or
# the printing away.
PROTECTED_NAMES = (
    "system", "registry", "dwm", "csrss", "svchost", "lsass", "wininit", "winlogon", "services", "wmiprvse",
    "audiodg", "fontdrvhost", "memory compression",
    "explorer", "sihost", "taskhostw", "runtimebroker", "ctfmon", "dllhost", "conhost", "smss", "spoolsv",
    "searchhost", "startmenuexperiencehost",
)


class ProcessReading(Protocol):
    """One process in a snapshot (the infrastructure's ProcessCounters has these fields)."""

    @property
    def pid(self) -> int: ...
    @property
    def name(self) -> str: ...
    @property
    def cpu_time_100ns(self) -> int: ...
    @property
    def working_set_bytes(self) -> int: ...


@dataclass(frozen=True, slots=True)
class BackgroundApp:
    name: str
    instances: int
    cpu_pct: float  # of the whole machine, over the sampling interval
    memory_mb: float


def is_protected(name: str) -> bool:
    stem = canonical(name)
    return stem in PROTECTED_NAMES or any(stem.startswith(p) for p in PROTECTED_PREFIXES)


def heavy_apps(before: Sequence[ProcessReading], after: Sequence[ProcessReading], interval_s: float, cpus: int,
               excluded: Collection[str] = (), own_pid: int | None = None,
               excluded_prefixes: Collection[str] = ()) -> list[BackgroundApp]:
    """The programs (every instance of a name counted together) using at least CPU_PCT_MIN of the CPU or
    MEMORY_MB_MIN of memory, heaviest first. Windows itself, anti-cheat and security programs, the names in
    ``excluded`` (the game, its launcher), the names starting with one of ``excluded_prefixes`` (FrameDoctor and
    the capture tool) and this program's own process are left out."""
    if not math.isfinite(interval_s) or interval_s <= 0 or cpus <= 0:
        return []
    skip = {canonical(n) for n in excluded}
    prefixes = tuple(canonical(n) for n in excluded_prefixes)
    earlier = {(p.pid, p.name): p.cpu_time_100ns for p in before}
    groups: dict[str, list[ProcessReading]] = {}
    cpu_100ns: dict[str, int] = {}
    for p in after:
        key = canonical(p.name)
        if (not key or p.pid in SYSTEM_PIDS or p.pid == own_pid or key in skip
                or (prefixes and key.startswith(prefixes)) or is_protected(p.name)):
            continue
        groups.setdefault(key, []).append(p)
        was = earlier.get((p.pid, p.name))
        if was is not None:
            cpu_100ns[key] = cpu_100ns.get(key, 0) + max(0, p.cpu_time_100ns - was)
    found = []
    for key, members in groups.items():
        cpu = cpu_100ns.get(key, 0) / 1e7 / interval_s / cpus * 100
        memory = sum(p.working_set_bytes for p in members) / MB
        if cpu >= CPU_PCT_MIN - CPU_PCT_EPSILON or memory >= MEMORY_MB_MIN:
            biggest = max(members, key=lambda p: p.working_set_bytes)
            found.append(BackgroundApp(biggest.name, len(members), cpu, memory))
    found.sort(key=lambda a: (-a.cpu_pct, -a.memory_mb))
    return found[:MAX_APPS]

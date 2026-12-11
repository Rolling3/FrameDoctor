"""Which programs are running, read from the handle-free process snapshot (no psutil, no per-process query)."""

from __future__ import annotations

from collections.abc import Callable

from framedoctor.infrastructure.presentmon.csv_reader import canonical_process_name
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters, snapshot


def running_names(names: tuple[str, ...], snapshot_fn: Callable[[], list[ProcessCounters]] = snapshot) -> list[str]:
    """The process names now running that match any of ``names`` (same rule as the capture: case and ".exe" ignored)."""
    wanted = {canonical_process_name(n) for n in names} - {""}  # an empty name matches no process, not even ".exe"
    found = {p.name for p in snapshot_fn() if p.name and canonical_process_name(p.name) in wanted}
    return sorted(found)


class RunningProcessNames:
    """Which of the given program names are running now (read-only)."""

    def __init__(self, snapshot_fn: Callable[[], list[ProcessCounters]] = snapshot) -> None:
        self._snapshot = snapshot_fn

    def running(self, names: tuple[str, ...]) -> list[str]:
        return running_names(names, self._snapshot)

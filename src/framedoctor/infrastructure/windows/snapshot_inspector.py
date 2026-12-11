"""Find running processes through the handle-free process snapshot (no psutil, no per-process query)."""

from __future__ import annotations

from collections.abc import Callable

from framedoctor.application.ports import CaptureTarget, RunningProcess
from framedoctor.infrastructure.presentmon.csv_reader import canonical_process_name
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters, snapshot


class SnapshotProcessInspector:
    def __init__(self, snapshot_fn: Callable[[], list[ProcessCounters]] = snapshot) -> None:
        self._snapshot = snapshot_fn

    def find(self, target: CaptureTarget) -> list[RunningProcess]:
        processes = [p for p in self._snapshot() if p.name]
        if target.process_id is not None:
            return [RunningProcess(p.pid, p.name) for p in processes if p.pid == target.process_id]
        wanted = {canonical_process_name(n) for n in target.process_names}
        return [RunningProcess(p.pid, p.name) for p in processes if canonical_process_name(p.name) in wanted]

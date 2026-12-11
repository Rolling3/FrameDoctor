"""Per-process CPU and hard page faults between two snapshots."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from framedoctor.domain.timeline import ProcessActivity
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters, snapshot

MB = 1024 * 1024
IDLE_PID = 0


class ProcessActivityTracker:
    def __init__(
        self,
        top_n: int = 5,
        snapshot_fn: Callable[[], Sequence[ProcessCounters]] = snapshot,
    ) -> None:
        self.top_n = top_n
        self._snapshot = snapshot_fn
        self._previous: dict[tuple[int, str], ProcessCounters] = {}
        self._previous_t = 0.0

    def prime(self, now_s: float) -> None:
        self._previous = {(p.pid, p.name): p for p in self._snapshot()}
        self._previous_t = now_s

    def read(self, now_s: float) -> tuple[tuple[ProcessActivity, ...], float]:
        """Busiest processes since the previous successful read, and system hard
        faults per second. The tracker keeps its own time, so a failed read is
        never divided by a too-short interval later."""
        current = {(p.pid, p.name): p for p in self._snapshot()}
        interval_s = now_s - self._previous_t
        if interval_s <= 0:
            raise ValueError("process activity read without time passing")
        activity: list[ProcessActivity] = []
        system_faults = 0
        for key, now in current.items():
            before = self._previous.get(key)
            if before is None or now.pid == IDLE_PID:
                continue  # new process (PIDs get reused, so the name is part of the key)
            cpu_delta = max(0, now.cpu_time_100ns - before.cpu_time_100ns)
            fault_delta = max(0, now.hard_faults - before.hard_faults)
            system_faults += fault_delta
            if cpu_delta == 0 and fault_delta == 0:
                continue
            activity.append(
                ProcessActivity(
                    pid=now.pid,
                    name=now.name,
                    cpu_pct=cpu_delta / 1e7 / interval_s * 100.0,
                    hard_faults_per_s=fault_delta / interval_s,
                    private_mb=now.private_bytes / MB,
                )
            )
        self._previous = current
        self._previous_t = now_s
        by_cpu = sorted(activity, key=lambda a: a.cpu_pct, reverse=True)[: self.top_n]
        by_faults = sorted(activity, key=lambda a: a.hard_faults_per_s, reverse=True)[:2]
        chosen = list(by_cpu) + [a for a in by_faults if a not in by_cpu and a.hard_faults_per_s > 0]
        return tuple(chosen), system_faults / interval_s

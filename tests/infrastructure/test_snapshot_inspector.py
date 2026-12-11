"""The handle-free process finder used before a measurement."""

from __future__ import annotations

from framedoctor.application.ports import CaptureTarget, RunningProcess
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters
from framedoctor.infrastructure.windows.snapshot_inspector import SnapshotProcessInspector


def proc(pid: int, name: str) -> ProcessCounters:
    return ProcessCounters(pid=pid, name=name, cpu_time_100ns=0, hard_faults=0, private_bytes=0, working_set_bytes=0)


def fake() -> list[ProcessCounters]:
    return [proc(4, "System"), proc(10, "r5apex.exe"), proc(11, "")]


def test_finds_by_name_ignoring_case_and_extension() -> None:
    found = SnapshotProcessInspector(fake).find(CaptureTarget(process_name="R5Apex"))
    assert found == [RunningProcess(10, "r5apex.exe")]


def test_finds_by_pid_and_reports_nothing_for_a_missing_one() -> None:
    inspector = SnapshotProcessInspector(fake)
    assert inspector.find(CaptureTarget(process_id=10)) == [RunningProcess(10, "r5apex.exe")]
    assert inspector.find(CaptureTarget(process_id=99)) == []

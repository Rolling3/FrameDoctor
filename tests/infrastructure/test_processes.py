"""Which programs run: read from the handle-free snapshot, never from a per-process query."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from framedoctor.domain.profiles import APEX
from framedoctor.infrastructure import processes
from framedoctor.infrastructure.games import common
from framedoctor.infrastructure.processes import RunningProcessNames, running_names
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters

SOURCE = Path(processes.__file__).parents[1]


def proc(pid: int, name: str) -> ProcessCounters:
    return ProcessCounters(pid=pid, name=name, cpu_time_100ns=0, hard_faults=0, private_bytes=0, working_set_bytes=0)


def fake() -> list[ProcessCounters]:
    return [proc(0, "System Idle Process"), proc(4, "System"), proc(10, "R5Apex_DX12.exe"), proc(11, "steam.exe"),
            proc(12, "steam.exe"), proc(13, ""), proc(14, "notepad.exe")]


def test_names_match_ignoring_case_and_extension_and_are_listed_once() -> None:
    assert running_names(("r5apex_dx12", "STEAM.EXE", "missing.exe"), fake) == ["R5Apex_DX12.exe", "steam.exe"]
    assert running_names((), fake) == [] and running_names(("",), fake) == []  # an empty name matches no process


def test_the_name_finder_answers_from_its_snapshot() -> None:
    assert RunningProcessNames(fake).running(("steam.exe",)) == ["steam.exe"]
    assert RunningProcessNames(lambda: []).running(("steam.exe",)) == []


def test_a_failing_snapshot_is_not_hidden_from_the_write_gate() -> None:
    def broken() -> list[ProcessCounters]:
        raise OSError("NtQuerySystemInformation failed")

    with pytest.raises(OSError):
        RunningProcessNames(broken).running(("steam.exe",))  # the apply use case then refuses to write


def test_a_profiles_running_programs_cover_the_game_anti_cheat_and_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "running_names", lambda names: running_names(names, fake))
    assert common.running_processes(APEX) == ("R5Apex_DX12.exe", "steam.exe")


def test_a_scan_does_not_fail_when_the_process_list_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_names: tuple[str, ...]) -> list[str]:
        raise OSError("not readable")

    monkeypatch.setattr(common, "running_names", broken)
    assert common.running_processes(APEX) == ()


def test_no_code_reads_other_processes_through_psutil() -> None:
    """psutil may only read the machine as a whole and FrameDoctor's own process (Process() without a pid)."""
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "psutil"                     and node.attr in {"process_iter", "Process", "pids", "pid_exists", "wait_procs"}:
                found.append((path.relative_to(SOURCE).as_posix(), node.attr))
    assert found == [("infrastructure/write_guard.py", "Process")]
    guard = (SOURCE / "infrastructure" / "write_guard.py").read_text(encoding="utf-8")
    assert "psutil.Process()" in guard  # this program's own image, no pid given


def test_the_command_line_capture_uses_the_snapshot_inspector() -> None:
    from framedoctor.presentation import commands

    text = Path(commands.__file__).read_text(encoding="utf-8")
    assert "SnapshotProcessInspector()" in text and "PsutilProcessInspector" not in text


def test_an_empty_name_matches_no_process_even_one_named_dot_exe() -> None:
    snapshot = lambda: [proc(1, ".exe"), proc(2, "game.exe")]  # noqa: E731
    assert running_names(("",), snapshot) == [] and running_names(("", ".exe"), snapshot) == []
    assert running_names(("", "game"), snapshot) == ["game.exe"]

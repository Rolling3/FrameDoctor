"""The background-app sampler reads two snapshots and never opens a process."""

from __future__ import annotations

import os

from framedoctor.infrastructure.windows.background_apps import sample_background
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters

MB = 1024 * 1024
SECOND = 10_000_000


def proc(pid: int, name: str, cpu_s: float, memory_mb: float = 50.0) -> ProcessCounters:
    return ProcessCounters(pid=pid, name=name, cpu_time_100ns=int(cpu_s * SECOND), hard_faults=0, private_bytes=0,
                           working_set_bytes=int(memory_mb * MB))


def test_two_snapshots_an_interval_apart_give_the_heavy_programs() -> None:
    snapshots = iter([[proc(10, "chrome.exe", 1.0), proc(11, "quiet.exe", 1.0)],
                      [proc(10, "chrome.exe", 2.0), proc(11, "quiet.exe", 1.01)]])
    slept: list[float] = []
    apps = sample_background(2.0, lambda: next(snapshots), slept.append, cpus=4)
    assert slept == [2.0]
    [app] = apps
    assert app.name == "chrome.exe" and abs(app.cpu_pct - 12.5) < 1e-9  # 1 s of CPU in 2 s on 4 processors


def test_the_game_the_tool_and_the_window_itself_are_left_out() -> None:
    first = [proc(10, "r5apex.exe", 0), proc(11, "PresentMon.exe", 0), proc(os.getpid(), "python.exe", 0),
             proc(12, "FrameDoctor.exe", 0), proc(13, "other.exe", 0)]
    second = [proc(p.pid, p.name, 5.0) for p in first]
    snapshots = iter([first, second])
    apps = sample_background(1.0, lambda: next(snapshots), lambda _s: None, cpus=4, excluded=("R5Apex.exe",))
    assert [a.name for a in apps] == ["other.exe"]


def test_it_uses_this_computers_processor_count_when_none_is_given() -> None:
    import psutil

    snapshots = iter([[proc(10, "a.exe", 0.0)], [proc(10, "a.exe", 1.0)]])
    [app] = sample_background(1.0, lambda: next(snapshots), lambda _s: None)
    assert abs(app.cpu_pct - 100 / (psutil.cpu_count(logical=True) or 1)) < 1e-9


def test_the_sampler_reads_only_the_snapshot_module() -> None:
    import ast
    from pathlib import Path

    from framedoctor.infrastructure.windows import background_apps

    tree = ast.parse(Path(background_apps.__file__).read_text(encoding="utf-8"))
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not {"Process", "process_iter", "OpenProcess"} & used  # no per-process handle


def test_the_versioned_capture_tool_and_the_command_line_build_are_left_out() -> None:
    first = [proc(11, "PresentMon-2.3.1-x64.exe", 0), proc(12, "framedoctor-cli.exe", 0),
             proc(13, "presentmon_helper.exe", 0), proc(14, "other.exe", 0)]
    second = [proc(p.pid, p.name, 5.0) for p in first]
    snapshots = iter([first, second])
    apps = sample_background(1.0, lambda: next(snapshots), lambda _s: None, cpus=4)
    assert [a.name for a in apps] == ["other.exe"]


def test_the_percent_uses_the_time_that_really_passed_between_the_snapshots(monkeypatch) -> None:
    import time

    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    snapshots = iter([[proc(10, "a.exe", 0.0)], [proc(10, "a.exe", 20.0)]])
    # sleep(2) came back after 20 s (the machine was suspended): 20 s of one core of 4 is 25%, not 250%
    apps = sample_background(2.0, lambda: next(snapshots), lambda _s: clock.__setitem__("t", clock["t"] + 20.0), cpus=4)
    [app] = apps
    assert abs(app.cpu_pct - 25.0) < 1e-9

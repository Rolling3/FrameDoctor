"""Which background programs are worth closing before a game: pure comparison of two snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from framedoctor.domain.background import PROTECTED_PREFIXES, BackgroundApp, heavy_apps, is_protected

MB = 1024 * 1024
SECOND = 10_000_000  # 100 ns units in one second


@dataclass(frozen=True)
class Proc:
    pid: int
    name: str
    cpu_time_100ns: int = 0
    working_set_bytes: int = 0


def busy(pid: int, name: str, cpu_seconds: float, memory_mb: float = 50.0) -> tuple[Proc, Proc]:
    """The same process in two snapshots, ``cpu_seconds`` of CPU time apart."""
    return (Proc(pid, name, 5 * SECOND, int(memory_mb * MB)),
            Proc(pid, name, 5 * SECOND + int(cpu_seconds * SECOND), int(memory_mb * MB)))


def run(pairs: list[tuple[Proc, Proc]], interval: float = 2.0, cpus: int = 8, **kw: object) -> list[BackgroundApp]:
    return heavy_apps([b for b, _ in pairs], [a for _, a in pairs], interval, cpus, **kw)  # type: ignore[arg-type]


def test_cpu_is_a_percent_of_the_whole_machine() -> None:
    # 1.0 s of CPU time over 2 s on 8 logical processors = 6.25% of the machine
    [app] = run([busy(10, "chrome.exe", 1.0)])
    assert app.name == "chrome.exe" and app.instances == 1
    assert abs(app.cpu_pct - 6.25) < 1e-9 and app.memory_mb == 50.0


def test_the_cpu_threshold_is_three_percent() -> None:
    assert run([busy(10, "a.exe", 0.47)]) == []  # 2.94%
    assert [a.name for a in run([busy(10, "a.exe", 0.48)])] == ["a.exe"]  # 3.0%


def test_a_memory_hog_is_listed_even_when_idle() -> None:
    assert run([busy(10, "a.exe", 0.0, 799.0)]) == []
    [app] = run([busy(10, "a.exe", 0.0, 800.0)])
    assert app.cpu_pct == 0.0 and app.memory_mb == 800.0


def test_instances_of_one_name_are_added_together_ignoring_case_folder_and_extension() -> None:
    pairs = [busy(10, "Chrome.exe", 0.2, 300.0), busy(11, "chrome.EXE", 0.2, 300.0), busy(12, "chrome", 0.2, 300.0)]
    [app] = run(pairs)
    assert app.instances == 3 and abs(app.memory_mb - 900.0) < 1e-9
    assert abs(app.cpu_pct - 0.6 / 2 / 8 * 100) < 1e-9
    assert app.name == "Chrome.exe"  # shown as the biggest instance spells it (the first of equals)


def test_a_process_that_started_after_the_first_snapshot_has_no_cpu_delta() -> None:
    before = [Proc(1, "a.exe", 0, 0)]
    after = [Proc(1, "a.exe", 0, 0), Proc(2, "b.exe", 100 * SECOND, 900 * MB)]  # b's whole age is not the interval
    [app] = heavy_apps(before, after, 2.0, 8)
    assert app.name == "b.exe" and app.cpu_pct == 0.0


def test_a_reused_pid_with_another_name_is_not_compared() -> None:
    before = [Proc(7, "old.exe", 1000 * SECOND, 0)]
    after = [Proc(7, "new.exe", 0, 900 * MB)]  # the number went down: a different process under the same pid
    [app] = heavy_apps(before, after, 2.0, 8)
    assert app.name == "new.exe" and app.cpu_pct == 0.0


def test_windows_security_and_anticheat_programs_are_never_listed() -> None:
    names = ["System", "svchost.exe", "MsMpEng.exe", "vgc.exe", "EasyAntiCheat_EOS.exe", "dwm.exe", "Registry",
             "Memory Compression"]
    assert run([busy(100 + i, n, 5.0, 2000.0) for i, n in enumerate(names)]) == []
    assert is_protected("MsMpEng.exe") and not is_protected("chrome.exe")
    assert "vgc" in PROTECTED_PREFIXES


def test_pid_0_and_4_and_the_own_pid_are_left_out() -> None:
    pairs = [busy(0, "System Idle Process", 15.0), busy(4, "Thing.exe", 5.0), busy(99, "framedoctor-window.exe", 5.0),
             busy(98, "other.exe", 5.0)]
    assert [a.name for a in run(pairs, own_pid=99)] == ["other.exe"]


def test_the_excluded_names_are_left_out_whatever_their_spelling() -> None:
    pairs = [busy(10, "R5Apex_DX12.exe", 5.0), busy(11, "steam.exe", 5.0), busy(12, "PresentMon.exe", 5.0),
             busy(13, "chrome.exe", 5.0)]
    shown = run(pairs, excluded=("r5apex_dx12", "STEAM.EXE", "presentmon"))
    assert [a.name for a in shown] == ["chrome.exe"]


def test_the_heaviest_come_first_and_at_most_eight_are_kept() -> None:
    pairs = [busy(10 + i, f"app{i}.exe", 0.5 + i * 0.1, 100.0) for i in range(10)]
    shown = run(pairs)
    assert len(shown) == 8
    assert [a.name for a in shown][:3] == ["app9.exe", "app8.exe", "app7.exe"]
    tie = run([busy(1, "small.exe", 0.0, 900.0), busy(2, "big.exe", 0.0, 2000.0)])
    assert [a.name for a in tie] == ["big.exe", "small.exe"]  # equal CPU: more memory first


def test_nothing_is_listed_for_an_unusable_interval_or_cpu_count() -> None:
    pair = [busy(10, "a.exe", 5.0)]
    assert run(pair, interval=0.0) == [] and run(pair, cpus=0) == []
    assert heavy_apps([], [], 2.0, 8) == []


def test_windows_shell_programs_are_never_listed() -> None:
    names = ["explorer.exe", "sihost.exe", "taskhostw.exe", "RuntimeBroker.exe", "ctfmon.exe", "dllhost.exe",
             "conhost.exe", "smss.exe", "spoolsv.exe", "SearchHost.exe", "StartMenuExperienceHost.exe"]
    assert run([busy(100 + i, n, 5.0, 2000.0) for i, n in enumerate(names)]) == []
    assert all(is_protected(n) for n in names)


def test_a_program_that_only_starts_with_a_short_protected_word_is_listed() -> None:
    names = ["SystemInformer.exe", "ServicesBackup.exe", "DwmCapture.exe", "RegistryFirst.exe"]
    shown = run([busy(100 + i, n, 5.0, 2000.0) for i, n in enumerate(names)])
    assert sorted(a.name for a in shown) == sorted(names)
    assert not any(is_protected(n) for n in names)


def test_deliberate_prefixes_stay_protected() -> None:
    assert all(is_protected(n) for n in ["EasyAntiCheat_EOS.exe", "vgtray.exe", "SecurityHealthSystray.exe",
                                         "BEService_x64.exe"])


def test_a_not_a_number_or_infinite_interval_lists_nothing() -> None:
    pair = [busy(10, "a.exe", 5.0, 2000.0)]
    assert run(pair, interval=float("nan")) == [] and run(pair, interval=float("inf")) == []


def test_exactly_three_percent_is_listed_on_any_processor_count() -> None:
    for cpus in (1, 8, 24, 67, 96):
        ticks = round(0.03 * 2.0 * cpus * 1e7)
        shown = heavy_apps([Proc(1, "a.exe", 0, 0)], [Proc(1, "a.exe", ticks, 0)], 2.0, cpus)
        assert [a.name for a in shown] == ["a.exe"], cpus

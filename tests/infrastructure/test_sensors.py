from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest

from framedoctor.domain.timeline import GpuReading, ProcessActivity, SensorSample, Timeline
from framedoctor.infrastructure.sensors.gpu_nvml import NvmlGpuReader
from framedoctor.infrastructure.sensors.process_activity import ProcessActivityTracker
from framedoctor.infrastructure.timeline_codec import read_timeline, write_timeline
from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows counters")


def counters(pid: int, name: str, cpu_s: float, faults: int = 0) -> ProcessCounters:
    return ProcessCounters(pid, name, int(cpu_s * 1e7), faults, 100 * 2**20, 50 * 2**20)


def test_process_activity_is_the_delta_between_snapshots() -> None:
    snaps = iter(
        [
            [counters(0, "System Idle Process", 10), counters(10, "game.exe", 1.0), counters(20, "updater.exe", 0.0, 5)],
            [counters(0, "System Idle Process", 12), counters(10, "game.exe", 1.5), counters(20, "updater.exe", 0.25, 105), counters(30, "new.exe", 9)],
        ]
    )
    tracker = ProcessActivityTracker(top_n=5, snapshot_fn=lambda: next(snaps))
    tracker.prime(10.0)
    activity, faults_per_s = tracker.read(10.5)
    by_name = {a.name: a for a in activity}
    assert set(by_name) == {"game.exe", "updater.exe"}  # idle and brand-new processes are skipped
    assert by_name["game.exe"].cpu_pct == pytest.approx(100.0)  # 0.5 s of CPU in 0.5 s = one full core
    assert by_name["updater.exe"].hard_faults_per_s == pytest.approx(200.0)
    assert faults_per_s == pytest.approx(200.0)
    assert by_name["game.exe"].private_mb == pytest.approx(100.0)


def test_reused_pid_with_a_new_name_is_not_compared_with_the_old_process() -> None:
    snaps = iter([[counters(10, "old.exe", 50)], [counters(10, "new.exe", 1)]])
    tracker = ProcessActivityTracker(snapshot_fn=lambda: next(snaps))
    tracker.prime(1.0)
    assert tracker.read(1.25)[0] == ()


class FakeNvml:
    NVML_CLOCK_GRAPHICS = 0
    NVML_CLOCK_MEM = 2
    NVML_TEMPERATURE_GPU = 0
    nvmlMemory_v2 = 2

    class NVMLError(Exception):
        pass

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def nvmlInit(self) -> None: ...
    def nvmlShutdown(self) -> None: ...
    def nvmlDeviceGetHandleByIndex(self, i: int) -> str:
        return "h"
    def nvmlDeviceGetName(self, h: str) -> bytes:
        return b"Fake GPU"
    def nvmlDeviceGetMaxClockInfo(self, h: str, kind: int) -> int:
        return 3105
    def nvmlDeviceGetEnforcedPowerLimit(self, h: str) -> int:
        return 160000
    def nvmlDeviceGetUtilizationRates(self, h: str) -> Any:
        return type("U", (), {"gpu": 97, "memory": 40})()
    def nvmlDeviceGetMemoryInfo(self, h: str, version: int | None = None) -> Any:
        return type("M", (), {"used": 7000 * 2**20, "total": 8188 * 2**20})()
    def nvmlDeviceGetPowerUsage(self, h: str) -> int:
        return 150500
    def nvmlDeviceGetTemperature(self, h: str, s: int) -> int:
        return 71
    def nvmlDeviceGetClockInfo(self, h: str, kind: int) -> int:
        return 2550 if kind == 0 else 9001
    def nvmlDeviceGetPerformanceState(self, h: str) -> int:
        return 0
    def nvmlDeviceGetCurrentClocksEventReasons(self, h: str) -> int:
        self._count("reasons")
        raise self.NVMLError("Not Supported")


def test_a_failed_open_releases_nvml() -> None:
    class NoDevice(FakeNvml):
        shutdowns = 0

        def nvmlShutdown(self) -> None:
            NoDevice.shutdowns += 1

        def nvmlDeviceGetHandleByIndex(self, i: int) -> str:
            raise self.NVMLError("Invalid Argument")

    reader = NvmlGpuReader(nvml=NoDevice())
    with pytest.raises(NoDevice.NVMLError):
        reader.open()
    assert NoDevice.shutdowns == 1
    reader.close()
    assert NoDevice.shutdowns == 1


def test_a_non_nvml_failure_after_the_handle_also_releases_nvml() -> None:
    # An older binding without a constant raises AttributeError after the handle is set.
    class OldBinding(FakeNvml):
        shutdowns = 0

        def nvmlShutdown(self) -> None:
            OldBinding.shutdowns += 1

        def nvmlDeviceGetMaxClockInfo(self, h: str, kind: int) -> int:
            raise AttributeError("NVML_CLOCK_GRAPHICS")

    reader = NvmlGpuReader(nvml=OldBinding())
    with pytest.raises(AttributeError):
        reader.open()
    assert OldBinding.shutdowns == 1
    reader.close()
    assert OldBinding.shutdowns == 1


def test_gpu_reader_maps_units_and_stops_asking_unsupported_queries() -> None:
    nvml = FakeNvml()
    reader = NvmlGpuReader(nvml=nvml)
    reader.open()
    first, second = reader.read(), reader.read()
    assert first.utilization_pct == 97 and first.vram_used_mb == pytest.approx(7000)
    assert first.power_w == pytest.approx(150.5) and first.power_limit_w == pytest.approx(160.0)
    assert first.max_graphics_clock_mhz == 3105 and first.memory_clock_mhz == 9001
    assert first.clock_event_reasons is None and second.clock_event_reasons is None
    assert nvml.calls["reasons"] == 1
    assert reader.notes == ["NVML clock_event_reasons unavailable: Not Supported"]
    assert reader.device_name == "Fake GPU"


def test_timeline_round_trips_through_json_lines(tmp_path: Path) -> None:
    sample = SensorSample(
        t_s=12345.25, interval_s=0.25, cpu_per_core_pct=(5.0, 99.0), ram_used_pct=40.0,
        ram_available_mb=19000.0, commit_used_mb=18000.0, commit_limit_mb=37000.0,
        gpu=GpuReading(utilization_pct=97.0, vram_used_mb=7000.0, vram_total_mb=8188.0, clock_event_reasons=4),
        top_processes=(ProcessActivity(10, "game.exe", 180.0, 0.0, 4000.0),),
        system_hard_faults_per_s=12.0,
    )
    timeline = Timeline((sample,), 0.25, ("limit one", "تجربة"))
    path = tmp_path / "timeline.jsonl"
    write_timeline(path, timeline)
    assert read_timeline(path) == timeline


def test_timeline_overlap_uses_sample_intervals() -> None:
    samples = tuple(SensorSample(t, 0.25, (1.0,), 1.0, 1.0, 1.0, 2.0) for t in (1.0, 1.25, 1.5, 1.75))
    timeline = Timeline(samples, 0.25)
    assert [s.t_s for s in timeline.overlapping(1.3, 1.4)] == [1.5]
    assert [s.t_s for s in timeline.overlapping(1.25, 1.25)] == [1.25, 1.5]


@windows_only
def test_live_sampler_records_on_the_qpc_clock() -> None:
    from framedoctor.infrastructure.sensors.sampler import ThreadedSensorSampler
    from framedoctor.infrastructure.windows.qpc import qpc_seconds

    sampler = ThreadedSensorSampler(period_s=0.1, use_gpu=False)
    before = qpc_seconds()
    sampler.start()
    time.sleep(0.65)
    timeline = sampler.stop()
    after = qpc_seconds()
    assert 4 <= len(timeline.samples) <= 8
    assert all(before < s.t_s < after for s in timeline.samples)
    assert all(0.05 < s.interval_s < 0.3 for s in timeline.samples)
    assert all(s.commit_limit_mb > s.commit_used_mb > 0 for s in timeline.samples)
    assert len(timeline.samples[0].cpu_per_core_pct) >= 1


@windows_only
def test_live_graphics_facts_are_readable_without_admin() -> None:
    from framedoctor.infrastructure.windows.graphics import list_displays, read_hags_state

    state = read_hags_state()
    assert state.adapters, "the graphics kernel lists at least one adapter"
    assert state.enabled in (True, False, None)
    displays = list_displays()
    assert displays and sum(d.primary for d in displays) == 1
    assert all(d.refresh_hz > 0 and d.width > 0 for d in displays)


def test_a_failed_process_read_does_not_inflate_the_next_rate() -> None:
    calls = {"n": 0}

    def snap() -> list[ProcessCounters]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("snapshot failed once")
        return [counters(10, "game.exe", calls["n"] * 0.25)]  # 0.25 s of CPU per call

    tracker = ProcessActivityTracker(snapshot_fn=snap)
    tracker.prime(0.0)  # call 1: 0.25 s
    with pytest.raises(OSError):
        tracker.read(0.25)  # call 2 fails
    activity, _ = tracker.read(0.5)  # call 3: 0.75 s; 0.5 s of CPU over 0.5 s
    assert activity[0].cpu_pct == pytest.approx(100.0)


def test_transient_nvml_errors_do_not_disable_a_sensor() -> None:
    nvml = FakeNvml()
    failures = {"left": 1}

    class Timeout(FakeNvml.NVMLError):
        value = 10  # NVML_ERROR_TIMEOUT

    def flaky(h: str) -> int:
        if failures["left"]:
            failures["left"] -= 1
            raise Timeout("Timeout")
        return 70

    nvml.nvmlDeviceGetTemperature = lambda h, s: flaky(h)  # type: ignore[method-assign]
    reader = NvmlGpuReader(nvml=nvml)
    reader.open()
    assert reader.read().temperature_c is None
    assert reader.read().temperature_c == 70


@windows_only
def test_sampler_skips_missed_ticks_after_an_overrun() -> None:
    from framedoctor.infrastructure.sensors.sampler import ThreadedSensorSampler

    class SlowOnce(ProcessActivityTracker):
        slept = False

        def read(self, now_s: float):  # type: ignore[no-untyped-def]
            if not SlowOnce.slept:
                SlowOnce.slept = True
                time.sleep(0.45)
            return super().read(now_s)

    sampler = ThreadedSensorSampler(period_s=0.1, use_gpu=False, processes=SlowOnce())
    sampler.start()
    time.sleep(1.0)
    timeline = sampler.stop()
    intervals = [s.interval_s for s in timeline.samples]
    assert intervals and min(intervals) >= 0.05, intervals


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("[]\n", "not a FrameDoctor timeline"),
        ("not json\n", "line 1"),
        ('{"format": "framedoctor-timeline", "version": 1, "period_s": 0.25}\n{"t_s": 1.0}\n', "line 2"),
        ('{"format": "framedoctor-timeline", "version": 1}\n', "period_s"),
    ],
)
def test_damaged_timeline_files_raise_value_error_with_a_location(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "timeline.jsonl"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        read_timeline(path)


def test_a_failing_shutdown_does_not_hide_why_open_failed() -> None:
    class BrokenShutdown(FakeNvml):
        def nvmlShutdown(self) -> None:
            raise self.NVMLError("Uninitialized")

        def nvmlDeviceGetName(self, h: str) -> bytes:
            raise ValueError("unexpected name")

    with pytest.raises(ValueError, match="unexpected name"):
        NvmlGpuReader(nvml=BrokenShutdown()).open()

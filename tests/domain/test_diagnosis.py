from __future__ import annotations

import pytest

from framedoctor.domain.diagnosis import (
    Cause,
    Confidence,
    DiagnosisContext,
    EventWindow,
    diagnose_event,
    diagnose_session,
)
from framedoctor.domain.dips import detect_dips
from framedoctor.domain.spikes import detect_spikes

from .diagnosis_factory import chain, proc, run, sample, steady_timeline, timeline

GAME = DiagnosisContext(game_process="game.exe")
HAGS = DiagnosisContext(game_process="game.exe", hags_enabled=True)

# A 300 FPS baseline where neither side is saturated (about 2 ms CPU, 2 ms GPU).
BASE = dict(ft=1000 / 300, cpu=2.2, gpu=2.0)


def only_event(frames: list, kind: str = "dip"):  # type: ignore[no-untyped-def]
    events = detect_dips(frames) if kind == "dip" else detect_spikes(frames)
    assert len(events) == 1, events
    return EventWindow.from_dip(events[0]) if kind == "dip" else EventWindow.from_spike(events[0])


# --- mechanism: where the frame time went -------------------------------------------------


def test_gpu_bound_dip_with_nvml_confirmation_is_high_confidence() -> None:
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=2.2, gpu=3.9), run(900, **BASE))
    event = only_event(frames)
    samples = steady_timeline(3.0, util=60) + [sample(3.0 + 0.25 * i, util=99) for i in range(1, 6)]
    result = diagnose_event(frames, event, timeline(sorted(samples, key=lambda s: s.t_s)), GAME)
    assert result.primary.cause is Cause.GPU_BOUND
    assert result.primary.confidence is Confidence.HIGH


def test_gpu_bound_verdict_with_hags_and_no_sensor_check_is_only_medium() -> None:
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=2.2, gpu=3.9), run(900, **BASE))
    result = diagnose_event(frames, only_event(frames), None, HAGS)
    assert result.primary.cause is Cause.GPU_BOUND
    assert result.primary.confidence is Confidence.MEDIUM
    assert any(e.key == "hags" for e in result.primary.evidence)


def test_borderline_gpu_ratio_that_hags_could_explain_is_low_confidence() -> None:
    # 3.1 ms of 4.0 ms is 0.78; minus the 0.5 ms HAGS allowance it is 0.65.
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=1.5, gpu=3.1, wait=2.5), run(900, **BASE))
    result = diagnose_event(frames, only_event(frames), None, HAGS)
    assert result.primary.cause is Cause.GPU_BOUND
    assert result.primary.confidence is Confidence.LOW


def test_cpu_bound_dip_with_a_saturated_core_is_high_confidence() -> None:
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=3.9, gpu=1.8), run(900, **BASE))
    samples = steady_timeline(3.0) + [sample(3.0 + 0.25 * i, max_core=100, util=55) for i in range(1, 6)]
    result = diagnose_event(frames, only_event(frames), timeline(sorted(samples, key=lambda s: s.t_s)), GAME)
    assert result.primary.cause is Cause.CPU_BOUND
    assert result.primary.confidence is Confidence.HIGH


def test_waiting_cpu_and_idle_gpu_is_never_called_cpu_bound() -> None:
    # A limiter or a blocked present looks like "GPU idle", which is not a CPU limit.
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=1.2, gpu=1.5, wait=2.8), run(900, **BASE))
    result = diagnose_event(frames, only_event(frames), None, GAME)
    assert result.primary.cause is not Cause.CPU_BOUND


def test_spike_where_gpu_work_grew_is_gpu_side() -> None:
    frames = chain(run(600, **BASE), run(1, 12.0, cpu=2.3, gpu=11.5), run(600, **BASE))
    result = diagnose_event(frames, only_event(frames, "spike"), None, GAME)
    assert result.primary.cause is Cause.GPU_BOUND


def test_spike_where_cpu_work_grew_is_cpu_side() -> None:
    frames = chain(run(600, **BASE), run(1, 12.0, cpu=11.6, gpu=2.0), run(600, **BASE))
    result = diagnose_event(frames, only_event(frames, "spike"), None, GAME)
    assert result.primary.cause is Cause.CPU_BOUND
    assert any(e.key == "cpu_busy_growth_ms" for e in result.primary.evidence)


def test_missed_vsync_refresh_is_sync_limited() -> None:
    # Presented a little after the second refresh: the frame missed one vblank.
    frames = chain(run(600, 1000 / 300, cpu=2.0, gpu=2.5, sync=1), run(1, 2000 / 300 + 0.05, cpu=3.6, gpu=2.4, sync=1),
                   run(600, 1000 / 300, cpu=2.0, gpu=2.5, sync=1))
    context = DiagnosisContext(game_process="game.exe", refresh_hz=300)
    result = diagnose_event(frames, only_event(frames, "spike"), None, context)
    assert result.primary.cause is Cause.FRAME_CAP
    assert result.primary.confidence is Confidence.HIGH


def test_spike_with_only_cpu_waiting_is_unknown_with_that_evidence() -> None:
    frames = chain(run(600, **BASE), run(1, 12.0, cpu=2.2, gpu=2.0, wait=9.8), run(600, **BASE))
    result = diagnose_event(frames, only_event(frames, "spike"), None, GAME)
    assert result.primary.cause is Cause.UNKNOWN
    assert any(e.key == "cpu_wait_growth_ms" for e in result.primary.evidence)


def test_no_timing_columns_and_no_timeline_is_unknown_not_invented() -> None:
    frames = chain(run(900, 1000 / 300), run(300, 4.0), run(900, 1000 / 300))
    result = diagnose_event(frames, only_event(frames), None, GAME)
    assert result.primary.cause is Cause.UNKNOWN
    assert result.others == ()


# --- root causes from the sensor timeline -------------------------------------------------


def spike_frames() -> list:  # type: ignore[type-arg]
    return chain(run(1200, **BASE), run(1, 14.0, cpu=13.5, gpu=2.0), run(1200, **BASE))


def spike_t() -> float:
    return spike_frames()[1200].t_s


def around_spike(**kw: object) -> list:  # type: ignore[type-arg]
    t = spike_t()
    quiet = steady_timeline(8.0, procs=[proc("MsMpEng.exe", 2.0), proc("game.exe", 180.0)])
    hit = [s for s in quiet if s.start_t_s <= t <= s.t_s][0]
    return [sample(hit.t_s, **kw) if s is hit else s for s in quiet]  # type: ignore[arg-type]


def test_background_jump_is_listed_next_to_the_measured_cpu_side_mechanism() -> None:
    # A correlated process (medium) does not displace a measured mechanism (high).
    frames = spike_frames()
    samples = around_spike(procs=[proc("MsMpEng.exe", 250.0), proc("game.exe", 180.0)])
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.CPU_BOUND
    background = [v for v in result.others if v.cause is Cause.BACKGROUND_PROCESS]
    assert background and background[0].subject == "MsMpEng.exe"
    assert background[0].confidence is Confidence.MEDIUM  # correlation, not proof


def test_background_jump_is_primary_when_the_timing_cannot_say_more() -> None:
    frames = chain(run(1200, 1000 / 300), run(1, 14.0), run(1200, 1000 / 300))  # no timing columns
    samples = around_spike(procs=[proc("MsMpEng.exe", 250.0)])
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.BACKGROUND_PROCESS
    assert result.primary.subject == "MsMpEng.exe"


def test_many_instances_of_one_program_are_summed_on_both_sides() -> None:
    frames = chain(run(1200, 1000 / 300), run(1, 14.0), run(1200, 1000 / 300))
    t = spike_frames()[1200].t_s
    usual = [proc("chrome.exe", 10.0, pid=1000 + i) for i in range(15)]  # 150 % in total
    busy = [proc("chrome.exe", 60.0, pid=1000 + i) for i in range(8)]  # 480 % in total
    samples = [
        sample(s.t_s, procs=busy) if s.start_t_s <= t <= s.t_s else sample(s.t_s, procs=usual)
        for s in steady_timeline(8.0)
    ]
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.BACKGROUND_PROCESS
    assert result.primary.value("process_cpu_pct") == pytest.approx(480.0)


def test_a_burst_in_a_neighbouring_sample_is_not_blamed_for_a_short_spike() -> None:
    # The spike lands 50 ms into the (4.0, 4.25] sample; the burst is in (3.75, 4.0].
    frames = chain(run(1215, **BASE), run(1, 14.0, cpu=13.5, gpu=2.0), run(1200, **BASE))
    samples = [
        sample(s.t_s, procs=[proc("updater.exe", 300.0)]) if abs(s.t_s - 4.0) < 1e-6 else s
        for s in steady_timeline(8.0)
    ]
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert all(v.cause is not Cause.BACKGROUND_PROCESS for v in (result.primary, *result.others))


def test_game_and_measurement_tools_are_never_blamed_as_background() -> None:
    frames = spike_frames()
    samples = around_spike(procs=[proc("game.exe", 400.0), proc("PresentMon-2.6.0-x64.exe", 300.0, pid=99)])
    context = DiagnosisContext(game_process="game.exe", tool_pids=frozenset({99}))
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), context)
    assert all(v.cause is not Cause.BACKGROUND_PROCESS for v in (result.primary, *result.others))


def test_vram_near_full_during_the_event_is_reported() -> None:
    frames = spike_frames()
    samples = around_spike(vram=7950.0)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    vram = [v for v in (result.primary, *result.others) if v.cause is Cause.VRAM_NEAR_FULL]
    assert vram and vram[0].confidence is Confidence.MEDIUM


def test_thermal_clock_drop_on_a_gpu_side_event_is_high_confidence() -> None:
    frames = chain(run(1200, **BASE), run(1, 12.0, cpu=2.3, gpu=11.5), run(1200, **BASE))
    samples = around_spike(clock=1800.0, util=99.0, reasons=0x40)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.GPU_CLOCK_DROP
    assert result.primary.confidence is Confidence.HIGH


def test_idle_clock_reason_with_an_idle_gpu_is_not_a_clock_drop() -> None:
    frames = spike_frames()
    samples = around_spike(clock=600.0, util=5.0, reasons=0x1)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert all(v.cause is not Cause.GPU_CLOCK_DROP for v in (result.primary, *result.others))


def test_clock_drop_on_a_cpu_side_spike_stays_secondary() -> None:
    frames = spike_frames()
    samples = around_spike(clock=1800.0, util=95.0, reasons=0x40)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.CPU_BOUND
    assert any(v.cause is Cause.GPU_CLOCK_DROP for v in result.others)


def test_paging_under_high_commit_is_memory_pressure() -> None:
    frames = spike_frames()
    samples = around_spike(commit=0.96, faults=2500.0, ram_available_mb=600.0)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.MEMORY_PRESSURE
    assert result.primary.confidence is Confidence.HIGH


def test_quiet_sensors_add_no_root_cause() -> None:
    frames = spike_frames()
    samples = around_spike(procs=[proc("MsMpEng.exe", 3.0)])
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is Cause.CPU_BOUND
    assert all(v.cause in {Cause.CPU_BOUND} for v in (result.primary, *result.others))


# --- whole session ------------------------------------------------------------------------


def test_session_diagnosis_counts_primary_causes_and_reports_the_cap() -> None:
    frames = chain(
        run(1200, 1000 / 300, cpu=1.4, gpu=1.6),
        run(1, 12.0, cpu=11.6, gpu=1.6),
        run(1200, 1000 / 300, cpu=1.4, gpu=1.6),
    )
    spikes = detect_spikes(frames)
    result = diagnose_session(frames, spikes, [], None, GAME)
    assert result.frame_cap is not None and abs(result.frame_cap.fps - 300) < 1
    assert result.counts == {Cause.CPU_BOUND: 1}
    assert len(result.diagnoses) == 1


def test_waiting_frames_at_the_capped_rate_are_a_frame_cap() -> None:
    # Capped at 250 FPS (the CPU sleeps ~2 ms per frame) while the player wants 300:
    # every frame is "below target" because of the cap, not because of CPU or GPU.
    from framedoctor.domain.dips import DipConfig

    frames = run(1500, 4.0, cpu=1.5, gpu=1.6, wait=2.5)
    dips = detect_dips(frames, DipConfig(reference_fps=300.0))
    result = diagnose_session(frames, [], dips, None, GAME)
    assert result.frame_cap is not None and abs(result.frame_cap.fps - 250) < 1
    assert [d.primary.cause for d in result.diagnoses] == [Cause.FRAME_CAP]


def test_waiting_without_a_cap_is_unknown_and_says_the_cpu_waited() -> None:
    frames = chain(run(900, **BASE), run(300, 4.0, cpu=1.2, gpu=1.5, wait=2.8), run(900, **BASE))
    result = diagnose_event(frames, only_event(frames), None, GAME)
    assert result.primary.cause is Cause.UNKNOWN
    assert result.primary.value("cpu_wait_ratio") is not None


def test_our_own_sampler_process_is_not_blamed_by_pid() -> None:
    frames = spike_frames()
    samples = around_spike(procs=[proc("python.exe", 300.0, pid=4321)])
    context = DiagnosisContext(game_process="game.exe", tool_pids=frozenset({4321}))
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), context)
    assert all(v.cause is not Cause.BACKGROUND_PROCESS for v in (result.primary, *result.others))


# --- review follow-ups --------------------------------------------------------------------


def gpu_dip_frames() -> list:  # type: ignore[type-arg]
    return chain(run(900, **BASE), run(300, 4.0, cpu=2.2, gpu=3.9), run(900, **BASE))


def test_vram_full_all_session_is_a_weak_hint_not_the_answer() -> None:
    frames = gpu_dip_frames()
    samples = [sample(s.t_s, vram=7950.0, util=99.0) for s in steady_timeline(8.0)]
    context = DiagnosisContext(game_process="game.exe", hags_enabled=False)
    result = diagnose_event(frames, only_event(frames), timeline(samples), context)
    assert result.primary.cause is Cause.GPU_BOUND
    vram = [v for v in result.others if v.cause is Cause.VRAM_NEAR_FULL]
    assert vram and vram[0].confidence is Confidence.LOW


def test_vram_filling_up_only_during_the_event_is_medium() -> None:
    frames = spike_frames()
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(around_spike(vram=7950.0)), GAME)
    vram = [v for v in (result.primary, *result.others) if v.cause is Cause.VRAM_NEAR_FULL]
    assert vram and vram[0].confidence is Confidence.MEDIUM


def test_hitch_on_a_vsynced_frame_is_still_attributed_to_the_cpu() -> None:
    # 100 ms is almost exactly 6 refreshes at 60 Hz, but the CPU work grew by 90 ms.
    base = run(600, 1000 / 60, cpu=6.0, gpu=7.0, sync=1)
    frames = chain(base, run(1, 100.05, cpu=96.0, gpu=7.0, sync=1), run(600, 1000 / 60, cpu=6.0, gpu=7.0, sync=1))
    context = DiagnosisContext(game_process="game.exe", refresh_hz=60)
    result = diagnose_event(frames, only_event(frames, "spike"), None, context)
    assert result.primary.cause is Cause.CPU_BOUND
    assert result.primary.value("refresh_multiple") == 6.0


def test_spike_extra_time_is_measured_against_the_local_baseline() -> None:
    # The session median is 20 ms, but the spike sits in a 5 ms stretch.
    frames = chain(run(2000, 20.0, cpu=19.0, gpu=5.0), run(800, 5.0, cpu=4.0, gpu=2.0),
                   run(1, 12.0, cpu=11.0, gpu=2.0), run(800, 5.0, cpu=4.0, gpu=2.0))
    result = diagnose_event(frames, only_event(frames, "spike"), None, GAME)
    assert result.primary.cause is Cause.CPU_BOUND


def test_when_both_sides_grew_the_larger_growth_wins() -> None:
    frames = chain(run(600, **BASE), run(1, 33.0, cpu=31.0, gpu=21.0), run(600, **BASE))
    result = diagnose_event(frames, only_event(frames, "spike"), None, GAME)
    assert result.primary.cause is Cause.CPU_BOUND


def test_sync_interval_without_refresh_rate_frames_is_not_a_vsync_cap() -> None:
    from framedoctor.domain.diagnosis import detect_frame_cap

    frames = run(700, 1000 / 45, cpu=8.0, gpu=21.0, sync=1)  # V-Sync on, but GPU-limited at 45 FPS
    cap = detect_frame_cap(frames, refresh_hz=60)
    assert cap is None or abs(cap.fps - 60) > 5


def test_power_limit_alone_keeps_a_clock_drop_at_medium() -> None:
    frames = chain(run(1200, **BASE), run(1, 12.0, cpu=2.3, gpu=11.5), run(1200, **BASE))
    samples = around_spike(clock=1800.0, util=99.0, reasons=0x4)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    drop = [v for v in (result.primary, *result.others) if v.cause is Cause.GPU_CLOCK_DROP]
    assert drop and drop[0].confidence is Confidence.MEDIUM


def test_clock_drop_does_not_explain_an_event_without_gpu_side_timing() -> None:
    frames = chain(run(1200, 1000 / 300), run(1, 14.0), run(1200, 1000 / 300))  # no timing columns
    samples = around_spike(clock=1800.0, util=99.0, reasons=0x40)
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    assert result.primary.cause is not Cause.GPU_CLOCK_DROP


def test_paging_alone_is_only_a_low_confidence_memory_hint() -> None:
    frames = spike_frames()
    samples = around_spike(faults=2500.0)  # file-backed page-ins while loading, plenty of RAM
    result = diagnose_event(frames, only_event(frames, "spike"), timeline(samples), GAME)
    memory = [v for v in (result.primary, *result.others) if v.cause is Cause.MEMORY_PRESSURE]
    assert memory and memory[0].confidence is Confidence.LOW
    assert result.primary.cause is Cause.CPU_BOUND


def test_waiting_evidence_is_marked_only_when_the_wait_explains_the_spike() -> None:
    frames = chain(run(600, **BASE), run(1, 12.0, cpu=2.2, gpu=2.0, wait=9.8), run(600, **BASE))
    waited = diagnose_event(frames, only_event(frames, "spike"), None, GAME).primary
    assert waited.value("cpu_waited") == "yes"
    frames = chain(run(600, **BASE), run(1, 12.0, cpu=2.6, gpu=2.4, wait=1.0), run(600, **BASE))
    unclear = diagnose_event(frames, only_event(frames, "spike"), None, GAME).primary
    assert unclear.cause is Cause.UNKNOWN and unclear.value("cpu_waited") is None

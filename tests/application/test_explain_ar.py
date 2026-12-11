from __future__ import annotations

import re

import pytest

from framedoctor.application.explain_ar import CONFIDENCE_AR, explain
from framedoctor.domain.diagnosis import Cause, Caveat, Confidence, Evidence, EventWindow, Verdict

ARABIC = re.compile("[\u0600-\u06ff]")
SPIKE = EventWindow("spike", 10, 10, 1.0, 1.012)
DIP = EventWindow("dip", 10, 400, 1.0, 2.3)

EXAMPLES = {
    Cause.FRAME_CAP: Verdict(Cause.FRAME_CAP, Confidence.HIGH, (Evidence("refresh_multiple", 2.0), Evidence("refresh_hz", 300.0))),
    Cause.CPU_BOUND: Verdict(Cause.CPU_BOUND, Confidence.HIGH, (Evidence("cpu_busy_ratio", 0.96), Evidence("gpu_busy_ratio", 0.48), Evidence("max_core_pct", 100.0))),
    Cause.GPU_BOUND: Verdict(Cause.GPU_BOUND, Confidence.MEDIUM, (Evidence("gpu_busy_ratio", 0.93), Evidence("nvml_gpu_util_pct", 98.0)), caveats=(Caveat.HAGS_INFLATES_GPU_BUSY,)),
    Cause.VRAM_NEAR_FULL: Verdict(Cause.VRAM_NEAR_FULL, Confidence.MEDIUM, (Evidence("vram_used_mb", 7950.0), Evidence("vram_total_mb", 8188.0), Evidence("vram_used_fraction", 0.971))),
    Cause.GPU_CLOCK_DROP: Verdict(Cause.GPU_CLOCK_DROP, Confidence.HIGH, (Evidence("graphics_clock_mhz", 1800.0), Evidence("baseline_clock_mhz", 2700.0), Evidence("throttle_reasons", "thermal (hardware)"))),
    Cause.BACKGROUND_PROCESS: Verdict(Cause.BACKGROUND_PROCESS, Confidence.MEDIUM, (Evidence("process_cpu_pct", 250.0), Evidence("process_baseline_cpu_pct", 2.0)), subject="MsMpEng.exe", caveats=(Caveat.CORRELATION_ONLY,)),
    Cause.MEMORY_PRESSURE: Verdict(Cause.MEMORY_PRESSURE, Confidence.HIGH, (Evidence("commit_fraction", 0.96), Evidence("ram_available_mb", 600.0), Evidence("hard_faults_per_s", 2500.0))),
    Cause.UNKNOWN: Verdict(Cause.UNKNOWN, Confidence.LOW, (Evidence("cpu_wait_growth_ms", 8.7),)),
}


def test_every_cause_has_an_example() -> None:
    assert set(EXAMPLES) == set(Cause)


@pytest.mark.parametrize("cause", list(Cause))
@pytest.mark.parametrize("event", [SPIKE, DIP])
def test_every_verdict_gets_arabic_title_explanation_and_fix(cause: Cause, event: EventWindow) -> None:
    text = explain(EXAMPLES[cause], event)
    for part in (text.title, text.explanation, text.fix, text.confidence):
        assert part.strip() and ARABIC.search(part), (cause, part)


def test_numbers_from_the_evidence_appear_in_the_explanation() -> None:
    text = explain(EXAMPLES[Cause.BACKGROUND_PROCESS], SPIKE)
    assert "MsMpEng.exe" in text.explanation and "250" in text.explanation and "MsMpEng.exe" in text.fix
    assert "7950" in explain(EXAMPLES[Cause.VRAM_NEAR_FULL], SPIKE).explanation
    assert "1800" in explain(EXAMPLES[Cause.GPU_CLOCK_DROP], DIP).explanation
    assert "96%" in explain(EXAMPLES[Cause.CPU_BOUND], DIP).explanation


def test_caveats_are_translated() -> None:
    text = explain(EXAMPLES[Cause.GPU_BOUND], DIP)
    assert len(text.caveats) == 1 and "HAGS" in text.caveats[0] and ARABIC.search(text.caveats[0])
    for caveat in Caveat:
        verdict = Verdict(Cause.UNKNOWN, Confidence.LOW, caveats=(caveat,))
        assert ARABIC.search(explain(verdict, SPIKE).caveats[0])


def test_confidence_labels() -> None:
    assert set(CONFIDENCE_AR) == set(Confidence)


FORBIDDEN_IN_FIXES = [
    "Game Mode", "وضع الألعاب", "خطة الطاقة", "Power plan", "HAGS", "Memory Integrity", "HVCI",
    "720p", "1080p",
]


@pytest.mark.parametrize("cause", list(Cause))
def test_fixes_never_repeat_done_items_or_suggest_lower_resolution(cause: Cause) -> None:
    for event in (SPIKE, DIP):
        fix = explain(EXAMPLES[cause], event).fix
        for word in FORBIDDEN_IN_FIXES:
            assert word not in fix, (cause, word)


def test_gpu_fix_uses_upscaling_not_lower_resolution() -> None:
    fix = explain(EXAMPLES[Cause.GPU_BOUND], DIP).fix
    assert "DLSS" in fix


@pytest.mark.parametrize("name", ["vgc.exe", "EasyAntiCheat_EOS.exe", "MsMpEng.exe", "dwm.exe", "System", "svchost.exe"])
def test_protection_and_system_processes_are_never_to_be_closed(name: str) -> None:
    verdict = Verdict(Cause.BACKGROUND_PROCESS, Confidence.MEDIUM,
                      (Evidence("process_cpu_pct", 250.0), Evidence("process_baseline_cpu_pct", 2.0)), subject=name)
    fix = explain(verdict, SPIKE).fix
    assert f"أغلق {name}" not in fix
    assert "لا تُغلق" in fix


def test_ordinary_programs_may_be_closed_and_faults_are_not_called_the_cause() -> None:
    verdict = Verdict(Cause.BACKGROUND_PROCESS, Confidence.MEDIUM,
                      (Evidence("process_cpu_pct", 250.0), Evidence("process_baseline_cpu_pct", 2.0),
                       Evidence("process_hard_faults_per_s", 900.0)), subject="OneDrive.exe")
    text = explain(verdict, SPIKE)
    assert "أغلق OneDrive.exe" in text.fix
    assert "سبّبت" not in text.explanation


def test_memory_text_claims_paging_only_with_paging_evidence() -> None:
    without = Verdict(Cause.MEMORY_PRESSURE, Confidence.LOW,
                      (Evidence("commit_fraction", 0.93), Evidence("ram_available_mb", 4000.0), Evidence("hard_faults_per_s", 4.0)))
    with_paging = Verdict(Cause.MEMORY_PRESSURE, Confidence.HIGH,
                          (Evidence("commit_fraction", 0.96), Evidence("ram_available_mb", 600.0),
                           Evidence("hard_faults_per_s", 2500.0), Evidence("paging", "yes")))
    assert "ملف الترحيل على القرص" not in explain(without, SPIKE).explanation
    assert "القرص" in explain(with_paging, SPIKE).explanation


def test_unknown_says_the_game_waited_only_when_the_evidence_says_so() -> None:
    plain = Verdict(Cause.UNKNOWN, Confidence.LOW, (Evidence("cpu_wait_growth_ms", 0.2),))
    waited = Verdict(Cause.UNKNOWN, Confidence.LOW, (Evidence("cpu_wait_growth_ms", 8.7), Evidence("cpu_waited", "yes")))
    assert "تنتظر" not in explain(plain, SPIKE).explanation
    assert "تنتظر" in explain(waited, SPIKE).explanation


def test_cpu_fix_does_not_sell_reflex_as_a_frame_rate_fix() -> None:
    fix = explain(EXAMPLES[Cause.CPU_BOUND], DIP).fix
    assert "Reflex (On)" not in fix


def test_gpu_threshold_in_the_text_comes_from_the_evidence() -> None:
    verdict = Verdict(Cause.GPU_BOUND, Confidence.HIGH,
                      (Evidence("gpu_busy_ratio", 0.9), Evidence("gpu_bound_threshold", 0.85)))
    assert "85%" in explain(verdict, DIP).explanation


@pytest.mark.parametrize("name", ["explorer.exe", "sihost.exe", "RuntimeBroker.exe"])
def test_windows_shell_programs_are_never_to_be_closed(name: str) -> None:
    verdict = Verdict(Cause.BACKGROUND_PROCESS, Confidence.MEDIUM,
                      (Evidence("process_cpu_pct", 250.0), Evidence("process_baseline_cpu_pct", 2.0)), subject=name)
    assert "عملية نظام أو حماية" in explain(verdict, SPIKE).fix


@pytest.mark.parametrize("name", ["SystemInformer.exe", "DwmCapture.exe"])
def test_a_program_that_only_starts_with_a_short_protected_word_may_be_closed(name: str) -> None:
    verdict = Verdict(Cause.BACKGROUND_PROCESS, Confidence.MEDIUM,
                      (Evidence("process_cpu_pct", 250.0), Evidence("process_baseline_cpu_pct", 2.0)), subject=name)
    assert "عملية نظام أو حماية" not in explain(verdict, SPIKE).fix

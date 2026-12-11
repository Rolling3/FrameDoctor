from __future__ import annotations

import re

from framedoctor.domain.system import (
    AdapterFact,
    CheckStatus,
    DisplayFact,
    PageFileFact,
    SystemFacts,
    evaluate_system,
)

ARABIC = re.compile("[\u0600-\u06ff]")
APEX_FILES = {
    "videoconfig": r"C:\Users\someone\Saved Games\Respawn\Apex\local\videoconfig.txt",
}
COD_FILES = {"options": r"C:\Users\someone\Documents\Call of Duty\players\options.4.cod25.cst"}
PROTECTED = (r"C:\Users\someone\Documents", r"C:\Users\someone\Pictures")


def facts(**overrides: object) -> SystemFacts:
    base: dict[str, object] = dict(
        capture_permission=True,
        hags_effective=False,
        hags_registry_mode=1,
        game_mode_enabled=True,
        power_scheme_name="High performance",
        cfa_mode=1,
        cfa_protected_paths=PROTECTED,
        adapters=(
            AdapterFact("NVIDIA GeForce RTX 4060 Ti", "PCI\\VEN_10DE&DEV_2803", "OK", virtual=False),
            AdapterFact("Parsec Virtual Display Adapter", "ROOT\\DISPLAY\\0000", "OK", virtual=True),
        ),
        displays=(
            DisplayFact("\\\\.\\DISPLAY1", "NVIDIA GeForce RTX 4060 Ti", 2560, 1440, 300, True),
            DisplayFact("\\\\.\\DISPLAY2", "NVIDIA GeForce RTX 4060 Ti", 1920, 1080, 59, False),
        ),
        gpu_preferences={r"D:\Games\Apex Legends\r5apex.exe": 2},
        page_file_automatic=False,
        page_files=(PageFileFact("C:\\pagefile.sys", 4968, 49152),),
        commit_limit_mb=37549.0,
        commit_peak_mb=35825.0,
        ram_total_mb=32768.0,
        windowed_optimizations=True,
    )
    base.update(overrides)
    return SystemFacts(**base)  # type: ignore[arg-type]


def by_id(checks):  # type: ignore[no-untyped-def]
    return {c.check_id: c for c in checks}


def test_every_check_has_status_summary_and_arabic_advice() -> None:
    for check in evaluate_system(facts(), APEX_FILES):
        assert check.summary.strip()
        assert ARABIC.search(check.advice_ar), check.check_id


def test_cfa_on_with_apex_files_outside_protected_folders_does_not_block() -> None:
    check = by_id(evaluate_system(facts(), APEX_FILES))["cfa"]
    assert check.status is CheckStatus.INFO
    assert "not blocked" in check.summary


def test_cfa_on_with_files_under_documents_is_a_warning() -> None:
    check = by_id(evaluate_system(facts(), COD_FILES))["cfa"]
    assert check.status is CheckStatus.WARN
    assert "options" in check.summary


def test_cfa_audit_mode_never_blocks() -> None:
    check = by_id(evaluate_system(facts(cfa_mode=2), COD_FILES))["cfa"]
    assert check.status is CheckStatus.INFO


def test_hags_reports_the_effective_state_and_a_pending_restart() -> None:
    off = by_id(evaluate_system(facts(), APEX_FILES))["hags"]
    assert off.status is CheckStatus.INFO and "off" in off.summary
    pending = by_id(evaluate_system(facts(hags_registry_mode=2, hags_effective=False), APEX_FILES))["hags"]
    assert pending.status is CheckStatus.WARN and "registry requests" in pending.summary


def test_virtual_adapter_without_a_display_is_only_info_when_games_prefer_the_real_gpu() -> None:
    check = by_id(evaluate_system(facts(), APEX_FILES))["virtual_adapters"]
    assert check.status is CheckStatus.INFO
    assert "Parsec" in check.summary


def test_missing_gpu_preference_with_a_virtual_adapter_is_a_warning() -> None:
    checks = by_id(evaluate_system(facts(gpu_preferences={r"D:\Games\Apex Legends\r5apex.exe": None}), APEX_FILES))
    assert checks["gpu_preference"].status is CheckStatus.WARN


def test_small_fixed_page_file_with_a_high_commit_peak_is_a_warning() -> None:
    check = by_id(evaluate_system(facts(), APEX_FILES))["page_file"]
    assert check.status is CheckStatus.WARN
    assert "95%" in check.summary  # 35825 of 37549 MB


def test_system_managed_page_file_with_headroom_is_ok() -> None:
    check = by_id(evaluate_system(facts(page_file_automatic=True, commit_peak_mb=20000.0), APEX_FILES))["page_file"]
    assert check.status is CheckStatus.OK


def test_a_commit_peak_above_todays_limit_is_told_as_the_page_file_growing() -> None:
    """The peak was recorded while the page file was larger; nothing commits more than its limit."""
    check = by_id(evaluate_system(facts(commit_limit_mb=16000.0, commit_peak_mb=18240.0), APEX_FILES))["page_file"]
    percents = [int(n) for n in re.findall(r"(\d+)%", check.summary + check.advice_ar)]
    assert check.status is CheckStatus.WARN and percents and max(percents) == 100
    assert "had to grow" in check.summary


def test_a_commit_charge_that_cannot_be_real_is_unknown() -> None:
    for limit, peak in ((0.0, 9000.0), (-4096.0, 9000.0), (float("nan"), 9000.0), (float("inf"), 9000.0),
                        (37549.0, None), (37549.0, float("nan"))):
        check = by_id(evaluate_system(facts(commit_limit_mb=limit, commit_peak_mb=peak), APEX_FILES))["page_file"]
        assert check.status is CheckStatus.UNKNOWN, (limit, peak, check.summary)


def test_adapter_checks_claim_only_what_the_adapter_facts_show() -> None:
    virtual = AdapterFact("Display", "ROOT\\DISPLAY\\0001", "OK", True)
    real = AdapterFact("AMD Radeon Display Engine", "PCI\\VEN_1002&DEV_1", "OK", False)
    main = DisplayFact("\\\\.\\DISPLAY1", "AMD Radeon Display Engine", 1920, 1080, 144, True)
    checks = by_id(evaluate_system(facts(adapters=(real, virtual), displays=(main,)), APEX_FILES))
    assert checks["virtual_adapters"].status is CheckStatus.INFO  # present, but only the real GPU drives a display
    game = {r"D:\Games\Apex Legends\r5apex.exe": None}
    unread = by_id(evaluate_system(facts(gpu_preferences=game, adapters=(), adapters_known=False), APEX_FILES))
    assert unread["gpu_preference"].status is CheckStatus.INFO
    plain = by_id(evaluate_system(facts(gpu_preferences=game, adapters=(real,)), APEX_FILES))["gpu_preference"]
    assert plain.status is CheckStatus.INFO and "افتراضية" not in plain.advice_ar


def test_values_that_were_not_read_are_never_printed() -> None:
    hags = by_id(evaluate_system(facts(hags_registry_mode=None), APEX_FILES))["hags"]
    assert "None" not in hags.summary and "not read" in hags.summary
    power = by_id(evaluate_system(facts(power_scheme_name="  "), APEX_FILES))["power_plan"]
    assert power.status is CheckStatus.UNKNOWN
    shown = [DisplayFact("\\\\.\\DISPLAY1", "GPU", 1920, 1080, hz, True) for hz in (0, 1)]
    shown.append(DisplayFact("\\\\.\\DISPLAY2", "GPU", 0, 0, 60, False))
    displays = by_id(evaluate_system(facts(displays=tuple(shown)), APEX_FILES))["displays"].summary
    assert "@0Hz" not in displays and "@1Hz" not in displays and "0x0" not in displays
    assert "1920x1080 on GPU (primary)" in displays and "size not reported@60Hz" in displays


def test_a_page_file_size_that_was_not_read_is_left_out_of_the_text() -> None:
    odd = PageFileFact("D:\\pagefile.sys", True, 4096.5)  # type: ignore[arg-type]
    files = (PageFileFact("C:\\pagefile.sys", None, 8192), odd)
    check = by_id(evaluate_system(facts(page_files=files), APEX_FILES))["page_file"]
    assert "None" not in check.summary and "True" not in check.summary and "up to 8192 MB" in check.summary


def test_missing_capture_permission_gives_the_exact_command() -> None:
    check = by_id(evaluate_system(facts(capture_permission=False), APEX_FILES))["capture_permission"]
    assert check.status is CheckStatus.WARN
    assert "Add-LocalGroupMember -SID S-1-5-32-559" in check.advice_ar


def test_unknown_facts_are_reported_as_unknown_not_guessed() -> None:
    checks = by_id(evaluate_system(facts(game_mode_enabled=None, cfa_mode=None, hags_effective=None), APEX_FILES))
    assert checks["game_mode"].status is CheckStatus.UNKNOWN
    assert checks["cfa"].status is CheckStatus.UNKNOWN
    assert checks["hags"].status is CheckStatus.UNKNOWN



def test_a_virtual_adapter_with_unread_displays_is_not_called_idle() -> None:
    virtual = AdapterFact("Parsec Virtual Display Adapter", "ROOT\\DISPLAY\\0000", "OK", True)
    check = by_id(evaluate_system(facts(adapters=(virtual,), displays=()), APEX_FILES))["virtual_adapters"]
    assert check.status is CheckStatus.UNKNOWN and "drives no display" not in check.summary


def test_a_fixed_page_file_that_cannot_grow_is_never_said_to_grow() -> None:
    fixed = (PageFileFact("C:\\pagefile.sys", 16000, 16000),)
    for limit, peak in ((16000.0, 20000.0), (20000.0, 19000.0)):
        check = by_id(evaluate_system(facts(page_files=fixed, commit_limit_mb=limit, commit_peak_mb=peak),
                                      APEX_FILES))["page_file"]
        assert check.status is CheckStatus.WARN and "grow" not in check.summary
        assert "يتوسع أثناء اللعب" not in check.advice_ar and "ثابت الحجم" in check.advice_ar

"""The window's text and decisions, without a window: what each row shows,
when applying is allowed, and how results and errors are worded."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from framedoctor.application.apply_ports import ApplyResult, ChangeRecord, VerifyCheck, VerifyResult
from framedoctor.application.errors import (
    BusyError,
    CaptureError,
    CapturePermissionError,
    GameRunningError,
    NoFramesError,
    NothingRecordedError,
    TargetNotRunningError,
    ToolDownloadError,
    ToolIntegrityError,
    ToolMissingError,
)
from framedoctor.application.measure import MeasureResult
from framedoctor.domain.measurements import Measurement
from framedoctor.application.scan import FoundFile, GameFiles, ScanReport
from framedoctor.domain.profiles import APEX, THE_FINALS, CompareStatus, compare_settings, proposed_changes
from framedoctor.domain.system import CheckStatus, SystemCheck
from framedoctor.presentation import gui_model
from framedoctor.presentation.i18n import EN, tr

VIDEO = {"setting.csm_coverage": "1", "setting.mat_vsync_mode": "0", "setting.particle_cpu_level": "2"}


def report(values: dict[str, dict[str, str]] | None = None, running: tuple[str, ...] = (),
           checks: tuple[SystemCheck, ...] = ()) -> ScanReport:
    values = {"videoconfig": dict(VIDEO), "settings_cfg": {"gfx_nvnUseLowLatency": "1"}} if values is None else values
    comparisons = tuple(compare_settings(APEX, values))
    files = tuple(FoundFile(f, Path(f), f, True, v) for f, v in values.items())
    return ScanReport(APEX, GameFiles(files, running=running), comparisons, tuple(proposed_changes(comparisons)),
                      checks)


def test_every_game_profile_is_offered_by_its_name() -> None:
    choices = gui_model.game_choices()
    assert ("apex", "Apex Legends") in choices and ("thefinals", "THE FINALS") in choices
    assert ("robrun", "ROB RUN") in choices
    assert [name for _, name in choices] == sorted((name for _, name in choices), key=str.casefold)


def test_rows_show_the_menu_label_values_and_an_arabic_status() -> None:
    rows = gui_model.rows(report())
    by_label = {r.label: r for r in rows}
    assert len(rows) == len(APEX.recommendations)
    changing = [r for r in rows if r.tag == "change"]
    assert changing and all(r.status == "سيتغيّر" for r in changing)
    assert all(r.reason for r in rows)  # the Arabic reason is shown for the selected row
    shadow = next(r for r in rows if r.key == "setting.csm_coverage")
    assert by_label[shadow.label].current == "1"


@pytest.mark.parametrize(
    ("status", "tag"),
    [(CompareStatus.MATCHES, "ok"), (CompareStatus.DIFFERS, "change"), (CompareStatus.MISSING, "warn"),
     (CompareStatus.FILE_NOT_FOUND, "warn"), (CompareStatus.UNEXPECTED_VALUE, "warn")],
)
def test_every_comparison_status_has_a_label_and_a_colour(status: CompareStatus, tag: str) -> None:
    text, found = gui_model.STATUS[status]
    assert text and found == tag


def test_a_setting_the_menu_cannot_produce_is_never_shown_as_a_change() -> None:
    rec = next(r for r in APEX.recommendations if not r.menu_producible)
    values = {"videoconfig": dict(VIDEO), "settings_cfg": {"gfx_nvnUseLowLatency": "1"}, rec.file: {rec.key: "999"}}
    row = next(r for r in gui_model.rows(report(values)) if r.key == rec.key)
    assert row.tag != "change"


def test_applying_is_blocked_while_the_game_or_its_launcher_runs() -> None:
    assert gui_model.apply_blocker(report(running=("steam.exe",))) == (
        "أغلق steam.exe أولًا: لا يُكتب أي إعداد واللعبة أو مشغّلها يعمل."
    )
    assert gui_model.apply_blocker(report()) is None


def test_nothing_to_apply_is_said_plainly() -> None:
    values: dict[str, dict[str, str]] = {}
    for c in report().comparisons:  # every file found, every setting at its recommendation
        values.setdefault(c.recommendation.file, {})[c.recommendation.key] = c.recommendation.recommended
    values["videoconfig"] = {**VIDEO, **values["videoconfig"]}
    matched = report(values)
    assert gui_model.plan(matched) == []
    assert gui_model.summary(matched) == "كل الإعدادات المقترحة مضبوطة؛ لا يوجد ما يُطبَّق."
    assert gui_model.apply_blocker(matched) == "لا يوجد ما يُطبَّق."


def test_nothing_to_apply_never_says_every_setting_matches_when_nothing_was_read() -> None:
    from framedoctor.domain.profiles import GameProfile

    unread = ScanReport(APEX, GameFiles(()), tuple(compare_settings(APEX, {})), (), ())
    assert gui_model.summary(unread) == tr("summary.files_missing")
    video = {c.recommendation.key: c.recommendation.recommended for c in report().comparisons
             if c.recommendation.file == "videoconfig"}
    part = report({"videoconfig": {**VIDEO, **video}})  # settings.cfg was not found
    assert gui_model.plan(part) == [] and gui_model.summary(part) == tr("summary.some_missing")
    no_files = GameProfile("x", "X", (), (), "", "", (), ())
    assert gui_model.summary(ScanReport(no_files, GameFiles(()), (), (), ())) == tr("summary.no_files")
    for text in (tr("summary.files_missing"), tr("summary.some_missing"), tr("summary.no_files")):
        assert "مضبوطة" not in text


def test_nothing_to_apply_says_the_settings_match_only_when_every_one_does() -> None:
    from dataclasses import replace

    from framedoctor.domain.profiles.model import CompareStatus

    scanned = report()
    matched = replace(scanned, proposed=(), comparisons=tuple(replace(c, status=CompareStatus.MATCHES)
                                                              for c in scanned.comparisons))
    assert gui_model.plan(matched) == [] and gui_model.summary(matched) == tr("summary.none")
    for status in (CompareStatus.UNEXPECTED_VALUE, CompareStatus.MISSING):
        odd = replace(matched, comparisons=(replace(matched.comparisons[0], status=status), *matched.comparisons[1:]))
        assert gui_model.plan(odd) == [] and gui_model.summary(odd, EN) == tr("summary.nothing_writable", EN)
    assert "مضبوطة" not in tr("summary.nothing_writable") and "مضبوطة" not in tr("summary.nothing_files")
    from framedoctor.presentation.scan_view import render_scan

    assert "already match the profile" in render_scan(matched)
    assert "already match" not in render_scan(odd) and "none that FrameDoctor can write" in render_scan(odd)


def test_the_plan_is_the_same_as_the_command_lines() -> None:
    from framedoctor.domain.tweaks import build_tweaks

    scanned = report()
    assert gui_model.plan(scanned) == build_tweaks(APEX, scanned.comparisons)
    assert gui_model.summary(scanned) == f"{len(gui_model.plan(scanned))} تغيير مقترح."


def test_the_confirmation_lists_every_change_and_the_safety_rules() -> None:
    scanned = report()
    text = gui_model.confirmation(APEX, gui_model.plan(scanned))
    for tweak in gui_model.plan(scanned):
        assert f"{tweak.menu_label}: {tweak.expected} ← {tweak.value}" in text
    assert tr("confirm.log") in text and APEX.anti_cheat in text
    assert "نسخة احتياطية" not in text and "استرجاع" not in text  # no copies are kept and nothing is rolled back
    assert tr("confirm.then_play") not in text


def test_the_confirmation_says_the_game_starts_after_applying_only_when_it_does() -> None:
    plan = gui_model.plan(report())
    assert tr("confirm.then_play") in gui_model.confirmation(APEX, plan, then_play=True)
    assert tr("confirm.then_play", "en") in gui_model.confirmation(APEX, plan, "en", then_play=True)
    assert tr("confirm.then_play") not in gui_model.confirmation(APEX, plan)


def test_only_warnings_from_the_system_checks_are_listed() -> None:
    checks = (SystemCheck("hags", CheckStatus.INFO, "HAGS is off", "معلومة"),
              SystemCheck("gpu", CheckStatus.WARN, "no GPU preference", "اضبط تفضيل كرت الشاشة"))
    assert gui_model.warnings(report(checks=checks)) == ["اضبط تفضيل كرت الشاشة"]


def record(**changes: object) -> ChangeRecord:
    base = ChangeRecord(change_id="20260102T030405-videoconfig", game_id="apex", file_id="videoconfig",
                        base="saved_games", relative="x", original_sha256="a" * 64, tweaks=(), created_at="t",
                        state="applied", applied_sha256="b" * 64)
    return replace(base, **changes)  # type: ignore[arg-type]


def test_results_are_worded_for_each_action() -> None:
    applied = gui_model.applied_text(ApplyResult(records=(record(),)))
    assert "videoconfig" in applied and "تحقق" in applied
    assert "20260102T030405" not in applied and "نسخة" not in applied  # the file is named, not an id or a copy
    assert gui_model.applied_text(ApplyResult(records=(record(), record(file_id="settings_cfg"))), "en").splitlines()[
        :3] == ["Applied:", "• videoconfig", "• settings_cfg"]
    checks = (VerifyCheck("videoconfig", "setting.csm_coverage", "0", "1", "0", "kept"),
              VerifyCheck("videoconfig", "setting.mat_vsync_mode", "0", "1", "1", "reverted"))
    verified = gui_model.verified_text(VerifyResult(checks=checks, file_changed_since_apply=True))
    assert "باقٍ" in verified and "رجع" in verified


@pytest.mark.parametrize(
    ("error", "title"),
    [(GameRunningError("close steam.exe first"), "اللعبة أو مشغّلها يعمل"),
     (NothingRecordedError("no change is recorded"), "لا يوجد تغيير مسجّل"),
     (OSError(28, "No space left on device"), "خطأ في القراءة أو الكتابة"),
     (BusyError("another FrameDoctor window is changing it"), "نافذة أخرى تعمل الآن"),
     (CapturePermissionError("access denied"), "لا يوجد إذن للقياس"),
     (TargetNotRunningError("not running"), "اللعبة لا تعمل"),
     (NoFramesError("PresentMon recorded no frames from g.exe"), "لم يُسجَّل أي إطار"),
     (CaptureError("PresentMon exited with code 1"), "تعذّر القياس"),
     (ToolMissingError("not installed"), "أداة القياس"),
     (ToolIntegrityError("hash differs"), "أداة القياس"),
     (ToolDownloadError("offline"), "أداة القياس"),
     (RuntimeError("anything"), "خطأ غير متوقع")],
)
def test_errors_get_an_arabic_title_and_keep_the_detail(error: Exception, title: str) -> None:
    shown_title, detail = gui_model.error_text(error)
    assert shown_title == title and detail


def test_error_detail_never_shows_the_user_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\someone")
    monkeypatch.setenv("USERNAME", "someone")
    _, detail = gui_model.error_text(OSError(13, "Access is denied", r"C:\Users\someone\x.ini"))
    assert "someone" not in detail


def test_the_finals_rows_come_from_its_own_profile() -> None:
    comparisons = tuple(compare_settings(THE_FINALS, {}))
    scanned = ScanReport(THE_FINALS, GameFiles(()), comparisons, (), ())
    rows = gui_model.rows(scanned)
    assert len(rows) == len(THE_FINALS.recommendations) and all(r.tag == "warn" for r in rows)
    assert gui_model.apply_blocker(scanned) == "لا يوجد ما يُطبَّق."


def test_values_from_the_files_cannot_reorder_or_hide_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\someone")
    monkeypatch.setenv("USERNAME", "someone")
    odd = chr(0x202E) + "1" + chr(27) + r"[31m C:\Users\someone\x"
    values = {"videoconfig": {**VIDEO, "setting.csm_coverage": odd}, "settings_cfg": {"gfx_nvnUseLowLatency": "1"}}
    row = next(r for r in gui_model.rows(report(values)) if r.key == "setting.csm_coverage")
    assert chr(0x202E) not in row.current and chr(27) not in row.current and "someone" not in row.current


def test_every_text_exists_in_both_languages() -> None:
    from framedoctor.presentation.i18n import LANGUAGES, TEXT

    for key, texts in TEXT.items():
        assert set(texts) == set(LANGUAGES) and all(t.strip() for t in texts.values()), key
        fields = [set(re.findall(r"{(\w+)}", t)) for t in texts.values()]
        assert all(f == fields[0] for f in fields), key  # both languages fill the same blanks


def test_english_texts_come_from_the_english_fields() -> None:
    scanned = report()
    rows = gui_model.rows(scanned, "en")
    by_key = {r.key: r for r in rows}
    assert by_key["setting.mat_vsync_mode"].reason.startswith("V-Sync ties")
    assert gui_model.summary(scanned, "en").endswith("proposed change(s).")
    text = gui_model.confirmation(APEX, gui_model.plan(scanned), "en")
    assert " → " in text and tr("confirm.log", "en") in text and "←" not in text and "backed up" not in text
    title, _ = gui_model.error_text(OSError(28, "No space left on device"), "en")
    assert title == "Read or write error"


def test_installed_games_are_listed_first() -> None:
    choices = gui_model.game_choices({"robrun": True, "apex": False})
    assert choices[0] == ("robrun", "ROB RUN")
    assert gui_model.game_label("apex", "Apex Legends", {"apex": False}, "en") == "Apex Legends (not installed)"
    assert gui_model.game_label("apex", "Apex Legends", None) == "Apex Legends"


def test_the_machine_line_leaves_out_what_is_unknown() -> None:
    from framedoctor.domain.hardware import NVIDIA, UNKNOWN, Hardware

    full = Hardware("NVIDIA GeForce RTX 4060 Ti", NVIDIA, 8188, 2560, 1440, 300)
    assert gui_model.machine_line(full, "en") == "This PC: NVIDIA GeForce RTX 4060 Ti · 8 GB · 2560×1440 @ 300 Hz"
    assert gui_model.machine_line(UNKNOWN, "en") == "This PC: GPU not identified"
    odd = Hardware(gpu_name="GPU" + chr(27) + "[2J")
    assert chr(27) not in gui_model.machine_line(odd)


@pytest.mark.parametrize(("vram_mb", "shown"), [(512, "512 MB"), (128, "128 MB"), (1024, "1 GB"), (8188, "8 GB")])
def test_a_small_video_memory_is_shown_in_megabytes_not_as_zero_gigabytes(vram_mb: int, shown: str) -> None:
    from framedoctor.domain.hardware import Hardware

    line = gui_model.machine_line(Hardware(gpu_name="Integrated GPU", vram_mb=vram_mb), "en")
    assert line == f"This PC: Integrated GPU · {shown}"


def test_a_value_the_game_leaves_out_is_shown_as_not_in_the_file() -> None:
    from framedoctor.domain.profiles import ROB_RUN

    comparisons = tuple(compare_settings(ROB_RUN, {"settings": {}}))
    scanned = ScanReport(ROB_RUN, GameFiles(()), comparisons, (), ())
    vsync = next(r for r in gui_model.rows(scanned, "en") if r.key == "vsync_setting")
    assert vsync.current == "0 (not in the file)" and vsync.tag == "ok"


@pytest.mark.parametrize("ch", ["\u202e", "\x1b", "\x9b", "\u2066"])
def test_ids_and_keys_read_back_from_a_change_record_are_shown_filtered(ch: str) -> None:
    check = VerifyCheck(f"file{ch}", f"setting.a{ch}b", "0", "1", f"0{ch}", "kept")
    shown = gui_model.verified_text(VerifyResult(checks=(check,), file_changed_since_apply=False))
    hostile = replace(record(), change_id=f"id{ch}1", file_id=f"file{ch}")
    shown += gui_model.applied_text(ApplyResult(records=(hostile,)), "en")
    assert ch not in shown and "setting.a" in shown


def test_running_executable_names_are_shown_filtered() -> None:
    blocker = gui_model.apply_blocker(report(running=("game\u202eexe.exe",)), "en")
    assert blocker is not None and "\u202e" not in blocker and "game" in blocker


@pytest.mark.parametrize("ch", ["\u202e", "\x1b", "\u2066"])
def test_names_windows_reports_are_shown_filtered_in_the_notes(ch: str) -> None:
    from framedoctor.domain.system import AdapterFact, DisplayFact, SystemFacts, evaluate_system

    name = f"Virtual{ch}Display"
    facts = SystemFacts(adapters=(AdapterFact(name, "ROOT\\DISPLAY\\0000", "OK", virtual=True),),
                        displays=(DisplayFact("\\\\.\\DISPLAY1", name, 1920, 1080, 60, True),))
    report = ScanReport(APEX, GameFiles(()), (), (), tuple(evaluate_system(facts, {})))
    shown = gui_model.warnings(report, "en") + gui_model.warnings(report, "ar")
    assert shown and all(ch not in note for note in shown)
    assert any("Virtual" in note for note in shown)



@pytest.mark.parametrize("ch", ["\n", "\t", "\u2028", "\u200b", "\ufeff"])
def test_names_and_values_shown_on_one_line_stay_on_one_line(ch: str) -> None:
    from framedoctor.domain.catalog import InstalledGame
    from framedoctor.domain.hardware import Hardware

    name = f"Evil{ch}Name"
    games = {"steam-1": InstalledGame("steam-1", name, "steam", None, engine="unreal")}
    shown = [gui_model.game_label("steam-1", name, {}, "en", games), gui_model.game_label("other", name, {"o": True}),
             gui_model.machine_line(Hardware(gpu_name=name)),
             " ".join(r.current for r in gui_model.rows(report({"videoconfig": {**VIDEO,
                                                                                "setting.csm_coverage": name}})))]
    assert all(ch not in text and "Evil" in text for text in shown), shown


def verify_result(*statuses: str) -> VerifyResult:
    checks = tuple(VerifyCheck("videoconfig", f"setting.k{i}", "0", "1", "1", status)
                   for i, status in enumerate(statuses))
    return VerifyResult(checks=checks, file_changed_since_apply=True)


def test_the_lost_changes_note_counts_values_put_back_or_left_out() -> None:
    note = gui_model.lost_note(verify_result("kept", "reverted", "missing", "changed"), "Apex Legends", "en")
    assert note == ("Apex Legends put 2 of FrameDoctor's changes back to their old values (this usually happens "
                    "after a game update). Press Apply changes to set them again.")
    ar = gui_model.lost_note(verify_result("reverted"), "Apex Legends")
    assert ar is not None and "1" in ar and "Apex Legends" in ar and "تطبيق التغييرات" in ar


def test_there_is_no_lost_changes_note_when_nothing_was_put_back() -> None:
    assert gui_model.lost_note(None, "Apex Legends") is None  # nothing recorded
    assert gui_model.lost_note(verify_result("kept", "kept"), "Apex Legends") is None
    assert gui_model.lost_note(verify_result("changed"), "Apex Legends") is None  # another value: the player's own


@pytest.mark.parametrize("ch", ["\u202e", "\x1b", "\n"])
def test_the_game_name_in_the_lost_changes_note_is_filtered(ch: str) -> None:
    note = gui_model.lost_note(verify_result("reverted"), f"Evil{ch}Game", "en")
    assert note is not None and ch not in note and "Evil" in note


# ---- the result of a measurement ------------------------------------------------------------------


def measurement(avg: float, low: float, seconds: float = 60.0, when: str = "2026-03-10T20:00:00+00:00") -> Measurement:
    return Measurement("apex", when, seconds, avg, low, 1000, "20260310-200000")


def local_date(when: str) -> str:
    from datetime import datetime

    return datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")


def test_the_first_measurement_shows_its_numbers_and_says_to_measure_again() -> None:
    result = MeasureResult(measurement(143.6, 91.4), None, "first", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert text.splitlines()[0] == "Apex Legends: 144 FPS average and 91 FPS 1% low over 60 s."
    assert tr("measure.first", "en") in text and tr("measure.fair", "en") in text
    assert "Difference" not in text and "ended early" not in text


def test_a_comparison_with_the_measurement_before_the_change_shows_signed_percentages() -> None:
    before = measurement(100.0, 50.0, when="2026-03-01T18:30:00+00:00")
    result = MeasureResult(measurement(112.3, 45.0), before, "before_change", ())
    lines = gui_model.measure_text(result, "Apex Legends", "en").splitlines()
    assert lines[1] == f"Before the last applied change ({local_date(before.started_at)}): 100 FPS average, 50 FPS 1% low."
    assert lines[2] == "Difference: average +12.3%, 1% low -10.0%."


def test_a_comparison_with_the_previous_measurement_says_so() -> None:
    previous = measurement(100.0, 50.0, when="2026-03-01T18:30:00+00:00")
    result = MeasureResult(measurement(101.0, 50.5), previous, "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert f"Previous measurement ({local_date(previous.started_at)}): 100 FPS average, 50 FPS 1% low." in text


@pytest.mark.parametrize("when", ["1960-01-01T00:00:00+00:00", "9999-12-31T23:59:59+00:00"])
def test_an_earlier_measurement_with_a_date_the_clock_cannot_show_still_gives_the_new_numbers(when: str) -> None:
    result = MeasureResult(measurement(112.0, 50.0), measurement(100.0, 50.0, when=when), "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert "Previous measurement (" in text and "112 FPS average" in text


def test_two_changes_under_two_percent_are_no_clear_difference() -> None:
    result = MeasureResult(measurement(101.9, 49.2), measurement(100.0, 50.0), "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert tr("measure.same", "en") in text and "Difference:" not in text
    clear = MeasureResult(measurement(102.0, 50.0), measurement(100.0, 50.0), "previous", ())
    assert "Difference: average +2.0%, 1% low 0.0%." in gui_model.measure_text(clear, "Apex Legends", "en")


def test_signed_percentages_keep_their_sign_on_the_left_inside_arabic_text() -> None:
    result = MeasureResult(measurement(112.3, 45.0), measurement(100.0, 50.0), "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "ar")
    assert gui_model.LRE + "+12.3%" + gui_model.PDF in text and gui_model.LRE + "-10.0%" + gui_model.PDF in text
    assert gui_model.LRE not in gui_model.measure_text(result, "Apex Legends", "en")


def test_a_baseline_with_no_frame_rate_gives_no_percentage() -> None:
    result = MeasureResult(measurement(100.0, 50.0), measurement(0.0, 0.0), "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert "Previous measurement" in text and "Difference:" not in text and "No clear difference" not in text


def test_a_measurement_cut_short_says_how_much_it_covers() -> None:
    result = MeasureResult(measurement(100.0, 50.0, seconds=23.4), None, "first",
                           ("warning: frames cover 23.4 s of the 60 s requested",))
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert "over 23 s." in text and "so the numbers cover only 23 s." in text
    assert "ended early" not in gui_model.measure_text(replace(result, notes=()), "Apex Legends", "en")


def test_the_game_name_in_a_measurement_cannot_reorder_the_text() -> None:
    result = MeasureResult(measurement(100.0, 50.0), None, "first", ())
    text = gui_model.measure_text(result, "Odd" + chr(0x202E) + "Name" + chr(27) + "[31m", "en")
    assert chr(0x202E) not in text and chr(27) not in text


def test_a_note_carries_its_check_and_the_page_that_opens_its_setting() -> None:
    checks = (SystemCheck("game_mode", CheckStatus.WARN, "Game Mode is off", "فعّل Game Mode"),
              SystemCheck("capture_permission", CheckStatus.WARN, "not in the group", "شغّل الأمر"),
              SystemCheck("hags", CheckStatus.INFO, "HAGS is off", "معلومة"),
              SystemCheck("cfa", CheckStatus.WARN, "CFA is on", "تنبيه"))
    shown = gui_model.notes(report(checks=checks), "en")
    assert shown == [
        gui_model.Note("game_mode", "Game Mode is off", "ms-settings:gaming-gamemode"),
        gui_model.Note("capture_permission", "not in the group", None),  # its note carries a command, not a page
        gui_model.Note("cfa", "CFA is on", "windowsdefender://ransomwareprotection"),
    ]
    assert [n.text for n in gui_model.notes(report(checks=checks))] == ["فعّل Game Mode", "شغّل الأمر", "تنبيه"]


def test_the_warning_texts_are_the_texts_of_the_notes() -> None:
    checks = (SystemCheck("page_file", CheckStatus.WARN, "page file is small", "ملف الترحيل صغير"),
              SystemCheck("unknown_check", CheckStatus.WARN, "something", "شيء"))
    r = report(checks=checks)
    assert gui_model.warnings(r) == [n.text for n in gui_model.notes(r)] == ["ملف الترحيل صغير", "شيء"]
    assert gui_model.notes(r)[1].page is None  # a check without a page has no button


def test_note_texts_from_windows_are_filtered_like_the_terminal() -> None:
    evil = "adapter\x1b[31m red \u202e"
    checks = (SystemCheck("virtual_adapters", CheckStatus.WARN, evil, evil),)
    [note] = gui_model.notes(report(checks=checks), "en")
    assert "\x1b" not in note.text and "\u202e" not in note.text and note.page == "ms-settings:display"


def test_memory_is_shown_in_mb_or_gb() -> None:
    assert gui_model.memory_text(900.0) == "900.0 MB"
    assert gui_model.memory_text(1023.9) == "1023.9 MB"
    assert gui_model.memory_text(1024.0) == "1.00 GB"
    assert gui_model.memory_text(2560.0) == "2.50 GB"


def test_the_background_text_lists_each_program_and_says_nothing_is_closed() -> None:
    from framedoctor.domain.background import BackgroundApp

    apps = [BackgroundApp("chrome.exe", 12, 6.25, 1800.0), BackgroundApp("Discord.exe", 1, 0.5, 900.0)]
    en = gui_model.background_text(apps, "en")
    lines = en.split("\n")
    assert lines[0] == tr("background.intro", "en") and "closes nothing" in lines[0] and lines[1] == ""
    assert lines[2] == "• chrome.exe (×12): CPU 6.2%, memory 1.76 GB"
    assert lines[3] == "• Discord.exe: CPU 0.5%, memory 900.0 MB"  # one instance: no count
    ar = gui_model.background_text(apps, "ar")
    assert "chrome.exe (العدد: 12)" in ar and "لا يغلق أي برنامج" in ar and "Discord.exe:" in ar
    assert gui_model.background_text([], "en") == tr("background.none", "en")
    assert gui_model.background_text([], "ar") == tr("background.none", "ar")


def test_program_names_in_the_background_text_are_filtered() -> None:
    from framedoctor.domain.background import BackgroundApp

    text = gui_model.background_text([BackgroundApp("evil\x1b[2J\u202e.exe", 1, 9.0, 10.0)], "en")
    assert "\x1b" not in text and "\u202e" not in text


def test_every_new_window_text_exists_in_both_languages() -> None:
    for key in ("notes.open", "window.background", "busy.background", "background.title", "background.intro",
                "background.line", "background.instances", "background.none"):
        assert tr(key, "ar").strip() and tr(key, "en").strip() and tr(key, "ar") != tr(key, "en"), key


# ---- apply and play ----------------------------------------------------------------------------------------


def steam_games() -> dict[str, object]:
    from pathlib import PureWindowsPath

    from framedoctor.domain.catalog import InstalledGame

    def game(game_id: str, store: str, store_id: str) -> InstalledGame:
        return InstalledGame(game_id, "Game", store, PureWindowsPath(r"D:\G"), store_id=store_id)

    return {"apex": game("apex", "steam", "1172470"), "epic-x": game("epic-x", "epic", "1172470"),
            "steam-bad": game("steam-bad", "steam", "12a"), "steam-none": game("steam-none", "steam", ""),
            "steam-long": game("steam-long", "steam", "12345678901"), "steam-wide": game("steam-wide", "steam", "٣٤٥"),
            "steam-ok": game("steam-ok", "steam", "1"), "steam-wide32": game("steam-wide32", "steam", "4294967296"),
            "steam-max": game("steam-max", "steam", "4294967295"), "custom-x": game("custom-x", "custom", "")}


def test_only_a_game_steam_lists_has_an_app_id_to_start() -> None:
    games = steam_games()
    assert gui_model.steam_app_id("apex", games) == "1172470"  # type: ignore[arg-type]
    assert gui_model.steam_app_id("steam-ok", games) == "1"  # type: ignore[arg-type]
    assert gui_model.steam_app_id("steam-max", games) == "4294967295"  # type: ignore[arg-type]
    for other in ("epic-x", "steam-bad", "steam-none", "steam-long", "steam-wide", "steam-wide32", "custom-x",
                  "not-listed"):
        assert gui_model.steam_app_id(other, games) is None, other  # type: ignore[arg-type]


def test_the_confirmation_says_the_game_starts_only_when_it_will() -> None:
    plan = gui_model.plan(report())
    for lang in ("ar", "en"):
        assert tr("confirm.then_play", lang) not in gui_model.confirmation(APEX, plan, lang)
        assert tr("confirm.then_play", lang) in gui_model.confirmation(APEX, plan, lang, then_play=True)


def test_the_applied_text_says_the_game_is_starting_only_when_it_is() -> None:
    result = ApplyResult(records=(record(),))
    for lang in ("ar", "en"):
        assert tr("applied.playing", lang) not in gui_model.applied_text(result, lang)
        text = gui_model.applied_text(result, lang, playing=True)
        assert text.endswith(tr("applied.playing", lang)) and tr("applied.next", lang) in text


# ---- clear cache -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("size", "text"), [
    (0, "0 KB"), (1, "1 KB"), (511, "1 KB"), (2048, "2 KB"), (1024 ** 2 - 1, "1.0 MB"), (1024 ** 2, "1.0 MB"),
    (1024 ** 3 - 1, "1.00 GB"), (1024 ** 2 - 600, "1023 KB"),
    (int(2.55 * 1024 ** 2), "2.5 MB"), (1024 ** 3, "1.00 GB"), (int(1.456 * 1024 ** 3), "1.46 GB"),
])
def test_sizes_are_shown_as_kb_mb_or_gb(size: int, text: str) -> None:
    assert gui_model.size_text(size) == text


def test_a_memory_just_below_a_gigabyte_is_not_shown_as_1024_megabytes() -> None:
    assert gui_model.memory_text(1023.96) == "1.00 GB" and gui_model.memory_text(1023.9) == "1023.9 MB"


def test_the_cache_question_lists_only_what_there_is_and_the_total() -> None:
    from framedoctor.infrastructure.cache_files import CacheContents

    contents = CacheContents(scans=(3, 4096), sessions=(0, 0), temp=(2, 2 * 1024 ** 2))
    for lang in ("ar", "en"):
        text = gui_model.cache_question(contents, lang)
        assert tr("cache.scans", lang, count=3, size="4 KB") in text
        assert tr("cache.temp", lang, count=2, size="2.0 MB") in text
        assert "0 KB" not in text and tr("cache.sessions", lang, count=0, size="0 KB") not in text
        assert gui_model.size_text(contents.size) in text


def test_the_cache_result_mentions_what_could_not_be_removed() -> None:
    from framedoctor.infrastructure.cache_files import ClearResult

    assert gui_model.cache_done_text(ClearResult(2048, 0), "en") == "2 KB cleared."
    text = gui_model.cache_done_text(ClearResult(2048, 3), "en")
    assert text.splitlines() == ["2 KB cleared.", "3 item(s) could not be removed (they may be in use)."]
    assert tr("cache.partial", "ar", count=3) in gui_model.cache_done_text(ClearResult(0, 3), "ar")


def test_a_change_that_rounds_to_zero_has_no_sign() -> None:
    result = MeasureResult(measurement(110.0, 49.98), measurement(100.0, 50.0), "previous", ())
    text = gui_model.measure_text(result, "Apex Legends", "en")
    assert "Difference: average +10.0%, 1% low 0.0%." in text
    assert "-0.0%" not in text and "+0.0%" not in text


def test_the_permission_command_in_an_arabic_note_is_embedded_left_to_right() -> None:
    from framedoctor.domain.system import ADD_TO_GROUP_COMMAND, SystemFacts, _capture

    advice = _capture(SystemFacts(capture_permission=False)).advice_ar
    checks = (SystemCheck("capture_permission", CheckStatus.WARN, "not in the group", advice),)
    [note] = gui_model.notes(report(checks=checks))
    assert gui_model.LRE + ADD_TO_GROUP_COMMAND + gui_model.PDF + " " in note.text
    [english] = gui_model.notes(report(checks=checks), "en")
    assert gui_model.LRE not in english.text


def test_arabic_counts_have_no_noun_that_must_agree_with_them() -> None:
    for key in ("notes.more", "cache.partial"):
        assert "{count}" in tr(key, "ar") and "تنبيهات أخرى" not in tr(key, "ar").replace("وتنبيهات أخرى (العدد", "")
    for key in ("measure.result", "measure.short"):
        assert "ثانية" not in tr(key, "ar")
    assert "عنصر" not in tr("cache.partial", "ar").replace("العناصر", "")

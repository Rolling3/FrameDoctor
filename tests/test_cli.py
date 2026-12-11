from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from framedoctor import __version__
from framedoctor.presentation.cli import main


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_the_release_is_named_beta_everywhere_it_is_shown() -> None:
    # This release carries no version number: the program, the executables' file properties and the
    # release tag all say "beta".
    root = Path(__file__).resolve().parents[1]
    assert __version__ == "beta"
    for name in ("version_info.txt", "version_info_cli.txt"):
        resource = (root / "packaging" / name).read_text(encoding="utf-8")
        assert "StringStruct('FileVersion', 'beta')" in resource
        assert "StringStruct('ProductVersion', 'beta')" in resource


@pytest.mark.parametrize(("exe", "resource"), [("FrameDoctor", "VERSION_INFO"),
                                               ("framedoctor-cli", "VERSION_INFO_CLI")])
def test_each_program_names_itself_in_its_file_properties(exe: str, resource: str) -> None:
    import re

    root = Path(__file__).resolve().parents[1]
    spec = (root / "packaging" / "framedoctor.spec").read_text(encoding="utf-8")
    block = re.search(rf'name="{exe}",.*?version=(\w+),', spec, re.S)
    assert block is not None and block.group(1) == resource
    files = {"VERSION_INFO": "version_info.txt", "VERSION_INFO_CLI": "version_info_cli.txt"}
    text = (root / "packaging" / files[resource]).read_text(encoding="utf-8")
    assert f"StringStruct('OriginalFilename', '{exe}.exe')" in text
    assert f"StringStruct('InternalName', '{exe}')" in text
    assert 'tags: ["beta"]' in (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")


def test_a_moved_beta_tag_updates_its_release_rather_than_failing_to_create_it() -> None:
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8")
    publish = workflow[workflow.index("- name: Publish"):]
    assert "gh release view" in publish
    assert "gh release upload" in publish and "--clobber" in publish
    assert "gh release edit" in publish and "--prerelease" in publish
    assert "gh release create" in publish


def test_the_home_help_names_the_folders_that_make_a_home(capsys: pytest.CaptureFixture[str]) -> None:
    from framedoctor.presentation.commands import HOME_MARKERS

    with pytest.raises(SystemExit):
        main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert all(marker in text for marker in HOME_MARKERS)
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert all(f"`{marker.replace('/', chr(92))}`" in readme for marker in HOME_MARKERS)


def test_no_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: framedoctor" in capsys.readouterr().out


def test_module_entry_point_runs() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "framedoctor", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert __version__ in result.stdout


@pytest.mark.parametrize(
    "argv",
    [
        ["capture", "--pid", "0"],
        ["capture", "--process", ""],
        ["capture", "--process", "x.exe", "--target-fps", "inf"],
        ["capture", "--process", "x.exe", "--spike-ratio", "1"],
        ["analyze", "missing-file.csv", "--dip-drop", "nan"],
    ],
)
def test_invalid_arguments_are_explained_without_a_traceback(
    argv: list[str], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["--home", str(tmp_path), *argv]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "Traceback" not in err


def test_unreadable_capture_file_is_an_error_not_a_traceback(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["analyze", str(tmp_path / "nothing.csv")]) == 2
    assert "not found" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("raised", "shown"),
    [
        (OverflowError("date value out of range"), "error: date value out of range"),
        (ZeroDivisionError("float division by zero"), "error: float division by zero"),
        (RuntimeError("something new"), "error: unexpected RuntimeError: something new"),
    ],
)
def test_an_unexpected_failure_is_one_redacted_line_not_a_traceback(
    raised: Exception, shown: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # A traceback would print absolute source paths and raw text, outside the terminal filter.
    from framedoctor.presentation import commands

    profile = tmp_path / "Users" / "someone"
    monkeypatch.setenv("USERPROFILE", str(profile))

    def fail(_args: object) -> int:
        raise type(raised)(f"{raised} in {profile}\\data\\x.json")

    monkeypatch.setattr(commands, "analyse", fail)
    assert main(["analyze", "x.csv"]) == 2
    err = capsys.readouterr().err
    assert err.startswith(shown) and "Traceback" not in err
    assert "someone" not in err and "%USERPROFILE%" in err


class Unprintable(RuntimeError):
    def __str__(self) -> str:
        raise ValueError("no text")


@pytest.mark.parametrize(
    ("raised", "shown"),
    [
        (Unprintable(), "error: unexpected Unprintable: (its message could not be shown)"),
        (RuntimeError("first line\r\nsecond line\nthird"), "error: unexpected RuntimeError: first line / second line / third"),
        (ValueError("bad value\non two lines"), "error: bad value / on two lines"),
        (OSError("disk\nfull"), "error: OSError: disk / full"),
    ],
)
def test_an_error_is_always_one_line(
    raised: Exception, shown: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from framedoctor.presentation import commands

    def fail(_args: object) -> int:
        raise raised

    monkeypatch.setattr(commands, "analyse", fail)
    assert main(["analyze", "x.csv"]) == 2
    assert capsys.readouterr().err == shown + "\n"


def test_analyze_a_session_folder_uses_the_recorded_machine_facts(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import json
    import shutil

    fixtures = Path(__file__).parent / "fixtures" / "presentmon"
    session = tmp_path / "session"
    session.mkdir()
    shutil.copy(fixtures / "v2_6_default_qpc.csv", session / "frames.csv")
    (session / "summary.json").write_text(
        json.dumps({"machine": {"hags_enabled": False, "refresh_hz": 300.0}}), encoding="utf-8"
    )
    assert main(["analyze", str(session), "--process", "game.exe"]) == 0
    out = capsys.readouterr().out
    assert "Diagnosis (most likely cause per event)" in out
    assert "GPU-bound" in out or "CPU-bound" in out or "unknown" in out


@pytest.mark.parametrize(
    "summary",
    [
        '{"machine": "x"}',
        '{"machine": [1, 2]}',
        '{"machine": 5}',
        '{"machine": {"refresh_hz": 1' + "0" * 400 + "}}",
        '{"machine": {"refresh_hz": Infinity, "hags_enabled": "yes"}}',
        '{"machine": {"refresh_hz": -60}}',
        '{"machine": {"refresh_hz": 1e300}}',  # finite, but frame time times refresh rate overflows
        "[" * 100000 + "]" * 100000,
        "null",
    ],
)
def test_a_damaged_summary_falls_back_to_the_current_machine_facts(tmp_path: Path, summary: str) -> None:
    from framedoctor.presentation.commands import _stored_facts

    session = tmp_path / "session"
    session.mkdir()
    (session / "summary.json").write_text(summary, encoding="utf-8")
    facts = _stored_facts(session)
    assert facts is None or (facts.refresh_hz is None and facts.hags_enabled is None)


def test_a_session_without_its_summary_is_flagged_as_possibly_cut_short(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # Ctrl-C after PresentMon created frames.csv leaves the folder without summary.json.
    import shutil

    session = tmp_path / "session"
    session.mkdir()
    shutil.copy(Path(__file__).parent / "fixtures" / "presentmon" / "v2_6_default_qpc.csv", session / "frames.csv")
    assert main(["analyze", str(session), "--process", "game.exe"]) == 0
    assert "no summary.json" in capsys.readouterr().out
    (session / "summary.json").write_text('{"machine": {"refresh_hz": 144.0}}', encoding="utf-8")
    assert main(["analyze", str(session), "--process", "game.exe"]) == 0
    assert "no summary.json" not in capsys.readouterr().out


def test_reanalysis_keeps_the_capturing_process_out_of_the_blame(tmp_path: Path) -> None:
    import json

    from framedoctor.presentation.commands import _stored_facts

    machine = {"hags_enabled": False, "refresh_hz": 300.0}
    session = tmp_path / "session"
    session.mkdir()
    (session / "summary.json").write_text(json.dumps({"machine": machine | {"tool_pids": [77, 4321]}}),
                                          encoding="utf-8")
    stored = _stored_facts(session)
    assert stored is not None and stored.tool_pids == frozenset({77, 4321})
    for bad in ([True], ["77"], [-1], [2**40], "77", [1.5]):
        (session / "summary.json").write_text(json.dumps({"machine": machine | {"tool_pids": bad}}),
                                              encoding="utf-8")
        stored = _stored_facts(session)
        assert stored is not None and stored.tool_pids == frozenset(), bad


@pytest.mark.parametrize(("game", "first"), [("thefinals", "Discovery-e.exe"), ("apex", "r5apex_dx12.exe")])
def test_game_option_targets_every_executable_of_the_profile(game: str, first: str) -> None:
    import argparse

    from framedoctor.domain.profiles import get_profile
    from framedoctor.presentation.commands import target_of

    target = target_of(argparse.Namespace(game=game, process=None, pid=None))
    assert target is not None and target.process_names == get_profile(game).capture_names
    assert target.process_name == first


def test_game_and_process_cannot_be_combined(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["capture", "--game", "thefinals", "--process", "x.exe"])
    assert "not allowed with" in capsys.readouterr().err


def test_a_damaged_timeline_next_to_a_capture_is_an_error_not_a_traceback(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import json
    import shutil

    fixtures = Path(__file__).parent / "fixtures" / "presentmon"
    session = tmp_path / "session"
    session.mkdir()
    shutil.copy(fixtures / "v2_6_default_qpc.csv", session / "frames.csv")
    header = {"format": "framedoctor-timeline", "version": 1, "period_s": 0.25, "limitations": 5}
    (session / "timeline.jsonl").write_text(json.dumps(header) + "\n", encoding="utf-8")
    assert main(["analyze", str(session)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error:") and "Traceback" not in err


# ---- the change log on the command line ------------------------------------------------


@pytest.fixture
def logged_apex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """The command line over a fake Apex settings file and a change log under tmp_path."""
    from framedoctor.application import scan as scan_module
    from framedoctor.application.scan import FoundFile, GameFiles, ScanReport
    from framedoctor.domain.hardware import UNKNOWN
    from framedoctor.domain.profiles import APEX, compare_settings, proposed_changes
    from framedoctor.presentation import apply_commands, commands
    from tests.application.test_apply import setup

    services, target = setup(tmp_path)
    values = {"videoconfig": {"setting.csm_coverage": "1", "setting.particle_cpu_level": "2"}}
    comparisons = tuple(compare_settings(APEX, values))
    files = tuple(FoundFile(f, Path(f), f, True, v) for f, v in values.items())
    report = ScanReport(APEX, GameFiles(files), comparisons, tuple(proposed_changes(comparisons)), ())
    monkeypatch.setattr(apply_commands, "_services", lambda args: services)
    monkeypatch.setattr(commands, "tuned_for_this_pc", lambda args: (APEX, UNKNOWN))
    monkeypatch.setattr(scan_module, "scan_game", lambda *args, **kw: report)
    monkeypatch.setattr(apply_commands, "scan_game", lambda *args, **kw: report)
    monkeypatch.setattr("framedoctor.presentation.games.settings_reader", lambda *args, **kw: None)
    return services, target


def test_the_old_backup_commands_and_switch_are_gone(capsys: pytest.CaptureFixture[str]) -> None:
    from framedoctor.presentation.cli import build_parser

    for argv in (["rollback", "apex"], ["backups", "apex"], ["apply", "apex", "--no-backup"]):
        with pytest.raises(SystemExit) as exit_info:
            build_parser().parse_args(argv)
        assert exit_info.value.code == 2
    assert "usage" in capsys.readouterr().err


def test_the_command_line_logs_changes_under_data_changes(tmp_path: Path) -> None:
    import argparse

    from framedoctor.infrastructure.change_log import FileChangeLog
    from framedoctor.presentation import apply_commands

    services = apply_commands._services(argparse.Namespace(home=str(tmp_path)))
    assert isinstance(services.changes, FileChangeLog) and services.changes.root == tmp_path / "data" / "changes"


def test_changes_lists_each_changed_value_newest_first_or_says_none(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    assert main(["--home", str(tmp_path), "changes", "apex"]) == 0
    assert capsys.readouterr().out.strip() == "No changes recorded."
    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage", "--yes"]) == 0
    capsys.readouterr()
    assert main(["--home", str(tmp_path), "changes", "apex"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "  2026-01-02T03:04:05  applied  videoconfig  setting.csm_coverage: 1 -> 0"]


def test_changes_strips_control_characters_from_a_record_edited_elsewhere(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    import json

    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage", "--yes"]) == 0
    capsys.readouterr()
    (path,) = (tmp_path / "data" / "changes" / "apex").glob("*.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["file_id"] = "video\x1b[31mconfig"
    data["state"] = "applied\x07"
    path.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    assert main(["--home", str(tmp_path), "changes", "apex"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "video\\x1b[31mconfig" in out


def test_verify_prints_one_line_per_value_whatever_a_record_edited_elsewhere_holds(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    import json

    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage", "--yes"]) == 0
    capsys.readouterr()
    (path,) = (tmp_path / "data" / "changes" / "apex").glob("*.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["tweaks"][0]["value"] = "0" + chr(10) + "  videoconfig  setting.csm_coverage: applied 0, now 0  -> kept"
    path.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    main(["--home", str(tmp_path), "verify", "apex"])
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_apply_says_what_is_logged_and_writes_nothing_without_yes(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    services, target = logged_apex
    before = target.read_bytes()
    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage"]) == 0
    out = capsys.readouterr().out
    assert "old and new value of each change are logged; no copy of any file is kept" in out
    assert "Nothing was written" in out and target.read_bytes() == before and services.changes.records("apex") == []


def test_apply_prints_the_hashes_and_the_next_step(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Applied to videoconfig\n" in out and "original sha256" in out and "applied  sha256" in out
    assert "Next: start the game, check the setting in its menu, close it, then run:  uv run framedoctor verify apex" in out
    assert "backup" not in out.lower() and "rollback" not in out.lower()


def test_scan_notes_when_the_game_put_changes_back(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    services, target = logged_apex
    note = ("Note: 1 of the changes FrameDoctor applied to Apex Legends are back to their old values "
            "(often after a game update); apply again to set them.")
    assert main(["--home", str(tmp_path), "scan", "apex"]) == 0
    assert "Note:" not in capsys.readouterr().out  # nothing recorded: no note
    assert main(["--home", str(tmp_path), "apply", "apex", "--only", "setting.csm_coverage", "--yes"]) == 0
    capsys.readouterr()
    assert main(["--home", str(tmp_path), "scan", "apex"]) == 0
    assert "Note:" not in capsys.readouterr().out  # the change is still in the file
    target.write_bytes(target.read_bytes().replace(b'"0"', b'"1"'))  # an update reset the value
    assert main(["--home", str(tmp_path), "scan", "apex"]) == 0
    out = capsys.readouterr().out
    assert note in out and out.index(note) > out.index("Settings files:")


def test_scan_does_not_save_inside_a_game_folder_reached_through_a_junction(
        logged_apex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    import _winapi

    from framedoctor.application import scan as scan_module
    from framedoctor.application.scan import FoundFile, GameFiles, ScanReport
    from framedoctor.domain.profiles import APEX, compare_settings, proposed_changes

    services, target = logged_apex
    alias = tmp_path / "alias"
    try:
        _winapi.CreateJunction(str(target.parent), str(alias))
    except OSError:
        pytest.skip("a junction cannot be made here")
    values = {"videoconfig": {"setting.csm_coverage": "1"}}
    comparisons = tuple(compare_settings(APEX, values))
    files = (FoundFile("videoconfig", alias / target.name, "videoconfig", True, values["videoconfig"]),)
    report = ScanReport(APEX, GameFiles(files), comparisons, tuple(proposed_changes(comparisons)), ())
    monkeypatch.setattr(scan_module, "scan_game", lambda *args, **kw: report)
    home = target.parent / "ourhome"  # inside the real game folder
    assert main(["--home", str(home), "scan", "apex"]) == 1
    assert "Not saved" in capsys.readouterr().out and not (home / "data" / "scans").exists()


def test_the_scan_note_never_stops_a_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import argparse

    from framedoctor.domain.profiles import APEX
    from framedoctor.presentation import apply_commands

    def broken(args: argparse.Namespace) -> None:
        raise OSError(5, "Access is denied")

    monkeypatch.setattr(apply_commands, "_services", broken)
    assert apply_commands.lost_changes_note(argparse.Namespace(game="apex", home=str(tmp_path)), APEX) is None


def test_clear_cache_lists_what_it_would_remove_and_removes_it_only_with_yes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import tempfile

    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))  # never the real temp folder
    scans = tmp_path / "home" / "data" / "scans"
    scans.mkdir(parents=True)
    scan = scans / "20260102-030405-apex.json"
    scan.write_bytes(b"x" * 2048)
    keep = scans / "notes.json"
    keep.write_bytes(b"{}")
    log = tmp_path / "home" / "data" / "changes" / "apex" / "20260102T030405-videoconfig.json"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"{}")
    home = str(tmp_path / "home")

    assert main(["--home", home, "clear-cache"]) == 0
    out = capsys.readouterr().out
    assert "Saved scan results: 1 (2 KB)" in out and "Total: 2 KB" in out and "--yes" in out
    assert scan.exists()  # listed only

    assert main(["--home", home, "clear-cache", "--yes"]) == 0
    assert "2 KB cleared." in capsys.readouterr().out
    assert not scan.exists() and keep.exists() and log.exists()

    assert main(["--home", home, "clear-cache", "--yes"]) == 0
    assert capsys.readouterr().out.strip() == "Nothing to clear."


def test_a_capture_without_frames_tells_what_to_do_and_keeps_the_tools_words() -> None:
    from framedoctor.application.errors import NoFramesError
    from framedoctor.presentation.console_view import render_error

    text = render_error(NoFramesError("PresentMon recorded no frames from g.exe", detail="warning: elevated"))
    lines = text.splitlines()
    assert lines[0] == "error: PresentMon recorded no frames from g.exe"
    assert lines[1] == "Keep the game in front and in a match while capturing."
    assert "  warning: elevated" in lines


def test_apply_says_when_the_game_was_not_found_installed(
        logged_apex, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from dataclasses import replace

    from framedoctor.presentation import apply_commands

    left = "The game was not found installed on this PC"
    assert main(["--home", str(tmp_path), "apply", "apex"]) == 0
    assert left in capsys.readouterr().out  # the fake report names no executable
    report = apply_commands.scan_game()
    installed = replace(report, game=replace(report.game, executables=(tmp_path / "r5apex.exe",)))
    monkeypatch.setattr(apply_commands, "scan_game", lambda *args, **kw: installed)
    assert main(["--home", str(tmp_path), "apply", "apex"]) == 0
    assert left not in capsys.readouterr().out


@pytest.mark.parametrize("seconds", ["-5", "0", "4", "3601", "nan"])
def test_a_wrong_capture_length_is_named_before_the_missing_tool(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], seconds: str) -> None:
    assert main(["--home", str(tmp_path), "capture", "--process", "x.exe", "--seconds", seconds]) == 2
    out = capsys.readouterr()
    assert "duration must be within 5..3600 seconds" in out.err + out.out
    assert "PresentMon" not in out.err + out.out


@pytest.mark.parametrize(("seconds", "period", "why"), [
    ("0", "0.25", "duration must be within 1..3600 seconds"), ("1", "5", "sampling period"),
    ("2", "0", "sampling period"), ("2", "-1", "sampling period"), ("2", "nan", "sampling period"),
])
def test_a_sensor_recording_that_cannot_take_a_sample_is_refused_before_it_starts(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], seconds: str, period: str, why: str) -> None:
    assert main(["--home", str(tmp_path), "sample", "--seconds", seconds, "--period", period]) == 2
    out = capsys.readouterr()
    assert why in out.err + out.out and "Recording sensors" not in out.out
    assert not (tmp_path / "data" / "sessions").exists()


def test_a_sensor_recording_with_no_sample_saves_nothing(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.domain.timeline import Timeline
    from framedoctor.presentation import commands

    monkeypatch.setattr(commands, "record_timeline", lambda *args, **kw: Timeline((), 0.25))
    assert main(["--home", str(tmp_path), "sample", "--seconds", "1"]) == 1
    assert "Nothing was recorded" in capsys.readouterr().out
    assert list((tmp_path / "data" / "sessions").iterdir()) == []

"""What the command line and the window say in cases the tests of the built program turned up."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from framedoctor.application.scan import FoundFile, GameFiles, ScanReport
from framedoctor.domain.profiles import APEX, compare_settings, proposed_changes
from framedoctor.domain.profiles.model import Recommendation, ValueRange
from framedoctor.presentation import gui_model
from framedoctor.presentation.i18n import EN
from framedoctor.presentation.scan_view import render_scan

SCALE = Recommendation("videoconfig", "setting.scale", "100", "Resolution Scale: 100%", (), "x",
                       ValueRange(minimum=10, maximum=100), lighter=ValueRange(minimum=10, maximum=100))


def scale_report(value: str) -> ScanReport:
    profile = replace(APEX, recommendations=(SCALE,))
    values = {"videoconfig": {"setting.scale": value}}
    comparisons = tuple(compare_settings(profile, values))
    files = tuple(FoundFile(f, Path(f), f, True, v) for f, v in values.items())
    return ScanReport(profile, GameFiles(files), comparisons, tuple(proposed_changes(comparisons)), ())


def test_a_lighter_value_of_the_players_own_is_shown_as_theirs_not_as_the_recommendation() -> None:
    text = render_scan(scale_report("75"))
    row = next(line for line in text.splitlines() if "Resolution Scale" in line)
    assert row.rstrip().endswith("ok (your value)") and "75" in row
    assert "are left as they are" in text
    assert gui_model.rows(scale_report("75"), EN)[0].status == "OK (your lighter value)"
    same = render_scan(scale_report("100"))
    assert next(line for line in same.splitlines() if "Resolution Scale" in line).rstrip().endswith("ok")
    assert "left as they are" not in same and gui_model.rows(scale_report("100"), EN)[0].status == "OK"


def test_a_command_is_named_as_the_player_types_it_here(monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.presentation import terminal

    monkeypatch.setattr(terminal.sys, "frozen", True, raising=False)
    assert terminal.command("scan apex") == "framedoctor-cli scan apex"
    monkeypatch.delattr(terminal.sys, "frozen")
    assert terminal.command("scan apex") == "uv run framedoctor scan apex"


def test_no_hint_names_the_program_by_hand() -> None:
    import re

    src = Path(__file__).resolve().parents[1] / "src" / "framedoctor" / "presentation"
    for path in src.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"uv run framedoctor |framedoctor (scan|set|verify|add-game|search-games|tools) ",
                             text), path.name


def test_the_settings_list_offers_set_only_when_a_setting_can_be_changed(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from framedoctor.presentation import apply_commands
    from framedoctor.presentation.gui_model import Row

    def listing(editable: bool) -> str:
        row = Row("a", "a", "1", "", "", "plain", "", file_id="f", editable=editable,
                  note="" if editable else "This file is in the game's install folder.")
        monkeypatch.setattr(apply_commands, "_files_report", lambda _args: scale_report("75"))
        monkeypatch.setattr("framedoctor.presentation.gui_model.all_rows", lambda *_a: ([row], 1))
        apply_commands.settings(argparse.Namespace(filter="", json=False))
        return capsys.readouterr().out

    assert "Change one with:" not in listing(False) and "the last column says why" in listing(False)
    assert "Change one with:" in listing(True) and "set apex <file id>" in listing(True)


def test_a_scan_with_nothing_to_list_prints_no_empty_block_or_table() -> None:
    from framedoctor.domain.profiles import GameProfile

    bare = replace(APEX, files=(), recommendations=())
    assert isinstance(bare, GameProfile)
    text = render_scan(ScanReport(bare, GameFiles((), running=("steam.exe",)), (), (), ()))
    assert "Settings files: none" in text and "setting (menu)" not in text
    assert "Settings files" not in render_scan(ScanReport(bare, GameFiles(()), (), (), ()))


def test_the_columns_stay_apart_when_a_value_holds_spaces() -> None:
    wide = replace(SCALE, key="setting.reflex", recommended="Enabled + boost",
                   menu_label="NVIDIA Reflex Low Latency: Enabled + boost", allowed=ValueRange(),
                   lighter=None)
    profile = replace(APEX, recommendations=(wide,))
    values = {"videoconfig": {"setting.reflex": "Enabled + boost"}}
    comparisons = tuple(compare_settings(profile, values))
    files = tuple(FoundFile(f, Path(f), f, True, v) for f, v in values.items())
    text = render_scan(ScanReport(profile, GameFiles(files), comparisons, (), ()))
    row = next(line for line in text.splitlines() if "NVIDIA Reflex" in line)
    assert "Enabled + boost  Enabled + boost  Enabled + boost" in row
    head = next(line for line in text.splitlines() if "setting (menu)" in line)
    assert head.index("status") == row.index("ok")


def test_a_long_game_name_is_cut_with_a_mark() -> None:
    from framedoctor.presentation.commands import _cut

    assert _cut("Grand Theft Auto: San Andreas - The Definitive Edition") == "Grand Theft Auto: San Andreas - The D..."
    assert len(_cut("x" * 41)) == 40 and _cut("x" * 40) == "x" * 40


def test_the_settings_json_carries_no_window_wording(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import argparse
    import json

    from framedoctor.presentation import apply_commands
    from framedoctor.presentation.i18n import tr

    monkeypatch.setattr(apply_commands, "_files_report", lambda _args: scale_report("75"))
    rows = [gui_model.Row("a", "a", "1", "", "", "plain", "", file_id="f", editable=True, note=tr("edit.can", EN)),
            gui_model.Row("b", "b", "1", "", "", "plain", "", file_id="f", editable=False, note="install folder")]
    monkeypatch.setattr("framedoctor.presentation.gui_model.all_rows", lambda *_a: (rows, 2))
    apply_commands.settings(argparse.Namespace(filter="", json=True))
    listed = json.loads(capsys.readouterr().out)
    assert [r["note"] for r in listed] == ["", "install folder"]

"""Everything the command line prints goes through one filter: the Windows user
name is masked and control characters from files are shown, not executed."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from framedoctor.presentation import commands
from framedoctor.presentation.cli import main
from framedoctor.presentation.terminal import for_line, terminal_safe

ESC = chr(0x1B)
BEL = chr(0x07)
RLO = chr(0x202E)
NBSP = chr(0xA0)
FIXTURES = Path(__file__).parent / "fixtures" / "presentmon"


@pytest.fixture
def dummy_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    profile = tmp_path / "Users" / "dummyuser"
    profile.mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("USERNAME", "dummyuser")
    return profile


def test_control_characters_are_shown_as_escapes() -> None:
    text = f"game{ESC}]0;title{BEL}.exe\r\x85{RLO}x"
    assert terminal_safe(text) == "game\\x1b]0;title\\x07.exe\\x0d\\x85\\u202ex"


def test_ordinary_text_is_unchanged() -> None:
    text = "line one\n\tindented  -> 97 % ok" + NBSP + "العربية"
    assert terminal_safe(text) == text



# Line and paragraph separators, zero-width space, word joiners, deprecated format controls, BOM, Mongolian
# vowel separator and a tag character: each can break a line or hide text without being seen.
HIDDEN = [0x2028, 0x2029, 0x200B, 0x2060, 0x2063, 0x206A, 0x206F, 0xFEFF, 0x180E, 0xE0041, 0xE007F]


@pytest.mark.parametrize("code", HIDDEN, ids=lambda c: f"U+{c:04X}")
def test_invisible_marks_that_break_lines_or_hide_text_are_shown_as_escapes(code: int) -> None:
    shown = terminal_safe(f"Apex{chr(code)}Legends")
    assert chr(code) not in shown
    assert shown == (f"Apex\\u{code:04x}Legends" if code < 0x10000 else f"Apex\\U{code:08x}Legends")


# Format characters (category Cf) the list above does not name: soft hyphen, Arabic number signs, interlinear
# annotation marks, a Kaithi number sign and a musical formatting character.
OTHER_FORMAT = [0x00AD, 0x0600, 0x06DD, 0xFFF9, 0xFFFA, 0x110BD, 0x1D173]


@pytest.mark.parametrize("code", OTHER_FORMAT, ids=lambda c: f"U+{c:04X}")
def test_any_other_invisible_format_character_is_shown_as_an_escape(code: int) -> None:
    shown = terminal_safe(f"Apex{chr(code)}Legends")
    assert chr(code) not in shown
    expected = f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}"
    assert shown == f"Apex{expected}Legends"


def test_joiners_that_words_and_emoji_need_are_kept() -> None:
    text = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645 \U0001f469\u200d\U0001f4bb"  # Persian word, emoji
    assert terminal_safe(text) == text


def test_text_on_one_line_never_breaks_into_another() -> None:
    assert for_line("Evil\nName\tx\u2028y") == "Evil Name x\\u2028y"


def test_error_output_does_not_show_the_user_name(
    dummy_profile: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["analyze", str(dummy_profile / "captures" / "missing.csv")]) == 2
    err = capsys.readouterr().err
    assert "dummyuser" not in err.lower()
    assert "%USERPROFILE%" in err


def test_status_lines_do_not_show_the_user_name(
    dummy_profile: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_tools(args: argparse.Namespace) -> int:
        print(f"Installed and verified: {dummy_profile / 'tools' / 'PresentMon.exe'}")
        print(f"Saved: {dummy_profile}{ESC}[2J")
        return 0

    monkeypatch.setattr(commands, "tools", fake_tools)
    assert main(["tools", "status"]) == 0
    out = capsys.readouterr().out
    assert "dummyuser" not in out.lower()
    assert "%USERPROFILE%\\tools\\PresentMon.exe" in out
    assert ESC not in out and "\\x1b[2J" in out


def test_process_names_from_a_shared_capture_cannot_drive_the_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session = tmp_path / "session"
    session.mkdir()
    text = (FIXTURES / "v2_6_default_qpc.csv").read_text(encoding="utf-8")
    hostile = f"game{ESC}]0;pwned{BEL}.exe"
    (session / "frames.csv").write_text(text.replace("game.exe", hostile), encoding="utf-8")
    assert main(["analyze", str(session)]) == 0
    out = capsys.readouterr().out
    assert ESC not in out and BEL not in out
    assert "game\\x1b]0;pwned\\x07.exe" in out

"""Call of Duty options files: what counts as a setting, and edits that change only the value."""

from __future__ import annotations

import pytest

from framedoctor.infrastructure.formats.cst_lines import parse_cst
from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor

SAMPLE = (
    "0\n\n//\n// System\n//\n\n"
    "// Set a target fraction of your PC's video memory to be used by the game\n"
    'VideoMemoryScale:1.0 = "0.900000" // 0.000000 to 2.000000\n\n'
    'LastUsedGPU:0.0 = "NVIDIA GeForce RTX 4060 Ti"\n'
    'ShadowQuality:2.0 = "high" // one of [low, normal, high, ultra]\n'
    'BindKey:0.0 = "a "quoted" word"\n'
)


def test_settings_lines_are_read_with_their_comment_and_version() -> None:
    parsed = parse_cst(SAMPLE)
    assert parsed.values() == {"VideoMemoryScale": "0.900000", "LastUsedGPU": "NVIDIA GeForce RTX 4060 Ti",
                               "ShadowQuality": "high"}
    entry = parsed.entries[0]
    assert (entry.version, entry.comment) == ("1.0", "0.000000 to 2.000000")
    assert SAMPLE[entry.span[0]:entry.span[1]] == '"0.900000"'
    assert parsed.other == ["0", 'BindKey:0.0 = "a "quoted" word"']  # never read as settings


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_an_edit_changes_only_the_quoted_value(newline: str) -> None:
    raw = SAMPLE.replace("\n", newline).encode()
    edited = SettingsEditor().edit(raw, "cst", {"ShadowQuality": "low", "VideoMemoryScale": "0.800000"})
    expected = raw.replace(b'"high"', b'"low"').replace(b'"0.900000"', b'"0.800000"')
    assert edited == expected


def test_a_value_that_is_not_plain_is_never_written() -> None:
    with pytest.raises(EditError):
        SettingsEditor().edit(SAMPLE.encode(), "cst", {"ShadowQuality": 'low" // x'})


def test_a_setting_written_twice_is_not_guessed_between() -> None:
    twice = SAMPLE + 'ShadowQuality:2.0 = "ultra"\n'
    with pytest.raises(EditError, match="more than once"):
        SettingsEditor().edit(twice.encode(), "cst", {"ShadowQuality": "low"})


@pytest.mark.parametrize("end", ['\x00', '\x00\x00', ' // 0.0 to 2.0\x00', '\r\n\x00'])
def test_a_nul_after_the_last_setting_neither_hides_it_nor_moves(end: str) -> None:
    raw = ('1\r\nVideoMemoryScale:1.0 = "0.900000"' + end).encode()
    editor = SettingsEditor()
    assert editor.read_values(raw, "cst") == {"videomemoryscale": "0.900000"}
    assert editor.edit(raw, "cst", {"VideoMemoryScale": "1.000000"}) == raw.replace(b"0.900000", b"1.000000")

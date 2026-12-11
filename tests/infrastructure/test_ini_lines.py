"""Unreal Engine style INI files (THE FINALS GameUserSettings.ini)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor
from framedoctor.infrastructure.formats.ini_lines import IniError, parse_ini, qualified

EMBARK = "/Script/EmbarkUserSettings.EmbarkGameUserSettings"
LINES = [
    ";METADATA=(Diff=true, UseCommands=true)",
    "[Internationalization]",
    "Culture=en",
    "",
    "[ScalabilityGroups]",
    "sg.ResolutionQuality=100",
    "sg.ShadowQuality=2",
    "",
    f"[{EMBARK}]",
    "NvReflexMode=Enabled",
    "bUseVSync=True",
    "FrameRateLimit=0.000000",
    "",
    "[/Script/Engine.GameUserSettings]",
    "bUseDesiredScreenHeight=False",
    "",
]
GAME_USER_SETTINGS = "\r\n".join(LINES)


def test_values_are_keyed_by_section_and_key() -> None:
    values = parse_ini(GAME_USER_SETTINGS).values()
    assert values[qualified("ScalabilityGroups", "sg.ShadowQuality")] == "2"
    assert values[qualified(EMBARK, "NvReflexMode")] == "Enabled"
    assert values[qualified("Internationalization", "Culture")] == "en"
    assert qualified(EMBARK, "bUseVSync") == f"{EMBARK}/bUseVSync"
    assert len(values) == 7  # the METADATA comment is not a value


def test_spans_point_at_the_value_text() -> None:
    doc = parse_ini(GAME_USER_SETTINGS)
    for entry in doc.entries:
        start, end = entry.span
        assert GAME_USER_SETTINGS[start:end] == entry.value


@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r"])
def test_line_endings_and_a_bom_keep_exact_offsets(newline: str) -> None:
    text = "\ufeff" + newline.join(LINES)
    doc = parse_ini(text)
    entry = doc.entry(qualified("ScalabilityGroups", "sg.ShadowQuality"))
    assert entry is not None and text[entry.span[0]:entry.span[1]] == "2"


def test_spaces_around_the_equal_sign_and_quotes_are_handled() -> None:
    text = '[A]\r\n  Key = Value  \r\nQuoted="two words"\r\nEmpty=\r\n'
    doc = parse_ini(text)
    key = doc.entry(qualified("A", "Key"))
    quoted = doc.entry(qualified("A", "Quoted"))
    empty = doc.entry(qualified("A", "Empty"))
    assert key is not None and key.value == "Value" and text[key.span[0]:key.span[1]] == "Value"
    assert quoted is not None and quoted.value == "two words" and text[quoted.span[0]:quoted.span[1]] == '"two words"'
    assert empty is not None and empty.value == "" and empty.span[0] == empty.span[1]


def test_comments_lines_without_a_key_and_array_lines_are_not_settings() -> None:
    text = "[A]\n; Key=1\n# Other=2\njust text\n+Paths=x\n-Paths=y\n!Paths=ClearArray\nReal=3\n"
    doc = parse_ini(text)
    assert doc.values() == {qualified("A", "Real"): "3"}
    assert len(doc.other_lines) == 4


def test_keys_before_any_section_and_case_differences() -> None:
    doc = parse_ini("Loose=1\n[Sec]\nKey=a\n[SEC]\nkey=b\n")
    assert doc.values()[qualified("", "Loose")] == "1"
    entry = doc.entry(qualified("sec", "KEY"))  # sections and keys are case-insensitive
    assert entry is not None and entry.value == "b"


@pytest.mark.parametrize("text", ["[Unclosed\nKey=1\n", "[A]\n=nokey\n", "[A]\nKey=\"open\n"])
def test_malformed_lines_are_refused(text: str) -> None:
    with pytest.raises(IniError):
        parse_ini(text)


def test_editing_changes_only_the_value_and_keeps_every_other_byte() -> None:
    raw = GAME_USER_SETTINGS.encode("utf-8")
    key = qualified(EMBARK, "bUseVSync")
    new = SettingsEditor().edit(raw, "ini", {key: "False"})
    assert new == raw.replace(b"bUseVSync=True", b"bUseVSync=False")
    assert SettingsEditor().read_values(new, "ini")[key.lower()] == "False"


def test_a_key_spelled_three_times_reads_its_last_value_everywhere() -> None:
    from framedoctor.domain.profiles import lookup_value
    from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
    from framedoctor.infrastructure.formats.keyvalues import parse_keyvalues

    text = "[ScalabilityGroups]\nsg.ShadowQuality=0\nSG.ShadowQuality=3\nsg.ShadowQuality=1\n"
    key = qualified("ScalabilityGroups", "sg.ShadowQuality")
    assert lookup_value(parse_ini(text).values(), key) == "1"
    assert SettingsEditor().read_values(text.encode(), "ini")[key.lower()] == "1"
    cfg = parse_cfg('a "0"\nA "3"\na "1"\n').values()
    assert lookup_value(cfg, "a") == "1" and len(cfg) == 1
    block = parse_keyvalues('"V" { "a" "0" "A" "3" "a" "1" }').child("V")
    assert block is not None and lookup_value(block.values(), "a") == "1"


def test_a_nul_after_the_last_value_is_kept_and_not_part_of_the_value() -> None:
    raw = b"[S]\nA=2\x00"
    assert parse_ini(raw.decode()).values() == {qualified("S", "A"): "2"}
    assert SettingsEditor().edit(raw, "ini", {qualified("S", "A"): "1"}) == b"[S]\nA=1\x00"


def test_an_empty_value_at_the_very_end_can_be_edited() -> None:
    assert SettingsEditor().edit(b"[S]\nA=", "ini", {qualified("S", "A"): "1"}) == b"[S]\nA=1"


def test_editing_refuses_a_key_that_appears_twice() -> None:
    raw = "[A]\r\nKey=1\r\n[a]\r\nkey=2\r\n".encode("utf-8")
    with pytest.raises(EditError, match="more than once"):
        SettingsEditor().edit(raw, "ini", {qualified("A", "Key"): "0"})


KEY = st.from_regex(r"[A-Za-z][A-Za-z0-9_.]{0,20}", fullmatch=True)
VALUE = st.from_regex(r"[A-Za-z0-9.+\-/(),:]{0,20}", fullmatch=True)
SECTION = st.from_regex(r"[A-Za-z/][A-Za-z0-9_./]{0,30}", fullmatch=True)


@st.composite
def ini_file(draw: st.DrawFn) -> tuple[str, dict[str, str]]:
    nl = draw(st.sampled_from(["\n", "\r\n"]))
    lines, expected = [";METADATA=(Diff=true, UseCommands=true)"], {}
    for section in draw(st.lists(SECTION, max_size=4, unique_by=str.lower)):
        lines.append(f"[{section}]")
        for key, value in draw(st.dictionaries(KEY, VALUE, max_size=6)).items():
            if qualified(section, key).lower() in {k.lower() for k in expected}:
                continue
            lines.append(f"{key}={value}")
            expected[qualified(section, key)] = value
        lines.append("")
    return nl.join(lines), expected


@given(ini_file())
@settings(max_examples=300)
def test_ini_spans_cover_exactly_the_values(case: tuple[str, dict[str, str]]) -> None:
    text, expected = case
    doc = parse_ini(text)
    assert doc.values() == expected
    for entry in doc.entries:
        assert text[entry.span[0]:entry.span[1]] == entry.value


@given(ini_file(), st.data())
@settings(max_examples=200)
def test_an_edit_changes_exactly_one_value_and_nothing_else(case: tuple[str, dict[str, str]], data: st.DataObject) -> None:
    text, expected = case
    if not expected:
        return
    key = data.draw(st.sampled_from(sorted(expected)))
    new_value = data.draw(st.from_regex(r"[A-Za-z0-9.+-]{1,12}", fullmatch=True))
    raw = text.encode("utf-8")
    edited = SettingsEditor().edit(raw, "ini", {key: new_value})
    entry = parse_ini(text).entry(key)
    assert entry is not None
    start, end = entry.span
    assert edited.decode("utf-8") == text[:start] + new_value + text[end:]
    assert SettingsEditor().read_values(edited, "ini")[key.lower()] == new_value


@given(st.text(max_size=400))
@settings(max_examples=300)
def test_any_text_parses_or_is_refused_with_ini_error(text: str) -> None:
    try:
        doc = parse_ini(text)
    except IniError:
        return
    for entry in doc.entries:
        start, end = entry.span
        raw = text[start:end]
        assert raw == entry.value or (raw.startswith('"') and raw.endswith('"'))

from __future__ import annotations

import pytest

from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor

VIDEO = (
    '\ufeff"VideoConfig"\r\n{\r\n'
    '\t"setting.csm_coverage"\t\t"1"\r\n'
    '\t"setting.mat_vsync_mode"\t\t"0"\r\n'
    '\t"setting.r_lod_switch_scale"\t\t"0.600000"\r\n'
    '}\r\n\x00'
)
CFG = 'gfx_nvnUseLowLatency "0"\nbind_US_standard "w" "+forward" 0\nmat_fps 144\n'


def test_keyvalues_edit_changes_only_the_value_token() -> None:
    editor = SettingsEditor()
    raw = VIDEO.encode("utf-8")
    new = editor.edit(raw, "keyvalues", {"setting.csm_coverage": "0"})
    assert new == raw.replace(b'"setting.csm_coverage"\t\t"1"', b'"setting.csm_coverage"\t\t"0"')
    assert new.startswith(b"\xef\xbb\xbf") and new.endswith(b"}\r\n\x00")  # BOM, CRLF and NUL kept
    assert editor.read_values(new, "keyvalues")["setting.csm_coverage"] == "0"


def test_several_edits_in_one_file_keep_every_other_byte() -> None:
    editor = SettingsEditor()
    raw = VIDEO.encode("utf-8")
    new = editor.edit(raw, "keyvalues", {"setting.csm_coverage": "0", "setting.r_lod_switch_scale": "0.8"})
    expected = raw.replace(b'"1"', b'"0"', 1).replace(b'"0.600000"', b'"0.8"')
    assert new == expected


def test_cfg_edit_keeps_quoting_style() -> None:
    editor = SettingsEditor()
    new = editor.edit(CFG.encode("utf-8"), "cfg", {"gfx_nvnUseLowLatency": "1", "mat_fps": "300"})
    assert new.decode("utf-8") == 'gfx_nvnUseLowLatency "1"\nbind_US_standard "w" "+forward" 0\nmat_fps 300\n'


@pytest.mark.parametrize("value", ['1"', "1 2", "a\\b", "", "1\n", "x" * 65, "١"])
def test_values_that_could_break_the_file_are_refused(value: str) -> None:
    with pytest.raises(EditError):
        SettingsEditor().edit(VIDEO.encode("utf-8"), "keyvalues", {"setting.csm_coverage": value})


def test_missing_and_duplicate_keys_are_refused() -> None:
    editor = SettingsEditor()
    with pytest.raises(EditError, match="not in the file"):
        editor.edit(VIDEO.encode("utf-8"), "keyvalues", {"setting.nope": "0"})
    duplicated = '"VideoConfig" { "setting.a" "1" "setting.a" "2" }'.encode("utf-8")
    with pytest.raises(EditError, match="more than once"):
        editor.edit(duplicated, "keyvalues", {"setting.a": "0"})


@pytest.mark.parametrize(("fmt", "text", "key"), [
    ("keyvalues", VIDEO, "setting.csm_coverage"),
    ("cfg", CFG, "gfx_nvnUseLowLatency"),
])
def test_one_setting_named_twice_in_a_request_is_refused(fmt: str, text: str, key: str) -> None:
    raw = text.encode("utf-8")
    with pytest.raises(EditError, match="more than once"):
        SettingsEditor().edit(raw, fmt, {key: "0", key.upper(): "055"})


def test_non_utf8_and_unknown_formats_are_refused() -> None:
    editor = SettingsEditor()
    with pytest.raises(EditError):
        editor.edit("x".encode("utf-16"), "cfg", {"x": "1"})
    with pytest.raises(EditError):
        editor.edit(CFG.encode("utf-8"), "ini", {"x": "1"})

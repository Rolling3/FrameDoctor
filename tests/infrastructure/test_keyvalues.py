from __future__ import annotations

import pytest

from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.keyvalues import KeyValuesError, parse_keyvalues

VIDEOCONFIG = (
    '"VideoConfig"\r\n{\r\n'
    '\t"setting.cl_ragdoll_maxcount"\t\t"0"\r\n'
    '\t"setting.r_lod_switch_scale"\t\t"0.600000"\r\n'
    '\t// a comment line\r\n'
    '\t"setting.mat_vsync_mode"\t\t"0" [$WIN32]\r\n'
    '}\r\n'
)


def test_videoconfig_style_file_is_parsed_with_value_spans() -> None:
    root = parse_keyvalues(VIDEOCONFIG)
    block = root.child("VideoConfig")
    assert block is not None
    assert block.values() == {
        "setting.cl_ragdoll_maxcount": "0",
        "setting.r_lod_switch_scale": "0.600000",
        "setting.mat_vsync_mode": "0",
    }
    leaf = block.child("setting.r_lod_switch_scale")
    assert leaf is not None and leaf.span is not None
    start, end = leaf.span
    assert VIDEOCONFIG[start:end] == '"0.600000"'


def test_lookup_is_case_insensitive_for_steam_files() -> None:
    text = '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { "1172470" { "LaunchOptions" "+fps_max 300" } } } } } }'
    root = parse_keyvalues(text)
    node = root.path("userlocalconfigstore", "software", "valve", "steam", "apps", "1172470", "launchoptions")
    assert node is not None and node.value == "+fps_max 300"
    assert root.path("UserLocalConfigStore", "missing") is None


def test_escapes_and_unquoted_tokens() -> None:
    root = parse_keyvalues('key "a \\"quoted\\" \\\\ value" bare token')
    assert root.child("key").value == 'a "quoted" \\ value'  # type: ignore[union-attr]
    assert root.child("bare").value == "token"  # type: ignore[union-attr]


def test_duplicate_keys_keep_every_entry_and_values_returns_the_last() -> None:
    root = parse_keyvalues('"a" "1" "a" "2"')
    assert [c.value for c in root.children if c.key == "a"] == ["1", "2"]
    assert root.values()["a"] == "2"


@pytest.mark.parametrize(
    "broken",
    ['"VideoConfig" {', '"a" "unterminated', '}', '"a" { "b" "1" } }', '"lonely"'],
)
def test_broken_files_raise_a_clear_error(broken: str) -> None:
    with pytest.raises(KeyValuesError):
        parse_keyvalues(broken)


def test_bom_is_tolerated() -> None:
    assert parse_keyvalues('\ufeff"a" "1"').values() == {"a": "1"}


def test_cfg_lines_keep_values_binds_and_spans() -> None:
    text = (
        'gfx_nvnUseLowLatency "1"\n'
        'gfx_nvnUseLowLatencyBoost "0"\n'
        'bind_US_standard "w" "+forward" 0\n'
        '// comment\n'
        'cl_fovScale 1.55\n'
        '\n'
    )
    cfg = parse_cfg(text)
    assert cfg.values() == {
        "gfx_nvnUseLowLatency": "1",
        "gfx_nvnUseLowLatencyBoost": "0",
        "cl_fovScale": "1.55",
    }
    entry = cfg.entry("gfx_nvnUseLowLatency")
    assert entry is not None and text[entry.span[0] : entry.span[1]] == '"1"'
    assert len(cfg.binds) == 1


def test_trailing_nul_written_by_the_game_is_tolerated() -> None:
    # Apex writes videoconfig.txt with a NUL byte after the closing brace.
    assert parse_keyvalues('"VideoConfig"\n{\n\t"setting.a"\t\t"1"\n}\n\x00').child("VideoConfig").values() == {  # type: ignore[union-attr]
        "setting.a": "1"
    }

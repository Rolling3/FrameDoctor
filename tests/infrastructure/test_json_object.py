"""One-object JSON settings files: values, exact spans, and edits that keep every other byte."""

from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor
from framedoctor.infrastructure.formats.json_object import JsonError, parse_json_object

BOM = chr(0xFEFF)
COMPACT = (
    '{"setting_quality":"custom","sound_volume":1,"game_music_volume":0.699999988,"hold_aim":true,'
    '"cast_shadow_setting":"low","lod_bias_setting":1,"streamer_software_port":"","nothing":null,'
    '"controls":"{\\"bindings\\":[{\\"cast_shadow_setting\\":\\"high\\",\\"path\\":\\"<Mouse>/x\\"}]}"}'
)


def test_values_are_the_text_of_each_scalar() -> None:
    values = parse_json_object(COMPACT).values()
    assert values["setting_quality"] == "custom"
    assert values["game_music_volume"] == "0.699999988"  # the token as written, not a re-printed float
    assert values["hold_aim"] == "true" and values["nothing"] == "null" and values["streamer_software_port"] == ""
    assert values["cast_shadow_setting"] == "low"  # the copy inside the "controls" string is not a member


def test_spans_cover_exactly_each_value_token() -> None:
    for member in parse_json_object(COMPACT).members:
        start, end = member.span
        token = COMPACT[start:end]
        assert json.loads(token) == json.loads(COMPACT)[member.name]
        if member.kind == "string":
            assert token.startswith('"') and token.endswith('"')


def test_containers_are_listed_but_not_values() -> None:
    parsed = parse_json_object('{"a":{"b":1},"c":[1,2],"d":2}')
    assert [m.name for m in parsed.members] == ["a", "c", "d"]
    assert parsed.values() == {"d": "2"}


@pytest.mark.parametrize(
    "text",
    [BOM + '{"a":1}', ' \r\n\t{ "a" : 1 }\r\n', "{}", "  {  }  "],
)
def test_whitespace_bom_and_empty_objects_are_read(text: str) -> None:
    assert parse_json_object(text).values() in ({"a": "1"}, {})


@pytest.mark.parametrize(
    "text",
    [
        "", "[1,2]", "{", '{"a":1,}', '{"a" 1}', "{'a':1}", '{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}',
        '{"a":1}x', '{"a":1}{"b":2}', '{"a":"unterminated}', '{"a":01}', '{"a":1.}', '{"a":tru}',
        '{"a":' + "9" * 5000 + "}", '{"a":' + "[" * 100000 + "]" * 100000 + "}", '{"a":1}' + chr(0),
        '{"a":"tab\there"}', '{"a":1' + chr(0xA0) + "}",
    ],
)
def test_anything_that_is_not_one_json_object_is_refused(text: str) -> None:
    with pytest.raises(JsonError):
        parse_json_object(text)


def test_names_in_other_letter_case_are_one_setting_and_the_last_one_wins() -> None:
    assert parse_json_object('{"A":"1","a":"2","A":"3"}').values() == {"A": "3"}


def test_an_edit_changes_only_the_value_tokens() -> None:
    edited = SettingsEditor().edit(
        COMPACT.encode("utf-8"), "json",
        {"cast_shadow_setting": "disabled", "hold_aim": "false", "lod_bias_setting": "0.800000012"},
    ).decode("utf-8")
    expected = (COMPACT.replace('"cast_shadow_setting":"low"', '"cast_shadow_setting":"disabled"')
                .replace('"hold_aim":true', '"hold_aim":false').replace('"lod_bias_setting":1', '"lod_bias_setting":0.800000012'))
    assert edited == expected
    assert json.loads(edited)["controls"] == json.loads(COMPACT)["controls"]


def test_a_bom_and_surrounding_whitespace_stay_as_they_are() -> None:
    raw = (BOM + ' {"a":"low"}\r\n').encode("utf-8")
    assert SettingsEditor().edit(raw, "json", {"a": "high"}) == (BOM + ' {"a":"high"}\r\n').encode("utf-8")


@pytest.mark.parametrize(
    ("key", "value"),
    [("hold_aim", "0"), ("hold_aim", "True"), ("lod_bias_setting", "low"), ("lod_bias_setting", "1.5e"),
     ("lod_bias_setting", "+1"), ("lod_bias_setting", ".5"), ("nothing", "1"), ("controls", 'x"y')],
)
def test_a_value_must_keep_the_kind_of_token_it_replaces(key: str, value: str) -> None:
    # Refused before anything is spliced, not only by the check of the edited text.
    with pytest.raises(EditError, match="holds a|only plain values"):
        SettingsEditor().edit(COMPACT.encode("utf-8"), "json", {key: value})


def test_containers_and_repeated_names_are_never_edited() -> None:
    editor = SettingsEditor()
    with pytest.raises(EditError):
        editor.edit(b'{"a":{"b":1}}', "json", {"a": "1"})
    with pytest.raises(EditError):
        editor.edit(b'{"a":1,"A":2}', "json", {"a": "3"})
    with pytest.raises(EditError):
        editor.edit(b'{"a":[1],"A":2}', "json", {"a": "3"})  # a container spelled like the key still counts
    with pytest.raises(EditError):
        editor.edit(b'{"a":1}', "json", {"b": "2"})  # a missing key is never added
    with pytest.raises(EditError):
        editor.edit(b'{"a":1', "json", {"a": "2"})


def test_read_values_gives_the_last_value_of_each_name() -> None:
    assert SettingsEditor().read_values(COMPACT.encode("utf-8"), "json")["cast_shadow_setting"] == "low"


_SCALARS = st.one_of(
    st.booleans(), st.none(), st.integers(min_value=-10**12, max_value=10**12),
    st.floats(allow_nan=False, allow_infinity=False, width=32), st.text(max_size=12),
)
_NAMES = st.text(alphabet="abcdefghij_", min_size=1, max_size=8)


@given(st.dictionaries(_NAMES, _SCALARS, max_size=8), st.sampled_from([(",", ":"), (", ", ": ")]))
def test_any_flat_object_reads_back_with_exact_spans(data: dict[str, object], separators: tuple[str, str]) -> None:
    text = json.dumps(data, separators=separators)
    parsed = parse_json_object(text)
    assert [m.name for m in parsed.members] == list(data)
    for member in parsed.members:
        start, end = member.span
        assert json.loads(text[start:end]) == data[member.name]


@given(st.dictionaries(_NAMES, st.sampled_from(["low", "high", "disabled"]), min_size=1, max_size=6),
       st.sampled_from(["low", "medium", "maximum"]))
def test_any_string_edit_changes_one_value_and_nothing_else(data: dict[str, str], value: str) -> None:
    text = json.dumps(data, separators=(",", ":"))
    key = sorted(data)[0]
    edited = SettingsEditor().edit(text.encode("utf-8"), "json", {key: value}).decode("utf-8")
    assert json.loads(edited) == {**data, key: value}
    assert len(edited) - len(text) == len(value) - len(data[key])

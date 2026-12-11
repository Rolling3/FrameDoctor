"""Unity PlayerPrefs carried as bytes: names, values, edits."""

from __future__ import annotations

import struct

import pytest

from framedoctor.infrastructure.formats.prefs import (
    MAX_INLINE,
    REG_BINARY,
    REG_DWORD,
    PrefsError,
    RawValue,
    carried,
    deserialize,
    djb2,
    edit_settings,
    read_settings,
    serialize,
    setting_name,
)


def name(setting: str) -> str:
    return f"{setting}_h{djb2(setting)}"


def whole(setting: str, number: int) -> RawValue:
    return RawValue(name(setting), REG_DWORD, struct.pack("<i", number))


def decimal(setting: str, number: float) -> RawValue:
    return RawValue(name(setting), REG_DWORD, struct.pack("<d", struct.unpack("<f", struct.pack("<f", number))[0]))


def text(setting: str, value: str) -> RawValue:
    return RawValue(name(setting), REG_BINARY, value.encode("utf-8") + b"\x00")


def test_the_hash_is_the_one_unity_writes() -> None:
    # Names and hashes as Unity wrote them in a game's key on Windows.
    assert djb2("Screenmanager Resolution Width") == 182942802
    assert djb2("UnityGraphicsQuality") == 1669003810


def test_a_setting_is_named_without_its_hash() -> None:
    assert setting_name(name("MasterVolume")) == "MasterVolume"
    assert setting_name("MasterVolume_h1") is None  # the wrong hash: not a PlayerPrefs value
    assert setting_name("MasterVolume") is None
    assert setting_name(name("unity.cloud_userid")) is None  # Unity's own services
    assert setting_name(name("76561198012345678_Volume")) is None  # kept per account
    assert setting_name(name("Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G1_Stingers")) is None  # a Firebase account id
    assert setting_name(name("active_battle_pass_Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G")) is None
    assert setting_name(name("Sensitivity 2")) == "Sensitivity 2"


def test_the_three_kinds_read_as_the_menu_shows_them() -> None:
    raw = serialize([whole("Quality", 3), whole("Offset", -2), decimal("MasterVolume", 0.565),
                     decimal("RenderScale", 1.0), text("VSync", "True"), text("Language", "English"),
                     text("Width", "1920")])
    settings, repeated, floats = read_settings(raw)
    assert settings == {"Quality": "3", "Offset": "-2", "MasterVolume": "0.565", "RenderScale": "1.0",
                        "VSync": "True", "Language": "English", "Width": "1920"}
    assert repeated == frozenset()
    assert floats == frozenset({"mastervolume", "renderscale"})  # "Width" is text, "Quality" a whole number


def test_values_that_are_not_settings_are_left_out() -> None:
    raw = serialize([
        RawValue("SomethingElse", 1, "x\x00".encode("utf-16-le")),  # REG_SZ, not Unity's
        RawValue(name("Odd"), REG_DWORD, b"\x01\x02"),  # neither 4 nor 8 bytes
        RawValue(name("NoNul"), REG_BINARY, b"abc"),
        RawValue(name("InnerNul"), REG_BINARY, b"a\x00b\x00"),
        RawValue(name("Latin1"), REG_BINARY, b"\xe9\x00"),
        RawValue(name("Double"), REG_DWORD, struct.pack("<d", 0.1)),  # not a 32-bit float
        whole("Kept", 1),
    ])
    assert read_settings(raw)[0] == {"Kept": "1"}


def test_the_keys_unnamed_default_value_is_carried_and_left_alone() -> None:
    default = RawValue("", 1, "x\x00".encode("utf-16-le"))  # REG_SZ (Default), set by another program
    raw = serialize([default, whole("Quality", 3)])
    assert deserialize(raw) == [default, whole("Quality", 3)]
    assert read_settings(raw)[0] == {"Quality": "3"}
    edited = edit_settings(raw, {"Quality": "1"})
    assert deserialize(edited) == [default, whole("Quality", 1)]


def test_the_bytes_of_a_key_do_not_depend_on_the_order_windows_lists_them() -> None:
    values = [whole("b", 1), whole("A", 2), text("c", "x")]
    assert serialize(values) == serialize(list(reversed(values)))
    assert deserialize(serialize(values)) == sorted(values, key=lambda v: v.name.casefold())


def test_a_long_value_is_carried_as_its_hash_and_shown_as_text() -> None:
    big = carried(name("SaveBlob"), REG_BINARY, b"{" + b"1" * MAX_INLINE + b"}\x00")
    assert big.data is None and big.size == MAX_INLINE + 3
    assert deserialize(serialize([big])) == [big]
    assert read_settings(serialize([big]))[0] == {"SaveBlob": f"({MAX_INLINE + 3} bytes)"}
    assert carried(name("Plain"), REG_BINARY, b"1" * 64 + b"\x00").data is not None  # a plain value stays whole


@pytest.mark.parametrize("raw", [b"", b"[]", b'{"format":"other","values":[]}', b"\xff",
                                 b'{"format":"unity-prefs-1","values":[["a",4,"zz"]]}',
                                 b'{"format":"unity-prefs-1","values":[["a",4,"00"],["A",4,"00"]]}',
                                 b'{"format":"unity-prefs-1","values":[["a",true,"00"]]}',
                                 b'{"format":"unity-prefs-1","values":[],"x":1}'])
def test_anything_else_is_refused(raw: bytes) -> None:
    with pytest.raises(PrefsError):
        deserialize(raw)


def test_an_edit_keeps_the_kind_and_touches_nothing_else() -> None:
    values = [whole("Quality", 3), decimal("MasterVolume", 0.565), text("VSync", "True"), text("Width", "1920"),
              text("Language", "English"), RawValue("Other", 1, b"x\x00\x00\x00")]
    raw = serialize(values)
    edited = edit_settings(raw, {"quality": "1", "MasterVolume": "0.8000000", "VSync": "False", "Width": "2560"})
    after = {v.name: v for v in deserialize(edited)}
    assert after[name("Quality")].data == struct.pack("<i", 1)
    assert after[name("MasterVolume")].data == struct.pack("<d", struct.unpack("<f", struct.pack("<f", 0.8))[0])
    assert after[name("VSync")].data == b"False\x00"
    assert after[name("Width")].data == b"2560\x00"
    assert after[name("Language")] == text("Language", "English")
    assert after["Other"] == values[-1]
    assert read_settings(edited)[0]["MasterVolume"] == "0.8"


@pytest.mark.parametrize(("key", "value"), [
    ("Quality", "1.5"),  # a whole number stays whole
    ("Quality", "3000000000"),  # past a 32-bit integer
    ("MasterVolume", "1e3"),
    ("MasterVolume", "0.80000001"),  # more digits than a 32-bit float keeps
    ("VSync", "1"),  # a true/false word stays one
    ("Width", "true"),  # a number stays one
    ("Language", "French"),  # text that is not true/false or a number is never written
    ("Missing", "1"),
    ("Quality", "1;2"),  # not a plain value
])
def test_an_edit_that_would_change_the_kind_is_refused(key: str, value: str) -> None:
    raw = serialize([whole("Quality", 3), decimal("MasterVolume", 0.5), text("VSync", "True"),
                     text("Width", "1920"), text("Language", "English")])
    with pytest.raises(PrefsError):
        edit_settings(raw, {key: value})


def test_a_setting_is_never_added_and_a_long_value_never_written() -> None:
    raw = serialize([whole("Quality", 3), carried(name("Blob"), REG_BINARY, b"1" * (MAX_INLINE + 1) + b"\x00")])
    with pytest.raises(PrefsError):
        edit_settings(raw, {"New": "1"}, added=["New"])
    with pytest.raises(PrefsError):
        edit_settings(raw, {"Blob": "1"})


def test_two_values_holding_one_setting_are_never_changed() -> None:
    first = whole("Quality", 3)
    second = RawValue(f"quality_h{djb2('quality')}", REG_DWORD, struct.pack("<i", 2))
    settings, repeated, _ = read_settings(serialize([first, second]))
    assert repeated == frozenset({"quality"})
    with pytest.raises(PrefsError):
        edit_settings(serialize([first, second]), {"Quality": "1"})

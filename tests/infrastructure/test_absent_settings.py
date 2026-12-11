"""Options a game leaves out of its file while they are off or zero (ROB RUN).

A missing key means the value the profile names (``Recommendation.absent``);
a change to another value adds the key at the end of the JSON object, and
verify and the recovery checks understand both directions.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from framedoctor.application.apply import apply_tweaks, verify_latest
from framedoctor.application.errors import StaleFileError
from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import CompareStatus, Mode, tuned_profile
from framedoctor.domain.tweaks import Tweak, TweakError, build_tweaks, check_tweaks
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor
from framedoctor.infrastructure.games.robrun import RobRunSettingsReader
from tests.infrastructure.test_robrun import (
    ACCOUNT,
    FOLDER,
    FakeSystem,
    file_name,
    make_local_low,
    make_steam,
    services,
    settings_text,
)

BALANCED = tuned_profile("robrun", Mode.BALANCED)


def without(text: str, key: str) -> str:
    """The settings text as the game saves it when ``key`` is off: the member is left out."""
    data = json.loads(text)
    del data[key]
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def scan(tmp_path: Path, low: Path, profile=BALANCED):  # type: ignore[no-untyped-def]
    return scan_game(profile, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())


# ---- the editor -------------------------------------------------------------


def test_a_missing_key_is_added_after_the_last_member_and_nothing_else_moves() -> None:
    raw = b'{"a":1,"b":"x","c":{"d":true}}'
    out = SettingsEditor().edit(raw, "json", {"hbao_setting": "true", "a": "2"}, added=["hbao_setting"])
    assert out == b'{"a":2,"b":"x","c":{"d":true},"hbao_setting":true}'
    assert json.loads(out)["hbao_setting"] is True


def test_numbers_can_be_added_and_an_empty_object_gets_its_first_member() -> None:
    editor = SettingsEditor()
    assert editor.edit(b"{}", "json", {"frame_rate_setting": "4"}, added=["frame_rate_setting"]) == (
        b'{"frame_rate_setting":4}')
    bom = chr(0xFEFF).encode("utf-8")
    assert editor.edit(bom + b' { } ', "json", {"x": "false"}, added=["x"]) == bom + b' {"x":false } '


@pytest.mark.parametrize(
    ("raw", "changes", "added", "message"),
    [
        (b'{"a":1}', {"a": "true"}, ["a"], "already in the file"),
        (b'{"A":{"x":1}}', {"a": "1"}, ["a"], "already in the file"),  # a container with that name counts
        (b'{"a":1}', {"b": "text"}, ["b"], "only plain names"),  # text is never added: its kind is unknown
        (b'{"a":1}', {"b c": "1"}, ["b c"], "plain values|only plain names"),
        (b'{"a":1}', {"b\\": "1"}, ["b\\"], "only plain names"),
        (b'{"a":1}', {}, ["b"], "has no value"),
    ],
)
def test_adding_refuses_anything_it_cannot_write_exactly(raw: bytes, changes: dict[str, str], added: list[str],
                                                         message: str) -> None:
    with pytest.raises(EditError, match=message):
        SettingsEditor().edit(raw, "json", changes, added=added)


@pytest.mark.parametrize(
    ("fmt", "raw"),
    [("ini", b"[A]\nx=1\n"), ("cfg", b'x "1"\n'), ("keyvalues", b'"VideoConfig"\n{\n\t"x"\t\t"1"\n}\n')],
)
def test_settings_are_only_added_to_json_files(fmt: str, raw: bytes) -> None:
    with pytest.raises(EditError, match="only added to JSON"):
        SettingsEditor().edit(raw, fmt, {"y": "1"}, added=["y"])


def test_a_key_that_is_not_in_the_file_is_still_refused_unless_it_is_to_be_added() -> None:
    with pytest.raises(EditError, match="not in the file"):
        SettingsEditor().edit(b'{"a":1}', "json", {"b": "1"})


# ---- comparison and the plan ------------------------------------------------


def test_a_missing_key_compares_as_the_value_its_absence_means(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: without(settings_text(crossfade="false"), "lod_cross_fade_setting")})
    by_key = {c.recommendation.key: c for c in scan(tmp_path, low, tuned_profile("robrun")).comparisons}
    for key in ("lod_cross_fade_setting", "vsync_setting", "frame_rate_setting", "hbao_setting",
                "screen_space_reflections_setting"):
        assert by_key[key].from_default and by_key[key].status is CompareStatus.MATCHES, key


def test_balanced_adds_the_options_it_turns_on(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    tweaks = {t.key: t for t in build_tweaks(BALANCED, scan(tmp_path, low).comparisons)}
    reflections = tweaks["screen_space_reflections_setting"]
    assert reflections.added and reflections.expected == "false" and reflections.value == "true"
    assert not tweaks["cast_shadow_setting"].added
    assert "hbao_setting" not in tweaks and "vsync_setting" not in tweaks  # off in Balanced, already off


def test_a_tweak_may_add_a_key_only_when_the_profile_says_what_its_absence_means() -> None:
    bad = Tweak("settings", "cast_shadow_setting", "low", "medium", "Shadows", added=True)
    with pytest.raises(TweakError, match="cannot be added"):
        check_tweaks(BALANCED, [bad])
    same = Tweak("settings", "screen_space_reflections_setting", "false", "false", "x", added=True)
    with pytest.raises(TweakError):
        check_tweaks(tuned_profile("robrun"), [same])


# ---- apply and verify -------------------------------------------------


def test_apply_adds_the_keys_after_the_old_members_and_logs_them(tmp_path: Path) -> None:
    original = settings_text().encode("utf-8")
    low = make_local_low(tmp_path, {ACCOUNT: original.decode("utf-8")})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    svc = services(tmp_path, low)
    tweaks = build_tweaks(BALANCED, scan(tmp_path, low).comparisons)
    apply_tweaks(BALANCED, tweaks, svc)
    written = json.loads(target.read_bytes())
    assert written["screen_space_reflections_setting"] is True
    assert written["cast_shadow_setting"] == "medium" and written["lod_bias_setting"] == 0.899999976
    assert list(written)[: len(json.loads(original))] == list(json.loads(original))  # old members keep their order
    assert all(c.status == "kept" for c in verify_latest(BALANCED, svc).checks)
    (record,) = FileChangeLog(tmp_path / "data").records("robrun")
    assert any(t.added for t in record.tweaks)


def test_the_game_leaving_out_a_key_that_was_turned_off_counts_as_kept(tmp_path: Path) -> None:
    """What the real game did after LOD crossfade was turned off: its next save left the key out."""
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    performance = tuned_profile("robrun")
    svc = services(tmp_path, low)
    apply_tweaks(performance, build_tweaks(performance, scan(tmp_path, low, performance).comparisons), svc)
    target.write_text(without(target.read_text(encoding="utf-8"), "lod_cross_fade_setting"), encoding="utf-8")
    checks = {c.key: c.status for c in verify_latest(performance, svc).checks}
    assert checks["lod_cross_fade_setting"] == "kept"


def test_the_game_leaving_out_an_added_key_again_is_a_revert(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    svc = services(tmp_path, low)
    apply_tweaks(BALANCED, build_tweaks(BALANCED, scan(tmp_path, low).comparisons), svc)
    target.write_text(without(target.read_text(encoding="utf-8"), "screen_space_reflections_setting"),
                      encoding="utf-8")
    checks = {c.key: c.status for c in verify_latest(BALANCED, svc).checks}
    assert checks["screen_space_reflections_setting"] == "reverted"


def test_a_replaced_key_the_game_leaves_out_again_is_a_revert(tmp_path: Path) -> None:
    """The file held V-Sync explicitly as off ("0"); Quality on a 60 Hz display caps the frame rate,
    and when the game later leaves the frame-rate key out it is back to Unlimited, the old value."""
    data = json.loads(settings_text())
    data["frame_rate_setting"] = 0
    low = make_local_low(tmp_path, {ACCOUNT: json.dumps(data, separators=(",", ":"))})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    from framedoctor.domain.hardware import Hardware

    quality = tuned_profile("robrun", Mode.QUALITY, Hardware(refresh_hz=60))
    svc = services(tmp_path, low)
    tweaks = build_tweaks(quality, scan(tmp_path, low, quality).comparisons)
    frame = next(t for t in tweaks if t.key == "frame_rate_setting")
    assert not frame.added and frame.expected == "0" and frame.value == "2"
    apply_tweaks(quality, tweaks, svc)
    target.write_text(without(target.read_text(encoding="utf-8"), "frame_rate_setting"), encoding="utf-8")
    checks = {c.key: c.status for c in verify_latest(quality, svc).checks}
    assert checks["frame_rate_setting"] == "reverted"


def test_a_key_that_appeared_since_the_scan_stops_the_apply(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    tweaks = build_tweaks(BALANCED, scan(tmp_path, low).comparisons)
    data = json.loads(target.read_bytes())
    data["screen_space_reflections_setting"] = True  # the player turned it on in the menu meanwhile
    target.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    before = target.read_bytes()
    with pytest.raises(StaleFileError, match="now in the file"):
        apply_tweaks(BALANCED, tweaks, services(tmp_path, low))
    assert target.read_bytes() == before


def test_change_records_without_the_added_flag_still_load(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    performance = tuned_profile("robrun")
    apply_tweaks(performance, build_tweaks(performance, scan(tmp_path, low, performance).comparisons),
                 services(tmp_path, low))
    store = FileChangeLog(tmp_path / "data")
    (record,) = store.records("robrun")
    path = tmp_path / "data" / "changes" / "robrun" / f"{record.change_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for tweak in data["tweaks"]:
        tweak.pop("added")
    path.write_text(json.dumps(data), encoding="utf-8")
    assert [t.added for t in store.records("robrun")[0].tweaks] == [False] * len(data["tweaks"])
    data["tweaks"][0]["added"] = "yes"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert store.records("robrun") == []  # a damaged record is skipped, never trusted

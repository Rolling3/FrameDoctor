from __future__ import annotations

import pytest

from framedoctor.domain.profiles import APEX, compare_settings
from framedoctor.domain.tweaks import TweakError, build_tweaks

VALUES = {
    "videoconfig": {"setting.csm_coverage": "1", "setting.mat_vsync_mode": "0", "setting.particle_cpu_level": "2"},
    "settings_cfg": {"gfx_nvnUseLowLatency": "1"},
    "launch_options": {"+fps_max": "244"},
}


def test_tweaks_come_only_from_menu_producible_differences_in_writable_files() -> None:
    tweaks = build_tweaks(APEX, compare_settings(APEX, VALUES))
    assert {(t.file_id, t.key, t.expected, t.value) for t in tweaks} == {
        ("videoconfig", "setting.csm_coverage", "1", "0"),
        ("videoconfig", "setting.particle_cpu_level", "2", "0"),
    }
    assert all(t.file_id != "launch_options" for t in tweaks)  # launcher files are never written


def test_a_selection_limits_the_tweaks() -> None:
    tweaks = build_tweaks(APEX, compare_settings(APEX, VALUES), only={"setting.csm_coverage"})
    assert [t.key for t in tweaks] == ["setting.csm_coverage"]


def test_unknown_or_unwritable_selection_is_an_error() -> None:
    with pytest.raises(TweakError, match="not a proposed change"):
        build_tweaks(APEX, compare_settings(APEX, VALUES), only={"setting.mat_vsync_mode"})
    with pytest.raises(TweakError, match="not a proposed change"):
        build_tweaks(APEX, compare_settings(APEX, VALUES), only={"+fps_max"})


def test_menu_producible_changes_in_files_that_are_never_written_are_skipped() -> None:
    from dataclasses import replace as dc_replace

    files =tuple(dc_replace(f, base=None, relative=None) if f.file_id == "settings_cfg" else f for f in APEX.files)
    profile = dc_replace(APEX, files=files)
    values = {"videoconfig": {}, "settings_cfg": {"gfx_nvnUseLowLatency": "0"}}
    tweaks = build_tweaks(profile, compare_settings(profile, values))
    assert all(t.file_id != "settings_cfg" for t in tweaks)


def test_only_names_a_change_in_any_letter_case() -> None:
    tweaks = build_tweaks(APEX, compare_settings(APEX, VALUES), only={"SETTING.CSM_COVERAGE"})
    assert [t.key for t in tweaks] == ["setting.csm_coverage"]


@pytest.mark.parametrize("spelling", ["1e2", "+1", "01", "1.0", " 1"])
def test_a_value_equal_only_as_a_number_is_refused(spelling: str) -> None:
    # The range check compares numbers; the game reads the text the menu writes.
    from framedoctor.domain.profiles import THE_FINALS
    from framedoctor.domain.tweaks import Tweak, TweakError, check_tweaks

    rec = next(r for r in THE_FINALS.recommendations if r.menu_producible and r.file == "gameusersettings"
               and r.recommended.isdigit())
    with pytest.raises(TweakError):
        check_tweaks(THE_FINALS, [Tweak(rec.file, rec.key, expected="x", value=spelling, menu_label="")])
    check_tweaks(THE_FINALS, [Tweak(rec.file, rec.key, expected="x", value=rec.recommended, menu_label="")])

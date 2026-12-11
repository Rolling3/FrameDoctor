from __future__ import annotations

import pytest

from framedoctor.domain.profiles import APEX, CompareStatus, ValueRange, compare_settings, get_profile


def test_value_range_accepts_listed_values_and_numeric_bounds() -> None:
    listed = ValueRange(allowed=("0", "1", "2"))
    assert listed.accepts("1") and not listed.accepts("3") and not listed.accepts("")
    numeric = ValueRange(minimum=0.6, maximum=1.0)
    assert numeric.accepts("0.600000") and numeric.accepts("1") and not numeric.accepts("1.2")
    assert not numeric.accepts("abc") and not numeric.accepts("nan") and not numeric.accepts("inf")


@pytest.mark.parametrize("pad", [chr(0xA0), chr(0x2003), chr(0x3000), chr(0x1F), chr(0x85), chr(0x2028), chr(0x0B)])
def test_only_ascii_whitespace_is_trimmed_from_values(pad: str) -> None:
    from framedoctor.domain.profiles import same_value

    boolean = ValueRange(allowed=("0", "1"))
    assert boolean.accepts(" 1\t") and same_value("1\r\n", "1")
    assert not same_value("1" + pad, "1") and not same_value(pad + "1", "1")
    assert not boolean.accepts("1" + pad)


def test_zero_with_an_exponent_beyond_decimal_range_is_still_zero() -> None:
    from framedoctor.domain.profiles import same_value

    assert same_value("0e99999999999999999999", "0") and same_value("-0.0E-99999999999999999999", "0")
    assert not same_value("1e99999999999999999999", "0")


def test_a_key_spelled_twice_reads_the_last_spelling_as_the_editor_does() -> None:
    from framedoctor.domain.profiles import lookup_value

    assert lookup_value({"setting.csm_coverage": "1", "SETTING.CSM_COVERAGE": "0"}, "setting.csm_coverage") == "0"
    assert lookup_value({"Setting.A": "1"}, "setting.a") == "1"
    assert lookup_value({"setting.a": "1"}, "setting.b") is None


def test_numbers_compare_by_value_not_text() -> None:
    values = {"videoconfig": {"setting.r_lod_switch_scale": "0.600000"}}
    result = {c.recommendation.key: c for c in compare_settings(APEX, values)}
    assert result["setting.r_lod_switch_scale"].status is CompareStatus.MATCHES


def test_missing_file_and_missing_key_are_reported_not_guessed() -> None:
    result = compare_settings(APEX, {"videoconfig": {}})
    statuses = {c.recommendation.key: c.status for c in result}
    assert statuses["setting.mat_vsync_mode"] is CompareStatus.MISSING
    assert all(c.current is None for c in result if c.recommendation.file == "settings_cfg")
    assert {c.status for c in result if c.recommendation.file == "settings_cfg"} == {CompareStatus.FILE_NOT_FOUND}


def test_out_of_range_current_value_is_flagged() -> None:
    result = compare_settings(APEX, {"videoconfig": {"setting.particle_cpu_level": "7"}})
    status = {c.recommendation.key: c.status for c in result}["setting.particle_cpu_level"]
    assert status is CompareStatus.UNEXPECTED_VALUE


def test_differing_value_is_a_proposed_change() -> None:
    result = compare_settings(APEX, {"videoconfig": {"setting.mat_vsync_mode": "1"}})
    change = {c.recommendation.key: c for c in result}["setting.mat_vsync_mode"]
    assert change.status is CompareStatus.DIFFERS and change.current == "1"


def test_every_recommendation_is_valid_against_its_own_range_and_explained() -> None:
    for rec in APEX.recommendations:
        assert rec.allowed.accepts(rec.recommended), rec.key
        assert rec.reason_ar.strip() and rec.menu_label.strip()
        assert rec.file in {f.file_id for f in APEX.files}


def test_profile_lookup() -> None:
    assert get_profile("apex") is APEX
    with pytest.raises(KeyError):
        get_profile("nope")


def test_apex_profile_never_lowers_render_resolution() -> None:
    keys = {r.key for r in APEX.recommendations}
    assert not keys & {"setting.defaultres", "setting.defaultresheight"}
    dvs = [r for r in APEX.recommendations if r.key == "setting.dvs_enable"]
    assert dvs and dvs[0].recommended == "0"  # dynamic resolution off: stay at native

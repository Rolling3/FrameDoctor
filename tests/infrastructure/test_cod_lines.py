"""Call of Duty settings text files: what counts as a setting, and edits that write only a listed value."""

from __future__ import annotations

from pathlib import Path

import pytest

from framedoctor.application.apply import ApplyServices, apply_tweaks, verify_latest
from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import CALL_OF_DUTY, Mode, tuned_profile
from framedoctor.domain.tweaks import build_tweaks
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.cod_lines import parse_cod
from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor
from framedoctor.infrastructure.games.profile_files import ProfileFilesReader
from framedoctor.infrastructure.settings_files import KnownFolderFiles
from tests.application.test_apply import Clock, FakeProcesses, NoGuard
from tests.infrastructure.test_generic_apply import NoFacts

SAMPLE = (
    "1\n\n\n//\n// Graphics\n\n"
    "// Shadow quality level\n"
    "ShadowQuality@0;3981;58629 = Very_Low // one of Very_Low, Low, Medium, High, Very_High\n\n"
    "NvidiaReflex@0;33761;11445 = Enabled + boost // one of Disabled, Enabled, Enabled + boost\n"
    "SSRQuality@0;63075;11445 = Off // one of Off, Low, Medium, High\n"
    "SSRQuality@1;63075;43096 = Off // one of Off, Low, Medium, High\n"
    "TextureQuality@0;61129;7764 = 1 // 0 to 3\n"
    "VideoMemoryScaleMP@0;59710;7707 = 0.900000 // 0.000000 to 2.000000\n"
    "CapFps@0;57752;20945 = false\n"
    "Resolution@0;56178;35888 = Auto:2560x1440\n"
    "MaxFpsInGame@0;1;2 = \n"
)


def test_settings_are_addressed_by_name_and_slot_with_the_values_the_file_lists() -> None:
    parsed = parse_cod(SAMPLE)
    values = parsed.values()
    assert values["SSRQuality@0"] == "Off" and values["SSRQuality@1"] == "Off"
    assert values["NvidiaReflex@0"] == "Enabled + boost" and values["MaxFpsInGame@0"] == ""
    shadow = parsed.entries[0]
    assert shadow.options == ("Very_Low", "Low", "Medium", "High", "Very_High")
    assert SAMPLE[shadow.span[0]:shadow.span[1]] == "Very_Low"
    assert next(e for e in parsed.entries if e.name == "TextureQuality@0").bounds == (0.0, 3.0)
    assert parsed.other == ["1"]


def test_an_edit_changes_only_the_value_and_keeps_ids_and_comments() -> None:
    edited = SettingsEditor().edit(SAMPLE.encode(), "codtxt", {"ShadowQuality@0": "Medium",
                                                                "NvidiaReflex@0": "Enabled", "SSRQuality@1": "Low",
                                                                "TextureQuality@0": "2", "CapFps@0": "true",
                                                                "VideoMemoryScaleMP@0": "0.850000"})
    expected = (SAMPLE.replace("= Very_Low //", "= Medium //").replace("= Enabled + boost //", "= Enabled //")
                .replace("43096 = Off", "43096 = Low").replace("= 1 // 0 to 3", "= 2 // 0 to 3")
                .replace("CapFps@0;57752;20945 = false", "CapFps@0;57752;20945 = true")
                .replace("= 0.900000 //", "= 0.850000 //"))
    assert edited == expected.encode()


@pytest.mark.parametrize(("key", "value"), [
    ("ShadowQuality@0", "Epic"),  # not in the file's list
    ("ShadowQuality@0", "medium"),  # the list is matched exactly
    ("TextureQuality@0", "4"),  # outside "0 to 3"
    ("TextureQuality@0", "1e0"),
    ("TextureQuality@0", "1.5"),  # a whole-number setting
    ("TextureQuality@0", "02"),
    ("VideoMemoryScaleMP@0", "0.85"),  # written with six places
    ("VideoMemoryScaleMP@0", "1"),
    ("CapFps@0", "yes"),
    ("Resolution@0", "Auto"),  # no list and not a boolean: never written
    ("ShadowQuality@0", "Low // x"),
    ("ShadowQuality@0", "Low\nInjected@0;1;2 = x"),
    ("ShadowQuality@0", " Low"),
])
def test_values_outside_the_files_own_list_are_refused(key: str, value: str) -> None:
    with pytest.raises(EditError):
        SettingsEditor().edit(SAMPLE.encode(), "codtxt", {key: value})


def test_the_profile_s_values_are_all_in_the_real_lists() -> None:
    """Every value any mode writes is one the game lists for that setting (checked on the sample's keys)."""
    for mode in Mode:
        for rec in tuned_profile("callofduty", mode).recommendations:
            assert rec.allowed.accepts(rec.recommended), (rec.key, rec.recommended)
            assert "@" in rec.key


def test_apply_and_verify_on_the_current_titles_file(tmp_path: Path) -> None:
    target = tmp_path / "Activision" / "Call of Duty" / "players" / "s.1.0.cod26.txt"
    target.parent.mkdir(parents=True)
    target.write_bytes(SAMPLE.encode())
    files = KnownFolderFiles({"local_app_data": tmp_path}, accounts={})
    services = ApplyServices(files=files, editor=SettingsEditor(), changes=FileChangeLog(tmp_path / "data"),
                             processes=FakeProcesses(), guard=NoGuard(), clock=Clock())
    profile = tuned_profile("callofduty", Mode.BALANCED)
    report = scan_game(profile, ProfileFilesReader(None, files), NoFacts())
    tweaks = build_tweaks(profile, report.comparisons)
    assert {(t.key, t.value) for t in tweaks} == {("ShadowQuality@0", "Medium"), ("NvidiaReflex@0", "Enabled"),
                                                   ("SSRQuality@0", "Low"), ("SSRQuality@1", "Low")}
    apply_tweaks(profile, tweaks, services)
    assert all(c.status == "kept" for c in verify_latest(profile, services).checks)
    target.write_bytes(SAMPLE.encode())  # the game wrote its old values back
    assert {c.status for c in verify_latest(profile, services).checks} == {"reverted"}
    assert CALL_OF_DUTY.process_names == ("cod.exe",)


@pytest.mark.parametrize("end", ['\x00', '\n\x00', '\x00\x00'])
def test_a_nul_after_the_last_line_is_not_part_of_its_value_or_its_list(end: str) -> None:
    raw = ("1\nShadow@0;1;2 = Low // one of Low, High" + end).encode()
    editor = SettingsEditor()
    assert editor.read_values(raw, "codtxt") == {"shadow@0": "Low"}
    assert editor.edit(raw, "codtxt", {"Shadow@0": "High"}) == raw.replace(b"= Low", b"= High")
    bare = ("1\nShadow@0;1;2 = Low" + end).encode()
    assert editor.read_values(bare, "codtxt") == {"shadow@0": "Low"}


def test_textures_follow_video_memory_and_balanced_stays_at_high_or_below() -> None:
    from framedoctor.domain.hardware import GB, Hardware

    def texture(mode: Mode, gigabytes: float | None) -> str:
        hw = Hardware(vram_mb=None if gigabytes is None else gigabytes * GB)
        rows = {r.key: r for r in tuned_profile("callofduty", mode, hw).recommendations}
        return rows["TextureQuality@0"].recommended

    assert [texture(Mode.QUALITY, g) for g in (2, 4, 6, 8, 12)] == ["3", "2", "1", "1", "0"]
    assert [texture(Mode.BALANCED, g) for g in (2, 4, 6, 8, 12)] == ["3", "2", "1", "1", "1"]
    assert texture(Mode.BALANCED, None) == texture(Mode.QUALITY, None) == "1"  # memory unknown: High, as before

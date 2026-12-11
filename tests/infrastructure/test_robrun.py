"""ROB RUN: finding the settings file of the right Steam account, reading its JSON
and changing it safely (synthetic files only; the account ids are made up)."""

from __future__ import annotations

import _winapi
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from framedoctor.application.apply import (
    ApplyServices,
    GameRunningError,
    WriteBlockedError,
    apply_tweaks,
    verify_latest,
)
from framedoctor.application.errors import NothingRecordedError
from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import ROB_RUN, STEAM_ID64, CompareStatus
from framedoctor.domain.system import SystemFacts
from framedoctor.domain.tweaks import build_tweaks
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.robrun import RobRunSettingsReader
from framedoctor.infrastructure.privacy import redact_path, redact_text
from framedoctor.infrastructure.settings_files import KnownFolderFiles

ACCOUNT = "76561197960265827"
OTHER = "76561197960278073"
FOLDER = ("Kefir", "ROB RUN", "settings")


def settings_text(shadows: str = "low", crossfade: str = "true", lod: str = "1", scale: str = "1") -> str:
    controls = json.dumps({"bindings": [{"action": "cast_shadow_setting", "path": "<Mouse>/forwardButton"}]},
                          separators=(",", ":"))
    return (
        '{"setting_quality":"custom","sound_volume":1,"game_music_volume":0.699999988,'
        f'"anti_aliasing_mode_id_setting":"disabled","render_scale_setting":{scale},'
        f'"cast_shadow_setting":"{shadows}","lod_bias_setting":{lod},"lod_cross_fade_setting":{crossfade},'
        '"settings_grass":"low","grass_vibile_distance_factor_setting":"low","settings_water":"minimum",'
        '"renderers_culling_preset_id_setting":"low","anisotropic_filtering":2,'
        '"streaming_mipmaps_memory_budget":1280,"global_texture_mipmap_limit":2,"fullscreen_setting":true,'
        '"resolution_setting":"2560x1440","streamer_software_secret":"",'
        f'"controls":{json.dumps(controls)}}}'
    )


def file_name(account: str) -> str:
    return f"settings_steam_4262460_{account}.dat"


def make_local_low(tmp_path: Path, files: dict[str, str]) -> Path:
    low = tmp_path / "AppData" / "LocalLow"
    folder = low.joinpath(*FOLDER)
    folder.mkdir(parents=True)
    for account, text in files.items():
        (folder / file_name(account)).write_bytes(text.encode("utf-8"))
    return low


def make_steam(tmp_path: Path, recent: str | None) -> Path:
    root = tmp_path / "Steam"
    install = root / "steamapps" / "common" / "Rob Run"
    install.mkdir(parents=True)
    (install / "ROB RUN.exe").write_bytes(b"")
    (root / "steamapps" / "appmanifest_4262460.acf").write_text(
        '"AppState" { "appid" "4262460" "installdir" "Rob Run" }', encoding="utf-8")
    if recent is not None:
        (root / "config").mkdir()
        (root / "config" / "loginusers.vdf").write_text(
            '"users" { "%s" { "MostRecent" "0" } "%s" { "MostRecent" "1" } }'
            % (OTHER if recent != OTHER else ACCOUNT, recent), encoding="utf-8")
    return root


class FakeSystem:
    def read(self, game_executables: tuple[Path, ...]) -> SystemFacts:
        self.executables = game_executables
        return SystemFacts()


class FakeProcesses:
    def __init__(self, running: list[str] | None = None) -> None:
        self.names = running or []

    def running(self, names: tuple[str, ...]) -> list[str]:
        wanted = {n.lower() for n in names}
        return [n for n in self.names if n.lower() in wanted]


class NoGuard:
    def blocked_reason(self, path: Path) -> str | None:
        return None


class Clock:
    def now(self) -> datetime:
        return datetime(2026, 11, 23, 12, 0, 0).astimezone()


def services(tmp_path: Path, low: Path, recent: str | None = ACCOUNT,
             processes: FakeProcesses | None = None) -> ApplyServices:
    return ApplyServices(
        files=KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda: recent),
        editor=SettingsEditor(),
        changes=FileChangeLog(tmp_path / "data"),
        processes=processes or FakeProcesses(),
        guard=NoGuard(),
        clock=Clock(),
    )


def test_profile_values_are_inside_their_own_ranges_and_only_menu_values_are_written() -> None:
    (settings,) = ROB_RUN.files
    assert settings.writable and settings.format == "json" and settings.relative.count(STEAM_ID64) == 1
    for rec in ROB_RUN.recommendations:
        assert rec.allowed.accepts(rec.recommended), rec.key
        assert rec.menu_producible, rec.key  # every option is now one the menu writes
        if rec.absent is not None:
            assert rec.allowed.accepts(rec.absent), rec.key
    menu_keys = {r.key for r in ROB_RUN.recommendations if r.menu_producible}
    assert "render_scale_setting" in menu_keys
    scale = next(r for r in ROB_RUN.recommendations if r.key == "render_scale_setting")
    assert scale.recommended == "1"  # never below native


def test_scan_reads_the_file_of_the_account_steam_signed_in_with_last(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(), OTHER: settings_text(shadows="maximum")})
    system = FakeSystem()
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), system)
    statuses = {c.recommendation.key: c.status for c in report.comparisons}
    assert statuses["cast_shadow_setting"] is CompareStatus.DIFFERS
    assert next(c.current for c in report.comparisons if c.recommendation.key == "cast_shadow_setting") == "low"
    # Not in the file: the game leaves out options that are off or zero, so V-Sync is off.
    vsync = next(c for c in report.comparisons if c.recommendation.key == "vsync_setting")
    assert vsync.status is CompareStatus.MATCHES and vsync.from_default and vsync.current == "0"
    assert any("2 Steam accounts" in n for n in report.game.notes)
    assert [p.name for p in system.executables] == ["ROB RUN.exe"]


def test_the_reader_and_the_writer_pick_the_same_file(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(), OTHER: settings_text(shadows="maximum")})
    (settings,) = ROB_RUN.files
    for recent in (ACCOUNT, OTHER):
        report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path / recent, recent)), FakeSystem())
        resolved = KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda r=recent: r).resolve(
            settings.base, settings.relative)
        assert report.game.files[0].path == resolved
        assert resolved is not None and resolved.name == file_name(recent)


def test_without_a_sign_in_record_only_a_single_file_is_used(tmp_path: Path) -> None:
    one = make_local_low(tmp_path / "one", {ACCOUNT: settings_text()})
    report = scan_game(ROB_RUN, RobRunSettingsReader(one, None), FakeSystem())
    assert report.game.files[0].exists
    two = make_local_low(tmp_path / "two", {ACCOUNT: settings_text(), OTHER: settings_text()})
    report = scan_game(ROB_RUN, RobRunSettingsReader(two, None), FakeSystem())
    assert not report.game.files[0].exists
    assert any("no record of the last sign-in" in n for n in report.game.notes)
    (settings,) = ROB_RUN.files
    assert KnownFolderFiles({"local_app_data_low": two}, steam_id64=lambda: None).resolve(
        settings.base, settings.relative) is None


def test_the_file_of_another_account_is_never_taken_for_the_last_one(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {OTHER: settings_text()})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    assert not report.game.files[0].exists
    assert all(c.status is CompareStatus.FILE_NOT_FOUND for c in report.comparisons)
    assert report.proposed == ()


@pytest.mark.parametrize(
    "name",
    [f"settings_steam_4262460_{ACCOUNT}.dat.bak", f"settings_steam_4262460_{ACCOUNT}0.dat",
     "settings_steam_4262460_7656119796026582x.dat", f"settings_steam_4262461_{ACCOUNT}.dat"],
)
def test_files_with_other_names_are_not_settings_files(tmp_path: Path, name: str) -> None:
    low = make_local_low(tmp_path, {})
    (low.joinpath(*FOLDER) / name).write_bytes(settings_text().encode("utf-8"))
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, None), FakeSystem())
    assert not report.game.files[0].exists


def test_a_folder_named_like_the_file_is_not_a_file(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {})
    (low.joinpath(*FOLDER) / file_name(ACCOUNT)).mkdir()
    (settings,) = ROB_RUN.files
    assert KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda: ACCOUNT).resolve(
        settings.base, settings.relative) is None


def test_a_link_named_like_the_file_is_not_followed(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {})
    elsewhere = tmp_path / "elsewhere.dat"
    elsewhere.write_bytes(settings_text().encode("utf-8"))
    try:
        os.symlink(elsewhere, low.joinpath(*FOLDER) / file_name(ACCOUNT))
    except OSError:
        pytest.skip("creating symbolic links needs Developer Mode or elevation")
    (settings,) = ROB_RUN.files
    assert KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda: ACCOUNT).resolve(
        settings.base, settings.relative) is None


def _junction_settings_folder(tmp_path: Path) -> Path:
    low = make_local_low(tmp_path, {})
    folder = low.joinpath(*FOLDER)
    folder.rmdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / file_name(ACCOUNT)).write_bytes(settings_text().encode("utf-8"))
    _winapi.CreateJunction(str(elsewhere), str(folder))
    return low


def test_a_junction_on_the_way_to_the_settings_file_counts_as_not_found(tmp_path: Path) -> None:
    low = _junction_settings_folder(tmp_path)
    (settings,) = ROB_RUN.files
    assert KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda: ACCOUNT).resolve(
        settings.base, settings.relative) is None


def test_the_reader_does_not_follow_a_junction_to_the_settings_file(tmp_path: Path) -> None:
    low = _junction_settings_folder(tmp_path)
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, None), FakeSystem())
    assert not report.game.files[0].exists


@pytest.mark.parametrize(
    "relative",
    [f"Kefir\\{STEAM_ID64}\\settings.dat", f"x_{STEAM_ID64}_{STEAM_ID64}.dat", f"..\\x_{STEAM_ID64}.dat",
     f"C:\\x_{STEAM_ID64}.dat"],
)
def test_the_account_id_may_stand_only_in_the_file_name_once(tmp_path: Path, relative: str) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    literal = low / "Kefir" / STEAM_ID64  # a folder really named like the placeholder
    literal.mkdir()
    (literal / f"settings.dat{ACCOUNT}").write_bytes(b"{}")
    assert KnownFolderFiles({"local_app_data_low": low}, steam_id64=lambda: ACCOUNT).resolve(
        "local_app_data_low", relative) is None


def test_apply_changes_only_the_values_and_leaves_the_other_account_alone(tmp_path: Path) -> None:
    original = settings_text().encode("utf-8")
    low = make_local_low(tmp_path, {ACCOUNT: original.decode("utf-8"), OTHER: settings_text(shadows="high")})
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    other_before = (low.joinpath(*FOLDER) / file_name(OTHER)).read_bytes()
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    svc = services(tmp_path, low)
    tweaks = build_tweaks(ROB_RUN, report.comparisons)
    assert {t.key: t.value for t in tweaks} == {
        "cast_shadow_setting": "disabled", "lod_cross_fade_setting": "false", "lod_bias_setting": "0.800000012"}
    apply_tweaks(ROB_RUN, tweaks, svc)
    assert target.read_bytes() == settings_text(shadows="disabled", crossfade="false", lod="0.800000012").encode()
    assert json.loads(target.read_bytes())["controls"] == json.loads(original)["controls"]
    assert (low.joinpath(*FOLDER) / file_name(OTHER)).read_bytes() == other_before
    assert all(c.status == "kept" for c in verify_latest(ROB_RUN, svc).checks)


def apply_for(tmp_path: Path, low: Path, account: str) -> None:
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path / f"steam-{account}", account)),
                       FakeSystem())
    apply_tweaks(ROB_RUN, build_tweaks(ROB_RUN, report.comparisons), services(tmp_path, low, recent=account))


def test_the_change_record_names_the_account_it_was_made_for(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text()})
    apply_for(tmp_path, low, ACCOUNT)
    (record,) = FileChangeLog(tmp_path / "data").records("robrun")
    assert record.account == ACCOUNT and "{steam_id64}" in record.relative and ACCOUNT not in record.change_id


def test_verify_after_another_account_signed_in_reads_the_account_that_was_changed(tmp_path: Path) -> None:
    original = settings_text()
    low = make_local_low(tmp_path, {ACCOUNT: original, OTHER: settings_text(shadows="high", scale="0.5")})
    other_file = low.joinpath(*FOLDER) / file_name(OTHER)
    other_before = other_file.read_bytes()
    apply_for(tmp_path, low, ACCOUNT)
    later = services(tmp_path, low, recent=OTHER)  # Steam signed in with the other account since
    assert all(c.status == "kept" for c in verify_latest(ROB_RUN, later).checks)
    changed = (low.joinpath(*FOLDER) / file_name(ACCOUNT)).read_bytes()
    (low.joinpath(*FOLDER) / file_name(ACCOUNT)).write_bytes(original.encode("utf-8"))  # the game reset that file
    assert [c.status for c in verify_latest(ROB_RUN, later).checks].count("reverted") == 3
    assert changed != original.encode("utf-8") and other_file.read_bytes() == other_before


def test_a_missing_file_of_the_changed_account_is_never_replaced_by_another_account_s_file(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(), OTHER: settings_text(shadows="high")})
    other_file = low.joinpath(*FOLDER) / file_name(OTHER)
    other_before = other_file.read_bytes()
    apply_for(tmp_path, low, ACCOUNT)
    (low.joinpath(*FOLDER) / file_name(ACCOUNT)).unlink()
    later = services(tmp_path, low, recent=OTHER)
    with pytest.raises(WriteBlockedError, match="Steam account the change was made for"):
        verify_latest(ROB_RUN, later)
    assert other_file.read_bytes() == other_before


@pytest.mark.parametrize("account", ["", "123", "..\\..\\x", "7656119796026582X", ACCOUNT + "0"])
def test_a_record_with_a_damaged_account_cannot_reach_any_file(tmp_path: Path, account: str) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(), OTHER: settings_text(shadows="high")})
    apply_for(tmp_path, low, ACCOUNT)
    target = low.joinpath(*FOLDER) / file_name(ACCOUNT)
    changed = target.read_bytes()
    (path,) = list((tmp_path / "data").rglob("*.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["account"] = account
    path.write_text(json.dumps(data), encoding="utf-8")
    later = services(tmp_path, low, recent=ACCOUNT)
    with pytest.raises((WriteBlockedError, NothingRecordedError)):
        verify_latest(ROB_RUN, later)
    assert target.read_bytes() == changed


def test_a_profile_that_is_already_lighter_is_never_raised(tmp_path: Path) -> None:
    text = settings_text(lod="0.600000024").replace('"settings_grass":"low"', '"settings_grass":"disabled"')
    low = make_local_low(tmp_path, {ACCOUNT: text})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    statuses = {c.recommendation.key: c.status for c in report.comparisons}
    assert statuses["lod_bias_setting"] is CompareStatus.MATCHES
    assert statuses["settings_grass"] is CompareStatus.MATCHES
    assert {c.recommendation.key for c in report.proposed} == {"cast_shadow_setting", "lod_cross_fade_setting"}
    heavier = make_local_low(tmp_path / "h", {ACCOUNT: settings_text(lod="2")})
    report = scan_game(ROB_RUN, RobRunSettingsReader(heavier, make_steam(tmp_path / "h", ACCOUNT)), FakeSystem())
    assert "lod_bias_setting" in {c.recommendation.key for c in report.proposed}


@pytest.mark.parametrize(
    "running", ["ROB RUN.exe", "rob run.exe", "start_protected_game.exe", "EasyAntiCheat_EOS.exe", "steam.exe"]
)
def test_nothing_is_written_while_the_game_its_anti_cheat_or_steam_runs(tmp_path: Path, running: str) -> None:
    original = settings_text()
    low = make_local_low(tmp_path, {ACCOUNT: original})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    with pytest.raises(GameRunningError):
        apply_tweaks(ROB_RUN, build_tweaks(ROB_RUN, report.comparisons),
                     services(tmp_path, low, processes=FakeProcesses([running])))
    assert (low.joinpath(*FOLDER) / file_name(ACCOUNT)).read_bytes() == original.encode("utf-8")


def test_lower_render_resolution_is_raised_back_to_native(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(scale="0.699999988")})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    proposed = {c.recommendation.key: c.recommendation.recommended for c in report.proposed}
    assert proposed["render_scale_setting"] == "1"


def test_a_value_the_game_writes_differently_is_still_read_as_the_same_number(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: settings_text(lod="0.800000012", scale="1.0")})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    statuses = {c.recommendation.key: c.status for c in report.comparisons}
    assert statuses["lod_bias_setting"] is CompareStatus.MATCHES
    assert statuses["render_scale_setting"] is CompareStatus.MATCHES


@pytest.mark.parametrize(
    "content",
    [b"", b"{", b"[1,2]", b'{"a":1}x', b"\xff\xfe{\x00}\x00", b'{"a":NaN}', "{\"a\":\"caf\xe9\"}".encode("cp1252"),
     b"\x00" * 100],
)
def test_damaged_settings_files_are_reported_not_raised(tmp_path: Path, content: bytes) -> None:
    low = make_local_low(tmp_path, {})
    (low.joinpath(*FOLDER) / file_name(ACCOUNT)).write_bytes(content)
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    found = report.game.files[0]
    assert found.exists and found.error is not None
    assert report.proposed == ()


def test_the_account_id_never_reaches_a_label_note_or_error(tmp_path: Path) -> None:
    low = make_local_low(tmp_path, {ACCOUNT: "not json", OTHER: settings_text()})
    report = scan_game(ROB_RUN, RobRunSettingsReader(low, make_steam(tmp_path, ACCOUNT)), FakeSystem())
    found = report.game.files[0]
    shown = [found.label, found.error or "", *report.game.notes]
    assert all(ACCOUNT not in s and OTHER not in s for s in shown)
    assert "<steamid>" in found.label
    missing = scan_game(ROB_RUN, RobRunSettingsReader(make_local_low(tmp_path / "m", {}), None), FakeSystem())
    assert "<steamid>" in missing.game.files[0].label


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"settings_steam_4262460_{ACCOUNT}.dat", "settings_steam_4262460_<steamid>.dat"),
        (f"cannot open C:\\x\\settings_steam_4262460_{OTHER}.dat: denied", "cannot open C:\\x\\settings_steam_4262460_<steamid>.dat: denied"),
        ("76561202255233023", "<steamid>"),
        ("4262460 and 1234567890123456 and 765611979602658270 and 1765611979602658", "unchanged"),
    ],
)
def test_steam_ids_are_masked_in_paths_and_text(text: str, expected: str) -> None:
    want = text if expected == "unchanged" else expected
    assert redact_text(text) == want
    if " " not in text:  # a path, not a sentence
        assert redact_path(text) == want


def test_the_most_recent_steam_id64_is_read_from_the_sign_in_record(tmp_path: Path) -> None:
    assert steam.most_recent_id64(make_steam(tmp_path / "a", ACCOUNT)) == ACCOUNT
    assert steam.most_recent_id64(make_steam(tmp_path / "b", None)) is None
    root = make_steam(tmp_path / "c", None)
    (root / "config").mkdir()
    (root / "config" / "loginusers.vdf").write_text('"users" { "12345" { "MostRecent" "1" } }', encoding="utf-8")
    assert steam.most_recent_id64(root) is None


@pytest.mark.parametrize(
    ("users", "expected"),
    [
        # Current clients write a Timestamp per account and no MostRecent flag.
        (f'"{ACCOUNT}" {{ "Timestamp" "1795450634" }} "{OTHER}" {{ "Timestamp" "1791998762" }}', ACCOUNT),
        (f'"{OTHER}" {{ "timestamp" "1795450634" }} "{ACCOUNT}" {{ "timestamp" "1791998762" }}', OTHER),
        (f'"{OTHER}" {{ "Timestamp" "1795450634" }} "{ACCOUNT}" {{ "MostRecent" "1" "Timestamp" "1" }}', ACCOUNT),
        (f'"{ACCOUNT}" {{ "Timestamp" "5" }} "{OTHER}" {{ "Timestamp" "5" }}', None),
        (f'"{ACCOUNT}" {{ "Timestamp" "x" }} "{OTHER}" {{ "Timestamp" "{"9" * 5000}" }}', None),
        (f'"{"7" * 5000}" {{ "Timestamp" "9" }} "{ACCOUNT}" {{ "Timestamp" "1" }}', ACCOUNT),
    ],
)
def test_the_last_sign_in_is_found_from_timestamps_when_no_account_is_marked(
    tmp_path: Path, users: str, expected: str | None
) -> None:
    root = tmp_path / "Steam"
    (root / "config").mkdir(parents=True)
    (root / "config" / "loginusers.vdf").write_text('"users" { ' + users + " }", encoding="utf-8")
    assert steam.most_recent_id64(root) == expected

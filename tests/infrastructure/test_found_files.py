"""Settings files of games without a profile: telling their format, finding them, reading and changing them."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from framedoctor.application.apply import ApplyServices, apply_tweaks, verify_latest
from framedoctor.application.scan import scan_game
from framedoctor.domain.catalog import (
    ACCOUNT_FOLDER,
    AMBIGUOUS,
    ANTI_CHEAT_FOUND,
    INSTALL_FOLDER,
    InstalledGame,
    Support,
)
from framedoctor.domain.profiles import Mode
from framedoctor.domain.profiles.unreal import catalog_profile
from framedoctor.domain.tweaks import build_tweaks, hand_change
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.formats.sniff import read_found, sniff
from framedoctor.infrastructure.games.generic import CatalogSettingsReader
from framedoctor.infrastructure.games.user_files import candidates, settings_name, with_settings_files
from framedoctor.infrastructure.settings_files import KnownFolderFiles
from tests.application.test_apply import Clock, FakeProcesses, NoGuard
from tests.infrastructure.test_generic_apply import NoFacts

DOOM_CFG = (
    "bindset \"default\"\r\nbind \"w\" \"_forward\"\r\nbindset \"menu\"\r\nr_swapInterval 1\r\n"
    "r_motionBlurQuality 2\r\nr_dof 1\r\nr_fov 90\r\nm_sensitivity 4.5\r\n"
)
VIDEO_INI = "[Video]\nWidth=2560\nHeight=1440\nUseVsync=True\nLensFlares=True\n[Audio]\nVolume=0.8\n"


# ---- the shape of a settings file ----------------------------------------------


@pytest.mark.parametrize(("text", "fmt"), [
    (DOOM_CFG, "cfg"),
    (VIDEO_INI, "ini"),
    ("\ufeff[Video]\nWidth=2560\n", "ini"),
    ("Width=2560\nHeight=1440\nFullscreen=1\n", "ini"),
    ('{"motionBlur": true, "fov": 90, "name": "x"}', "json"),
])
def test_settings_files_are_told_by_their_shape(text: str, fmt: str) -> None:
    assert sniff(text) == fmt


@pytest.mark.parametrize("text", [
    "",
    "just some notes about the game\nand another line of prose\n",
    '{"version": 3, "timestamp": 1700000000}',
    '{"fov": 90}',
    "[2024-01-01 10:00] started\n[2024-01-01 10:01] loaded level\nerror: something\n",
    '{"broken": ',
    "a=1\n",
    "Width=2560\nthis line is prose\nand this one\nand that one\nand more prose here\n",
])
def test_text_without_a_settings_shape_is_not_a_settings_file(text: str) -> None:
    assert sniff(text) is None


def test_a_file_of_seta_commands_is_not_read() -> None:
    # Each line is a command with the name inside its value; the cfg editor changes "name value" lines only.
    assert sniff("seta r_fov 90\nseta r_dof 1\nseta r_mode 4\n") is None


def test_console_commands_are_not_settings_and_a_repeated_name_is_marked() -> None:
    values, repeated = read_found(DOOM_CFG, "cfg")
    assert "bindset" not in values and "bind" not in values
    assert values["r_swapInterval"] == "1" and values["m_sensitivity"] == "4.5"
    assert "bindset" in repeated and "r_fov" not in repeated


def test_an_ini_name_repeated_in_its_section_is_marked() -> None:
    values, repeated = read_found("[Video]\nWidth=1\nwidth=2\nHeight=3\n[Other]\nHeight=4\n", "ini")
    assert values["Video/width"] == "2" or values.get("Video/Width") == "2"
    assert "video/width" in repeated and "video/height" not in repeated


def test_a_json_file_reads_its_top_level_values() -> None:
    values, repeated = read_found('{"fov": 90, "vsync": false, "keys": {"jump": 1}, "fov": 80}', "json")
    assert values["fov"] == "80" and values["vsync"] == "false" and "keys" not in values
    assert repeated == frozenset({"fov"})


@pytest.mark.parametrize(("name", "kept"), [
    ("GameUserSettings.ini", True), ("DOOMEternalConfig.cfg", True), ("graphics_options.json", True),
    ("video.txt", True), ("autoexec.cfg", True), ("savegame.cfg", False), ("settings_backup.ini", False),
    ("crash_settings.ini", False), ("Game.exe.config", False), ("settings.dat", False), ("readme.txt", False),
    ("steam_emu.ini", False), ("login_settings.json", False), ("user.cfg", True), ("System.ini", True),
    ("UserData.json", False), ("SystemInfo.txt", False), ("user_wallet_config.json", False),
    ("coin_settings.json", False), ("AnalogStickConfig.ini", True), ("DialogOptions.json", True),
    ("PreventSleepSettings.ini", True), ("LogitechSettings.ini", True), ("LogSettings.ini", False),
    ("SaveGames.cfg", False), ("DOOMEternalConfig.local.cfg", True), ("myaccountsettings.ini", False),
    ("settingsauthkey.json", False), ("overtokenconfig.cfg", False), ("EventSettings.ini", False),
    ("settingslog.ini", False), ("configevent.json", False), ("settingshash.json", False), ("logconfig.ini", False),
    ("SETTINGSLOG.INI", False), ("settingsdialog.ini", True), ("analogconfig.json", True),
])
def test_only_names_that_say_settings_and_nothing_else_are_kept(name: str, kept: bool) -> None:
    assert settings_name(name) is kept


# ---- finding the files ---------------------------------------------------------


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def installed(tmp_path: Path, name: str, folder: str, exe: str = "Game.exe", **kw: object) -> InstalledGame:
    install = tmp_path / "Games" / folder
    write(install / exe, "MZ")
    fields = {"game_id": f"steam-{abs(hash(name)) % 100000}", "name": name, "store": "steam", "folder": install,
              "executables": (install / exe,), "process_names": (exe,), "launcher_process_names": ("steam.exe",)}
    fields.update(kw)
    return InstalledGame(**fields)  # type: ignore[arg-type]


@pytest.fixture
def bases(tmp_path: Path) -> dict[str, Path]:
    found = {b: tmp_path / b for b in ("saved_games", "documents", "local_app_data", "local_app_data_low",
                                       "roaming_app_data")}
    for folder in found.values():
        folder.mkdir()
    return found


def test_a_games_folder_in_saved_games_gives_its_writable_cfg(tmp_path: Path, bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "DOOM Eternal", "DOOMEternal", "DOOMEternalx64vk.exe")
    folder = bases["saved_games"] / "id Software" / "DOOMEternal" / "base"
    write(folder / "DOOMEternalConfig.cfg", DOOM_CFG)
    write(folder / "savegame.cfg", DOOM_CFG)  # a save, by its name
    write(folder / "logs" / "settings.cfg", DOOM_CFG)  # a log folder
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert [(f.base, f.relative, f.format, f.read_only) for f in found.settings_files] == [
        ("saved_games", "id Software\\DOOMEternal\\base\\DOOMEternalConfig.cfg", "cfg", None)]
    assert found.settings_files[0].label.startswith("%USERPROFILE%\\Saved Games\\")
    assert found.support is Support.FILES and found.anti_cheat == ""


def test_files_per_account_twice_named_or_in_the_install_folder_are_read_only(tmp_path: Path,
                                                                              bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    write(bases["documents"] / "My Games" / "Racer Pro" / "76561198000000000" / "GameSettings.ini", VIDEO_INI)
    write(bases["local_app_data"] / "RacerPro" / "Settings.json", '{"fov": 90, "vsync": true}')
    write(bases["local_app_data"] / "RacerPro" / "v2" / "Settings.json", '{"fov": 90, "vsync": true}')
    write(tmp_path / "Games" / "RacerPro" / "graphics.ini", VIDEO_INI)
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    reasons = {f.relative.rsplit("\\", 1)[-1] if f.base else "install": f.read_only for f in files}
    assert reasons == {"GameSettings.ini": ACCOUNT_FOLDER, "Settings.json": AMBIGUOUS, "install": INSTALL_FOLDER}
    assert all(not f.writable for f in files)
    install = next(f for f in files if f.base is None)
    assert "Games" in install.label  # where it is, through the privacy filter


@pytest.mark.parametrize("relative", [
    ("76561198012345678", "GameSettings.ini"),
    ("Settings_76561198012345678.ini",),
    ("Steam_76561198012345678", "settings.ini"),
    ("0123456789abcdef0123", "settings.ini"),
    ("3f2504e0-4f89-11d3-9a0c-0305e82c3301", "settings.ini"),
    ("Player 1", "settings.ini"),
    ("profile_2", "settings.ini"),
    ("Users", "settings.ini"),
    ("12345678", "settings.ini"),
    ("20121231", "settings.ini"),
    ("Config", "19991231", "GameUserSettings.ini"),
    ("Settings_123456789.ini",),
    ("Config_20241399.ini",),
    ("Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G", "settings.json"),  # a Firebase account id
])
def test_a_file_kept_per_account_is_read_only_and_its_label_shows_no_id(tmp_path: Path, bases: dict[str, Path],
                                                                        relative: tuple[str, ...]) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    write(bases["local_app_data"].joinpath("RacerPro", *relative), VIDEO_INI)
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    assert [f.read_only for f in files] == [ACCOUNT_FOLDER]
    for secret in ("76561198012345678", "0123456789abcdef0123", "3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                   "Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G"):
        assert secret not in files[0].label
    if any(ch.isdigit() for ch in relative[0]) and len(relative[0]) > 12:
        assert "<id>" in files[0].label or "<steamid>" in files[0].label


@pytest.mark.parametrize("name", ["UserSettings.ini", "PlayerSettings.json", "settings_v2.ini",
                                  "Config_20240115.ini", "settings_19991231.json"])
def test_a_settings_name_with_a_word_or_a_short_number_is_not_an_account(tmp_path: Path, bases: dict[str, Path],
                                                                         name: str) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    write(bases["local_app_data"] / "RacerPro" / name, VIDEO_INI if name.endswith(".ini") else '{"fov": 90, "hdr": 1}')
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    assert [f.read_only for f in files] == [None]


def test_an_account_number_folder_is_read_only_and_a_date_is_not_an_account(tmp_path: Path,
                                                                         bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    write(bases["local_app_data"] / "RacerPro" / "12345678" / "GameSettings.ini", VIDEO_INI)
    write(bases["local_app_data"] / "RacerPro" / "Build 20240115" / "VideoConfig.ini", VIDEO_INI)
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    labels = {f.label: f.read_only for f in files}
    assert labels == {r"%LOCALAPPDATA%\RacerPro\<id>\GameSettings.ini": ACCOUNT_FOLDER,
                      r"%LOCALAPPDATA%\RacerPro\Build <id>\VideoConfig.ini": None}  # hidden all the same


def test_a_game_with_an_anti_cheat_has_its_files_read_only(tmp_path: Path, bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    write(tmp_path / "Games" / "ArenaSiege" / "EasyAntiCheat" / "Settings.json", "{}")
    write(bases["local_app_data"] / "ArenaSiege" / "Config" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == "EasyAntiCheat"
    assert [f.read_only for f in found.settings_files] == [ANTI_CHEAT_FOUND]
    assert found.support is Support.CHECKS


@pytest.mark.parametrize(("marker", "label"), [
    (("Engine", "Binaries", "ThirdParty", "EasyAntiCheat", "Settings.json"), "EasyAntiCheat"),
    (("start_protected_game.exe",), "EasyAntiCheat"),
    (("Vanguard", "vgc.dll"), "Riot Vanguard"),
    (("bin", "xigncode", "x3.xem"), "XIGNCODE3"),
    (("GameGuard", "GameMon.des"), "nProtect GameGuard"),
    (("Binaries", "Win64", "Anti-Cheat.dll"), "an anti-cheat"),
    (("EAAntiCheat.GameServiceLauncher.exe",), "EA anticheat"),
    (("Bin", "GameAntiCheat.exe"), "an anti-cheat"),
])
def test_an_anti_cheat_deeper_in_the_install_folder_or_of_another_kind_is_found(
        tmp_path: Path, bases: dict[str, Path], marker: tuple[str, ...], label: str) -> None:
    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    write((tmp_path / "Games" / "ArenaSiege").joinpath(*marker), "x")
    write(bases["local_app_data"] / "ArenaSiege" / "Config" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == label
    assert [f.read_only for f in found.settings_files] == [ANTI_CHEAT_FOUND]


@pytest.mark.parametrize("asset", [
    ("FPSAimTrainer", "sounds", "missRicochet_A.ogg"),
    ("Content", "Maps", "VanguardOutpost.umap"),
    ("Content", "Textures", "anticheat_poster.png"),
])
def test_a_game_file_that_only_mentions_an_anti_cheat_is_not_one(tmp_path: Path, bases: dict[str, Path],
                                                                  asset: tuple[str, ...]) -> None:
    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    write((tmp_path / "Games" / "ArenaSiege").joinpath(*asset), "x")
    write(bases["local_app_data"] / "ArenaSiege" / "Config" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == "" and [f.read_only for f in found.settings_files] == [None]


def test_a_folder_of_the_install_folder_that_cannot_be_listed_leaves_the_anti_cheat_unknown(
        tmp_path: Path, bases: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.games import user_files

    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    locked = tmp_path / "Games" / "ArenaSiege" / "Locked"
    write(locked / "x.txt", "x")
    write(bases["local_app_data"] / "ArenaSiege" / "settings.ini", VIDEO_INI)
    real = os.scandir

    def scandir(path: object) -> object:
        if Path(str(path)) == locked:
            raise PermissionError(13, "Access is denied")
        return real(path)  # type: ignore[arg-type]

    monkeypatch.setattr(user_files.os, "scandir", scandir)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == user_files.UNCHECKED_ANTI_CHEAT
    assert [f.read_only for f in found.settings_files] == [ANTI_CHEAT_FOUND]


def test_a_hidden_or_linked_anti_cheat_folder_is_still_seen(tmp_path: Path, bases: dict[str, Path]) -> None:
    import ctypes
    import subprocess

    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    install = tmp_path / "Games" / "ArenaSiege"
    hidden = install / "EasyAntiCheat"
    write(hidden / "x.txt", "x")
    assert ctypes.windll.kernel32.SetFileAttributesW(str(hidden), 0x2)  # hidden
    write(bases["local_app_data"] / "ArenaSiege" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == "EasyAntiCheat"
    ctypes.windll.kernel32.SetFileAttributesW(str(hidden), 0x80)  # normal again, so the folder can be cleaned up
    subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", str(hidden)], check=True, capture_output=True)
    target = tmp_path / "Shared" / "BattlEye"
    write(target / "x.txt", "x")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(install / "BattlEye"), str(target)], check=True,
                   capture_output=True)
    assert with_settings_files({game.game_id: game}, bases)[game.game_id].anti_cheat == "BattlEye"


def test_a_linked_folder_that_is_not_followed_leaves_the_anti_cheat_unknown(tmp_path: Path,
                                                                            bases: dict[str, Path]) -> None:
    import subprocess

    from framedoctor.infrastructure.games.user_files import UNCHECKED_ANTI_CHEAT

    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    target = tmp_path / "Shared" / "Binaries"
    write(target / "Win64" / "x.txt", "x")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "Games" / "ArenaSiege" / "Binaries"), str(target)],
                   check=True, capture_output=True)
    write(bases["local_app_data"] / "ArenaSiege" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == UNCHECKED_ANTI_CHEAT


def test_a_game_whose_install_folder_cannot_be_read_has_its_files_read_only(tmp_path: Path,
                                                                            bases: dict[str, Path]) -> None:
    from framedoctor.infrastructure.games.user_files import UNCHECKED_ANTI_CHEAT

    game = replace(installed(tmp_path, "Arena Siege", "ArenaSiege"), folder=tmp_path / "Games" / "Gone")
    write(bases["local_app_data"] / "ArenaSiege" / "Config" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    assert found.anti_cheat == UNCHECKED_ANTI_CHEAT
    assert [f.read_only for f in found.settings_files] == [ANTI_CHEAT_FOUND]


def test_an_install_folder_is_listed_once_and_at_most_a_set_number_of_folders(
        tmp_path: Path, bases: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.games import user_files

    game = installed(tmp_path, "Arena Siege", "ArenaSiege")
    for n in range(30):
        write(tmp_path / "Games" / "ArenaSiege" / f"Locale{n:02d}" / "strings.txt", "x")
    write(tmp_path / "Games" / "ArenaSiege" / "Locale29" / "deep" / "EasyAntiCheat" / "x.txt", "x")
    listed: list[str] = []
    real = os.scandir

    def counting(path: object) -> object:
        listed.append(str(path))
        return real(path)  # type: ignore[arg-type]

    monkeypatch.setattr(user_files.os, "scandir", counting)
    monkeypatch.setattr(user_files, "MAX_INSTALL_LISTS", 10)
    write(bases["local_app_data"] / "ArenaSiege" / "settings.ini", VIDEO_INI)
    found = with_settings_files({game.game_id: game}, bases)[game.game_id]
    install = [f for f in listed if str(tmp_path / "Games") in f]
    assert install and len(install) == len(set(install)) <= 10  # each folder once, never past the limit
    # Past the limit an anti-cheat may be in what was not read: not known, so the files stay read only.
    assert found.anti_cheat == user_files.UNCHECKED_ANTI_CHEAT
    assert [f.read_only for f in found.settings_files] == [ANTI_CHEAT_FOUND]


def test_files_that_are_not_settings_do_not_take_the_places_of_real_ones(tmp_path: Path,
                                                                         bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    folder = bases["local_app_data"] / "RacerPro"
    for n in range(45):
        write(folder / f"config_{n:02d}.txt", "just some notes about the game\nand another line of prose\n")
    write(folder / "Saved" / "Config" / "GameUserSettings.ini", VIDEO_INI)
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    assert [f.relative for f in files] == ["RacerPro\\Saved\\Config\\GameUserSettings.ini"]


def test_folders_that_are_not_the_games_settings_are_never_read(tmp_path: Path, bases: dict[str, Path]) -> None:
    named_game = installed(tmp_path, "Game", "Game")  # a generic name tells nothing
    twin_a = installed(tmp_path, "Star Pilot", "StarPilotA")
    twin_b = installed(tmp_path, "Star Pilot", "StarPilotB", game_id="epic-2")  # two games of one name
    program = installed(tmp_path, "Tool Box", "ToolBox")
    profiled = installed(tmp_path, "Profiled Game", "ProfiledGame", profile_id="apex")
    for name in ("Game", "Star Pilot", "ProfiledGame"):
        write(bases["local_app_data"] / name / "settings.ini", VIDEO_INI)
    write(bases["local_app_data"] / "ToolBox" / "settings.ini", VIDEO_INI)
    write(bases["local_app_data"] / "ToolBox" / "ToolBox.exe", "MZ")  # an install folder, not a settings folder
    games = {g.game_id: g for g in (named_game, twin_a, twin_b, program, profiled)}
    found = with_settings_files(games, bases)
    assert all(g.settings_files == () for g in found.values())


def test_an_install_folder_inside_a_users_folder_is_not_its_settings_folder(tmp_path: Path,
                                                                            bases: dict[str, Path]) -> None:
    install = bases["documents"] / "Indie Run"
    write(install / "IndieRun.exe", "MZ")
    game = InstalledGame("steam-9", "Indie Run", "steam", install, executables=(install / "IndieRun.exe",),
                         process_names=("IndieRun.exe",))
    write(install / "Data" / "settings.ini", VIDEO_INI)
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    assert all(f.base is None for f in files)  # only as install-folder files, never written


def test_an_xbox_games_content_folder_is_not_its_name(tmp_path: Path) -> None:
    game = InstalledGame("xbox-1", "Space Drift", "xbox", PureWindowsPath("C:\\XboxGames\\Space Drift\\Content"))
    assert candidates(game) == {"spacedrift"}


def test_a_placeholder_named_folder_is_never_walked(tmp_path: Path, bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Brace Game", "BraceGame")
    write(bases["local_app_data"] / "BraceGame" / "{steam_id64}" / "settings.ini", VIDEO_INI)
    assert with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files == ()


# ---- reading and changing them -------------------------------------------------


def doom(tmp_path: Path, bases: dict[str, Path]) -> tuple[InstalledGame, ApplyServices, Path]:
    game = installed(tmp_path, "DOOM Eternal", "DOOMEternal", "DOOMEternalx64vk.exe")
    target = write(bases["saved_games"] / "id Software" / "DOOMEternal" / "base" / "DOOMEternalConfig.cfg", DOOM_CFG)
    game = with_settings_files({game.game_id: game}, bases)[game.game_id]
    services = ApplyServices(files=KnownFolderFiles(bases), editor=SettingsEditor(),
                             changes=FileChangeLog(tmp_path / "data"), processes=FakeProcesses(), guard=NoGuard(),
                             clock=Clock())
    return game, services, target


def test_suggestions_by_name_are_applied_and_verified(tmp_path: Path, bases: dict[str, Path]) -> None:
    game, services, target = doom(tmp_path, bases)
    profile = catalog_profile(game, Mode.PERFORMANCE)
    report = scan_game(profile, CatalogSettingsReader(game, folders=KnownFolderFiles(bases)), NoFacts())
    tweaks = build_tweaks(report.profile, report.comparisons)
    assert {(t.key, t.value) for t in tweaks} == {("r_swapInterval", "0"), ("r_motionBlurQuality", "0"),
                                                  ("r_dof", "0")}
    apply_tweaks(report.profile, tweaks, services)
    assert target.read_text(encoding="utf-8").replace("\r\n", "\n") == DOOM_CFG.replace("\r\n", "\n").replace(
        "r_swapInterval 1", "r_swapInterval 0").replace("r_motionBlurQuality 2", "r_motionBlurQuality 0").replace(
        "r_dof 1", "r_dof 0")
    assert b"\r\n" in target.read_bytes()  # the file's own line ends stay
    assert all(c.status == "kept" for c in verify_latest(report.profile, services).checks)


def test_a_hand_edit_changes_one_value_and_nothing_else(tmp_path: Path, bases: dict[str, Path]) -> None:
    game, services, target = doom(tmp_path, bases)
    profile = catalog_profile(game, Mode.PERFORMANCE)
    report = scan_game(profile, CatalogSettingsReader(game, folders=KnownFolderFiles(bases)), NoFacts())
    file = report.game.files[0]
    assert file.values is not None and "bindset" in file.repeated
    changed, tweak = hand_change(report.profile, file.file_id, "r_fov", file.values["r_fov"], "100", file.repeated)
    apply_tweaks(changed, [tweak], services)
    assert target.read_bytes() == DOOM_CFG.replace("r_fov 90", "r_fov 100").encode()
    record = services.changes.records(game.game_id)[0]
    assert [(t.key, t.expected, t.value) for t in record.tweaks] == [("r_fov", "90", "100")]


def test_nothing_is_written_while_the_game_runs(tmp_path: Path, bases: dict[str, Path]) -> None:
    from framedoctor.application.apply import GameRunningError

    game, services, target = doom(tmp_path, bases)
    profile = catalog_profile(game)
    report = scan_game(profile, CatalogSettingsReader(game, folders=KnownFolderFiles(bases)), NoFacts())
    file = report.game.files[0]
    changed, tweak = hand_change(report.profile, file.file_id, "r_fov", "90", "100", file.repeated)
    running = replace(services, processes=FakeProcesses(("DOOMEternalx64vk.exe",)))
    with pytest.raises(GameRunningError):
        apply_tweaks(changed, [tweak], running)
    assert target.read_bytes() == DOOM_CFG.encode()


def test_a_file_that_changed_after_the_scan_is_not_written(tmp_path: Path, bases: dict[str, Path]) -> None:
    from framedoctor.application.errors import StaleFileError

    game, services, target = doom(tmp_path, bases)
    profile = catalog_profile(game)
    report = scan_game(profile, CatalogSettingsReader(game, folders=KnownFolderFiles(bases)), NoFacts())
    file = report.game.files[0]
    changed, tweak = hand_change(report.profile, file.file_id, "r_fov", "90", "100", file.repeated)
    target.write_bytes(DOOM_CFG.replace("r_fov 90", "r_fov 75").encode())  # the game saved meanwhile
    with pytest.raises(StaleFileError):
        apply_tweaks(changed, [tweak], services)
    assert b"r_fov 75" in target.read_bytes()


def test_a_players_data_file_is_not_taken_for_settings(tmp_path: Path, bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Coin Quest", "CoinQuest")
    folder = bases["local_app_data_low"] / "Studio" / "CoinQuest"
    write(folder / "UserData.json", '{"coins": 1200, "level": 14, "tutorialDone": true}')
    write(folder / "user.cfg", "r_fov 90\nr_vsync 1\nr_dof 0\n")
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    assert [f.relative.rsplit("\\", 1)[-1] for f in files] == ["user.cfg"]


def test_a_copy_left_unread_by_the_limit_still_makes_a_file_read_only(tmp_path: Path, bases: dict[str, Path]) -> None:
    game = installed(tmp_path, "Racer Pro", "RacerPro")
    folder = bases["local_app_data"] / "RacerPro"
    write(folder / "Settings.json", '{"fov": 90, "hdr": 1}')
    for n in range(45):
        write(folder / f"VideoSettings{n:02d}.json", '{"fov": 90, "hdr": 1}')
    write(folder / "v2" / "Settings.json", '{"fov": 90, "hdr": 1}')  # deeper, so past the limit
    files = with_settings_files({game.game_id: game}, bases)[game.game_id].settings_files
    first = next(f for f in files if f.relative == r"RacerPro\Settings.json")
    assert len(files) == 40 and all(f.relative != r"RacerPro\v2\Settings.json" for f in files)
    assert first.read_only == AMBIGUOUS

"""Installed games from every store: what is listed, how each game is identified, and what is read."""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path

import pytest

from framedoctor.domain.catalog import Support
from framedoctor.infrastructure.games import catalog, steam, steam_appinfo
from framedoctor.infrastructure.games.catalog import _Listed, find_games, inspect_folder, unreal_settings

GUS = (
    "[ScalabilityGroups]\r\nsg.ResolutionQuality=75\r\nsg.ShadowQuality=3\r\nsg.TextureQuality=4\r\n"
    "[/Script/Engine.GameUserSettings]\r\nbUseVSync=True\r\nFrameRateLimit=0.000000\r\n"
)
SAFE_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}")


def touch(path: Path, data: bytes = b"MZ") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def unreal_game(folder: Path, project: str = "Wardogs") -> Path:
    (folder / project / "Content" / "Paks").mkdir(parents=True)
    touch(folder / project / "Binaries" / "Win64" / f"{project}Client-Win64-Shipping.exe")
    touch(folder / project / "Binaries" / "Win64" / "CrashReportClient.exe")
    touch(folder / f"{project}.exe")
    (folder / "Engine" / "Binaries").mkdir(parents=True)
    return folder


# ---- engine and executables -------------------------------------------------------


def test_an_unreal_game_is_told_by_its_project_folder(tmp_path: Path) -> None:
    found = inspect_folder(unreal_game(tmp_path / "WARDOGS"))
    assert found.engine == "unreal" and found.projects == ("Wardogs",)
    assert [p.name for p in found.main] == ["WardogsClient-Win64-Shipping.exe", "Wardogs.exe"]
    # The crash reporter is not the game, but it runs with it: it still means "the game is running".
    assert found.names[:2] == ("WardogsClient-Win64-Shipping.exe", "Wardogs.exe")
    assert "CrashReportClient.exe" in found.names


def test_a_unity_game_is_told_by_its_player_and_data_folder(tmp_path: Path) -> None:
    folder = tmp_path / "Hollow Knight"
    touch(folder / "hollow_knight.exe")
    touch(folder / "UnityCrashHandler64.exe")
    touch(folder / "hollow_knight_Data" / "globalgamemanagers", b"x")
    found = inspect_folder(folder)
    assert found.engine == "unity" and [p.name for p in found.main] == ["hollow_knight.exe"]
    assert set(found.names) == {"hollow_knight.exe", "UnityCrashHandler64.exe"}


@pytest.mark.parametrize("name", ["Crashlands.exe", "CrashLands-Win64-Shipping.exe", "TheUpdater.exe",
                                  "Reporter.exe", "PythonQuest.exe"])
def test_a_game_whose_name_looks_like_a_helper_is_still_the_game(tmp_path: Path, name: str) -> None:
    folder = tmp_path / "Game"
    touch(folder / name)
    touch(folder / "unins000.exe")
    found = inspect_folder(folder)
    assert [p.name for p in found.main] == [name] and name in found.names


def test_an_unreal_game_named_like_a_helper_keeps_its_running_check(tmp_path: Path) -> None:
    folder = tmp_path / "CrashLands"
    (folder / "CrashLands" / "Content" / "Paks").mkdir(parents=True)
    touch(folder / "CrashLands" / "Binaries" / "Win64" / "CrashLands-Win64-Shipping.exe")
    found = inspect_folder(folder)
    assert found.names == ("CrashLands-Win64-Shipping.exe",) and found.main


def test_many_executables_never_push_out_the_game_s_own(tmp_path: Path) -> None:
    folder = tmp_path / "Big"
    for index in range(80):
        touch(folder / "tools" / f"tool{index:02}.exe")
    (folder / "Big" / "Content" / "Paks").mkdir(parents=True)
    touch(folder / "Big" / "Binaries" / "Win64" / "Big-Win64-Shipping.exe")
    found = inspect_folder(folder)
    assert found.names[0] == "Big-Win64-Shipping.exe" and len(found.names) == catalog.MAX_NAMES


def test_starters_and_services_are_not_taken_for_the_game(tmp_path: Path) -> None:
    folder = tmp_path / "Call of Duty"
    for name in ("bootstrapper.exe", "cod.exe", "CODBrokerService.exe", "createdump.exe", "RainbowSix_BE.exe"):
        touch(folder / name)
    found = inspect_folder(folder)
    assert found.engine == "other" and [p.name for p in found.main] == ["cod.exe"]
    assert "bootstrapper.exe" in found.names  # still a sign that the game is running


def test_installers_and_redistributables_are_never_taken_for_the_game(tmp_path: Path) -> None:
    folder = tmp_path / "Game"
    touch(folder / "Game.exe")
    for name in ("_CommonRedist/vcredist_x64.exe", "Setup.exe", "unins000.exe", "DXSETUP.exe", "Updater.exe"):
        touch(folder / name)
    found = inspect_folder(folder)
    assert [p.name for p in found.main] == ["Game.exe"]
    assert "vcredist_x64.exe" not in found.names  # redistributable folders are not walked at all


def test_the_folder_walk_stays_shallow(tmp_path: Path) -> None:
    folder = tmp_path / "Deep"
    touch(folder / "a" / "b" / "c" / "d" / "Hidden.exe")
    touch(folder / "a" / "b" / "c" / "Found.exe")
    assert inspect_folder(folder).names == ("Found.exe",)


# ---- Unreal user settings ---------------------------------------------------------


def test_the_newest_settings_file_is_used_and_the_others_are_counted(tmp_path: Path) -> None:
    old = touch(tmp_path / "Wardogs" / "Saved" / "Config" / "WindowsNoEditor" / "GameUserSettings.ini", b"[x]\n")
    new = touch(tmp_path / "Wardogs" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    os.utime(old, (1_000_000, 1_000_000))
    found = unreal_settings(tmp_path, ["Wardogs"])
    assert found is not None and found.other_files == 1
    assert found.relative == "Wardogs\\Saved\\Config\\Windows\\GameUserSettings.ini"
    assert found.keys == {"ScalabilityGroups/sg.ResolutionQuality", "ScalabilityGroups/sg.ShadowQuality",
                          "ScalabilityGroups/sg.TextureQuality", "/Script/Engine.GameUserSettings/bUseVSync"}
    assert new.read_bytes() == GUS.encode()  # read only


def test_names_that_differ_only_in_letter_case_count_one_folder_once(tmp_path: Path) -> None:
    touch(tmp_path / "LORT" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    touch(tmp_path / "LORT" / "Saved" / "Logs" / "BW.log", b"Log file open\r\n")
    for found in (unreal_settings(tmp_path, ["LORT", "Lort"], written_by=["BW"]),
                  unreal_settings(tmp_path, ["LORT", "lort"])):
        assert found is not None and found.other_files == 0  # one file, not "one more for another platform"
        assert found.relative == "LORT\\Saved\\Config\\Windows\\GameUserSettings.ini"  # the first spelling


@pytest.mark.parametrize("data", [b"\xff\xfe[\x00x\x00", b"\xc3\x28 not utf-8", b"a" * (4 * 1024 * 1024 + 1)])
def test_an_unreadable_settings_file_means_no_unreal_settings(tmp_path: Path, data: bytes) -> None:
    touch(tmp_path / "P" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", data)
    assert unreal_settings(tmp_path, ["P"]) is None


def test_no_settings_file_means_no_unreal_settings(tmp_path: Path) -> None:
    assert unreal_settings(tmp_path, ["Missing"]) is None


def test_settings_kept_under_the_install_folder_name_are_found(tmp_path: Path) -> None:
    """LORT: project folder "BW", settings under Local AppData\\LORT, beside the game's own log BW.log."""
    folder = unreal_game(tmp_path / "Library" / "LORT", project="BW")
    local = tmp_path / "Local"
    touch(local / "LORT" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    touch(local / "LORT" / "Saved" / "Logs" / "BW.log", b"Log file open\r\n")
    games = find_games([lambda: [listed("steam", "2956680", "LORT", folder)]], local_app_data=local)
    assert games["steam-2956680"].support is Support.UNREAL
    assert games["steam-2956680"].unreal.relative.startswith("LORT\\")  # type: ignore[union-attr]


def test_per_account_settings_folders_are_never_guessed_between(tmp_path: Path) -> None:
    """VALORANT keeps a folder per account next to the platform folders: no file there is changed."""
    config = tmp_path / "VALORANT" / "Saved" / "Config"
    touch(config / "WindowsClient" / "GameUserSettings.ini", GUS.encode())
    touch(config / "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b-eu" / "WindowsClient" / "GameUserSettings.ini",
          GUS.encode())
    assert unreal_settings(tmp_path, ["ShooterGame", "live", "VALORANT"]) is None


def test_other_folders_next_to_the_platform_ones_do_not_hide_the_file(tmp_path: Path) -> None:
    config = tmp_path / "Game" / "Saved" / "Config"
    touch(config / "Windows" / "GameUserSettings.ini", GUS.encode())
    (config / "EGS").mkdir()
    (config / "CrashReportClient").mkdir()
    assert unreal_settings(tmp_path, ["Game"]) is not None


def test_the_project_name_wins_over_the_install_folder_name(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Library" / "Other", project="Real")
    local = tmp_path / "Local"
    touch(local / "Real" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    newer = touch(local / "Other" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    os.utime(newer, (4_000_000_000, 4_000_000_000))  # another game's newer file under the install folder name
    games = find_games([lambda: [listed("steam", "9", "Other", folder)]], local_app_data=local)
    assert games["steam-9"].unreal.relative.startswith("Real\\")  # type: ignore[union-attr]


@pytest.mark.parametrize(("logs", "used"), [
    (["BW.log"], True),  # the folder holds the log Unreal names after this install's project (as LORT does)
    (["BW-backup-2026.08.25-05.26.28.log", "cef3.log"], True),
    (["OtherGame.log"], False),  # another game's log: that game's folder
    (["cef3.log", "Modio.log"], False),  # only plugin logs: nothing ties the folder to this install
    ([], False),
    (["BW.log.txt", "xBW.log"], False),
])
def test_a_folder_named_after_the_install_or_store_is_used_only_when_its_log_is_this_games(
        tmp_path: Path, logs: list[str], used: bool) -> None:
    folder = unreal_game(tmp_path / "Library" / "LORT", project="BW")
    local = tmp_path / "Local"
    touch(local / "LORT" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    for name in logs:
        touch(local / "LORT" / "Saved" / "Logs" / name, b"Log file open\r\n")
    games = find_games([lambda: [listed("steam", "9", "LORT", folder)]], local_app_data=local)
    unreal = games["steam-9"].unreal
    assert (unreal is not None and unreal.relative.startswith("LORT\\")) is used
    assert games["steam-9"].support is (Support.UNREAL if used else Support.CHECKS)


def test_a_folder_found_by_the_store_name_is_tied_by_its_log_too(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Library" / "lort-install", project="BW")
    local = tmp_path / "Local"
    touch(local / "LORT" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    games = find_games([lambda: [listed("epic", "L", "LORT", folder)]], local_app_data=local)
    assert games["epic-l"].unreal is None
    touch(local / "LORT" / "Saved" / "Logs" / "BW.log", b"Log file open\r\n")
    games = find_games([lambda: [listed("epic", "L", "LORT", folder)]], local_app_data=local)
    assert games["epic-l"].unreal is not None and games["epic-l"].unreal.relative.startswith("LORT\\")


def test_a_log_reached_through_a_link_does_not_tie_a_folder_to_the_install(tmp_path: Path) -> None:
    import _winapi

    folder = unreal_game(tmp_path / "Library" / "LORT", project="BW")
    local = tmp_path / "Local"
    touch(local / "LORT" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    elsewhere = tmp_path / "elsewhere"
    touch(elsewhere / "BW.log", b"Log file open\r\n")
    _winapi.CreateJunction(str(elsewhere), str(local / "LORT" / "Saved" / "Logs"))
    games = find_games([lambda: [listed("steam", "9", "LORT", folder)]], local_app_data=local)
    assert games["steam-9"].unreal is None


@pytest.mark.parametrize("name", ["..", ".", "a/b", "RV There Yet?", "C:", "x" + chr(9)])
def test_names_that_are_not_plain_folder_names_are_not_looked_up(tmp_path: Path, name: str) -> None:
    assert unreal_settings(tmp_path, [name]) is None



@pytest.mark.parametrize("name", ["{riot_account}", "{ubisoft_profile}", "{steam_id64}", "Game {x}"])
def test_a_project_folder_named_like_an_account_placeholder_is_never_used(tmp_path: Path, name: str) -> None:
    """The name would be filled in with the signed-in account when written: another folder than this one."""
    touch(tmp_path / name / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    assert unreal_settings(tmp_path, [name]) is None


# ---- stores -----------------------------------------------------------------------


def vdf(app_id: str, name: str, installdir: str) -> str:
    return f'"AppState"\n{{\n\t"appid"\t"{app_id}"\n\t"name"\t"{name}"\n\t"installdir"\t"{installdir}"\n}}\n'


def appinfo_v29(entries: dict[int, str]) -> bytes:
    """A minimal appinfo.vdf (version 29) holding appinfo/common/type for each app."""
    strings = ["appinfo", "common", "type", "name"]
    index = {s: i for i, s in enumerate(strings)}
    body = b""
    for app_id, kind in entries.items():
        kv = (b"\x00" + struct.pack("<I", index["appinfo"]) + b"\x00" + struct.pack("<I", index["common"])
              + b"\x01" + struct.pack("<I", index["name"]) + b"Some name\x00"
              + b"\x02" + struct.pack("<I", index["name"]) + struct.pack("<i", 7)
              + b"\x01" + struct.pack("<I", index["type"]) + kind.encode() + b"\x00" + b"\x08" + b"\x08" + b"\x08")
        rest = struct.pack("<IIQ20sI20s", 0, 0, 0, b"\x00" * 20, 0, b"\x00" * 20) + kv
        body += struct.pack("<II", app_id, len(rest)) + rest
    body += struct.pack("<I", 0)
    table_offset = 16 + len(body)
    table = struct.pack("<I", len(strings)) + b"".join(s.encode() + b"\x00" for s in strings)
    return struct.pack("<IIq", steam_appinfo.MAGIC_29, 1, table_offset) + body + table


def steam_root(tmp_path: Path, apps: dict[str, tuple[str, str]], types: dict[int, str]) -> Path:
    root = tmp_path / "Steam"
    for app_id, (name, installdir) in apps.items():
        touch(root / "steamapps" / f"appmanifest_{app_id}.acf", vdf(app_id, name, installdir).encode())
        touch(root / "steamapps" / "common" / installdir / f"{installdir}.exe")
    touch(root / "appcache" / "appinfo.vdf", appinfo_v29(types))
    return root


def test_steam_lists_games_and_leaves_out_applications_and_tools(tmp_path: Path) -> None:
    root = steam_root(tmp_path, {"1": ("Blender", "Blender"), "2": ("Hollow Knight", "Hollow Knight"),
                                 "3": ("Redist", "Redist"), "4": ("Unknown Type", "Unknown")},
                      {1: "Application", 2: "Game", 3: "Tool"})
    listed = catalog.steam_games(root)
    assert sorted(g.name for g in listed) == ["Hollow Knight", "Unknown Type"]  # no type known: kept


def test_steam_apps_with_a_profile_keep_the_profile_id(tmp_path: Path) -> None:
    root = steam_root(tmp_path, {"2073850": ("THE FINALS", "THE FINALS")}, {2073850: "Game"})
    assert catalog.steam_games(root)[0].profile_id == "thefinals"


def test_a_steam_manifest_that_leaves_the_library_is_ignored(tmp_path: Path) -> None:
    root = steam_root(tmp_path, {}, {})
    touch(root / "steamapps" / "appmanifest_9.acf", vdf("9", "Bad", "..\\..\\Windows").encode())
    assert catalog.steam_games(root) == []


@pytest.mark.parametrize("app_id", ["9" * 11, "9" * 5000])
def test_a_manifest_whose_app_id_is_no_steam_number_is_left_out(tmp_path: Path, app_id: str) -> None:
    root = steam_root(tmp_path, {"2": ("Hollow Knight", "Hollow Knight")}, {2: "Game"})
    touch(root / "steamapps" / "appmanifest_5.acf", vdf(app_id, "Odd", "Hollow Knight").encode())
    assert [g.raw_id for g in catalog.steam_games(root)] == ["2"]


def test_a_store_whose_records_cannot_be_read_never_hides_the_others(tmp_path: Path) -> None:
    def broken() -> list[catalog._Listed]:
        raise ValueError("a record this version cannot read")

    games = find_games([broken, lambda: [listed("steam", "9", "Game", tmp_path / "G")]], local_app_data=None)
    assert list(games) == ["steam-9"]


def test_epic_manifests_list_installed_games_only(tmp_path: Path) -> None:
    manifests = tmp_path / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    game = tmp_path / "Games" / "RocketLeague"
    game.mkdir(parents=True)
    items = {
        "a": {"DisplayName": "Rocket League", "AppName": "Sugar", "InstallLocation": str(game),
              "AppCategories": ["public", "games", "applications"]},
        "b": {"DisplayName": "Half", "AppName": "Half", "InstallLocation": str(game), "bIsIncompleteInstall": True},
        "c": {"DisplayName": "Editor", "AppName": "UE", "InstallLocation": str(game), "AppCategories": ["engines"]},
        "d": {"DisplayName": "Remote", "AppName": "Net", "InstallLocation": "\\\\server\\share\\game"},
    }
    for name, data in items.items():
        touch(manifests / f"{name}.item", json.dumps(data).encode())
    touch(manifests / "broken.item", b"{not json")
    assert [(g.raw_id, g.name) for g in catalog.epic_games(tmp_path)] == [("Sugar", "Rocket League")]


def test_riot_games_are_named_after_their_folder(tmp_path: Path) -> None:
    live = tmp_path / "Riot Games" / "VALORANT" / "live"
    live.mkdir(parents=True)
    metadata = tmp_path / "Riot Games" / "Metadata"
    path = str(live).replace("\\", "/")
    touch(metadata / "valorant.live" / "valorant.live.product_settings.yaml",
          f'product_install_full_path: "{path}"\r\nproduct_install_root: "x"\r\n'.encode())
    touch(metadata / "league.live" / "league.live.product_settings.yaml",
          b'product_install_full_path: "C:/Nowhere/League of Legends"\n')
    assert [(g.raw_id, g.name) for g in catalog.riot_games(tmp_path)] == [("valorant.live", "VALORANT")]


# ---- the whole list -------------------------------------------------------------------


def listed(store: str, raw_id: str, name: str, folder: Path, profile_id: str | None = None) -> _Listed:
    folder.mkdir(parents=True, exist_ok=True)
    return _Listed(store, raw_id, name, folder, profile_id)


def test_every_game_gets_a_safe_stable_id_and_one_entry_per_folder(tmp_path: Path) -> None:
    shared = tmp_path / "Shared"
    sources = [
        lambda: [listed("steam", "1867240", "WARDOGS", tmp_path / "W"),
                 listed("steam", "2073850", "THE FINALS", tmp_path / "F", "thefinals")],
        lambda: [listed("ea", "Need for Speed™ Heat / Deluxe", "Need for Speed Heat", shared)],
        lambda: [listed("xbox", "Same folder", "Again", shared)],
    ]
    games = find_games(sources, local_app_data=None)
    heat = catalog.game_id_for("ea", "Need for Speed™ Heat / Deluxe")
    assert set(games) == {"steam-1867240", "thefinals", heat}
    assert re.fullmatch(r"ea-need-for-speed-heat-deluxe-[0-9a-f]{8}", heat)
    assert all(SAFE_ID.fullmatch(gid) for gid in games)
    assert games["thefinals"].support is Support.PROFILE
    assert games["steam-1867240"].launcher_process_names == ("steam.exe",)


@pytest.mark.parametrize("raw", ["valorant.live", "1867240", "Sugar", "Минecraft", "ゲーム", "", "x" * 200,
                                 "a/b", "A B", "a\u0000b"])
def test_ids_are_safe_and_depend_only_on_the_store_and_its_id(raw: str) -> None:
    gid = catalog.game_id_for("battlenet", raw)
    assert SAFE_ID.fullmatch(gid) and gid == catalog.game_id_for("battlenet", raw)


def test_different_store_ids_never_share_a_game_id() -> None:
    raws = ["ゲーム", "ゲーム2", "", " ", "A B", "a-b", "a b", "x" * 200, "x" * 201]
    ids = [catalog.game_id_for("xbox", r) for r in raws]
    assert len(set(ids)) == len(ids)


def test_a_game_keeps_its_id_whatever_else_is_installed(tmp_path: Path) -> None:
    one = listed("xbox", "ゲーム", "A", tmp_path / "A")
    other = listed("xbox", "ゲーム！", "B", tmp_path / "B")
    alone = find_games([lambda: [one]], local_app_data=None)
    together = find_games([lambda: [other, one]], local_app_data=None)
    assert set(alone) <= set(together)


def test_the_same_game_listed_twice_by_its_store_is_kept_once(tmp_path: Path) -> None:
    games = find_games([lambda: [listed("ea", "Game", "Game", tmp_path / "A"),
                                 listed("ea", "Game", "Game", tmp_path / "B")]], local_app_data=None)
    assert list(games) == ["ea-game"] and games["ea-game"].folder == tmp_path / "A"


def test_names_from_store_files_lose_control_and_direction_characters(tmp_path: Path) -> None:
    name = "Good" + chr(0x202E) + "Game" + chr(27) + "[2J" + chr(0x200B) + "\r\n"
    games = find_games([lambda: [listed("epic", "x", name, tmp_path / "X")]], local_app_data=None)
    assert games["epic-x"].name == "GoodGame[2J"
    assert catalog.display_name(chr(0x202E), "Folder") == "Folder"


def test_a_store_that_cannot_be_read_does_not_hide_the_others(tmp_path: Path) -> None:
    def broken() -> list[_Listed]:
        raise OSError("access denied")

    games = find_games([broken, lambda: [listed("gog", "1", "Game", tmp_path / "G")]], local_app_data=None)
    assert list(games) == ["gog-1"]


def test_an_unreal_game_with_its_settings_file_gets_unreal_support(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Library" / "WARDOGS")
    local = tmp_path / "Local"
    touch(local / "Wardogs" / "Saved" / "Config" / "WindowsClient" / "GameUserSettings.ini", GUS.encode())
    games = find_games([lambda: [listed("steam", "1867240", "WARDOGS", folder)]], local_app_data=local)
    game = games["steam-1867240"]
    assert game.support is Support.UNREAL and game.engine == "unreal"
    assert game.unreal is not None and game.unreal.relative.startswith("Wardogs\\Saved\\Config\\WindowsClient")
    assert game.executables[0].name == "WardogsClient-Win64-Shipping.exe"


def test_an_unreal_game_without_its_settings_file_gets_checks_only(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Other", project="ShooterGame")
    games = find_games([lambda: [listed("riot", "other.live", "Other", folder)]], local_app_data=tmp_path)
    assert games["riot-other.live"].support is Support.CHECKS


@pytest.mark.parametrize(("store", "raw", "profile"), [
    ("steam", "2073850", "thefinals"), ("ubisoft", "635", "rainbowsix"), ("steam", "359550", "rainbowsix"),
    ("riot", "valorant.live", "valorant"), ("epic", "Sugar", "rocketleague"), ("steam", "252950", "rocketleague"),
])
def test_games_with_a_profile_are_listed_under_it_from_every_store(tmp_path: Path, store: str, raw: str,
                                                                    profile: str) -> None:
    games = find_games([lambda: [listed(store, raw, "Game", tmp_path / "G")]], local_app_data=tmp_path)
    assert list(games) == [profile] and games[profile].support is Support.PROFILE


@pytest.mark.parametrize("names", [(), ("",), ("  ",), ("", " ")])
def test_a_game_without_a_usable_process_name_is_never_offered_for_writing(names: tuple[str, ...]) -> None:
    from framedoctor.domain.catalog import InstalledGame, Support, UnrealSettings

    settings = UnrealSettings("W\\Saved\\Config\\Windows\\GameUserSettings.ini",
                              frozenset({"ScalabilityGroups/sg.ShadowQuality"}))
    game = InstalledGame("steam-1", "W", "steam", None, "unreal", (), names, (), settings)
    assert game.support is Support.CHECKS
    assert InstalledGame("steam-1", "W", "steam", None, "unreal", (), (*names, "W.exe"), (), settings).support \
        is Support.UNREAL


def test_a_game_keeps_the_store_s_own_id_for_launching_it(tmp_path: Path) -> None:
    games = find_games([lambda: [listed("steam", "1867240", "WARDOGS", tmp_path / "W"),
                                 listed("steam", "1172470", "Apex Legends", tmp_path / "A", "apex"),
                                 listed("epic", "Sugar", "Rocket League", tmp_path / "R", "rocketleague")]],
                       local_app_data=None)
    assert games["steam-1867240"].store_id == "1867240"
    assert games["apex"].store == "steam" and games["apex"].store_id == "1172470"  # a profile game from Steam too
    assert games["rocketleague"].store_id == "Sugar"  # the id is the store's; only Steam ids are ever launched


# ---- Steam folders and ids --------------------------------------------------------


@pytest.mark.parametrize("installdir", ["...", ". ", ".. ", "Fine Game ", "Fine Game."])
def test_an_install_folder_name_windows_reads_as_another_folder_is_no_game_folder(
        tmp_path: Path, installdir: str) -> None:
    root = tmp_path / "Steam"
    touch(root / "steamapps" / "common" / "Fine Game" / "Fine Game.exe")
    touch(root / "steamapps" / "appmanifest_5.acf", vdf("5", "Odd", installdir).encode("utf-8"))
    assert catalog.steam_games(root) == []
    assert steam.app_install_dir(root, "5") is None


@pytest.mark.parametrize("app_id", ["4294967296", "9999999999", "0004294967296"])
def test_a_manifest_whose_app_id_does_not_fit_32_bits_is_left_out(tmp_path: Path, app_id: str) -> None:
    root = steam_root(tmp_path, {"2": ("Hollow Knight", "Hollow Knight")}, {2: "Game"})
    touch(root / "steamapps" / "appmanifest_5.acf", vdf(app_id, "Odd", "Hollow Knight").encode("utf-8"))
    assert [g.raw_id for g in catalog.steam_games(root)] == ["2"]


def test_the_largest_32_bit_app_id_is_a_game(tmp_path: Path) -> None:
    root = steam_root(tmp_path, {"4294967295": ("Odd", "Odd")}, {})
    assert [g.raw_id for g in catalog.steam_games(root)] == ["4294967295"]


def test_an_app_id_with_leading_zeros_gets_the_profile_of_the_plain_id(tmp_path: Path) -> None:
    root = steam_root(tmp_path, {"0002073850": ("THE FINALS", "THE FINALS")}, {2073850: "Game"})
    assert catalog.steam_games(root)[0].profile_id == "thefinals"


@pytest.mark.parametrize("raw", ["\u2800\u2800", "\u3164", "\u00ad", "\U000e0041\U000e0042", "\u00a0 \u200a"],
                         ids=["braille_blank", "hangul_filler", "soft_hyphen", "tag_chars", "spaces"])
def test_a_store_name_of_invisible_characters_falls_back_to_the_folder_name(tmp_path: Path, raw: str) -> None:
    games = find_games([lambda: [listed("epic", "x", raw, tmp_path / "Folder Name")]], local_app_data=None)
    assert games["epic-x"].name == "Folder Name"


def test_a_name_with_one_visible_character_is_kept() -> None:
    assert catalog.display_name("\u2800A\u2800", "Folder") == "\u2800A\u2800"


def test_a_name_and_folder_that_are_both_invisible_still_show_something() -> None:
    assert catalog.display_name("\u2800", "\u3164") == "?"

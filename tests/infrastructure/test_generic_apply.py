"""A game found on this PC, end to end: read, apply and verify its Unreal settings file."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from framedoctor.application.apply import (
    ApplyServices,
    WriteBlockedError,
    apply_tweaks,
    verify_latest,
)
from framedoctor.application.scan import scan_game
from framedoctor.domain.catalog import InstalledGame, UnrealSettings
from framedoctor.domain.profiles import Mode
from framedoctor.domain.profiles.unreal import FILE_ID, catalog_profile
from framedoctor.domain.system import SystemFacts
from framedoctor.domain.tweaks import build_tweaks
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.games.generic import CatalogSettingsReader
from framedoctor.infrastructure.settings_files import KnownFolderFiles
from tests.application.test_apply import Clock, FakeProcesses, NoGuard

RELATIVE = "Wardogs\\Saved\\Config\\WindowsClient\\GameUserSettings.ini"
GUS = (
    ";METADATA=(Diff=true, UseCommands=true)\r\n[ScalabilityGroups]\r\nsg.ResolutionQuality=75.000000\r\n"
    "sg.ShadowQuality=3\r\nsg.FoliageQuality=0\r\n\r\n[/Script/WDGame.WDUserSettings]\r\nbUseVSync=True\r\n"
    "FrameRateLimit=360.000000\r\n"
).encode()


class NoFacts:
    def read(self, game_executables: tuple[Path, ...]) -> SystemFacts:
        return SystemFacts()


def setup(tmp_path: Path) -> tuple[InstalledGame, ApplyServices, Path]:
    local = tmp_path / "Local"
    target = local.joinpath(*PureWindowsPath(RELATIVE).parts)
    target.parent.mkdir(parents=True)
    target.write_bytes(GUS)
    exe = tmp_path / "W" / "W-Win64-Shipping.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    keys = frozenset({"ScalabilityGroups/sg.ResolutionQuality", "ScalabilityGroups/sg.ShadowQuality",
                      "ScalabilityGroups/sg.FoliageQuality", "/Script/WDGame.WDUserSettings/bUseVSync"})
    game = InstalledGame("steam-1867240", "WARDOGS", "steam", tmp_path / "W", "unreal", (exe,),
                         ("W-Win64-Shipping.exe",), ("steam.exe",), UnrealSettings(RELATIVE, keys))
    services = ApplyServices(files=KnownFolderFiles({"local_app_data": local}), editor=SettingsEditor(),
                             changes=FileChangeLog(tmp_path / "data"), processes=FakeProcesses(), guard=NoGuard(),
                             clock=Clock())
    return game, services, target


def test_apply_changes_only_the_shared_values_and_verify_reads_them(tmp_path: Path) -> None:
    game, services, target = setup(tmp_path)
    profile = catalog_profile(game, Mode.PERFORMANCE)
    report = scan_game(profile, CatalogSettingsReader(game, tmp_path / "Local"), NoFacts())
    assert report.game.executables == game.executables
    tweaks = build_tweaks(profile, report.comparisons)
    assert {(t.key, t.expected, t.value) for t in tweaks} == {
        ("ScalabilityGroups/sg.ShadowQuality", "3", "0"), ("/Script/WDGame.WDUserSettings/bUseVSync", "True", "False")}
    apply_tweaks(profile, tweaks, services)
    assert target.read_bytes() == GUS.replace(b"ShadowQuality=3", b"ShadowQuality=0").replace(b"=True", b"=False")
    assert all(c.status == "kept" for c in verify_latest(profile, services).checks)
    target.write_bytes(GUS)  # the game wrote its old values back
    assert {c.status for c in verify_latest(profile, services).checks} == {"reverted"}


def test_nothing_is_written_while_the_game_or_its_store_runs(tmp_path: Path) -> None:
    from framedoctor.application.apply import GameRunningError

    game, services, target = setup(tmp_path)
    profile = catalog_profile(game)
    tweaks = build_tweaks(profile, scan_game(profile, CatalogSettingsReader(game, tmp_path / "Local"),
                                             NoFacts()).comparisons)
    for running in ("steam.exe", "W-Win64-Shipping.exe"):
        with pytest.raises(GameRunningError):
            apply_tweaks(profile, tweaks, replace(services, processes=FakeProcesses([running])))
    assert target.read_bytes() == GUS


def test_a_change_is_never_checked_in_another_file(tmp_path: Path) -> None:
    """After the change, the game starts writing another platform's file: the profile now names that one."""
    game, services, target = setup(tmp_path)
    profile = catalog_profile(game)
    tweaks = build_tweaks(profile, scan_game(profile, CatalogSettingsReader(game, tmp_path / "Local"),
                                             NoFacts()).comparisons)
    apply_tweaks(profile, tweaks, services)
    applied = target.read_bytes()
    moved = "Wardogs\\Saved\\Config\\Windows\\GameUserSettings.ini"
    other = tmp_path / "Local" / "Wardogs" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini"
    other.parent.mkdir()
    other.write_bytes(applied)
    later = catalog_profile(replace(game, unreal=replace(game.unreal, relative=moved)))  # type: ignore[arg-type]
    with pytest.raises(WriteBlockedError, match="the game now uses"):
        verify_latest(later, services)
    assert target.read_bytes() == applied and other.read_bytes() == applied


def test_a_game_without_settings_reads_no_file_and_says_so(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    plain = replace(game, unreal=None, engine="unity")
    files = CatalogSettingsReader(plain, tmp_path / "Local").read(catalog_profile(plain))
    assert files.files == () and any("system checks only" in n for n in files.notes)
    assert FILE_ID not in {f.file_id for f in catalog_profile(plain).files}


@pytest.mark.parametrize(("log", "written"), [("SelfGame.log", True), ("OtherGame.log", False)])
def test_another_running_games_file_named_like_this_install_is_never_written(tmp_path: Path, log: str,
                                                                             written: bool) -> None:
    """The install folder "OtherGame" holds the project SelfGame; the Local AppData folder OtherGame is told apart
    by the log Unreal names after the project that wrote there. OtherGame runs; SelfGame is closed."""
    from framedoctor.infrastructure.games.catalog import _Listed, find_games
    from tests.infrastructure.test_catalog import touch, unreal_game

    install = unreal_game(tmp_path / "Library" / "OtherGame", project="SelfGame")
    local = tmp_path / "Local"
    target = touch(local / "OtherGame" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS)
    touch(local / "OtherGame" / "Saved" / "Logs" / log, b"Log file open\r\n")
    game = find_games([lambda: [_Listed("epic", "Self", "OtherGame", install)]], local_app_data=local)["epic-self"]
    services = ApplyServices(files=KnownFolderFiles({"local_app_data": local}), editor=SettingsEditor(),
                             changes=FileChangeLog(tmp_path / "data"),
                             processes=FakeProcesses(["OtherGame-Win64-Shipping.exe"]), guard=NoGuard(), clock=Clock())
    if game.unreal is not None:
        profile = catalog_profile(game, Mode.PERFORMANCE)
        report = scan_game(profile, CatalogSettingsReader(game, local), NoFacts())
        apply_tweaks(profile, build_tweaks(profile, report.comparisons), services)
    assert (target.read_bytes() != GUS) is written

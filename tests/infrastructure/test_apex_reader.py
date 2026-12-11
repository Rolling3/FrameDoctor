from __future__ import annotations

from pathlib import Path

import pytest

from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import APEX, CompareStatus
from framedoctor.domain.system import SystemFacts
from framedoctor.infrastructure.games.apex import ApexSettingsReader

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "apex"


def make_saved_games(tmp_path: Path, video: str | None, settings: str | None) -> Path:
    local = tmp_path / "Saved Games" / "Respawn" / "Apex" / "local"
    local.mkdir(parents=True)
    if video is not None:
        (local / "videoconfig.txt").write_text(video, encoding="utf-8")
    if settings is not None:
        (local / "settings.cfg").write_text(settings, encoding="utf-8")
    return tmp_path / "Saved Games"


def make_steam(tmp_path: Path, launch: str) -> Path:
    root = tmp_path / "Steam"
    (root / "steamapps" / "common" / "Apex Legends" / "cfg").mkdir(parents=True)
    (root / "steamapps" / "common" / "Apex Legends" / "r5apex.exe").write_bytes(b"")
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders" { "0" { "path" "%s" } }' % str(root).replace("\\", "\\\\"), encoding="utf-8"
    )
    (root / "steamapps" / "appmanifest_1172470.acf").write_text(
        '"AppState" { "appid" "1172470" "installdir" "Apex Legends" }', encoding="utf-8"
    )
    config = root / "userdata" / "12345" / "config"
    config.mkdir(parents=True)
    (config / "localconfig.vdf").write_text(
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"1172470" { "LaunchOptions" "%s" } } } } } }' % launch,
        encoding="utf-8",
    )
    return root


class FakeSystem:
    def read(self, game_executables: tuple[Path, ...]) -> SystemFacts:
        self.executables = game_executables
        return SystemFacts()


def test_scan_reads_fixture_files_and_compares_with_the_profile(tmp_path: Path) -> None:
    saved = make_saved_games(
        tmp_path,
        (FIXTURES / "videoconfig.txt").read_text(encoding="utf-8"),
        (FIXTURES / "settings.cfg").read_text(encoding="utf-8"),
    )
    steam_root = make_steam(tmp_path, "-novid +fps_max 240")
    system = FakeSystem()
    report = scan_game(APEX, ApexSettingsReader(saved, steam_root), system)
    status = {c.recommendation.key: (c.status, c.current) for c in report.comparisons}
    assert status["setting.mat_vsync_mode"] == (CompareStatus.MATCHES, "0")
    assert status["setting.csm_coverage"] == (CompareStatus.DIFFERS, "1")
    assert status["gfx_nvnUseLowLatency"] == (CompareStatus.MATCHES, "1")
    assert status["+fps_max"] == (CompareStatus.DIFFERS, "240")
    proposed = {c.recommendation.key for c in report.proposed}
    assert "setting.csm_coverage" in proposed
    assert "+fps_max" not in proposed  # launch options are advice only, never written
    assert system.executables and system.executables[0].name == "r5apex.exe"
    labels = [f.label for f in report.game.files]
    assert all("12345" not in label for label in labels)  # Steam account ID is never shown


def test_missing_files_are_reported_as_not_found(tmp_path: Path) -> None:
    saved = make_saved_games(tmp_path, None, None)
    report = scan_game(APEX, ApexSettingsReader(saved, None), FakeSystem())
    assert {c.status for c in report.comparisons} == {CompareStatus.FILE_NOT_FOUND}
    assert any("Steam not found" in n for n in report.game.notes)


def test_a_corrupt_videoconfig_is_an_error_not_a_crash(tmp_path: Path) -> None:
    saved = make_saved_games(tmp_path, '"VideoConfig" { "setting.a" ', 'gfx_nvnUseLowLatency "1"\n')
    report = scan_game(APEX, ApexSettingsReader(saved, None), FakeSystem())
    video = [f for f in report.game.files if f.file_id == "videoconfig"][0]
    assert video.exists and video.values is None and video.error and "parse" in video.error


def test_no_file_is_modified_by_a_scan(tmp_path: Path) -> None:
    saved = make_saved_games(
        tmp_path,
        (FIXTURES / "videoconfig.txt").read_text(encoding="utf-8"),
        (FIXTURES / "settings.cfg").read_text(encoding="utf-8"),
    )
    steam_root = make_steam(tmp_path, "+fps_max 300")
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()}
    scan_game(APEX, ApexSettingsReader(saved, steam_root), FakeSystem())
    after = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after


def test_launch_options_come_from_the_most_recent_steam_account(tmp_path: Path) -> None:
    root = make_steam(tmp_path, "+fps_max 144")
    other = root / "userdata" / "99" / "config"
    other.mkdir(parents=True)
    (other / "localconfig.vdf").write_text(
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"1172470" { "LaunchOptions" "+fps_max 300" } } } } } }', encoding="utf-8")
    (root / "config").mkdir()
    # SteamID64 of account 99 = 76561197960265728 + 99
    (root / "config" / "loginusers.vdf").write_text(
        '"users" { "76561197960265827" { "AccountName" "x" "MostRecent" "1" } '
        '"76561197960278073" { "AccountName" "y" "MostRecent" "0" } }', encoding="utf-8")
    from framedoctor.infrastructure.games import steam

    options = steam.app_launch_options(root, "1172470")
    assert options[0].values() == {"+fps_max": "300"}


def test_a_giant_account_key_in_loginusers_does_not_end_the_scan(tmp_path: Path) -> None:
    # int() refuses digit strings over 4300 characters (ValueError); Steam IDs have 17.
    root = make_steam(tmp_path, "+fps_max 144")
    (root / "config").mkdir()
    (root / "config" / "loginusers.vdf").write_text(
        '"users" { "' + "7" * 5000 + '" { "MostRecent" "1" } }', encoding="utf-8")
    from framedoctor.infrastructure.games import steam

    assert steam.app_launch_options(root, "1172470")[0].values() == {"+fps_max": "144"}


@pytest.mark.parametrize("zeros", [4, 10, 5000])
def test_a_zero_padded_account_key_still_selects_its_account(tmp_path: Path, zeros: int) -> None:
    root = make_steam(tmp_path, "+fps_max 144")
    other = root / "userdata" / "99" / "config"
    other.mkdir(parents=True)
    (other / "localconfig.vdf").write_text(
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"1172470" { "LaunchOptions" "+fps_max 300" } } } } } }', encoding="utf-8")
    (root / "config").mkdir()
    (root / "config" / "loginusers.vdf").write_text(
        '"users" { "' + "0" * zeros + '76561197960265827" { "MostRecent" "1" } }', encoding="utf-8")
    from framedoctor.infrastructure.games import steam

    assert steam.app_launch_options(root, "1172470")[0].values() == {"+fps_max": "300"}

"""Per-account settings folders: which account is signed in, which file that means, and that a change
is checked in the account it was made for."""

from __future__ import annotations

import time
from pathlib import Path, PureWindowsPath

import pytest

from framedoctor.application.apply import ApplyServices, WriteBlockedError, apply_tweaks, verify_latest
from framedoctor.domain.profiles import RIOT_ACCOUNT, UBISOFT_PROFILE, VALORANT, with_account
from framedoctor.domain.tweaks import Tweak
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.games import accounts
from framedoctor.infrastructure.games.profile_files import ProfileFilesReader
from framedoctor.infrastructure.settings_files import KnownFolderFiles
from tests.application.test_apply import Clock, FakeProcesses, NoGuard

A = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
B = "1a2b3c4d-5e6f-7081-92a3-b4c5d6e7f809"
USER = b"[Settings]\r\nEAresBoolSettingName::ShadowsEnabled=True\r\nEAresBoolSettingName::VignetteEnabled=False\r\n"
GUS = b"[/Script/ShooterGame.ShooterGameUserSettings]\r\nbUseVSync=True\r\n"


def log_line(user: str, day: str = "2026-11-02") -> str:
    return (f"[ 23140]  {day} 03:33:26      [ 21968]     INFO       AccountStartupUser.cpp (238)"
            f"                     User: {user}\n")


def test_the_last_ubisoft_sign_in_is_the_profile(tmp_path: Path) -> None:
    log = tmp_path / "launcher_log.txt"
    log.write_text("noise\n" + log_line(A, "2026-10-29") + "more noise User: not-a-uuid\n" + log_line(B.upper()),
                   encoding="utf-8")
    assert accounts.last_ubisoft_profile(log) == B


def test_a_sign_in_by_hand_after_a_restored_session_wins(tmp_path: Path) -> None:
    by_hand = log_line(B).replace("AccountStartupUser.cpp (238)", "AccountStartupLogin.cpp (321)")
    log = tmp_path / "launcher_log.txt"
    log.write_text(log_line(A) + by_hand, encoding="utf-8")
    assert accounts.last_ubisoft_profile(log) == B


def test_a_long_line_of_sign_in_words_is_read_quickly(tmp_path: Path) -> None:
    # One line that repeats the sign-in word and never ends in "User: <id>": each start must not rescan the line.
    log = tmp_path / "launcher_log.txt"
    log.write_text("AccountStartupUser " * (128 * 1024 // 19) + "\n" + log_line(B), encoding="utf-8")
    started = time.perf_counter()
    assert accounts.last_ubisoft_profile(log) == B
    assert time.perf_counter() - started < 1.0


def test_a_sign_in_line_split_over_two_lines_is_not_a_sign_in(tmp_path: Path) -> None:
    log = tmp_path / "launcher_log.txt"
    log.write_text(log_line(A) + "AccountStartupUser.cpp (238)\nUser: " + B + "\n", encoding="utf-8")
    assert accounts.last_ubisoft_profile(log) == A


@pytest.mark.parametrize("text", ["", "AccountStartupUser.cpp (238) User: 1234\n", "User: " + A + "\n"])
def test_no_sign_in_line_means_no_profile(tmp_path: Path, text: str) -> None:
    log = tmp_path / "launcher_log.txt"
    log.write_text(text, encoding="utf-8")
    assert accounts.last_ubisoft_profile(log) is None
    assert accounts.last_ubisoft_profile(tmp_path / "missing.txt") is None


def riot_config(tmp_path: Path, last: str | None, folders: list[str]) -> Path:
    config = tmp_path / "VALORANT" / "Saved" / "Config"
    (config / "WindowsClient").mkdir(parents=True)
    if last is not None:
        (config / "WindowsClient" / "RiotLocalMachine.ini").write_bytes(
            f"[UserInfo]\r\nLastKnownUser={last}\r\n".encode())
    for name in folders:
        (config / name / "Windows").mkdir(parents=True)
    return config


@pytest.mark.parametrize(("last", "folders", "expected"), [
    (A, [f"{A}-eu", f"{B}-eu", "OP-1234abcd-eu"], f"{A}-eu"),
    (A, [f"{B}-eu"], None),  # the signed-in account has no folder yet
    (A, [f"{A}-eu", f"{A}-na"], None),  # two regions: not guessed between
    ("not-an-id", [f"{A}-eu"], None),
    (None, [f"{A}-eu"], None),
])
def test_the_valorant_account_is_the_one_signed_in_last(tmp_path: Path, last: str | None, folders: list[str],
                                                        expected: str | None) -> None:
    riot_config(tmp_path, last, folders)
    assert accounts.riot_account(tmp_path) == expected


def setup(tmp_path: Path, signed_in: list[str]) -> tuple[ApplyServices, dict[str, Path]]:
    config = riot_config(tmp_path, A, [f"{A}-eu", f"{B}-eu"])
    paths = {}
    for account in (A, B):
        for sub, name, data in (("Windows", "RiotUserSettings.ini", USER),
                                ("WindowsClient", "GameUserSettings.ini", GUS)):
            path = config / f"{account}-eu" / sub / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            paths[f"{account}/{name}"] = path
    files = KnownFolderFiles({"local_app_data": tmp_path}, accounts={RIOT_ACCOUNT: lambda: signed_in[0]})
    services = ApplyServices(files=files, editor=SettingsEditor(), changes=FileChangeLog(tmp_path / "data"),
                             processes=FakeProcesses(), guard=NoGuard(), clock=Clock())
    return services, paths


SHADOWS = Tweak("riotusersettings", "Settings/EAresBoolSettingName::ShadowsEnabled", "True", "False",
                "Cast Shadows: Off")


def test_a_change_goes_to_the_signed_in_account_and_is_checked_in_it(tmp_path: Path) -> None:
    signed_in = [f"{A}-eu"]
    services, paths = setup(tmp_path, signed_in)
    result = apply_tweaks(VALORANT, [SHADOWS], services)
    assert result.records[0].account == f"{A}-eu"
    assert b"ShadowsEnabled=False" in paths[f"{A}/RiotUserSettings.ini"].read_bytes()
    assert paths[f"{B}/RiotUserSettings.ini"].read_bytes() == USER
    signed_in[0] = f"{B}-eu"  # another account signs in before the check
    assert [c.status for c in verify_latest(VALORANT, services).checks] == ["kept"]
    paths[f"{A}/RiotUserSettings.ini"].write_bytes(USER)  # the game resets the first account's file
    assert [c.status for c in verify_latest(VALORANT, services).checks] == ["reverted"]
    assert paths[f"{B}/RiotUserSettings.ini"].read_bytes() == USER  # the other account's file is never read


def test_nothing_is_written_when_the_signed_in_account_is_not_known(tmp_path: Path) -> None:
    from dataclasses import replace

    services, paths = setup(tmp_path, [""])
    services = replace(services, files=KnownFolderFiles({"local_app_data": tmp_path},
                                                        accounts={RIOT_ACCOUNT: lambda: None}))
    with pytest.raises(WriteBlockedError, match="not found"):
        apply_tweaks(VALORANT, [SHADOWS], services)
    assert all(p.read_bytes() in (USER, GUS) for p in paths.values())


@pytest.mark.parametrize("signed_in", ["..", f"{A}-eu\\..\\x", "C:\\x", f"{A.upper()}-eu", A, "x" * 40])
def test_an_account_value_of_the_wrong_form_resolves_to_nothing(tmp_path: Path, signed_in: str) -> None:
    files = KnownFolderFiles({"local_app_data": tmp_path}, accounts={RIOT_ACCOUNT: lambda: signed_in})
    assert files.resolve("local_app_data", f"VALORANT\\Saved\\Config\\{RIOT_ACCOUNT}\\Windows\\x.ini") is None


def test_a_placeholder_without_a_resolver_resolves_to_nothing(tmp_path: Path) -> None:
    files = KnownFolderFiles({"documents": tmp_path}, accounts={})
    assert files.resolve("documents", f"My Games\\R6\\{UBISOFT_PROFILE}\\GameSettings.ini") is None
    assert with_account(f"x\\{UBISOFT_PROFILE}\\y", f"{A}-eu") is None  # a Riot form is not a Ubisoft profile


def test_the_scan_shows_the_account_file_without_the_account_id(tmp_path: Path) -> None:
    services, _ = setup(tmp_path, [f"{A}-eu"])
    found = ProfileFilesReader(None, services.files).read(VALORANT)  # type: ignore[arg-type]
    labels = [f.label for f in found.files]
    assert all("<account>" in label and A not in label for label in labels)
    values = {f.file_id: f.values for f in found.files}
    assert values["riotusersettings"]["Settings/EAresBoolSettingName::ShadowsEnabled"] == "True"  # type: ignore[index]
    assert any("not found in any store" in n for n in found.notes)


def test_the_game_s_own_executable_is_used_for_the_checks(tmp_path: Path) -> None:
    from framedoctor.domain.catalog import InstalledGame
    from framedoctor.domain.profiles import CALL_OF_DUTY

    folder = tmp_path / "Call of Duty HQ"
    folder.mkdir()
    for name in ("cod.exe", "codinstallcleaner.exe", "CrashLogsGenerator.exe"):
        (folder / name).write_bytes(b"MZ")
    game = InstalledGame("callofduty", "Call of Duty", "steam", folder,
                         executables=(folder / "codinstallcleaner.exe", folder / "CrashLogsGenerator.exe"),
                         profile_id="callofduty")
    files = ProfileFilesReader(game, KnownFolderFiles({"local_app_data": tmp_path}, accounts={})).read(CALL_OF_DUTY)
    assert files.executables == (folder / "cod.exe",)


def test_records_accept_only_known_account_forms(tmp_path: Path) -> None:
    from framedoctor.infrastructure.change_log import _account_ok

    for ok in ("", "7" * 17, A, f"{A}-eu"):
        assert _account_ok(ok)
    for bad in ("..", A.upper(), f"{A}-", "x", f"{A}-eu\\x"):
        assert not _account_ok(bad)


def test_the_files_of_each_new_profile_resolve_under_their_base(tmp_path: Path) -> None:
    from framedoctor.domain.profiles import RAINBOW_SIX, ROCKET_LEAGUE

    for profile in (RAINBOW_SIX, VALORANT, ROCKET_LEAGUE):
        for pf in profile.files:
            assert pf.base in {"documents", "local_app_data"} and pf.writable
            assert not PureWindowsPath(pf.relative or "").is_absolute()

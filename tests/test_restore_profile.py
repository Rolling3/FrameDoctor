"""Verify of a game found on this PC reaches the file its change was made to, whatever the game lists now."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from framedoctor.application.apply import apply_tweaks, verify_latest
from framedoctor.application.apply_ports import ChangeRecord
from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import Mode
from framedoctor.domain.profiles.unreal import FILE_ID, catalog_profile, recorded_file
from framedoctor.domain.tweaks import build_tweaks
from framedoctor.infrastructure.games.generic import CatalogSettingsReader
from framedoctor.presentation.games import restore_profile
from tests.application.test_apply import LaterClock
from tests.infrastructure.test_generic_apply import GUS, RELATIVE, NoFacts, setup

OTHER = "Wardogs\\Saved\\Config\\Windows\\GameUserSettings.ini"


def record(relative: str = RELATIVE, state: str = "applied", base: str = "local_app_data",
           file_id: str = FILE_ID) -> ChangeRecord:
    return ChangeRecord(change_id="20260102T030405-gameusersettings", game_id="steam-1867240", file_id=file_id,
                        base=base, relative=relative, original_sha256="a" * 64, tweaks=(), created_at="t",
                        state=state, applied_sha256="b" * 64)


@pytest.mark.parametrize(("file_id", "base", "relative", "ok"), [
    (FILE_ID, "local_app_data", RELATIVE, True),
    (FILE_ID, "local_app_data", "..\\Saved\\Config\\Windows\\GameUserSettings.ini", False),
    (FILE_ID, "local_app_data", "A\\..\\Saved\\Config\\Windows\\GameUserSettings.ini", False),
    (FILE_ID, "saved_games", RELATIVE, False),
    ("videoconfig", "local_app_data", RELATIVE, False),
    (FILE_ID, "local_app_data", "Wardogs\\Saved\\Config\\Windows\\Engine.ini", False),
    (FILE_ID, "local_app_data", "C:\\Wardogs\\Saved\\Config\\Windows\\GameUserSettings.ini", False),
    (FILE_ID, "local_app_data", "{riot_account}\\Saved\\Config\\Windows\\GameUserSettings.ini", False),
])
def test_only_an_unreal_user_settings_file_is_taken_from_a_record(file_id: str, base: str, relative: str,
                                                                  ok: bool) -> None:
    assert (recorded_file(file_id, base, relative) is not None) is ok


def test_the_recorded_file_replaces_the_one_the_game_lists_now(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    profile = restore_profile(game.game_id, [record()], {game.game_id: moved})
    assert [f.relative for f in profile.files] == [RELATIVE]


def test_a_game_that_is_no_longer_installed_can_still_be_verified(tmp_path: Path) -> None:
    profile = restore_profile("steam-1867240", [record()], {})
    assert [f.relative for f in profile.files] == [RELATIVE] and profile.recommendations == ()
    assert profile.launcher_process_names == ("steam.exe",)
    with pytest.raises(ValueError, match="unknown game"):
        restore_profile("steam-1", [], {})


def test_verify_survives_a_file_the_game_rewrote_without_its_keys(tmp_path: Path) -> None:
    """The game rewrites its file after the change; the next listing finds no shared keys (checks only)."""
    game, services, target = setup(tmp_path)
    profile = catalog_profile(game, Mode.PERFORMANCE)
    tweaks = build_tweaks(profile, scan_game(profile, CatalogSettingsReader(game, tmp_path / "Local"),
                                             NoFacts()).comparisons)
    apply_tweaks(profile, tweaks, services)
    now = replace(game, unreal=None)
    live = catalog_profile(now)
    assert live.files == ()
    restorable = restore_profile(game.game_id, services.changes.records(game.game_id), {game.game_id: now}, live)
    target.write_bytes(b"[Other]\r\nA=1\r\n")  # rewritten without the shared keys
    assert {c.status for c in verify_latest(restorable, services).checks} == {"missing"}
    target.write_bytes(b"[ScalabilityGroups\r\nbroken")  # or so that it no longer parses
    with pytest.raises(ValueError, match="could not parse"):
        verify_latest(restorable, services)  # said plainly, not "nothing recorded"


def test_the_scan_of_a_game_without_settings_says_why_nothing_is_proposed(tmp_path: Path) -> None:
    from framedoctor.presentation.scan_view import render_scan

    game, _, _ = setup(tmp_path)
    plain = replace(game, unreal=None, engine="unity")
    text = render_scan(scan_game(catalog_profile(plain), CatalogSettingsReader(plain, tmp_path), NoFacts()))
    assert "registry" in text and "no settings it can change for this game" in text


def test_a_profile_game_keeps_its_own_files() -> None:
    from framedoctor.domain.profiles import THE_FINALS

    assert restore_profile("thefinals", [record()]).files == THE_FINALS.files


def test_the_window_and_the_command_line_use_the_recorded_file(tmp_path: Path) -> None:
    from framedoctor.presentation import gui

    game, services, target = setup(tmp_path)
    actions = gui.RealActions(tmp_path)
    actions._games = {game.game_id: game}
    assert PureWindowsPath(actions._restorable(catalog_profile(game), services).files[0].relative) == \
        PureWindowsPath(RELATIVE)


def test_verify_reaches_the_recorded_file_after_the_game_moved_it(tmp_path: Path) -> None:
    game, services, target = setup(tmp_path)
    profile = catalog_profile(game, Mode.PERFORMANCE)
    tweaks = sorted(build_tweaks(profile, scan_game(profile, CatalogSettingsReader(game, tmp_path / "Local"),
                                                    NoFacts()).comparisons), key=lambda t: t.key)
    assert len(tweaks) == 2
    apply_tweaks(profile, tweaks[:1], services)
    apply_tweaks(profile, tweaks[1:], replace(services, clock=LaterClock()))
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    restorable = restore_profile(game.game_id, services.changes.records(game.game_id), {game.game_id: moved})
    assert sorted((c.key, c.status) for c in verify_latest(restorable, services).checks) == [
        (t.key, "kept") for t in tweaks]  # both applies are followed, in the file they were made to
    target.write_bytes(GUS)  # the game wrote its old values back, in the file the change was made to
    assert [c.status for c in verify_latest(restorable, services).checks] == ["reverted", "reverted"]


@pytest.mark.parametrize("state", ["aborted_file_changed", "aborted_game_running", "aborted_write_failed",
                                   "restored_after_failed_write", "changed_after_failed_write"])
def test_a_newer_attempt_that_wrote_nothing_does_not_hide_the_change_in_effect(tmp_path: Path, state: str) -> None:
    game, _, _ = setup(tmp_path)
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    attempt = record(OTHER, state=state)  # tried the other platform's file, wrote nothing there
    profile = restore_profile(game.game_id, [attempt, record()], {game.game_id: moved})
    assert [f.relative for f in profile.files] == [RELATIVE]


def test_without_a_change_in_effect_the_newest_record_still_names_the_file(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    profile = restore_profile(game.game_id, [record(state="aborted_file_changed")], {game.game_id: moved})
    assert [f.relative for f in profile.files] == [RELATIVE]



def test_a_newer_attempt_that_stopped_part_way_does_not_hide_an_applied_change(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    profile = restore_profile(game.game_id, [record(OTHER, state="pending"), record()], {game.game_id: moved})
    assert [f.relative for f in profile.files] == [RELATIVE]
    alone = restore_profile(game.game_id, [record(OTHER, state="pending")], {game.game_id: moved})
    assert [f.relative for f in alone.files] == [OTHER]  # with nothing applied, the attempt names its own file


def test_a_newer_write_whose_undo_failed_does_not_hide_an_applied_change(tmp_path: Path) -> None:
    """Verify does not follow a write that never completed, so such a record must not name the file it checks."""
    game, _, _ = setup(tmp_path)
    moved = replace(game, unreal=replace(game.unreal, relative=OTHER))  # type: ignore[arg-type]
    failed = record(OTHER, state="write_mismatch_restore_failed")
    profile = restore_profile(game.game_id, [failed, record()], {game.game_id: moved})
    assert [f.relative for f in profile.files] == [RELATIVE]
    alone = restore_profile(game.game_id, [failed], {game.game_id: moved})
    assert [f.relative for f in alone.files] == [OTHER]


def test_a_change_to_a_file_another_game_uses_waits_for_that_game_too(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    sharer = replace(game, game_id="epic-sharer", process_names=("Sharer-Win64-Shipping.exe",),
                     launcher_process_names=("EpicGamesLauncher.exe",),
                     unreal=replace(game.unreal, relative=RELATIVE.upper()))  # type: ignore[arg-type]
    installed = restore_profile(game.game_id, [record()], {game.game_id: game, sharer.game_id: sharer})
    gone = restore_profile(game.game_id, [record()], {sharer.game_id: sharer})  # this game was uninstalled
    for profile in (installed, gone):
        assert {"Sharer-Win64-Shipping.exe", "EpicGamesLauncher.exe"} <= set(profile.launcher_process_names)

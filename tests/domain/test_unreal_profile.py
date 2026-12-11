"""Profiles for games found on this PC that FrameDoctor does not know by name."""

from __future__ import annotations

from pathlib import PureWindowsPath

import pytest

from framedoctor.domain.catalog import InstalledGame, Support, UnrealSettings
from framedoctor.domain.hardware import NVIDIA, UNKNOWN, Hardware
from framedoctor.domain.profiles import (
    THE_FINALS,
    CompareStatus,
    Mode,
    compare_settings,
    profile_for,
    proposed_changes,
)
from framedoctor.domain.profiles.unreal import FILE_ID, catalog_profile, recommendations

SG = "ScalabilityGroups/sg."
ALL_KEYS = frozenset({f"{SG}{g}" for g in (
    "ResolutionQuality", "ViewDistanceQuality", "AntiAliasingQuality", "ShadowQuality", "GlobalIlluminationQuality",
    "ReflectionQuality", "PostProcessQuality", "TextureQuality", "EffectsQuality", "FoliageQuality",
    "ShadingQuality")} | {"/Script/Engine.GameUserSettings/bUseVSync"})
GPU_8GB = Hardware("NVIDIA GeForce RTX 4060 Ti", NVIDIA, 8188, 2560, 1440, 300)


def game(keys: frozenset[str] | None = ALL_KEYS, engine: str = "unreal", **kw: object) -> InstalledGame:
    unreal = UnrealSettings("Wardogs\\Saved\\Config\\WindowsClient\\GameUserSettings.ini", keys) if keys else None
    fields = {"game_id": "steam-1867240", "name": "WARDOGS", "store": "steam", "folder": PureWindowsPath("D:\\W"),
              "engine": engine, "executables": (PureWindowsPath("D:\\W\\W-Win64-Shipping.exe"),),
              "process_names": ("W-Win64-Shipping.exe",), "launcher_process_names": ("steam.exe",),
              "unreal": unreal}
    fields.update(kw)
    return InstalledGame(**fields)  # type: ignore[arg-type]


def by_key(rows: tuple) -> dict[str, str]:  # type: ignore[type-arg]
    return {r.key: r.recommended for r in rows}


@pytest.mark.parametrize(("mode", "level"), [(Mode.PERFORMANCE, "0"), (Mode.BALANCED, "1"), (Mode.QUALITY, "2")])
def test_every_quality_group_follows_the_mode(mode: Mode, level: str) -> None:
    rows = by_key(recommendations(ALL_KEYS, mode, GPU_8GB))
    for group in ("ViewDistance", "AntiAliasing", "Shadow", "GlobalIllumination", "Reflection", "PostProcess",
                  "Effects", "Foliage", "Shading"):
        assert rows[f"{SG}{group}Quality"] == level
    assert rows[f"{SG}ResolutionQuality"] == "100" and rows["/Script/Engine.GameUserSettings/bUseVSync"] == "False"


def test_textures_follow_video_memory_and_performance_leaves_them() -> None:
    assert f"{SG}TextureQuality" not in by_key(recommendations(ALL_KEYS, Mode.PERFORMANCE, GPU_8GB))
    assert by_key(recommendations(ALL_KEYS, Mode.BALANCED, GPU_8GB))[f"{SG}TextureQuality"] == "2"
    assert by_key(recommendations(ALL_KEYS, Mode.QUALITY, GPU_8GB))[f"{SG}TextureQuality"] == "2"
    big = Hardware(vram_mb=16 * 1024)
    assert by_key(recommendations(ALL_KEYS, Mode.QUALITY, big))[f"{SG}TextureQuality"] == "3"
    assert by_key(recommendations(ALL_KEYS, Mode.QUALITY, UNKNOWN))[f"{SG}TextureQuality"] == "2"


def test_only_keys_the_file_has_get_a_row_in_its_own_spelling() -> None:
    keys = frozenset({"scalabilitygroups/SG.SHADOWQUALITY", "Other/sg.FoliageQuality"})
    rows = recommendations(keys)
    assert [r.key for r in rows] == ["scalabilitygroups/SG.SHADOWQUALITY"]


@pytest.mark.parametrize(("keys", "expected"), [
    ({"/Script/WDGame.WDUserSettings/bUseVSync", "None.WDUserSettings/bUseVSync"},
     "/Script/WDGame.WDUserSettings/bUseVSync"),
    ({"/Script/Ride.RGGameUserSettings/bUseVSync"}, "/Script/Ride.RGGameUserSettings/bUseVSync"),
    ({"/Script/A.AGameUserSettings/bUseVSync", "/Script/Engine.GameUserSettings/bUseVSync"}, None),
    ({"Rendering/bUseVSync"}, None),
])
def test_v_sync_is_changed_only_where_the_game_reads_it(keys: set[str], expected: str | None) -> None:
    rows = [r.key for r in recommendations(frozenset(keys)) if r.key.lower().endswith("busevsync")]
    assert rows == ([expected] if expected else [])


@pytest.mark.parametrize(("mode", "current", "status"), [
    (Mode.PERFORMANCE, "75", CompareStatus.MATCHES),  # the player's upscaling choice stays
    (Mode.BALANCED, "66.666", CompareStatus.MATCHES),
    (Mode.QUALITY, "75", CompareStatus.DIFFERS),  # Quality renders at native
    (Mode.PERFORMANCE, "150", CompareStatus.DIFFERS),  # above native costs GPU time
    (Mode.PERFORMANCE, "100.000000", CompareStatus.MATCHES),
    (Mode.PERFORMANCE, "0", CompareStatus.UNEXPECTED_VALUE),
])
def test_resolution_scale_is_never_lowered_below_native(mode: Mode, current: str, status: CompareStatus) -> None:
    profile = catalog_profile(game(), mode, GPU_8GB)
    values = {FILE_ID: {f"{SG}ResolutionQuality": current}}
    comparison = next(c for c in compare_settings(profile, values) if c.recommendation.key.endswith("Resolution"
                                                                                                   "Quality"))
    assert comparison.status is status


def test_an_unreal_game_profile_writes_only_its_settings_file() -> None:
    profile = catalog_profile(game(), Mode.PERFORMANCE, GPU_8GB)
    assert [(f.file_id, f.base, f.relative, f.writable) for f in profile.files] == [
        (FILE_ID, "local_app_data", "Wardogs\\Saved\\Config\\WindowsClient\\GameUserSettings.ini", True)]
    assert profile.launcher_process_names == ("steam.exe",) and profile.capture_names == ("W-Win64-Shipping.exe",)
    assert "Unreal" in profile.warning_en and "Unreal" in profile.warning_ar
    values = {FILE_ID: {f"{SG}ShadowQuality": "3", f"{SG}FoliageQuality": "0"}}
    changes = proposed_changes(compare_settings(profile, values))
    assert [(c.recommendation.key, c.recommendation.recommended) for c in changes] == [(f"{SG}ShadowQuality", "0")]


@pytest.mark.parametrize(("engine", "phrase"), [("unity", "registry"), ("unreal", "GameUserSettings.ini"),
                                                ("other", "system checks")])
def test_a_game_without_known_settings_gets_checks_only(engine: str, phrase: str) -> None:
    found = game(keys=None, engine=engine)
    assert found.support is Support.CHECKS
    profile = catalog_profile(found)
    assert profile.files == () and profile.recommendations == ()
    assert phrase in profile.warning_en and profile.warning_ar


def test_an_unreal_file_without_shared_keys_is_checks_only() -> None:
    assert game(keys=frozenset()).support is Support.CHECKS


def test_no_write_without_a_way_to_tell_that_the_game_runs() -> None:
    """Without its process names, "close the game first" could not be checked: no writable file then."""
    found = game(process_names=())
    assert found.support is Support.CHECKS and catalog_profile(found).files == ()


def test_profiles_are_found_by_id() -> None:
    found = {"steam-1867240": game(), "thefinals": game(game_id="thefinals", profile_id="thefinals")}
    assert profile_for("THEFINALS", {}).name == THE_FINALS.name
    assert profile_for("thefinals", found).files == THE_FINALS.files  # the profile, not the found entry
    assert profile_for("steam-1867240", found, Mode.BALANCED).recommendations[0].file == FILE_ID
    with pytest.raises(KeyError):
        profile_for("steam-1", found)


# ---- a settings file several games use ------------------------------------------------------------------

SHARED = "ShooterGame\\Saved\\Config\\Windows\\GameUserSettings.ini"


def test_games_that_share_one_settings_file_each_wait_for_the_others_to_close() -> None:
    """Two installs built from one Unreal project name share Local AppData\\<project>: a change for one is
    written only when the other game and its store are closed too."""
    alpha = game(game_id="steam-1", process_names=("Alpha-Win64-Shipping.exe",), launcher_process_names=("steam.exe",),
                 unreal=UnrealSettings(SHARED, ALL_KEYS))
    bravo = game(game_id="epic-b", process_names=("Bravo-Win64-Shipping.exe",),
                 launcher_process_names=("EpicGamesLauncher.exe",), unreal=UnrealSettings(SHARED.upper(), ALL_KEYS))
    other = game(game_id="gog-c", process_names=("Charlie.exe",), launcher_process_names=("GalaxyClient.exe",))
    games = {g.game_id: g for g in (alpha, bravo, other)}
    first = profile_for("steam-1", games)
    assert first.process_names == ("Alpha-Win64-Shipping.exe",)  # still what is captured and shown as the game
    assert set(first.launcher_process_names) == {"steam.exe", "Bravo-Win64-Shipping.exe", "EpicGamesLauncher.exe"}
    second = profile_for("epic-b", games)
    assert set(second.launcher_process_names) == {"EpicGamesLauncher.exe", "Alpha-Win64-Shipping.exe", "steam.exe"}
    assert profile_for("gog-c", games).launcher_process_names == ("GalaxyClient.exe",)  # its own file: nobody else


def test_a_found_game_using_a_profiled_games_file_waits_for_that_game_and_the_other_way_round() -> None:
    (finals_file,) = [f for f in THE_FINALS.files if f.base == "local_app_data"]
    playtest = game(game_id="steam-99", process_names=("Discovery-Playtest.exe",), launcher_process_names=("steam.exe",),
                    unreal=UnrealSettings(finals_file.relative, ALL_KEYS))  # type: ignore[arg-type]
    games = {"steam-99": playtest}
    found = profile_for("steam-99", games)
    assert set(THE_FINALS.process_names) <= set(found.launcher_process_names)
    assert "Discovery-Playtest.exe" in profile_for("thefinals", games).launcher_process_names

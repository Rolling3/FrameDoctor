"""Profile modes: every mode and every kind of PC gives values the game's menu writes,
keeps native resolution and V-Sync off, and follows the GPU's memory and the display."""

from __future__ import annotations

from itertools import product

import pytest

from framedoctor.domain.hardware import AMD, INTEL, NVIDIA, UNKNOWN, Hardware
from framedoctor.domain.profiles import PROFILES, Mode, tuned_profile

MACHINES = [
    UNKNOWN,
    Hardware("RTX 4060 Ti", NVIDIA, 8188, 2560, 1440, 300),
    Hardware("RX 6500 XT", AMD, 4080, 1920, 1080, 60),
    Hardware("Arc A380", INTEL, 6000, 1920, 1080, 144),
    Hardware("GTX 1050", NVIDIA, 2048, 1366, 768, 75),
    Hardware("RTX 4090", NVIDIA, 24564, 3840, 2160, 240),
]
NATIVE = {"render_scale_setting": "1", "setting.dvs_enable": "0",
          "ScalabilityGroups/sg.ResolutionQuality": "100",
          "/Script/EmbarkUserSettings.EmbarkGameUserSettings/bUseDynamicResolution": "False"}
VSYNC_OFF = {"vsync_setting": "0", "setting.mat_vsync_mode": "0",
             "/Script/EmbarkUserSettings.EmbarkGameUserSettings/bUseVSync": "False",
             "DISPLAY_SETTINGS/VSync": "0", "/Script/ShooterGame.ShooterGameUserSettings/bUseVSync": "False",
             "SystemSettings/UseVsync": "False", "SystemSettings/MotionBlur": "False",
             "Settings/EAresBoolSettingName::VignetteEnabled": "False"}
REFLEX = {"gfx_nvnUseLowLatency", "/Script/EmbarkUserSettings.EmbarkGameUserSettings/NvReflexMode",
          "DISPLAY/NVReflex"}


def test_the_new_profiles_turn_effects_on_only_as_the_mode_rises() -> None:
    steps = {
        ("valorant", "Settings/EAresBoolSettingName::ShadowsEnabled"): ["False", "False", "True"],
        ("valorant", "Settings/EAresBoolSettingName::DisableDistortion"): ["True", "True", "False"],  # inverted key
        ("rocketleague", "SystemSettings/Bloom"): ["False", "True", "True"],
        ("rocketleague", "SystemSettings/AmbientOcclusion"): ["False", "False", "True"],
        ("rainbowsix", "DISPLAY/NVReflex"): ["1", "1", "1"],
    }
    for (game_id, key), expected in steps.items():
        assert [values(game_id, mode, MACHINES[1])[key] for mode in Mode] == expected, (game_id, key)
    assert "DISPLAY/NVReflex" not in values("rainbowsix", Mode.PERFORMANCE, MACHINES[2])  # AMD: no Reflex


def values(game_id: str, mode: Mode, hw: Hardware) -> dict[str, str]:
    return {r.key: r.recommended for r in tuned_profile(game_id, mode, hw).recommendations}


@pytest.mark.parametrize(("game_id", "mode", "hw"), list(product(sorted(PROFILES), Mode, MACHINES)))
def test_every_mode_and_machine_gives_menu_values_and_keeps_the_rules(game_id: str, mode: Mode,
                                                                      hw: Hardware) -> None:
    profile = tuned_profile(game_id, mode, hw)
    keys = [(r.file, r.key.lower()) for r in profile.recommendations]
    assert len(keys) == len(set(keys))
    files = {f.file_id for f in profile.files}
    for rec in profile.recommendations:
        assert rec.allowed.accepts(rec.recommended), (rec.key, rec.recommended)
        assert rec.file in files and rec.menu_label.strip() and rec.reason_ar.strip() and rec.reason_en.strip()
        if rec.lighter is not None:  # "lighter than the target" exists only where the target is the lightest
            assert mode is Mode.PERFORMANCE, rec.key
        if rec.absent is not None:
            assert rec.allowed.accepts(rec.absent), rec.key
            assert next(f for f in profile.files if f.file_id == rec.file).format == "json", rec.key
    chosen = values(game_id, mode, hw)
    for key, native in {**NATIVE, **VSYNC_OFF}.items():
        if key in chosen:
            assert chosen[key] == native, key
    assert profile.files == PROFILES[game_id].files and profile.process_names == PROFILES[game_id].process_names


@pytest.mark.parametrize("game_id", sorted(PROFILES))
def test_performance_on_unknown_hardware_is_the_published_profile(game_id: str) -> None:
    assert tuned_profile(game_id).recommendations == PROFILES[game_id].recommendations


def test_modes_raise_the_picture_step_by_step() -> None:
    for game_id, key in (("robrun", "cast_shadow_setting"), ("thefinals", "ScalabilityGroups/sg.ShadowQuality"),
                         ("apex", "setting.ssao_quality")):
        steps = [values(game_id, mode, UNKNOWN)[key] for mode in Mode]
        assert len(set(steps)) == 3, (game_id, steps)


def test_reflex_rows_are_dropped_only_for_a_known_gpu_that_is_not_nvidia() -> None:
    for game_id in ("apex", "thefinals"):
        for hw, kept in ((UNKNOWN, True), (MACHINES[1], True), (MACHINES[2], False), (MACHINES[3], False)):
            assert bool(REFLEX & set(values(game_id, Mode.PERFORMANCE, hw))) is kept, (game_id, hw.gpu_name)


@pytest.mark.parametrize(
    ("vram", "balanced", "quality"),
    [(None, "1", "0"), (2048, "2", "2"), (4080, "1", "1"), (6000, "1", "1"), (8188, "1", "0"), (24564, "1", "0")],
)
def test_robrun_texture_detail_follows_the_video_memory(vram: int | None, balanced: str, quality: str) -> None:
    hw = Hardware(vram_mb=vram)
    assert values("robrun", Mode.PERFORMANCE, hw)["global_texture_mipmap_limit"] == "2"
    assert values("robrun", Mode.BALANCED, hw)["global_texture_mipmap_limit"] == balanced
    assert values("robrun", Mode.QUALITY, hw)["global_texture_mipmap_limit"] == quality


def test_robrun_streaming_budget_is_only_lowered_for_small_cards() -> None:
    assert values("robrun", Mode.QUALITY, Hardware(vram_mb=2048))["streaming_mipmaps_memory_budget"] == "512"
    for vram in (None, 3072, 8188):
        assert values("robrun", Mode.PERFORMANCE, Hardware(vram_mb=vram))["streaming_mipmaps_memory_budget"] == "1280"


@pytest.mark.parametrize(
    ("vram", "balanced", "quality"),
    [(None, "1", "2"), (2048, "0", "0"), (4080, "1", "1"), (5600, "1", "1"), (6000, "2", "2"), (8188, "2", "2"),
     (12282, "2", "3")],
)
def test_the_finals_textures_follow_the_video_memory(vram: int | None, balanced: str, quality: str) -> None:
    key = "ScalabilityGroups/sg.TextureQuality"
    hw = Hardware(vram_mb=vram)
    assert key not in values("thefinals", Mode.PERFORMANCE, hw)  # performance leaves textures alone
    assert values("thefinals", Mode.BALANCED, hw)[key] == balanced
    assert values("thefinals", Mode.QUALITY, hw)[key] == quality


@pytest.mark.parametrize(
    ("refresh", "quality_index"),
    [(None, "0"), (60, "2"), (75, "3"), (120, "3"), (144, "4"), (165, "5"), (240, "5"), (300, "0")],
)
def test_robrun_quality_caps_at_the_first_menu_rate_at_or_above_the_display(refresh: int | None,
                                                                             quality_index: str) -> None:
    hw = Hardware(refresh_hz=refresh)
    assert values("robrun", Mode.QUALITY, hw)["frame_rate_setting"] == quality_index
    assert values("robrun", Mode.PERFORMANCE, hw)["frame_rate_setting"] == "0"  # Unlimited
    assert values("robrun", Mode.BALANCED, hw)["frame_rate_setting"] == "0"


@pytest.mark.parametrize(("refresh", "fps_max"), [(None, "300"), (60, "60"), (144, "144"), (20, "300"), (2000, "300")])
def test_apex_fps_max_advice_follows_the_display(refresh: int | None, fps_max: str) -> None:
    assert values("apex", Mode.PERFORMANCE, Hardware(refresh_hz=refresh))["+fps_max"] == fps_max


def test_vram_thresholds_allow_for_memory_windows_reserves() -> None:
    assert Hardware(vram_mb=8188).vram_at_least(8) and Hardware(vram_mb=7710).vram_at_least(8)
    assert Hardware(vram_mb=6144).vram_at_least(8) is False
    assert UNKNOWN.vram_at_least(4) is None and not UNKNOWN.not_nvidia

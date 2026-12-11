"""Games without a profile of their own: their found settings files, suggestions by name, and hand edits."""

from __future__ import annotations

from pathlib import PureWindowsPath

import pytest

from framedoctor.domain.catalog import (
    ACCOUNT_FOLDER,
    AMBIGUOUS,
    ANTI_CHEAT_FOUND,
    INSTALL_FOLDER,
    FoundSettingsFile,
    InstalledGame,
    Support,
)
from framedoctor.domain.profiles import APEX, Mode, compare_settings
from framedoctor.domain.profiles.generic import (
    BOOL,
    HAND_ANTI_CHEAT,
    HIDDEN,
    NEED_NOT_NEGATIVE,
    NEED_NUMBER,
    NEED_SMALLER,
    NEED_WHOLE,
    NEED_TRUE_FALSE,
    NO_PROCESS,
    NOT_CATALOG,
    NOT_PLAIN,
    NOT_WRITABLE,
    NUMBER,
    REPEATED,
    SAME,
    edit_problem,
    effect_of,
    found_file_id,
    hand_value,
    hidden,
    name_suggestions,
    recorded_found_file,
    safe_relative,
    squash,
    value_kind,
    with_name_suggestions,
)
from framedoctor.domain.profiles.model import BY_HAND, BY_NAME
from framedoctor.domain.profiles.unreal import catalog_profile
from framedoctor.domain.tweaks import HandEditError, build_tweaks, check_tweaks, hand_change

CFG = "doometernal\\base\\doometernalconfig.cfg"


def found(relative: str = "id Software\\DOOMEternal\\base\\DOOMEternalConfig.cfg", fmt: str = "cfg",
          base: str | None = "saved_games", read_only: str | None = None) -> FoundSettingsFile:
    return FoundSettingsFile(found_file_id(fmt, base, relative), base, relative, fmt, read_only,
                             f"%USERPROFILE%\\Saved Games\\{relative}")


def game(*files: FoundSettingsFile, process_names: tuple[str, ...] = ("DOOMEternalx64vk.exe",),
         executables: tuple[PureWindowsPath, ...] = (PureWindowsPath("D:\\DOOM\\DOOMEternalx64vk.exe"),),
         **kw: object) -> InstalledGame:
    fields = {"game_id": "steam-782330", "name": "DOOM Eternal", "store": "steam", "folder": PureWindowsPath("D:\\DOOM"),
              "executables": executables, "process_names": process_names, "launcher_process_names": ("steam.exe",),
              "settings_files": files or (found(),)}
    fields.update(kw)
    return InstalledGame(**fields)  # type: ignore[arg-type]


def profile_of(g: InstalledGame, mode: Mode = Mode.PERFORMANCE):  # type: ignore[no-untyped-def]
    return catalog_profile(g, mode)


# ---- the catalog game -----------------------------------------------------------


def test_a_game_with_a_writable_found_file_and_its_own_program_is_supported_by_its_files() -> None:
    g = game()
    assert g.support is Support.FILES
    profile = profile_of(g)
    assert profile.catalog_mode == "performance" and profile.recommendations == ()
    assert [f.writable for f in profile.files] == [True]
    assert profile.files[0].base == "saved_games" and profile.files[0].relative.endswith(".cfg")


@pytest.mark.parametrize("reason", [INSTALL_FOLDER, ACCOUNT_FOLDER, AMBIGUOUS, ANTI_CHEAT_FOUND])
def test_a_game_whose_files_are_all_read_only_is_checks_only_and_its_files_are_shown_only(reason: str) -> None:
    g = game(found(read_only=reason))
    assert g.support is Support.CHECKS
    profile = profile_of(g)
    assert profile.catalog_mode is not None  # its settings are still listed
    assert [f.writable for f in profile.files] == [False] and profile.files[0].read_only == reason


def test_an_install_folder_file_is_never_writable() -> None:
    install = FoundSettingsFile(found_file_id("ini", None, "settings.ini"), None, "settings.ini", "ini")
    assert not install.writable
    assert game(install).support is Support.CHECKS


@pytest.mark.parametrize(("names", "exes"), [((), (PureWindowsPath("D:\\DOOM\\d.exe"),)), ((" ",), (PureWindowsPath("D:\\d.exe"),)),
                                             (("d.exe",), ())])
def test_without_the_games_own_program_nothing_is_written(names: tuple[str, ...], exes: tuple[PureWindowsPath, ...]) -> None:
    g = game(process_names=names, executables=exes)
    assert g.support is Support.CHECKS
    profile = profile_of(g)
    assert not any(f.writable for f in profile.files)
    assert profile.files[0].read_only == NO_PROCESS


def test_a_profile_without_process_names_refuses_every_hand_edit() -> None:
    from dataclasses import replace

    profile = replace(profile_of(game()), process_names=())
    file_id = profile.files[0].file_id
    assert edit_problem(profile, file_id, "r_motionBlur", "1") == NO_PROCESS
    assert name_suggestions(profile, {file_id: {"r_motionBlur": "1"}}) == ()


# ---- values ---------------------------------------------------------------------


@pytest.mark.parametrize(("value", "kind"), [
    ("true", BOOL), ("False", BOOL), ("TRUE", BOOL), ("0", NUMBER), ("-1", NUMBER), ("0.75", NUMBER),
    ("1e3", None), ("+1", None), (".5", None), ("1.", None), ("", None), ("on", None), ("1920x1080", None),
    ("١", None), ("0" * 19, None), (None, None),
])
def test_only_true_false_words_and_plain_numbers_are_values_a_hand_edit_may_change(value: str | None,
                                                                                  kind: str | None) -> None:
    assert value_kind(value) == kind


@pytest.mark.parametrize(("key", "value"), [
    ("PlayerSteamId", "1"), ("auth_token", "0"), ("/Account/Email", "1"), ("LastUser", "76561198000000000"),
    ("hwid", "12"), ("x", "123456789"), ("x", "-123456789.5"), ("Account/Id", "a"), ("Steam/ID", "1"),
    ("Login/AuthToken", "1"), ("Profile/UserID", "7"), ("Section/Sub/SessionKey", "1"), ("LocalUser/Id", "7"),
    ("CurrentDevice/Id", "7"), ("LocalMachine/ID", "7"), ("localuser/id", "7"), ("Player/Steam/Id", "7"),
    ("GameApi/Key", "7"), ("XboxDevice/Id", "7"),
])
def test_ids_secrets_and_long_numbers_are_hidden(key: str, value: str) -> None:
    assert hidden(key, value)


def test_ordinary_settings_are_not_hidden() -> None:
    assert not hidden("r_motionBlur", "1") and not hidden("Resolution/Width", "2560") and not hidden("fov", "12345678")


@pytest.mark.parametrize("key", ["AudioMenu/uID0", "AudioMenu/uID7", "Menu/uid"])
def test_a_secret_word_spelled_only_across_the_section_and_the_key_is_not_one(key: str) -> None:
    assert not hidden(key, "554685")


@pytest.mark.parametrize(("fmt", "current", "typed", "result"), [
    ("ini", "True", "false", ("False", None)),
    ("ini", "TRUE", "False", ("FALSE", None)),
    ("cfg", "false", " TRUE ", ("true", None)),
    ("ini", "True", "0", (None, NEED_TRUE_FALSE)),
    ("ini", "True", "true", (None, SAME)),
    ("cfg", "1", "0", ("0", None)),
    ("cfg", "1", "0.5", (None, NEED_WHOLE)),
    ("json", "3", "2.5", (None, NEED_WHOLE)),
    ("cfg", "1", "-2", (None, NEED_NOT_NEGATIVE)),
    ("ini", "3", "-1", (None, NEED_NOT_NEGATIVE)),
    ("cfg", "-1", "-3", ("-3", None)),
    ("cfg", "1", "99999999999", (None, NEED_SMALLER)),
    ("cfg", "1", "123456789", (None, NEED_SMALLER)),
    ("cfg", "-1", "-123456789", (None, NEED_SMALLER)),
    ("ini", "0.5", "123456789.5", (None, NEED_SMALLER)),
    ("cfg", "1", "99999999", ("99999999", None)),
    ("cfg", "1", "000000002", ("000000002", None)),
    ("cfg", "-1", "2", ("2", None)),
    ("ini", "0.8", "1", ("1.0", None)),
    ("json", "0.800000", "0.5", ("0.500000", None)),
    ("ini", "0.5", "0.125", ("0.125", None)),
    ("cfg", "1", "1.0", (None, SAME)),
    ("ini", "0.80", "0.8", (None, SAME)),
    ("cfg", "1", "1e2", (None, NEED_NUMBER)),
    ("cfg", "1", "+1", (None, NEED_NUMBER)),
    ("cfg", "1", "٠", (None, NEED_NUMBER)),
    ("cfg", "1", "0x10", (None, NEED_NUMBER)),
    ("cfg", "1", "1; exec evil", (None, NEED_NUMBER)),
    ("cfg", "1", "", (None, NEED_NUMBER)),
    ("json", "1", "007", (None, NEED_NUMBER)),
    ("ini", "1", "007", ("007", None)),
    ("ini", "1920x1080", "1", (None, NOT_PLAIN)),
])
def test_a_typed_value_keeps_the_old_ones_kind_and_spelling(fmt: str, current: str, typed: str,
                                                           result: tuple[str | None, str | None]) -> None:
    assert hand_value(fmt, current, typed) == result


def test_why_a_setting_cannot_be_changed() -> None:
    profile = profile_of(game())
    file_id = profile.files[0].file_id
    assert edit_problem(profile, file_id, "r_fov", "90") is None
    assert edit_problem(profile, file_id, "r_fov", "90", repeated=("R_FOV",)) == REPEATED
    assert edit_problem(profile, file_id, "lastSteamId", "1") == HIDDEN
    assert edit_problem(profile, file_id, "name", "Player") == NOT_PLAIN
    assert edit_problem(profile, file_id, "r_fov", None) == NOT_PLAIN
    assert edit_problem(profile, "found-cfg-0000000000", "r_fov", "90") == NOT_WRITABLE
    assert edit_problem(APEX, "videoconfig", "setting.mat_vsync_mode", "0") == NOT_CATALOG


def test_a_read_only_file_says_why() -> None:
    profile = profile_of(game(found(read_only=ACCOUNT_FOLDER)))
    assert edit_problem(profile, profile.files[0].file_id, "r_fov", "90") == ACCOUNT_FOLDER


# ---- hand edits -----------------------------------------------------------------


def test_a_hand_edit_is_one_checked_change_of_a_value_already_in_the_file() -> None:
    profile = profile_of(game())
    file_id = profile.files[0].file_id
    changed, tweak = hand_change(profile, file_id, "r_fov", "90", "100")
    assert (tweak.file_id, tweak.key, tweak.expected, tweak.value, tweak.added) == (file_id, "r_fov", "90", "100",
                                                                                     False)
    rule = next(r for r in changed.recommendations if r.key == "r_fov")
    assert rule.origin == BY_HAND and rule.allowed.accepts("100") and not rule.allowed.accepts("101")
    check_tweaks(changed, [tweak])  # the same gate as every suggested change


def test_a_hand_edit_replaces_the_suggestion_for_the_same_setting() -> None:
    profile = profile_of(game())
    file_id = profile.files[0].file_id
    suggested = with_name_suggestions(profile, {file_id: {"r_motionBlur": "1"}})
    assert [r.origin for r in suggested.recommendations] == [BY_NAME]
    changed, tweak = hand_change(suggested, file_id, "r_motionblur", "1", "2")
    assert [(r.key, r.origin) for r in changed.recommendations] == [("r_motionblur", BY_HAND)]
    check_tweaks(changed, [tweak])


@pytest.mark.parametrize(("key", "current", "typed", "reason"), [
    ("r_fov", "90", "abc", NEED_NUMBER),
    ("r_fov", "90", "90", SAME),
    ("name", "Player", "1", NOT_PLAIN),
    ("steamid", "1", "2", HIDDEN),
])
def test_a_refused_hand_edit_says_why(key: str, current: str, typed: str, reason: str) -> None:
    profile = profile_of(game())
    with pytest.raises(HandEditError) as refused:
        hand_change(profile, profile.files[0].file_id, key, current, typed)
    assert refused.value.reason == reason


def test_a_game_with_its_own_profile_takes_no_hand_edit() -> None:
    with pytest.raises(HandEditError) as refused:
        hand_change(APEX, "videoconfig", "setting.mat_vsync_mode", "0", "1")
    assert refused.value.reason == NOT_CATALOG


def test_a_repeated_name_takes_no_hand_edit() -> None:
    profile = profile_of(game())
    with pytest.raises(HandEditError) as refused:
        hand_change(profile, profile.files[0].file_id, "r_fov", "90", "100", repeated=("r_fov",))
    assert refused.value.reason == REPEATED


# ---- suggestions by name -------------------------------------------------------


@pytest.mark.parametrize(("key", "effect"), [
    ("r_motionBlur", "Motion Blur"), ("bMotionBlur", "Motion Blur"), ("MotionBlurQuality", "Motion Blur"),
    ("/Script/Game.Settings/bEnableDepthOfField", "Depth of Field"), ("r_dof", "Depth of Field"),
    ("FilmGrain", "Film Grain"), ("ChromaticAberrationEnabled", "Chromatic Aberration"),
    ("Graphics/Vignette", "Vignette"), ("LensFlares", "Lens Flare"), ("r_swapInterval", "V-Sync"),
    ("UseVsync", "V-Sync"), ("VerticalSyncMode", "V-Sync"),
])
def test_an_effect_is_recognised_only_by_an_exact_name(key: str, effect: str) -> None:
    assert effect_of(key) == effect


@pytest.mark.parametrize("key", [
    "NoMotionBlur", "MotionBlurDisabled", "DisableFilmGrain", "MotionBlurScale", "r_motionBlurMax", "dofFocus",
    "VSyncInterval", "AllowVsync", "Mobile/MotionBlur", "/Script/Engine.Editor/bMotionBlur", "Debug/Vignette",
    "fov", "",
])
def test_a_name_that_could_mean_the_opposite_or_something_else_is_not_recognised(key: str) -> None:
    assert effect_of(key) is None


def test_suggestions_turn_effects_off_in_the_files_own_spelling() -> None:
    profile = profile_of(game())
    file_id = profile.files[0].file_id
    values = {file_id: {"r_motionBlur": "2", "bFilmGrain": "True", "r_swapInterval": "1", "r_fov": "90",
                        "LensFlares": "-1"}}
    rows = {r.key: r for r in name_suggestions(profile, values)}
    assert {k: r.recommended for k, r in rows.items()} == {"r_motionBlur": "0", "bFilmGrain": "False",
                                                           "r_swapInterval": "0"}
    assert all(r.origin == BY_NAME and r.menu_producible for r in rows.values())
    assert "لم نتحقق" in rows["r_motionBlur"].reason_ar and "not checked" in rows["r_motionBlur"].reason_en


def test_quality_mode_suggests_only_turning_v_sync_off() -> None:
    profile = profile_of(game(), Mode.QUALITY)
    file_id = profile.files[0].file_id
    rows = name_suggestions(profile, {file_id: {"r_motionBlur": "2", "r_swapInterval": "1"}})
    assert [r.key for r in rows] == ["r_swapInterval"]


def test_a_name_in_two_files_or_twice_in_one_gets_no_suggestion() -> None:
    a = found("Game\\settings.cfg")
    b = found("Game\\video_settings.cfg")
    profile = profile_of(game(a, b))
    values = {a.file_id: {"r_motionBlur": "1", "r_dof": "1"}, b.file_id: {"r_motionblur": "1"}}
    assert [r.key for r in name_suggestions(profile, values)] == ["r_dof"]
    assert name_suggestions(profile, {a.file_id: {"r_dof": "1"}}, {a.file_id: frozenset({"r_dof"})}) == ()


def test_no_suggestion_for_read_only_files_or_games_with_a_profile() -> None:
    profile = profile_of(game(found(read_only=AMBIGUOUS)))
    assert name_suggestions(profile, {profile.files[0].file_id: {"r_motionBlur": "1"}}) == ()
    assert name_suggestions(APEX, {"videoconfig": {"r_motionBlur": "1"}}) == ()


def test_suggestions_become_a_plan_the_tweak_gate_accepts() -> None:
    profile = profile_of(game())
    file_id = profile.files[0].file_id
    values = {file_id: {"r_motionBlur": "2", "bFilmGrain": "True"}}
    suggested = with_name_suggestions(profile, values)
    tweaks = build_tweaks(suggested, compare_settings(suggested, values))
    assert {(t.key, t.value) for t in tweaks} == {("r_motionBlur", "0"), ("bFilmGrain", "False")}
    check_tweaks(suggested, tweaks)


# ---- names and change records --------------------------------------------------


def test_names_are_compared_by_their_letters_and_digits() -> None:
    assert squash("HELLDIVERS™ 2") == "helldivers2"
    assert squash("r_motionBlur") == "rmotionblur" and squash("DOOM Eternal") == "doometernal"


@pytest.mark.parametrize("relative", [
    "Game\\settings.ini", "id Software\\DOOMEternal\\base\\DOOMEternalConfig.cfg", "a\\b\\c.json",
])
def test_a_plain_path_below_a_known_folder_is_safe(relative: str) -> None:
    assert safe_relative(relative)


@pytest.mark.parametrize("relative", [
    "settings.ini", "..\\x\\settings.ini", "Game\\..\\settings.ini", "C:\\Game\\settings.ini", "Game\\{steam_id64}\\a.ini",
    "Game\\settings.ini:stream", "Game\\CON\\a.ini", "Game\\nul.ini", "Game\\settings.ini.", "Game \\a.ini",
    "Game\\settings.exe", "Game\\a/b.ini", "a\\b\\c\\d\\e\\f\\g\\h\\i.ini", "Game\\\\a.ini", "Game\\a\x01.ini",
])
def test_paths_that_leave_the_folder_or_name_something_else_are_refused(relative: str) -> None:
    assert not safe_relative(relative)


def test_a_change_record_reaches_its_found_file_only_when_its_id_matches_its_place() -> None:
    relative = "Game\\settings.ini"
    file_id = found_file_id("ini", "documents", relative)
    file = recorded_found_file(file_id, "documents", relative)
    assert file is not None and file.writable and file.base == "documents" and file.format == "ini"
    assert recorded_found_file(file_id, "saved_games", relative) is None  # another place, another id
    assert recorded_found_file(file_id, "documents", "Game\\other.ini") is None
    assert recorded_found_file(file_id, "program_files", relative) is None
    assert recorded_found_file("found-exe-0123456789", "documents", relative) is None
    assert recorded_found_file("videoconfig", "documents", relative) is None
    bad = "Game\\{steam_id64}\\settings.ini"
    assert recorded_found_file(found_file_id("ini", "documents", bad), "documents", bad) is None


def test_the_id_ignores_letter_case_but_not_the_folder() -> None:
    assert found_file_id("ini", "documents", "Game\\Settings.INI") == found_file_id("ini", "documents", "game\\settings.ini")
    assert found_file_id("ini", "documents", "Game\\a.ini") != found_file_id("ini", None, "Game\\a.ini")


def test_an_unreal_game_with_an_anti_cheat_keeps_its_menu_values_but_takes_nothing_by_hand_or_by_name() -> None:
    from dataclasses import replace

    from framedoctor.domain.catalog import UnrealSettings

    relative = "Arena\\Saved\\Config\\WindowsClient\\GameUserSettings.ini"
    keys = frozenset({"ScalabilityGroups/sg.ShadowQuality", "/Script/Engine.GameUserSettings/bUseVSync"})
    other = found("Arena\\Config\\video.ini", fmt="ini", base="local_app_data", read_only=ANTI_CHEAT_FOUND)
    g = game(other, unreal=UnrealSettings(relative, keys), anti_cheat="EasyAntiCheat")
    assert g.support is Support.UNREAL
    profile = profile_of(g)
    main = profile.files[0]
    assert main.writable and profile.recommendations  # the engine's menu values are still offered
    key = "/Script/Engine.GameUserSettings/ResolutionSizeX"
    assert edit_problem(profile, main.file_id, key, "2560") == HAND_ANTI_CHEAT
    assert name_suggestions(profile, {main.file_id: {"/Script/Engine.GameUserSettings/bMotionBlur": "True"}}) == ()
    with pytest.raises(HandEditError) as refused:
        hand_change(profile, main.file_id, key, "2560", "1920")
    assert refused.value.reason == HAND_ANTI_CHEAT
    assert edit_problem(profile, other.file_id, "Video/Fov", "90") == ANTI_CHEAT_FOUND  # its own reason first
    assert edit_problem(profile_of(replace(g, anti_cheat="")), main.file_id, key, "2560") is None


# ---- a Unity game's registry key ------------------------------------------------------


@pytest.mark.parametrize(("relative", "safe"), [
    ("Black Salt Games\\DREDGE", True),
    ("Team Cherry\\Hollow Knight", True),
    ("Microsoft\\Windows", False),  # Windows' own keys
    ("Classes\\x", False),
    ("Unity Technologies\\Unity Editor 5.x", False),  # the Unity editor's own preferences
    ("UNITY\\x", False),
    ("A\\B\\C", False),
    ("A", False),
    ("A/B\\C", False),
    ("C:\\x", False),
    ("A\\{steam_id64}", False),
    (" A\\B", False),
    ("A\\..", False),
    ("A\\" + "x" * 121, False),
])
def test_a_games_registry_key_is_its_own_by_name(relative: str, safe: bool) -> None:
    from framedoctor.domain.profiles.generic import safe_prefs_relative

    assert safe_prefs_relative(relative) is safe


def test_a_change_record_reaches_a_games_registry_key_only_by_its_own_id() -> None:
    from framedoctor.domain.profiles.generic import PREFS_BASE

    relative = "Black Salt Games\\DREDGE"
    file_id = found_file_id("reg", PREFS_BASE, relative)
    file = recorded_found_file(file_id, PREFS_BASE, relative)
    assert file is not None and file.writable and file.format == "reg"
    assert file.description == "HKCU\\Software\\Black Salt Games\\DREDGE"
    assert recorded_found_file(file_id, "documents", relative) is None
    assert recorded_found_file(found_file_id("ini", PREFS_BASE, relative), PREFS_BASE, relative) is None
    bad = "Microsoft\\Windows"
    assert recorded_found_file(found_file_id("reg", PREFS_BASE, bad), PREFS_BASE, bad) is None
    other = "Documents\\Game\\settings.ini"
    assert recorded_found_file(found_file_id("reg", "documents", other), "documents", other) is None


@pytest.mark.parametrize(("current", "typed", "result"), [
    ("0.565", "0.8", ("0.800", None)),
    ("0.565", "0.123456789", (None, "need_fewer_digits")),  # a 32-bit float keeps about 7 digits
    ("1.0", "1234567.5", ("1234567.5", None)),
    ("1.0", "12345678.5", (None, "need_fewer_digits")),
    ("3", "1", ("1", None)),
])
def test_a_decimal_number_of_a_unity_game_keeps_the_digits_it_can_hold(current: str, typed: str,
                                                                      result: tuple[str | None, str | None]) -> None:
    assert hand_value("reg", current, typed, float32_value=True) == result


def test_a_number_a_unity_game_keeps_as_text_has_no_float_limit() -> None:
    assert hand_value("reg", "1234.5", "1234.56789") == ("1234.56789", None)
    assert hand_value("reg", "0.565", "0.123456789") == ("0.123456789", None)


def test_the_digits_a_32_bit_float_gives_back() -> None:
    from framedoctor.domain.profiles.generic import float32_kept

    assert float32_kept("0.800") == "0.8"
    assert float32_kept("3") == "3.0"
    assert float32_kept("0.123456789") is None
    assert float32_kept("1e39") is None and float32_kept("x") is None


@pytest.mark.parametrize(("text", "ids"), [
    ("Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G", ["Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G"]),  # a Firebase account id
    ("active_battle_pass_Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G", ["Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G"]),
    ("Xq7KpT2mWzR9bLc4NvH8sJd3Fy5GCards", ["Xq7KpT2mWzR9bLc4NvH8sJd3Fy5GCards"]),
    ("k3j5h2g7f9d1s8a4", ["k3j5h2g7f9d1s8a4"]),
    ("k7x2q9m4t1v8b3n6z5r0wj", ["k7x2q9m4t1v8b3n6z5r0wj"]),  # base36, one letter case
    ("save_K7XQ9MRT1VBB3NZ5R0WJ", ["K7XQ9MRT1VBB3NZ5R0WJ"]),
    ("qwkzp3vxtrmn8bhgfd2lsjc9", ["qwkzp3vxtrmn8bhgfd2lsjc9"]),
    ("Mixer2MusicVol0SfxVol1", []),
    ("Player1Controller2Axis3", []),
    ("Keybind1Slot2Mode3", []),
    ("ScreenmanagerResolutionWidth", []),
    ("Screenmanager Resolution Width", []),
    ("Quality0Level1Shadow2", []),
    ("UnityGraphicsQuality", []),
    ("HUDFPSCounterUIScale1", []),
    ("Resolution1920x1080Setting", []),
    ("WindowsNoEditor", []),
])
def test_a_random_account_id_is_told_from_the_words_of_a_name(text: str, ids: list[str]) -> None:
    from framedoctor.domain.profiles.generic import random_ids

    assert random_ids(text) == ids


def test_a_32_bit_float_is_shown_with_the_fewest_places_that_give_it_back() -> None:
    from framedoctor.domain.profiles.generic import float32, float32_text

    assert float32_text(float32(0.565)) == "0.565"
    assert float32_text(1.0) == "1.0"
    assert float32_text(float32(-2.25)) == "-2.25"
    assert float32_text(0.1) is None  # a double that no 32-bit float is
    assert float32_text(float("nan")) is None and float32_text(float32(1e-30)) is None

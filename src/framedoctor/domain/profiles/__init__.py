"""Per-game settings profiles and their comparison with current values."""

from collections.abc import Mapping
from dataclasses import replace

from framedoctor.domain.catalog import InstalledGame
from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles import apex, callofduty, rainbowsix, robrun, rocketleague, thefinals, valorant
from framedoctor.domain.profiles.apex import APEX
from framedoctor.domain.profiles.callofduty import CALL_OF_DUTY
from framedoctor.domain.profiles.model import (
    ACCOUNT_FORMS,
    RIOT_ACCOUNT,
    STEAM_ID64,
    UBISOFT_PROFILE,
    account_placeholder,
    with_account,
    CompareStatus,
    GameProfile,
    Impact,
    ProfileFile,
    Recommendation,
    SettingComparison,
    ValueRange,
    compare_settings,
    lookup_value,
    proposed_changes,
    same_value,
)
from framedoctor.domain.profiles.rainbowsix import RAINBOW_SIX
from framedoctor.domain.profiles.robrun import ROB_RUN
from framedoctor.domain.profiles.rocketleague import ROCKET_LEAGUE
from framedoctor.domain.profiles.thefinals import THE_FINALS
from framedoctor.domain.profiles.tuning import DEFAULT_MODE, MODE_IDS, Mode, Tuner
from framedoctor.domain.profiles.unreal import catalog_profile
from framedoctor.domain.profiles.valorant import VALORANT

PROFILES = {p.game_id: p for p in (APEX, THE_FINALS, ROB_RUN, RAINBOW_SIX, VALORANT, ROCKET_LEAGUE, CALL_OF_DUTY)}
TUNERS: dict[str, Tuner] = {
    CALL_OF_DUTY.game_id: callofduty.recommendations,
    APEX.game_id: apex.recommendations,
    THE_FINALS.game_id: thefinals.recommendations,
    ROB_RUN.game_id: robrun.recommendations,
    RAINBOW_SIX.game_id: rainbowsix.recommendations,
    VALORANT.game_id: valorant.recommendations,
    ROCKET_LEAGUE.game_id: rocketleague.recommendations,
}
# Store ids of the games that have a profile of their own: (store, the store's id) -> profile id.
STORE_PROFILES = {
    ("steam", "1172470"): APEX.game_id,
    ("steam", "2073850"): THE_FINALS.game_id,
    ("steam", "4262460"): ROB_RUN.game_id,
    ("steam", rainbowsix.STEAM_APP_ID): RAINBOW_SIX.game_id,
    ("ubisoft", rainbowsix.UBISOFT_INSTALL_ID): RAINBOW_SIX.game_id,
    ("riot", valorant.RIOT_PRODUCT): VALORANT.game_id,
    ("steam", rocketleague.STEAM_APP_ID): ROCKET_LEAGUE.game_id,
    ("epic", rocketleague.EPIC_APP_NAME.lower()): ROCKET_LEAGUE.game_id,
    ("steam", callofduty.STEAM_APP_ID): CALL_OF_DUTY.game_id,
}


def get_profile(game_id: str) -> GameProfile:
    return PROFILES[game_id.lower()]


def tuned_profile(game_id: str, mode: Mode = DEFAULT_MODE, hardware: Hardware = UNKNOWN) -> GameProfile:
    """The profile with the recommendations of ``mode`` for ``hardware``; files and rules stay the same."""
    profile = get_profile(game_id)
    return replace(profile, recommendations=TUNERS[profile.game_id](mode, hardware))


def profile_for(game_id: str, games: Mapping[str, InstalledGame], mode: Mode = DEFAULT_MODE,
                hardware: Hardware = UNKNOWN) -> GameProfile:
    """A game's profile tuned for ``mode``: its own profile, or one built from what was found on this PC.

    Raises KeyError for a game that has neither."""
    if game_id.lower() in PROFILES:
        return with_games_sharing_files(tuned_profile(game_id, mode, hardware), games)
    game = games[game_id]
    if game.profile_id is not None:
        return with_games_sharing_files(tuned_profile(game.profile_id, mode, hardware), games)
    return with_games_sharing_files(catalog_profile(game, mode, hardware), games)


def _written(profile: GameProfile) -> set[tuple[str, str]]:
    return {(f.base, f.relative.casefold()) for f in profile.files
            if f.writable and f.base is not None and f.relative is not None}


def with_games_sharing_files(profile: GameProfile, games: Mapping[str, InstalledGame]) -> GameProfile:
    """``profile`` that also waits for every other game writing one of its files, and that game's store.

    Unreal keeps a game's settings in Local AppData under its project's name, so two games built from one
    project share one file; a change to it is never written while either game, or its store, runs."""
    mine = _written(profile)
    if not mine:
        return profile
    others = [*PROFILES.values(), *(catalog_profile(g) for g in games.values() if g.profile_id is None)]
    names = [name for other in others if other.game_id != profile.game_id and _written(other) & mine
             for name in (*other.process_names, *other.launcher_process_names)]
    if not names:
        return profile
    own = {n.lower() for n in profile.process_names}
    waits = dict.fromkeys(n for n in (*profile.launcher_process_names, *names) if n.lower() not in own)
    return replace(profile, launcher_process_names=tuple(waits))


__all__ = [
    "ACCOUNT_FORMS",
    "APEX",
    "CALL_OF_DUTY",
    "RAINBOW_SIX",
    "RIOT_ACCOUNT",
    "ROCKET_LEAGUE",
    "STORE_PROFILES",
    "UBISOFT_PROFILE",
    "VALORANT",
    "account_placeholder",
    "with_account",
    "DEFAULT_MODE",
    "MODE_IDS",
    "PROFILES",
    "ROB_RUN",
    "STEAM_ID64",
    "THE_FINALS",
    "TUNERS",
    "CompareStatus",
    "GameProfile",
    "Hardware",
    "Impact",
    "Mode",
    "ProfileFile",
    "Recommendation",
    "SettingComparison",
    "ValueRange",
    "compare_settings",
    "catalog_profile",
    "get_profile",
    "lookup_value",
    "profile_for",
    "proposed_changes",
    "same_value",
    "tuned_profile",
    "with_games_sharing_files",
]

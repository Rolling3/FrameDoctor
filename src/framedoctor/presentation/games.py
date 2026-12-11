"""Which game profile and settings reader belong to a game id (composition root).

Games with a profile of their own keep their short ids (``apex``,
``thefinals``, ``robrun``); every other installed game is known by the id the
store listing gives it (``steam-1867240``), and is looked up in the list of
games found on this PC.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from framedoctor.application.apply_ports import ChangeRecord
from framedoctor.application.scan import GameSettingsReader
from framedoctor.domain.catalog import InstalledGame
from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles import (
    DEFAULT_MODE,
    PROFILES,
    GameProfile,
    Mode,
    ProfileFile,
    profile_for,
    with_games_sharing_files,
)
from framedoctor.domain.profiles.generic import recorded_found_file
from framedoctor.domain.profiles.unreal import ANTI_CHEAT, recorded_file
from framedoctor.infrastructure.games.disk_search import SearchResult

GAME_IDS = tuple(sorted(PROFILES))
_FOUND: dict[str, InstalledGame] | None = None
# The games of the last listing with their settings files found, and what that listing was: the files are
# looked for again only when the list of games changes (a refresh, a game added or removed).
_WITH_FILES: tuple[object, dict[str, InstalledGame]] | None = None
_HOME: Path | None = None  # FrameDoctor's home folder: where the games the player added are kept


def set_home(home: Path | None) -> None:
    global _HOME
    _HOME = home


def found_games(refresh: bool = False) -> dict[str, InstalledGame]:
    """Every installed game the stores list (read once per run), and the games the player added."""
    global _FOUND
    if _FOUND is None or refresh:
        from framedoctor.infrastructure.games.catalog import find_games

        try:
            _FOUND = find_games()
        except OSError:
            _FOUND = {}
    games = dict(_FOUND)
    from framedoctor.infrastructure.games.custom import custom_games, listed_game_of

    for game_id, game in custom_games(_HOME).items():
        exe = Path(game.executables[0])
        if listed_game_of(exe, games) is None:  # a game a store lists is listed once, under the store
            games.setdefault(game_id, game)
    return with_settings_files(games, refresh)


def find_settings_files(games: Mapping[str, InstalledGame]) -> dict[str, InstalledGame]:
    """``games`` with the settings files found in the user's folders and the registry keys of Unity games
    (replaced in tests)."""
    from framedoctor.infrastructure.games.unity_prefs import found_prefs
    from framedoctor.infrastructure.games.user_files import with_settings_files as found_in
    from framedoctor.infrastructure.settings_files import default_bases

    return found_in(games, default_bases(), prefs=found_prefs)


def with_settings_files(games: dict[str, InstalledGame], refresh: bool = False) -> dict[str, InstalledGame]:
    """``games`` with their settings files, looked for once per listing."""
    global _WITH_FILES
    key = tuple(sorted((gid, str(g.folder), g.name, g.unreal.relative if g.unreal else "", g.profile_id or "")
                       for gid, g in games.items()))
    if _WITH_FILES is None or refresh or _WITH_FILES[0] != key:
        try:
            found = find_settings_files(games)
        except OSError:
            found = dict(games)
        _WITH_FILES = (key, found)
    return dict(_WITH_FILES[1])


def add_game(exe: Path) -> str:
    """Add the game of ``exe`` to the list and return its id: the profile or listed game it belongs to
    when there is one (nothing is stored then), else a new entry kept in the home folder."""
    added, failures = add_games([exe])
    if failures:
        raise failures[0][1]
    return added[0]


def add_games(exes: Sequence[Path]) -> tuple[list[str], list[tuple[Path, ValueError]]]:
    """Add several games at once: one look at the list, one write of the kept file. Returns the ids of the
    games now in the list for the executables that worked, and why each other one did not."""
    from framedoctor.infrastructure.games.custom import (
        MAX_CUSTOM,
        GameListError,
        NotAGameError,
        checked_executable,
        executable_problem,
        game_from_executable,
        is_gone,
        list_lock,
        listed_game_of,
        long_form,
        paths_for_change,
        profile_of_executable,
        require_keepable,
        save_paths,
    )

    games = found_games()
    # Per executable: the id it is listed under, the path to keep for it (None when none is kept), or why not.
    outcomes: list[tuple[Path, str | None, Path | None, ValueError | None]] = []
    for exe in exes:
        try:
            checked = checked_executable(str(exe))
            if checked is None:
                raise NotAGameError(executable_problem(exe))
            checked = long_form(checked)  # SOMELO~1 and the long name are one executable
            listed = profile_of_executable(checked) or listed_game_of(checked, games)
            if listed is not None:
                outcomes.append((exe, listed, None, None))
                continue
            if _HOME is None:
                raise GameListError("the window has no home folder, so an added game could not be kept")
            require_keepable(checked)
            outcomes.append((exe, game_from_executable(checked).game_id, checked, None))
        except (GameListError, OSError) as exc:
            outcomes.append((exe, None, None, exc if isinstance(exc, ValueError) else GameListError(str(exc))))
    if _HOME is not None and any(keep is not None for _, _, keep, _ in outcomes):
        with list_lock(_HOME):  # read again under the lock: another window may have changed the list since
            paths = paths_for_change(_HOME)
            kept = {os.path.normcase(str(p)) for p in paths}
            new: list[Path] = []
            pruned = False
            for index, (exe, _, keep, _) in enumerate(outcomes):
                if keep is None or os.path.normcase(str(keep)) in kept:
                    continue
                if len(paths) + len(new) >= MAX_CUSTOM and not pruned:
                    # Games uninstalled long ago are not listed, so they must not fill the list.
                    paths, pruned = [p for p in paths if not is_gone(p)], True
                if len(paths) + len(new) >= MAX_CUSTOM:
                    full = GameListError(f"the list of added games is full ({MAX_CUSTOM}); remove one first")
                    outcomes[index] = (exe, None, None, full)
                    continue
                new.append(keep)
                kept.add(os.path.normcase(str(keep)))
            if new:
                save_paths(_HOME, [*paths, *new])  # entries whose drive is away now are kept as they are
    added = [game_id for _, game_id, _, error in outcomes if error is None and game_id is not None]
    return added, [(exe, error) for exe, _, _, error in outcomes if error is not None]


def search_new_games(stop: threading.Event | None = None) -> SearchResult:
    """Games on this PC's drives that are not in the list yet and have no profile of their own."""
    from framedoctor.infrastructure.games.custom import profile_of_executable
    from framedoctor.infrastructure.games.disk_search import search

    known = [Path(g.folder) for g in found_games().values() if g.folder is not None]
    result = search(None, known, stop)
    fresh = tuple(g for g in result.games if profile_of_executable(g.exe) is None)
    return replace(result, games=fresh)


def remove_game(game_id: str) -> bool:
    """Take a game the player added off the list; False for any other game. Nothing is deleted: the change
    log stays, so Verify still reaches the file through ``restore_profile``."""
    from framedoctor.infrastructure.games.custom import (
        id_of_path,
        list_lock,
        paths_for_change,
        save_paths,
    )

    if _HOME is None:
        return False
    game_id = game_id.lower()
    with list_lock(_HOME):  # read again under the lock: another window may have changed the list since
        paths = paths_for_change(_HOME)
        kept = [p for p in paths if id_of_path(p) != game_id]
        if len(kept) == len(paths):
            return False
        save_paths(_HOME, kept)
    return True


def installed_profiles(games: Mapping[str, InstalledGame]) -> dict[str, bool]:
    """Profile id -> installed: the install check of the first profiles (their executables in the store's
    folder), and for the others, whether a store lists the game."""
    from framedoctor.infrastructure.games.installed import installed_games

    try:
        installed = installed_games()
    except OSError:
        installed = {}
    # A store listing counts only with an executable in the game's folder, as the first profiles' check.
    listed = {g.profile_id for g in games.values()
              if g.profile_id is not None and any(Path(p).is_file() for p in g.executables)}
    return {gid: bool(installed[gid]) if gid in installed else gid in listed for gid in PROFILES}


def games_for(game_id: str) -> dict[str, InstalledGame]:
    """The installed games, looked for only when ``game_id`` is not a game with its own profile."""
    return {} if game_id.lower() in PROFILES else found_games()


def known_id(game_id: str, games: Mapping[str, InstalledGame]) -> str:
    if game_id.lower() in PROFILES:
        return game_id.lower()
    if game_id.lower() in games:
        return game_id.lower()
    raise ValueError(f"unknown game {game_id!r}; 'games' lists the games found on this PC and their ids")


def profile_of(game_id: str, games: Mapping[str, InstalledGame] | None = None, mode: Mode = DEFAULT_MODE,
               hardware: Hardware = UNKNOWN) -> GameProfile:
    games = games_for(game_id) if games is None else games
    return profile_for(known_id(game_id, games), games, mode, hardware)


def restore_profile(game_id: str, records: Sequence[ChangeRecord], games: Mapping[str, InstalledGame] | None = None,
                    live: GameProfile | None = None) -> GameProfile:
    """The profile verify and the change log use.

    A game with its own profile names fixed files. For a game found on this PC, the file its newest change
    was made to comes from the change record, so the change stays reachable when the game no longer lists
    that file (gone, unreadable, without the shared keys, another platform's file is newer) or is no
    longer installed. Only an Unreal user settings file under Local AppData, or a found settings file below one
    of the user's folders, is taken from a record."""
    if game_id.lower() in PROFILES:
        return live if live is not None else profile_of(game_id)
    games = games_for(game_id) if games is None else games
    if live is None and game_id.lower() in games:
        live = profile_for(game_id.lower(), games)
    # Per file, the newest record that Verify can follow decides which file that is: an applied one before one
    # that stopped part-way (pending, whose bytes may never have landed), before any other. A newer attempt
    # that Verify does not follow (aborted, put back, a write whose undo failed, another platform's file) must
    # not hide a change in effect.
    def rank(state: str) -> int:
        return 2 if state == "applied" else 1 if state == "pending" else 0

    deciding: dict[str, ChangeRecord] = {}
    for record in records:  # newest first
        best = deciding.get(record.file_id)
        if best is None or rank(record.state) > rank(best.state):
            deciding[record.file_id] = record
    recorded: dict[str, ProfileFile] = {}
    for file_id, record in deciding.items():
        found = recorded_file(file_id, record.base, record.relative) or recorded_found_file(
            file_id, record.base, record.relative)
        if found is not None:
            recorded[file_id] = found
    if live is None:
        if not recorded:
            known_id(game_id, games)  # raises: neither installed nor changed by FrameDoctor
        from framedoctor.infrastructure.games.catalog import LAUNCHERS

        gone = GameProfile(
            game_id=game_id.lower(), name=game_id, process_names=(),  # no longer installed, so not running
            launcher_process_names=LAUNCHERS.get(game_id.split("-", 1)[0], ()), anti_cheat=ANTI_CHEAT,
            warning_ar="", warning_en="", files=tuple(recorded.values()), recommendations=())
        return with_games_sharing_files(gone, games)
    files = [recorded.pop(f.file_id, f) for f in live.files]
    return with_games_sharing_files(replace(live, files=(*files, *recorded.values())), games)


def settings_reader(game_id: str, games: Mapping[str, InstalledGame] | None = None) -> GameSettingsReader:
    if game_id == "apex":
        from framedoctor.infrastructure.games.apex import ApexSettingsReader

        return ApexSettingsReader()
    if game_id == "thefinals":
        from framedoctor.infrastructure.games.thefinals import TheFinalsSettingsReader

        return TheFinalsSettingsReader()
    if game_id == "robrun":
        from framedoctor.infrastructure.games.robrun import RobRunSettingsReader

        return RobRunSettingsReader()
    if game_id in PROFILES:  # a profile that names its files itself; the store listing gives its executables
        from framedoctor.infrastructure.games.profile_files import ProfileFilesReader

        return ProfileFilesReader((found_games() if games is None else games).get(game_id))
    game = (games_for(game_id) if games is None else games).get(game_id)
    if game is None:
        raise ValueError(f"no settings reader for {game_id!r}")
    from framedoctor.infrastructure.games.generic import CatalogSettingsReader

    return CatalogSettingsReader(game)

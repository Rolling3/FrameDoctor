"""Which supported games are installed on this PC (read-only).

A game counts as installed when its executable is in the folder its store
records: the Steam libraries (``appmanifest_<app>.acf``) for every game, and
for Apex Legends also the EA app's ``Install Dir`` registry value. A path
remembered elsewhere (graphics preferences, old settings files) is not an
install.
"""

from __future__ import annotations

import winreg
from collections.abc import Callable
from pathlib import Path

from framedoctor.infrastructure.games import apex, robrun, steam, thefinals
from framedoctor.infrastructure.local_paths import local_absolute

EA_APEX_KEYS = (r"SOFTWARE\Respawn\Apex", r"SOFTWARE\WOW6432Node\Respawn\Apex")

# game id -> (Steam app id, executables relative to the install folder)
STEAM_GAMES: dict[str, tuple[str, tuple[tuple[str, ...], ...]]] = {
    "apex": (apex.STEAM_APP_ID, tuple((name,) for name in apex.EXECUTABLES)),
    "thefinals": (thefinals.STEAM_APP_ID, thefinals.EXECUTABLES),
    "robrun": (robrun.STEAM_APP_ID, ((robrun.EXECUTABLE,),)),
}


def _has_executable(folder: Path, executables: tuple[tuple[str, ...], ...]) -> bool:
    return any(folder.joinpath(*parts).is_file() for parts in executables)


def _ea_apex_folder() -> Path | None:
    for key in EA_APEX_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                value = winreg.QueryValueEx(handle, "Install Dir")[0]
        except OSError:
            continue
        folder = local_absolute(value)  # a network path would make Windows contact that server
        if folder is not None:
            return folder
    return None


def installed_games(
    steam_root: Callable[[], Path | None] = steam.steam_root,
    ea_apex_folder: Callable[[], Path | None] = _ea_apex_folder,
) -> dict[str, bool]:
    """Game id -> installed, for every game FrameDoctor has a profile for."""
    root = steam_root()
    result: dict[str, bool] = {}
    for game_id, (app_id, executables) in STEAM_GAMES.items():
        folder = steam.app_install_dir(root, app_id) if root is not None else None
        result[game_id] = folder is not None and _has_executable(folder, executables)
    if not result["apex"]:
        folder = ea_apex_folder()
        result["apex"] = folder is not None and _has_executable(folder, STEAM_GAMES["apex"][1])
    return result

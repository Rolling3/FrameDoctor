"""Locate and read THE FINALS settings (read-only).

- ``%LOCALAPPDATA%\\Discovery\\Saved\\Config\\WindowsClient\\GameUserSettings.ini``
  (Unreal Engine INI), found through the Local AppData known folder.
- Steam launch options for app 2073850 and the install folder (for the game
  executables). Options the game keeps in ``Saved\\SaveGames\\*.sav`` (binary)
  are never read or written.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from framedoctor.application.scan import FoundFile, GameFiles
from framedoctor.domain.profiles import GameProfile
from framedoctor.infrastructure.formats.ini_lines import parse_ini
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.common import read_settings_file, running_processes
from framedoctor.infrastructure.privacy import redact_text
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA, known_folder
from framedoctor.infrastructure.windows.system_facts import registered_gpu_preference_paths

STEAM_APP_ID = "2073850"
SETTINGS_RELATIVE = ("Discovery", "Saved", "Config", "WindowsClient", "GameUserSettings.ini")
# The starter in the install folder and the game builds below it.
EXECUTABLES = (
    ("Discovery.exe",),
    ("Discovery", "Binaries", "Win64", "Discovery-e.exe"),
    ("Discovery", "Binaries", "Win64", "Discovery-d.exe"),
)


def _gameusersettings(text: str) -> Mapping[str, str]:
    return parse_ini(text).values()


class TheFinalsSettingsReader:
    def __init__(self, local_app_data: Path | None = None, steam_root: Path | None | object = ...) -> None:
        self._local_app_data = local_app_data
        self._steam_root = steam_root

    def read(self, profile: GameProfile) -> GameFiles:
        notes: list[str] = []
        files: list[FoundFile] = []
        local = self._local_app_data or known_folder(FOLDERID_LOCAL_APPDATA)
        if local is None:
            notes.append("Local AppData folder not found")
        else:
            files.append(read_settings_file("gameusersettings", local.joinpath(*SETTINGS_RELATIVE), _gameusersettings))
        root = steam.steam_root() if self._steam_root is ... else self._steam_root
        executables: list[Path] = []
        if isinstance(root, Path):
            options = steam.app_launch_options(root, STEAM_APP_ID)
            if len(options) > 1:
                notes.append(f"{len(options)} Steam accounts on this PC have THE FINALS; using the most recent one")
            if options:
                split = steam.LaunchOptions(redact_text(options[0].text), options[0].source).values()
                values = {redact_text(k): redact_text(v) for k, v in split.items()}
                files.append(FoundFile("launch_options", None, options[0].source, exists=True, values=values))
            install = steam.app_install_dir(root, STEAM_APP_ID)
            if install is not None:
                executables = [install.joinpath(*parts) for parts in EXECUTABLES if install.joinpath(*parts).is_file()]
        else:
            notes.append("Steam not found; launch options not read")
        if not executables:
            registered = [p for p in registered_gpu_preference_paths() if p.name.lower().startswith("discovery")]
            executables = [p for p in registered if p.is_file()]
            if not executables:
                notes.append("THE FINALS install not found in the Steam libraries")
        notes.append("options kept in Saved\\SaveGames\\*.sav are not read; the game may restore values from them")
        return GameFiles(files=tuple(files), executables=tuple(executables), running=running_processes(profile),
                         notes=tuple(notes))

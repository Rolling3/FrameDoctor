"""Locate and read Apex Legends settings (read-only).

- ``Saved Games\\Respawn\\Apex\\local\\videoconfig.txt`` (KeyValues) and
  ``settings.cfg`` (console commands), found through the Saved Games known
  folder so a relocated folder is handled.
- Steam launch options for app 1172470 and the install folder (for the game
  executables). EA app installs keep the same Saved Games files; their launch
  options are not read.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from framedoctor.application.scan import FoundFile, GameFiles
from framedoctor.domain.profiles import GameProfile
from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.keyvalues import KeyValuesError, parse_keyvalues
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.common import read_settings_file, running_processes
from framedoctor.infrastructure.privacy import redact_path, redact_text
from framedoctor.infrastructure.windows.known_folders import FOLDERID_SAVED_GAMES, known_folder
from framedoctor.infrastructure.windows.system_facts import registered_gpu_preference_paths

STEAM_APP_ID = "1172470"
EXECUTABLES = ("r5apex.exe", "r5apex_dx12.exe")


def redact(path: Path) -> str:
    """Show a path without the user name."""
    return redact_path(path)


_read_file = read_settings_file  # kept under its old name for callers and tests


def _videoconfig(text: str) -> Mapping[str, str]:
    root = parse_keyvalues(text)
    if root.count("VideoConfig") > 1:
        raise KeyValuesError("more than one VideoConfig block; it is not clear which one the game reads")
    block = root.child("VideoConfig")
    if block is None:
        raise KeyValuesError("no VideoConfig block")
    return block.values()


class ApexSettingsReader:
    def __init__(
        self,
        saved_games: Path | None = None,
        steam_root: Path | None | object = ...,
    ) -> None:
        self._saved_games = saved_games
        self._steam_root = steam_root

    def read(self, profile: GameProfile) -> GameFiles:
        notes: list[str] = []
        saved = self._saved_games or known_folder(FOLDERID_SAVED_GAMES)
        local = saved / "Respawn" / "Apex" / "local" if saved else None
        files: list[FoundFile] = []
        if local is None:
            notes.append("Saved Games folder not found")
        else:
            files.append(_read_file("videoconfig", local / "videoconfig.txt", _videoconfig))
            files.append(_read_file("settings_cfg", local / "settings.cfg", lambda t: parse_cfg(t).values()))
        root = steam.steam_root() if self._steam_root is ... else self._steam_root
        executables: list[Path] = []
        if isinstance(root, Path):
            options = steam.app_launch_options(root, STEAM_APP_ID)
            if len(options) > 1:
                notes.append(f"{len(options)} Steam accounts on this PC have Apex; using the most recent one")
            if options:
                # Redact before splitting (keys and values) and again after, because
                # splitting removes quotes and can join a path back together.
                split = steam.LaunchOptions(redact_text(options[0].text), options[0].source).values()
                values = {redact_text(k): redact_text(v) for k, v in split.items()}
                files.append(FoundFile("launch_options", None, options[0].source, exists=True, values=values))
            install = steam.app_install_dir(root, STEAM_APP_ID)
            if install is not None:
                executables = [install / exe for exe in EXECUTABLES if (install / exe).is_file()]
                autoexec = install / "cfg" / "autoexec.cfg"
                if autoexec.is_file():
                    notes.append(f"autoexec.cfg present: {redact(autoexec)}")
        else:
            notes.append("Steam not found; launch options not read (EA app launch options are not supported)")
        if not executables:
            registered = self._registered()
            executables = [p for p in registered if p.is_file()]
            if not executables:
                where = "the Steam libraries"
                if registered:
                    where += " or at the path Windows graphics settings remember (it no longer exists)"
                notes.append(f"Apex install not found in {where}; the settings files above are from an earlier "
                             "install or an install this tool does not know about")
        return GameFiles(files=tuple(files), executables=tuple(executables), running=running_processes(profile),
                         notes=tuple(notes))

    @staticmethod
    def _registered() -> list[Path]:
        """Apex executables named in Windows' per-app graphics preferences."""
        return [p for p in registered_gpu_preference_paths() if p.name.lower() in EXECUTABLES]

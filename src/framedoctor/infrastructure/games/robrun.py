"""Locate and read ROB RUN settings (read-only).

- ``%USERPROFILE%\\AppData\\LocalLow\\Kefir\\ROB RUN\\settings\\settings_steam_4262460_<SteamID64>.dat``,
  one compact JSON object per Steam account, found through the LocalLow known
  folder. The file of the account Steam signed in with last is read; the same
  rule picks the file to write (``KnownFolderFiles.resolve``).
- The install folder from the Steam libraries, for the game executable.

The Steam account id is part of the file name; it never reaches a label or a
note (``redact_path`` masks it).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PureWindowsPath

from framedoctor.application.scan import FoundFile, GameFiles
from framedoctor.domain.profiles import STEAM_ID64, GameProfile
from framedoctor.infrastructure.formats.json_object import parse_json_object
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.common import read_settings_file, running_processes
from framedoctor.infrastructure.privacy import STEAM_ID_TOKEN, redact_path
from framedoctor.infrastructure.settings_files import account_file, account_files, through_link
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA_LOW, known_folder
from framedoctor.infrastructure.windows.system_facts import registered_gpu_preference_paths

STEAM_APP_ID = "4262460"
FILE_ID = "settings"
EXECUTABLE = "ROB RUN.exe"


def _settings(text: str) -> Mapping[str, str]:
    return parse_json_object(text).values()


class RobRunSettingsReader:
    def __init__(self, local_low: Path | None = None, steam_root: Path | None | object = ...) -> None:
        self._local_low = local_low
        self._steam_root = steam_root

    def read(self, profile: GameProfile) -> GameFiles:
        notes: list[str] = []
        files: list[FoundFile] = []
        root = steam.steam_root() if self._steam_root is ... else self._steam_root
        recent = steam.most_recent_id64(root) if isinstance(root, Path) else None
        local_low = self._local_low or known_folder(FOLDERID_LOCAL_APPDATA_LOW)
        settings = next(f for f in profile.files if f.file_id == FILE_ID)
        relative = PureWindowsPath(settings.relative or "")
        if local_low is None:
            notes.append("LocalLow folder not found")
        else:
            folder = local_low.joinpath(*relative.parent.parts)
            found = {} if through_link(local_low, folder) else account_files(folder, relative.name)
            chosen = account_file(found, recent)
            if chosen is not None:
                files.append(read_settings_file(FILE_ID, chosen, _settings))
            else:
                label = redact_path(folder / relative.name.replace(STEAM_ID64, STEAM_ID_TOKEN))
                files.append(FoundFile(FILE_ID, None, label, exists=False))
                if found:
                    notes.append(
                        f"{len(found)} settings files of other Steam accounts, none of the account Steam signed in "
                        "with last" if recent is not None else
                        f"{len(found)} settings files of different Steam accounts and no record of the last sign-in"
                    )
            if len(found) > 1 and chosen is not None:
                notes.append(f"{len(found)} Steam accounts have ROB RUN settings; using the one signed in last")
        executables: list[Path] = []
        if isinstance(root, Path):
            install = steam.app_install_dir(root, STEAM_APP_ID)
            if install is not None and (install / EXECUTABLE).is_file():
                executables = [install / EXECUTABLE]
        else:
            notes.append("Steam not found")
        if not executables:
            registered = [p for p in registered_gpu_preference_paths() if p.name.lower() == EXECUTABLE.lower()]
            executables = [p for p in registered if p.is_file()]
            if not executables:
                notes.append("ROB RUN install not found in the Steam libraries")
        notes.append("Steam Cloud syncs the settings folder; after an apply, keep the local files if Steam asks")
        return GameFiles(files=tuple(files), executables=tuple(executables), running=running_processes(profile),
                         notes=tuple(notes))

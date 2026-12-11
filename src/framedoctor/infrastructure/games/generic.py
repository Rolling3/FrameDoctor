"""Read the settings of a game found on this PC that has no profile of its own (read-only).

An Unreal Engine game's ``GameUserSettings.ini`` is read from the place found
when the game was listed, and so is every settings file found in the user's
folders or the install folder (see ``user_files``), and so is a Unity game's
registry key (see ``unity_prefs``). A file in a known folder or a key is reached
the way a change reaches it (no link or junction on the way); a file in the
install folder is read only when no link or junction leads to it. A game
without any of these has no settings FrameDoctor reads, and its scan holds the
system checks only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from framedoctor.application.scan import (
    NOTE_NO_EXECUTABLE,
    NOTE_NO_LOCAL_APP_DATA,
    NOTE_NO_SETTINGS,
    NOTE_OTHER_PLATFORMS,
    FoundFile,
    GameFiles,
    ReadNote,
)
from framedoctor.domain.catalog import FoundSettingsFile, InstalledGame
from framedoctor.domain.profiles import GameProfile
from framedoctor.domain.profiles.generic import PREFS_BASE, safe_relative
from framedoctor.domain.profiles.unreal import FILE_ID
from framedoctor.infrastructure.formats.prefs import PrefsError, read_settings
from framedoctor.infrastructure.formats.sniff import read_found
from framedoctor.infrastructure.games.common import read_settings_file, running_processes
from framedoctor.infrastructure.prefs_store import UnityPrefsStore
from framedoctor.infrastructure.privacy import redact_path, redact_text
from framedoctor.infrastructure.settings_files import KnownFolderFiles, through_link
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA, known_folder


class _Parse:
    """A parser for read_settings_file that also keeps the names the file holds more than once."""

    def __init__(self, fmt: str) -> None:
        self.fmt = fmt
        self.repeated: frozenset[str] = frozenset()

    def __call__(self, text: str) -> Mapping[str, str]:
        values, self.repeated = read_found(text, self.fmt)
        return values


class CatalogSettingsReader:
    def __init__(self, game: InstalledGame, local_app_data: Path | None = None,
                 folders: KnownFolderFiles | None = None, prefs: UnityPrefsStore | None = None) -> None:
        self._game = game
        self._local_app_data = local_app_data
        self._folders = folders
        self._prefs = prefs

    def _known(self) -> KnownFolderFiles:
        if self._folders is None:
            self._folders = KnownFolderFiles()
        return self._folders

    def _path(self, found: FoundSettingsFile) -> Path | None:
        if found.base is not None:
            return self._known().resolve(found.base, found.relative)
        folder = self._game.folder
        if folder is None or not safe_relative(found.relative, min_parts=1):
            return None
        root = Path(folder)
        path = root.joinpath(*PureWindowsPath(found.relative).parts)
        return path if path.is_file() and not through_link(root, path) else None

    def _read_prefs(self, found: FoundSettingsFile) -> FoundFile:
        """A Unity game's registry key, read the way a change reads it."""
        if self._prefs is None:
            self._prefs = UnityPrefsStore()
        location = self._prefs.resolve(PREFS_BASE, found.relative)
        if location is None:
            return FoundFile(found.file_id, None, found.label, exists=False)
        try:
            values, repeated, floats = read_settings(self._prefs.read(location))
            read_only = self._prefs.is_read_only(location)
            modified = self._prefs.modified(location)
        except (OSError, PrefsError) as exc:
            return FoundFile(found.file_id, None, found.label, exists=True, error=f"could not read: "
                             f"{redact_text(str(exc))}")
        return FoundFile(found.file_id, None, found.label, exists=True, values=values, modified=modified,
                         read_only=read_only, repeated=repeated, floats=floats)

    def _read_found(self, found: FoundSettingsFile) -> FoundFile:
        if found.base == PREFS_BASE:
            return self._read_prefs(found)
        path = self._path(found)
        if path is None:
            return FoundFile(found.file_id, None, found.label, exists=False)
        parse = _Parse(found.format)
        read = read_settings_file(found.file_id, path, parse)
        return replace(read, label=found.label or redact_path(path), repeated=parse.repeated)

    def read(self, profile: GameProfile) -> GameFiles:
        game = self._game
        notes: list[ReadNote] = []
        files: list[FoundFile] = []
        wanted = {f.file_id for f in profile.files}
        if game.unreal is not None and FILE_ID in wanted:
            local = self._local_app_data or known_folder(FOLDERID_LOCAL_APPDATA)
            if local is None:
                notes.append(ReadNote("Local AppData folder not found", NOTE_NO_LOCAL_APP_DATA))
            else:
                path = local.joinpath(*PureWindowsPath(game.unreal.relative).parts)
                parse = _Parse("ini")
                files.append(replace(read_settings_file(FILE_ID, path, parse), repeated=parse.repeated))
            if game.unreal.other_files:
                notes.append(ReadNote(f"{game.unreal.other_files} more GameUserSettings.ini for other platforms; "
                                      "the one the game wrote last is used", NOTE_OTHER_PLATFORMS,
                                      count=str(game.unreal.other_files)))
        for found in game.settings_files:
            if found.file_id in wanted:
                files.append(self._read_found(found))
        if not profile.files:
            notes.append(ReadNote(f"no settings FrameDoctor can change for this game ({game.engine} engine); "
                                  "system checks only", NOTE_NO_SETTINGS, engine=game.engine))
        executables = tuple(Path(p) for p in game.executables if Path(p).is_file())
        if not executables:
            notes.append(ReadNote("no game executable found in its folder", NOTE_NO_EXECUTABLE))
        return GameFiles(files=tuple(files), executables=executables, running=running_processes(profile),
                         notes=tuple(notes))

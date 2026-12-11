"""Read a profile's settings files where the profile itself names them (read-only).

Used by the profiles whose files sit at a fixed place under a known folder, or in the folder of the
account signed in now (Rainbow Six Siege, VALORANT, Rocket League). The same ``KnownFolderFiles.resolve``
picks the file here and in apply, so the scan shows exactly the file a change would go to. The game's
executables come from the store listing of the game.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from framedoctor.application.scan import NOTE_NO_EXECUTABLE, FoundFile, GameFiles, ReadNote
from framedoctor.domain.catalog import InstalledGame
from framedoctor.domain.profiles import GameProfile, account_placeholder
from framedoctor.infrastructure.formats.cod_lines import parse_cod
from framedoctor.infrastructure.formats.cst_lines import parse_cst
from framedoctor.infrastructure.formats.ini_lines import parse_ini
from framedoctor.infrastructure.games.common import read_settings_file, running_processes
from framedoctor.infrastructure.privacy import redact_path
from framedoctor.infrastructure.settings_files import KnownFolderFiles

PARSERS: dict[str, Callable[[str], Mapping[str, str]]] = {
    "ini": lambda text: parse_ini(text).values(),
    "cst": lambda text: parse_cst(text).values(),
    "codtxt": lambda text: parse_cod(text).values(),
}
ACCOUNT_LABEL = "<account>"


def _game_executables(game: InstalledGame, profile: GameProfile) -> tuple[Path, ...]:
    """The executables that draw the game's frames, as the profile names them, found in the game's folder
    (its top level and one folder down); the store listing's guess only when none of them is there."""
    wanted = {n.lower() for n in profile.capture_names}
    found: list[Path] = []
    if game.folder is not None and wanted:
        folder = Path(game.folder)
        for candidate in (folder, *(p for p in _subfolders(folder))):
            found += [candidate / name for name in profile.capture_names if (candidate / name).is_file()]
            if found:
                break  # the shallowest folder that has them: copies deeper down are not the game
    if found:
        return tuple(dict.fromkeys(found))
    return tuple(Path(p) for p in game.executables if Path(p).is_file())


def _subfolders(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()][:200]
    except OSError:
        return []


class ProfileFilesReader:
    def __init__(self, game: InstalledGame | None, files: KnownFolderFiles | None = None) -> None:
        self._game = game
        self._files = files

    def read(self, profile: GameProfile) -> GameFiles:
        files = self._files or KnownFolderFiles()
        found: list[FoundFile] = []
        notes: list[str] = []
        for pf in profile.files:
            if not pf.writable or pf.format not in PARSERS:
                continue
            assert pf.base is not None and pf.relative is not None
            placeholder = account_placeholder(pf.relative)
            path = files.resolve(pf.base, pf.relative)
            if path is None:
                found.append(FoundFile(pf.file_id, None, pf.description, exists=False))
                if placeholder is not None:
                    notes.append(f"{pf.file_id}: the account signed in now is not known, or has no such file yet "
                                 "(start the game once with it); nothing of another account is used")
                else:
                    notes.append(f"{pf.file_id}: not found; the game creates it the first time it starts (a link "
                                 "or junction on the way to it also counts as not found)")
                continue
            entry = read_settings_file(pf.file_id, path, PARSERS[pf.format])
            if placeholder is not None:  # the account id is part of the path: shown as <account>
                parts = PureWindowsPath(pf.relative).parts
                masked = [ACCOUNT_LABEL if placeholder in part else part for part in parts]
                root = Path(*path.parts[: len(path.parts) - len(parts)])
                entry = replace(entry, label=redact_path(root.joinpath(*masked)))
            found.append(entry)
        game = self._game
        executables = _game_executables(game, profile) if game else ()
        if game is None:
            notes.append(f"{profile.name} was not found in any store's list of installed games")
        elif not executables:
            notes.append(ReadNote("no game executable found in its folder", NOTE_NO_EXECUTABLE))
        return GameFiles(files=tuple(found), executables=executables, running=running_processes(profile),
                         notes=tuple(notes))

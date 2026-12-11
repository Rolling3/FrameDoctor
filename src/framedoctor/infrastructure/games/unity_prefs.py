"""Find the registry key where a Unity game found on this PC keeps its PlayerPrefs (read-only).

A Unity game names its key in ``<Game>_Data\\app.info`` next to its executable:
the first line is the company, the second the product, and the key is
``HKEY_CURRENT_USER\\Software\\<company>\\<product>``. The key is offered only
when it is there, is a game's own key by its name (see ``safe_prefs_relative``),
has no keys below it and holds at least one PlayerPrefs value (a name ending in
its own hash). A key that another listed game names too, or a game that names
more than one key, is shown but never written: which one the game reads is not
known. So is a key whose product is not the game's name, nor its folder's or
one of its programs': app.info is only a file in the game's folder, and the key
it names may be another program's, whose program is not checked to be closed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from framedoctor.domain.catalog import AMBIGUOUS_KEY, FOREIGN_KEY, FoundSettingsFile, InstalledGame
from framedoctor.domain.profiles.generic import (
    PREFS_BASE,
    PREFS_FORMAT,
    found_file_id,
    prefs_label,
    safe_prefs_relative,
    squash,
)
from framedoctor.infrastructure.formats.prefs import PrefsError, deserialize, setting_name
from framedoctor.infrastructure.prefs_store import UnityPrefsStore
from framedoctor.infrastructure.settings_files import through_link

APP_INFO = "app.info"
MAX_APP_INFO = 4096  # bytes; the file holds two short lines


def _app_info(folder: Path, executable: Path) -> str | None:
    """"<company>\\<product>" from the app.info of ``executable``, or None."""
    path = folder / f"{executable.stem}_Data" / APP_INFO
    try:
        if not path.is_file() or through_link(folder, path) or path.stat().st_size > MAX_APP_INFO:
            return None
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    lines = text.splitlines()
    if len(lines) < 2:
        return None
    relative = f"{lines[0]}\\{lines[1]}"
    return relative if safe_prefs_relative(relative) else None


def prefs_keys(game: InstalledGame) -> list[str]:
    """The keys a Unity game's app.info files name (one per main executable, usually one in all)."""
    if game.engine != "unity" or game.folder is None:
        return []
    folder = Path(game.folder)
    found: dict[str, str] = {}
    for executable in game.executables:
        exe = Path(executable)
        if exe.parent != folder:
            continue
        relative = _app_info(folder, exe)
        if relative is not None:
            found.setdefault(relative.casefold(), relative)
    return list(found.values())


def named_for(game: InstalledGame, relative: str) -> bool:
    """The key's product ("<company>\\<product>") is the game's name, its folder's or one of its programs' (letters
    and digits only, letter case ignored)."""
    product = squash(relative.split("\\", 1)[-1])
    names = [game.name, *(Path(executable).stem for executable in game.executables)]
    if game.folder is not None:
        names.append(Path(game.folder).name)
    return bool(product) and product in {squash(name) for name in names}


def _holds_prefs(store: UnityPrefsStore, relative: str) -> bool:
    location = store.resolve(PREFS_BASE, relative)
    if location is None:
        return False
    try:
        values = deserialize(store.read(location))
    except (OSError, PrefsError):
        return False
    return any(setting_name(value.name) is not None for value in values)


def found_prefs(games: Mapping[str, InstalledGame], wanted: Iterable[str],
                store: UnityPrefsStore | None = None) -> dict[str, tuple[FoundSettingsFile, ...]]:
    """game id -> its PlayerPrefs key, for the ``wanted`` games; every game listed counts when a key is shared."""
    store = store if store is not None else UnityPrefsStore()
    keys = {gid: prefs_keys(game) for gid, game in games.items()}
    named: dict[str, int] = {}
    for relatives in keys.values():
        for relative in relatives:
            named[relative.casefold()] = named.get(relative.casefold(), 0) + 1
    result: dict[str, tuple[FoundSettingsFile, ...]] = {}
    for gid in wanted:
        relatives = keys.get(gid, [])
        files = []
        for relative in relatives:
            if not _holds_prefs(store, relative):
                continue
            if named[relative.casefold()] > 1 or len(relatives) > 1:
                reason: str | None = AMBIGUOUS_KEY
            else:
                reason = None if named_for(games[gid], relative) else FOREIGN_KEY
            files.append(FoundSettingsFile(found_file_id(PREFS_FORMAT, PREFS_BASE, relative), PREFS_BASE, relative,
                                           PREFS_FORMAT, reason, prefs_label(relative)))
        if files:
            result[gid] = tuple(files)
    return result

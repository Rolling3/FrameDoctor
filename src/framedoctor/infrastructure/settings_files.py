"""Game settings files on disk, addressed by known folder + relative path."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Mapping
from pathlib import Path, PureWindowsPath

from framedoctor.application.apply_ports import MAX_SETTINGS_BYTES
from framedoctor.domain.profiles import ACCOUNT_FORMS, STEAM_ID64, account_placeholder, with_account
from framedoctor.infrastructure.checked_replace import replace_bytes_checked
from framedoctor.infrastructure.windows.known_folders import (
    FOLDERID_DOCUMENTS,
    FOLDERID_LOCAL_APPDATA,
    FOLDERID_LOCAL_APPDATA_LOW,
    FOLDERID_ROAMING_APPDATA,
    FOLDERID_SAVED_GAMES,
    known_folder,
)

_ID64 = re.compile(r"[0-9]{17}", re.ASCII)


def default_bases() -> dict[str, Path]:
    bases = {}
    for name, folder_id in (
        ("saved_games", FOLDERID_SAVED_GAMES),
        ("local_app_data", FOLDERID_LOCAL_APPDATA),
        ("local_app_data_low", FOLDERID_LOCAL_APPDATA_LOW),
        ("documents", FOLDERID_DOCUMENTS),  # Controlled Folder Access protects it by default; the guard says so
        ("roaming_app_data", FOLDERID_ROAMING_APPDATA),  # some games keep their settings here (AppData\Roaming)
    ):
        folder = known_folder(folder_id)
        if folder is not None:
            bases[name] = folder
    return bases


def most_recent_steam_id64() -> str | None:
    from framedoctor.infrastructure.games import steam

    root = steam.steam_root()
    return None if root is None else steam.most_recent_id64(root)


def account_files(folder: Path, pattern: str) -> dict[str, Path]:
    """SteamID64 -> file, for every regular file in ``folder`` named like ``pattern``
    with a 17-digit id in place of STEAM_ID64. Links are not followed."""
    prefix, _, suffix = pattern.partition(STEAM_ID64)
    found: dict[str, Path] = {}
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return found
    for entry in entries:
        name = entry.name
        if len(name) != len(prefix) + 17 + len(suffix) or not (name.startswith(prefix) and name.endswith(suffix)):
            continue
        middle = name[len(prefix): len(name) - len(suffix)]
        try:
            regular = entry.is_file(follow_symlinks=False) and not entry.is_junction()
        except OSError:
            continue
        if _ID64.fullmatch(middle) and regular:
            found[middle] = Path(entry.path)
    return found


def through_link(root: Path, path: Path) -> bool:
    """A folder or file between ``root`` and ``path`` is a link or junction (so it may lead elsewhere)."""
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        try:
            if current.is_symlink() or current.is_junction():
                return True
        except OSError:
            return True
    return False


def account_file(files: Mapping[str, Path], recent: str | None) -> Path | None:
    """The file of the account Steam signed in with last. Without that signal, a
    single file is unambiguous; several are never chosen between by name or date."""
    if recent is not None:
        return files.get(recent)
    return next(iter(files.values())) if len(files) == 1 else None


def _default_accounts() -> dict[str, Callable[[], str | None]]:
    from framedoctor.infrastructure.games.accounts import default_accounts

    return default_accounts()


class KnownFolderFiles:
    def __init__(
        self, bases: Mapping[str, Path] | None = None, steam_id64: Callable[[], str | None] = most_recent_steam_id64,
        accounts: Mapping[str, Callable[[], str | None]] | None = None,
    ) -> None:
        self._bases = dict(bases) if bases is not None else default_bases()
        self._steam_id64 = steam_id64
        # Placeholder of a per-account folder -> the account signed in now (see games.accounts).
        self._accounts = dict(accounts) if accounts is not None else _default_accounts()

    def resolve(self, base: str, relative: str) -> Path | None:
        root = self._bases.get(base)
        rel = PureWindowsPath(relative)
        if root is None or rel.is_absolute() or rel.drive or any(part in {"..", "."} for part in rel.parts):
            return None
        if STEAM_ID64 in relative:
            if relative.count(STEAM_ID64) != 1 or STEAM_ID64 not in rel.name:
                return None
            folder = root.joinpath(*rel.parent.parts)
            if through_link(root, folder):
                return None
            return account_file(account_files(folder, rel.name), self._steam_id64())
        placeholder = account_placeholder(relative)
        if placeholder is not None:
            signed_in = self._accounts.get(placeholder, lambda: None)()
            filled = with_account(relative, signed_in) if signed_in is not None else None
            if filled is None:
                return None  # the account signed in now is not known: nothing is guessed
            rel = PureWindowsPath(filled)
        elif any(p in relative for p in ACCOUNT_FORMS):
            return None
        path = root.joinpath(*rel.parts)
        return path if path.is_file() and not through_link(root, path) else None

    def read(self, path: Path) -> bytes:
        if path.stat().st_size > MAX_SETTINGS_BYTES:
            raise OSError(f"{path.name} is larger than expected for a settings file")
        return path.read_bytes()

    def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
        replace_bytes_checked(path, data, expected)

    def is_read_only(self, path: Path) -> bool:
        info = path.stat()
        attributes = getattr(info, "st_file_attributes", 0)
        return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_READONLY", 0)) or not os.access(path, os.W_OK)

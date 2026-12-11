"""Read-only access to a local Steam installation: library folders, an app's
install folder, and an app's launch options.

Nothing here writes to Steam's files. Account folder names under ``userdata``
are numeric account IDs; they are used to find files but never shown.
"""

from __future__ import annotations

import winreg
from dataclasses import dataclass
from pathlib import Path

from framedoctor.infrastructure.formats.keyvalues import KeyValuesError, KvNode, parse_keyvalues
from framedoctor.infrastructure.local_paths import local_absolute

MAX_VDF_BYTES = 8 * 1024 * 1024
MAX_APP_ID = 0xFFFFFFFF


def steam_root() -> Path | None:
    for hive, key, value in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(hive, key) as handle:
                path = local_absolute(winreg.QueryValueEx(handle, value)[0])
        except OSError:
            continue
        if path is not None and path.is_dir():
            return path
    return None


def _ascii_digits(text: str) -> bool:
    """str.isdigit() also accepts superscripts and other scripts' digits, which int() rejects."""
    return text.isascii() and text.isdigit()


def is_app_id(text: str) -> bool:
    """A Steam app id: 1 to 10 ASCII digits that fit 32 bits (int() also refuses a digit string over 4300)."""
    return text.isascii() and text.isdigit() and len(text) <= 10 and int(text) <= MAX_APP_ID


def _read_vdf(path: Path) -> KvNode | None:
    try:
        if path.stat().st_size > MAX_VDF_BYTES:
            return None
        # Bytes, not read_text: universal newlines would shift every span in CRLF files.
        return parse_keyvalues(path.read_bytes().decode("utf-8-sig", errors="replace"))
    except (OSError, KeyValuesError):
        return None


def library_folders(root: Path) -> list[Path]:
    folders = [root]
    data = _read_vdf(root / "steamapps" / "libraryfolders.vdf")
    block = data.child("libraryfolders") if data else None
    for entry in block.children if block else []:
        path_node = entry.child("path")
        if path_node is not None and path_node.value:
            value = path_node.value
        elif _ascii_digits(entry.key) and entry.value:
            value = entry.value  # old layout: "1" "D:\\SteamLibrary"
        else:
            continue
        folder = _local_folder(value)
        if folder is not None and folder not in folders:
            folders.append(folder)
    return folders


def _local_folder(value: str) -> Path | None:
    """A library path from libraryfolders.vdf, if it is an absolute local path.

    Network paths are not followed (looking at one makes Windows connect to
    that server), nor relative paths or text with control characters.
    """
    return local_absolute(value)


def _plain_name(value: str) -> bool:
    """A single folder name: no drive, separator, parent step or control character. Windows drops trailing
    dots and spaces, so "..." or ". " would name the parent folder itself and "Game." another folder."""
    return bool(value) and value == value.rstrip(". ") and not any(ch in value for ch in "\\/:") and all(
        ord(ch) >= 32 for ch in value
    )


def app_install_dir(root: Path, app_id: str) -> Path | None:
    for library in library_folders(root):
        manifest = _read_vdf(library / "steamapps" / f"appmanifest_{app_id}.acf")
        installdir = manifest.path("AppState", "installdir") if manifest else None
        # installdir is one folder under steamapps\common; anything else would leave the library.
        if installdir is not None and installdir.value and _plain_name(installdir.value):
            candidate = library / "steamapps" / "common" / installdir.value
            if candidate.is_dir():
                return candidate
    return None


def split_windows_arguments(text: str) -> list[str]:
    """Split like a Windows command line: whitespace outside double quotes ends a
    token, quotes are removed, and backslashes are kept as they are (a POSIX
    splitter would eat them and mangle paths)."""
    tokens: list[str] = []
    current: list[str] = []
    quoted = in_token = False
    for ch in text:
        if ch == '"':
            quoted = not quoted
            in_token = True
        elif ch in " \t" and not quoted:
            if in_token:
                tokens.append("".join(current))
                current, in_token = [], False
        else:
            current.append(ch)
            in_token = True
    if in_token:
        tokens.append("".join(current))
    return tokens


@dataclass(frozen=True, slots=True)
class LaunchOptions:
    text: str
    source: str  # shown to the user without the account ID

    def values(self) -> dict[str, str]:
        """``+cmd value`` pairs and bare ``-flags`` from the launch option text."""
        tokens = split_windows_arguments(self.text)
        result: dict[str, str] = {}
        i = 0
        while i < len(tokens):
            token = tokens[i]
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            if token.startswith("+") and nxt is not None and (not nxt.startswith(("+", "-")) or _is_number(nxt)):
                result[token] = tokens[i + 1]
                i += 2
                continue
            result[token] = ""
            i += 1
        return result


STEAM_ID64_BASE = 76561197960265728


def _id64(key: str) -> str | None:
    # A SteamID64 has 17 digits; int() refuses digit strings over 4300 characters,
    # so leading zeros are dropped and the length is checked first.
    digits = key.lstrip("0") or "0"
    if not _ascii_digits(key) or len(digits) != 17 or int(digits) < STEAM_ID64_BASE:
        return None
    return digits


def most_recent_id64(root: Path) -> str | None:
    """SteamID64 (17 digits) of the account Steam signed in with last: the one
    marked ``MostRecent``, else the one with the latest ``Timestamp`` (current
    Steam clients no longer write the flag). A tie is no answer."""
    users = _read_vdf(root / "config" / "loginusers.vdf")
    block = users.child("users") if users else None
    latest: str | None = None
    latest_time, tie = -1, False
    for entry in block.children if block else []:
        id64 = _id64(entry.key)
        if id64 is None:
            continue
        recent = entry.child("MostRecent")
        if recent is not None and recent.value == "1":
            return id64
        stamp = entry.child("Timestamp")
        text = stamp.value if stamp is not None and stamp.value else ""
        if not (_ascii_digits(text) and len(text) <= 12):
            continue
        if int(text) > latest_time:
            latest, latest_time, tie = id64, int(text), False
        elif int(text) == latest_time:
            tie = True
    return None if tie else latest


def _most_recent_account(root: Path) -> str | None:
    """Folder name (account ID) of the account Steam marks as most recent."""
    id64 = most_recent_id64(root)
    return None if id64 is None else str(int(id64) - STEAM_ID64_BASE)


def _account_order(root: Path, userdata: Path) -> list[Path]:
    try:
        accounts = [p for p in userdata.iterdir() if p.is_dir()] if userdata.is_dir() else []
    except OSError:
        return []

    def config_mtime(p: Path) -> float:
        try:
            return (p / "config" / "localconfig.vdf").stat().st_mtime
        except OSError:
            return 0.0

    recent = _most_recent_account(root)
    return sorted(accounts, key=lambda p: (p.name != recent, -config_mtime(p)))


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def app_launch_options(root: Path, app_id: str) -> list[LaunchOptions]:
    """Launch options of the app for every Steam account on this PC that has it,
    the account Steam last signed in with first."""
    found = []
    userdata = root / "userdata"
    for account in _account_order(root, userdata):
        data = _read_vdf(account / "config" / "localconfig.vdf")
        if data is None:
            continue
        apps = data.path("UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
        app = apps.child(app_id) if apps else None
        if app is None:
            continue
        node = app.child("LaunchOptions")
        found.append(
            LaunchOptions(
                text=node.value if node is not None and node.value is not None else "",
                source="Steam userdata\\<account>\\config\\localconfig.vdf",
            )
        )
    return found

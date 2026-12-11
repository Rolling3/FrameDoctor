"""Which account a per-account settings folder belongs to, from the launchers' own files (read-only).

- Ubisoft Connect logs every sign-in in ``logs\\launcher_log.txt`` under its install folder
  (``AccountStartupUser`` or ``AccountStartupLogin ... User: <profile id>``); the last such line is
  the profile signed in now.
  Rainbow Six Siege keeps its settings in a folder named after that profile id.
- VALORANT names the account signed in last in ``RiotLocalMachine.ini`` (``[UserInfo]
  LastKnownUser``) and keeps that account's settings in ``<account id>-<region>``.

Nothing is guessed: when the launcher file is missing, unreadable, or names no account, or when no
folder (or more than one) matches the account, the answer is None and nothing is written.
"""

from __future__ import annotations

import os
import re
import winreg
from collections.abc import Callable
from pathlib import Path

from framedoctor.domain.profiles import ACCOUNT_FORMS, RIOT_ACCOUNT, UBISOFT_PROFILE
from framedoctor.infrastructure.formats.ini_lines import IniError, parse_ini
from framedoctor.infrastructure.games.common import MAX_SETTINGS_BYTES, decode_settings
from framedoctor.infrastructure.local_paths import local_absolute
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA, known_folder

UBISOFT_KEYS = (r"SOFTWARE\WOW6432Node\Ubisoft\Launcher", r"SOFTWARE\Ubisoft\Launcher")
LOG_TAIL_BYTES = 8 * 1024 * 1024  # the log grows; the last sign-in is near its end
# Both kinds of sign-in: a saved session restored at start (AccountStartupUser) and a sign-in by hand
# (AccountStartupLogin). The last one of either kind, in file order, is the profile signed in now.
# A sign-in line: the word, the rest of that word and a blank, then anything, and "User: <profile id>" at its end.
# Each part is found on its own so that a long line costs time in proportion to its length.
_SIGN_IN = re.compile(r"AccountStartup(?:User|Login)")
_REST_OF_WORD = re.compile(r"\S*\s")
_PROFILE_AT_END = re.compile(r"\bUser:\s*([0-9A-Fa-f-]{36})\s*$")
VALORANT_CONFIG = ("VALORANT", "Saved", "Config")


def _ubisoft_folder() -> Path | None:
    for key in UBISOFT_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                value = winreg.QueryValueEx(handle, "InstallDir")[0]
        except OSError:
            continue
        folder = local_absolute(value.rstrip("\\/") if isinstance(value, str) else value)
        if folder is not None and folder.is_dir():
            return folder
    return None


def last_ubisoft_profile(log: Path) -> str | None:
    """The profile id of the last sign-in the launcher logged."""
    try:
        size = log.stat().st_size
        with log.open("rb") as handle:
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            text = handle.read(LOG_TAIL_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(text.split("\n")):
        found = _signed_in(line)
        if found is not None:
            profile = found.lower()
            return profile if ACCOUNT_FORMS[UBISOFT_PROFILE].fullmatch(profile) else None
    return None


def _signed_in(line: str) -> str | None:
    """The profile id a sign-in line names, or None for any other line."""
    word = _SIGN_IN.search(line)
    if word is None:
        return None
    end = _PROFILE_AT_END.search(line)
    gap = _REST_OF_WORD.match(line, word.end())
    return end.group(1) if end is not None and gap is not None and gap.end() <= end.start() else None


def ubisoft_profile(folder: Callable[[], Path | None] = _ubisoft_folder) -> str | None:
    launcher = folder()
    return None if launcher is None else last_ubisoft_profile(launcher / "logs" / "launcher_log.txt")


def riot_account(local_app_data: Path | None = None) -> str | None:
    """The VALORANT account folder name (``<id>-<region>``) of the account signed in last."""
    local = local_app_data or known_folder(FOLDERID_LOCAL_APPDATA)
    if local is None:
        return None
    config = local.joinpath(*VALORANT_CONFIG)
    machine = config / "WindowsClient" / "RiotLocalMachine.ini"
    try:
        if machine.stat().st_size > MAX_SETTINGS_BYTES:
            return None
        values = parse_ini(decode_settings(machine.read_bytes())).values()
    except (OSError, UnicodeError, IniError):
        return None
    user = next((v for k, v in values.items() if k.lower() == "userinfo/lastknownuser"), "").strip().strip('"')
    user = user.lower()
    if not ACCOUNT_FORMS[UBISOFT_PROFILE].fullmatch(user):  # a bare UUID, the same form as a Ubisoft profile id
        return None
    try:
        names = [e.name for e in os.scandir(config) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return None
    matches = [n for n in names if n.lower().startswith(user + "-") and ACCOUNT_FORMS[RIOT_ACCOUNT].fullmatch(n)]
    return matches[0] if len(matches) == 1 else None


def default_accounts() -> dict[str, Callable[[], str | None]]:
    return {UBISOFT_PROFILE: ubisoft_profile, RIOT_ACCOUNT: riot_account}

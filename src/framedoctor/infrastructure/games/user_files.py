"""Find the settings files of games that have no profile of their own (read-only).

Games keep their user settings in a folder named after the game below the
user's own folders: Saved Games, Documents (often ``My Games``), AppData Local,
LocalLow and Roaming, at most two folders down (``<publisher>\\<game>``). A
folder counts as the game's when its name, letters and digits only, equals the
game's name, its install folder's name or its Unreal project's name; a name
two listed games share, a generic name (``Data``, ``Game``, ``Steam`` ...), a
folder inside an install folder, a folder with programs in it and a browser's
data folder never count.

Inside such a folder, files up to three folders down are kept when their name
says settings (``settings``, ``config``, ``options`` ...) and nothing else
(``save``, ``cache``, ``log`` ...), they are small plain UTF-8 text, and their
text has the shape of an ini, console cfg or JSON settings file. A file is
shown but never written when it is kept per account or player (a folder
named for one, or an id in a folder's or its own name; labels show "<id>"), when
the same file is in two folders (which one the game reads is not known), when
the game has an anti-cheat (a known one's files up to four folders down in the
install folder, or an install folder that cannot be read whole), or when it
is in the install folder. Links,
junctions, hidden and system files and files kept only in the cloud are never
read.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from framedoctor.domain.catalog import (
    ACCOUNT_FOLDER,
    AMBIGUOUS,
    ANTI_CHEAT_FOUND,
    INSTALL_FOLDER,
    FoundSettingsFile,
    InstalledGame,
)
from framedoctor.domain.profiles.generic import (
    BASE_LABELS,
    FOUND_SUFFIXES,
    USER_BASES,
    found_file_id,
    random_ids,
    safe_relative,
    squash,
)
from framedoctor.infrastructure.formats.sniff import sniff
from framedoctor.infrastructure.games.common import decode_settings
from framedoctor.infrastructure.privacy import redact_path, redact_text

MAX_INDEX = 5000  # folders indexed per known folder
MAX_WALK = 300  # folders looked into per game
MAX_FILES = 40  # settings files kept per game
MAX_BYTES = 1024 * 1024
MIN_BYTES = 5
MIN_NAME = 4  # letters and digits a name needs to identify a game
WALK_DEPTH = 3

# Names too common to tell one game's folder from another program's.
GENERIC = frozenset({
    "content", "data", "game", "games", "bin", "binaries", "win64", "win32", "release", "live", "client", "server",
    "app", "apps", "build", "windows", "steam", "steamapps", "epic", "epicgames", "launcher", "settings", "config",
    "configs", "cache", "logs", "saves", "save", "savegames", "unity", "unreal", "unrealengine", "microsoft",
    "google", "nvidia", "amd", "intel", "discord", "chrome", "temp", "documents", "mygames", "savedgames",
    "programs", "common", "shared", "local", "user", "users", "player", "players", "default", "test", "demo",
})
# Folders right below a known folder that hold no game's settings, or a great many folders of other programs.
SKIP_TOP = frozenset({
    "temp", "packages", "d3dscache", "microsoft", "google", "programs", "crashdumps", "nvidia", "nvidiacorporation",
    "npmcache", "pip", "cache", "caches", "mozilla", "pythonsoftwarefoundation", "jetbrains", "connecteddevicesplatform",
    "comms", "publishers", "virtualstore", "squirreltemp", "elevateddiagnostics", "mymusic", "mypictures",
    "myvideos", "windowspowershell", "visualstudio",
})
# Folders inside a game's folder that never hold its settings.
SKIP_WALK = frozenset({
    "logs", "log", "crashes", "crash", "crashreportclient", "crashdata", "crashdumps", "attachments", "cache",
    "caches", "shadercache", "shadercaches", "temp", "tmp", "saves", "save", "savegames", "savedata", "screenshots",
    "replays", "demos", "generated", "webcache", "gpucache", "imgui", "backup", "backups", "unity",
    "shadervariantanalytics", "addressables", "localstorage", "blobstorage", "mods", "plugins", "dumps", "telemetry",
    "analytics", "downloads", "cloud", "remote",
})
BROWSER_MARKERS = ("local storage", "gpucache", "blob_storage", "cookies", "code cache")
SETTINGS_NAMES = ("setting", "config", "option", "pref", "graphic", "video", "display", "gameuser", "engine",
                  "autoexec", "input", "control")
# Words that say settings only when they are the whole name ("user.cfg", "System.ini"): "UserData.json" is a player's
# data, not settings.
WHOLE_SETTINGS_NAMES = frozenset({"user", "system"})
NOT_SETTINGS_NAMES = ("save", "slot", "progress", "campaign", "unlock", "analytic", "catalog", "manifest", "hash",
                      "cache", "telemetry", "event", "crash", "log", "token", "auth", "session", "login", "account",
                      "history", "stats", "inventory", "license", "backup", "friend", "chat", "achievement",
                      "cloud", "steam_emu", "cookie", "credential", "password", "secret", "wallet", "currency",
                      "coin", "reward", "purchase", "quest", "score")
# Words that rule a file out only as a word of its own name, because inside other words they mean something else
# ("Analog", "Dialog", "PreventSleep"). Every other word, the account and secret ones above all, rules a file out
# wherever it is in the name.
WORD_ONLY_NOT_NAMES = frozenset({"log", "event", "hash", "chat", "slot"})
_HIDING_WORDS = ("analog", "dialog", "prevent", "logitech", "logic")
NOT_SETTINGS_SUFFIXES = (".exe.config", ".dll.config", ".exe.local", ".dll.local", "web.config")
# In an install folder, ".config" and ".local" files are the program's own (.NET, Unity, DLL redirection).
INSTALL_SUFFIXES = (".ini", ".cfg", ".txt", ".json")
PROGRAM_SUFFIXES = (".exe", ".dll", ".sys", ".pak", ".pck")
_SKIPPED_ATTRIBUTES = (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_OFFLINE
                       | 0x40000 | 0x400000)  # RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS: kept in the cloud
# An id of an account, a player profile or a machine anywhere in a folder or file name: a UUID, a long hex id or a
# number of 8 digits or more (a SteamID64 is one). Labels hide every one of them.
_ACCOUNT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{16,}|[0-9]{8,}",
                         re.ASCII | re.IGNORECASE)
# A date (YYYYMMDD) inside a longer name ("Config_20240115.ini") is not an account's id; it is still hidden in
# labels.
_DATE = re.compile(r"(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])", re.ASCII)
# A folder named for an account or a player: "Profiles", "User", "Player 1", "account_2", or Unreal's "UECC-...".
_ACCOUNT_FOLDER = re.compile(r"uecc-.*|(?:profiles?|users?|accounts?|players?)(?:[ _.-]?[0-9][0-9a-z]*)?",
                             re.ASCII | re.IGNORECASE)
# The words of a file name, split at separators and capitals: "DOOMEternalConfig" -> DOOM, Eternal, Config.
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", re.ASCII)
_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|{}\x00-\x1f]')
# The start of a folder's or program's name (letters and digits only) that shows an anti-cheat ships with the game,
# and the anti-cheat's name.
ANTI_CHEATS = (("easyanticheat", "EasyAntiCheat"), ("startprotectedgame", "EasyAntiCheat"),
               ("battleye", "BattlEye"), ("beservice", "BattlEye"), ("vanguard", "Riot Vanguard"),
               ("ricochet", "RICOCHET"), ("xigncode", "XIGNCODE3"), ("gameguard", "nProtect GameGuard"),
               ("npgamemon", "nProtect GameGuard"), ("faceit", "FACEIT"), ("punkbuster", "PunkBuster"),
               ("pnkbstr", "PunkBuster"), ("equ8", "EQU8"), ("mhyprot", "mhyprot"), ("eaanticheat", "EA anticheat"),
               ("anticheat", "an anti-cheat"))
# The generic word is looked for anywhere in a folder's or program's name ("GameAntiCheat.exe").
_ANYWHERE = frozenset({"anticheat"})
# Part of the install folder could not be read or was past the listing limit, so whether the game has an anti-cheat
# is not known: its files are not written.
UNCHECKED_ANTI_CHEAT = "not known (part of the install folder could not be read)"
ANTI_CHEAT_DEPTH = 4  # Unreal games keep it in Engine\Binaries\ThirdParty\EasyAntiCheat
MAX_INSTALL_LISTS = 1000  # folders of an install folder listed per game
MAX_INSTALL_ENTRIES = 2000  # entries of an install folder looked at for settings files
MAX_READS = 200  # candidate files read per game


@dataclass(frozen=True, slots=True)
class _Candidate:
    path: Path
    base: str | None  # None: the install folder
    root: Path
    file_name: str


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return sorted(it, key=lambda e: e.name.casefold())
    except OSError:
        return []


def _plain_dir(entry: os.DirEntry[str]) -> bool:
    """A real folder (not a link or junction, not hidden or system) with a name safe to keep in a path."""
    try:
        if not entry.is_dir(follow_symlinks=False) or entry.is_junction():
            return False
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return not attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM) and _safe_name(entry.name)


def _plain_file(entry: os.DirEntry[str]) -> int | None:
    """The size of a regular file that is read where it is (not a link, hidden, system or kept in the cloud)."""
    try:
        if not entry.is_file(follow_symlinks=False) or entry.is_symlink():
            return None
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    if getattr(info, "st_file_attributes", 0) & _SKIPPED_ATTRIBUTES or not _safe_name(entry.name):
        return None
    return info.st_size


def _safe_name(name: str) -> bool:
    return bool(name) and name not in {".", ".."} and not _UNSAFE_NAME.search(name) and \
        not name.endswith((".", " "))


def settings_name(name: str) -> bool:
    """A file name that says settings and nothing else, with a suffix settings files have."""
    lowered = name.lower()
    if not lowered.endswith(FOUND_SUFFIXES) or lowered.endswith(NOT_SETTINGS_SUFFIXES):
        return False
    stem = squash(lowered.rsplit(".", 1)[0])
    says_settings = any(word in lowered for word in SETTINGS_NAMES) or stem in WHOLE_SETTINGS_NAMES
    words = [w.lower() for w in _WORDS.findall(name)]
    refused = any(_has_word(words, w) if w in WORD_ONLY_NOT_NAMES else w in lowered for w in NOT_SETTINGS_NAMES)
    return says_settings and not refused


def _has_word(words: list[str], word: str) -> bool:
    """A word of the name starts or ends with ``word`` ("logs", "settingslog"), once the words that only hide it are
    taken out ("Analog", "Dialog", "PreventSleep" do not say "log" or "event")."""
    for found in words:
        for hiding in _HIDING_WORDS:
            found = found.replace(hiding, " ")
        if any(part.startswith(word) or part.endswith((word, word + "s")) for part in found.split()):
            return True
    return False


def candidates(game: InstalledGame) -> set[str]:
    """The game's names a settings folder may have, letters and digits only."""
    names = [game.name]
    if game.folder is not None and game.store != "xbox":  # an Xbox game's folder is "<game>\Content"
        names.append(game.folder.name)
    if game.unreal is not None:
        names.append(game.unreal.relative.split("\\", 1)[0])
    found = {squash(n) for n in names}
    return {n for n in found if len(n) >= MIN_NAME and n not in GENERIC}


def index(root: Path) -> dict[str, list[Path]]:
    """Name (letters and digits only) -> folders one and two levels below ``root`` with that name."""
    names: dict[str, list[Path]] = {}
    count = 0
    top = [e for e in _entries(root) if squash(e.name) not in SKIP_TOP and _plain_dir(e)]
    for entry in top:
        names.setdefault(squash(entry.name), []).append(Path(entry.path))
        count += 1
    for entry in top:
        if count >= MAX_INDEX:
            break
        for sub in _entries(Path(entry.path)):
            if count >= MAX_INDEX:
                break
            if _plain_dir(sub):
                names.setdefault(squash(sub.name), []).append(Path(sub.path))
                count += 1
    return names


def _inside(path: Path, folders: list[str]) -> bool:
    here = os.path.normcase(os.path.abspath(path))
    return any(here == f or here.startswith(f.rstrip("\\/") + os.sep) for f in folders)


def _not_a_settings_folder(folder: Path) -> bool:
    """A folder with programs in it (an install folder) or a browser's data (an app built on a browser)."""
    for entry in _entries(folder):
        lowered = entry.name.lower()
        if lowered in BROWSER_MARKERS:
            return True
        if lowered.endswith(PROGRAM_SUFFIXES):
            return True
    return False


def _walk(folder: Path, depth: int = WALK_DEPTH) -> Iterator[tuple[os.DirEntry[str], int]]:
    """(file, size) of the plain files in ``folder`` and up to ``depth`` folders down, skipping folders that never
    hold settings; at most MAX_WALK folders."""
    queue = [(folder, 0)]
    seen = 0
    while queue and seen < MAX_WALK:
        current, level = queue.pop(0)
        seen += 1
        for entry in _entries(current):
            size = _plain_file(entry)
            if size is not None:
                yield entry, size
            elif level < depth and _plain_dir(entry):
                name = squash(entry.name)
                if name not in SKIP_WALK and not name.startswith(("crash", "uecc")):
                    queue.append((Path(entry.path), level + 1))


def _other_unreal_file(path: Path) -> bool:
    """An Unreal file in Saved/Config other than GameUserSettings.ini (Engine.ini, Input.ini ...): the engine's
    console variables and bindings, which the game's menu does not write."""
    parts = [p.lower() for p in path.parts]
    for i in range(len(parts) - 2):
        if parts[i] == "saved" and parts[i + 1] == "config":
            return parts[-1] != "gameusersettings.ini"
    return False


def _account_like(relative_parts: tuple[str, ...]) -> bool:
    """A file kept per account or player: an id in any folder or in the file's own name (a random one such as a
    Firebase id too), or a folder named for an account or a player. Which account's copy the game reads is not
    known, so such a file is never written."""
    folders = relative_parts[:-1]
    return any(_ACCOUNT_FOLDER.fullmatch(part) for part in folders) or any(
        _an_id(part, found) for part in relative_parts for found in _ACCOUNT_ID.finditer(part)) or any(
        random_ids(part) for part in relative_parts)


def _an_id(part: str, found: re.Match[str]) -> bool:
    """``found`` in ``part`` is an account's id: a name that is a number and nothing else always is, whatever the
    number ("20121231" can be an account); a date inside a longer name ("Build 20240115") is not."""
    bare = found.start() == 0 and (found.end() == len(part) or part[found.end()] == ".")
    return bare or not _DATE.fullmatch(found.group())


def _without_ids(text: str) -> str:
    """``text`` with every account-like id, and every long number, replaced by "<id>", for a label that is shown or
    saved: hiding a date too costs nothing."""
    text = _ACCOUNT_ID.sub("<id>", redact_text(text))
    for found in random_ids(text):
        text = text.replace(found, "<id>")
    return text


class _Listing:
    """The entries of an install folder's folders, each listed once per game and at most MAX_INSTALL_LISTS.
    ``cut`` tells that a folder was left unread: past the limit, or it could not be listed."""

    def __init__(self) -> None:
        self._seen: dict[str, list[os.DirEntry[str]]] = {}
        self.cut = False

    def __call__(self, folder: Path) -> list[os.DirEntry[str]]:
        key = os.path.normcase(str(folder))
        if key not in self._seen:
            if len(self._seen) >= MAX_INSTALL_LISTS:
                self.cut = True
                return []
            try:
                with os.scandir(folder) as it:
                    self._seen[key] = sorted(it, key=lambda e: e.name.casefold())
            except OSError:
                self.cut = True
                self._seen[key] = []
        return self._seen[key]


def anti_cheat_of(folder: Path | None, listing: _Listing | None = None) -> str:
    """The anti-cheat found in an install folder, up to ANTI_CHEAT_DEPTH folders down; "" when none, and
    UNCHECKED_ANTI_CHEAT when a folder of it could not be read or the listing limit left some unread (an
    anti-cheat may be there, so the game's files are treated as if one were)."""
    if folder is None:
        return ""
    listing = listing or _Listing()
    queue = [(folder, 0)]
    while queue:
        current, level = queue.pop(0)
        for entry in listing(current):
            try:  # any folder, a link, a junction or a hidden one included: its name alone is the sign
                any_folder = entry.is_dir(follow_symlinks=False) or entry.is_symlink() or entry.is_junction()
            except OSError:
                listing.cut = True
                continue
            # Only a folder or a program file counts: a sound named "missRicochet_A.ogg" is not an anti-cheat.
            if any_folder or entry.name.lower().endswith(PROGRAM_SUFFIXES):
                name = squash(entry.name)
                for marker, label in ANTI_CHEATS:
                    if name.startswith(marker) or (marker in _ANYWHERE and marker in name):
                        return label
            if any_folder and level + 1 < ANTI_CHEAT_DEPTH:
                if _plain_dir(entry):
                    queue.append((Path(entry.path), level + 1))
                else:  # a link, a junction or a hidden folder is not followed, so what it holds is not known
                    listing.cut = True
    return UNCHECKED_ANTI_CHEAT if listing.cut else ""


def _read_kind(path: Path, size: int) -> str | None:
    if not MIN_BYTES <= size <= MAX_BYTES:
        return None
    try:
        text = decode_settings(path.read_bytes())
    except (OSError, UnicodeError, ValueError):
        return None
    return sniff(text)


def _files_of(game: InstalledGame, folders: list[tuple[str, Path, Path]],
              install_folders: list[str], listing: _Listing | None = None) -> tuple[FoundSettingsFile, ...]:
    """The settings files in the game's matched folders (base, known folder, folder) and its install folder."""
    picked: list[_Candidate] = []
    seen: set[str] = set()
    for base, root, folder in folders:
        for entry, size in _walk(folder):
            path = Path(entry.path)
            key = os.path.normcase(str(path))
            if key in seen or not settings_name(entry.name) or not MIN_BYTES <= size <= MAX_BYTES:
                continue
            if _inside(path, install_folders) or _other_unreal_file(path):
                continue
            seen.add(key)
            picked.append(_Candidate(path, base, root, entry.name))
    if game.folder is not None:
        listing = listing or _Listing()
        install = Path(game.folder)
        looked = 0
        for entry in listing(install):
            if _plain_file(entry) is not None:
                subs = [entry]
            elif _plain_dir(entry) and not entry.name.lower().endswith("_data"):  # Unity's engine files
                subs = [e for e in listing(Path(entry.path)) if _plain_file(e) is not None]
            else:
                subs = []
            looked += 1 + len(subs)
            if looked > MAX_INSTALL_ENTRIES:
                break
            for item in subs:
                if settings_name(item.name) and item.name.lower().endswith(INSTALL_SUFFIXES):
                    picked.append(_Candidate(Path(item.path), None, install, item.name))
    picked.sort(key=lambda c: (c.base is None, len(c.path.parts)))
    files: list[FoundSettingsFile] = []
    unread: list[str] = []  # names of the user-folder files the limits or an error left unread
    reads = 0
    for index, candidate in enumerate(picked):  # the limit counts files kept, so other files take no places
        if len(files) >= MAX_FILES or reads >= MAX_READS:
            unread += [c.file_name.casefold() for c in picked[index:] if c.base is not None]
            break
        try:
            size = candidate.path.stat().st_size
        except OSError:
            if candidate.base is not None:
                unread.append(candidate.file_name.casefold())
            continue
        reads += 1
        fmt = _read_kind(candidate.path, size)
        if fmt is None:
            continue
        parts = candidate.path.relative_to(candidate.root).parts
        relative = "\\".join(parts)
        if not safe_relative(relative) and candidate.base is not None:
            continue
        if candidate.base is None:
            label = _without_ids(redact_path(candidate.path))
            reason: str | None = INSTALL_FOLDER
        else:
            label = _without_ids(f"{BASE_LABELS[candidate.base]}\\{relative}")
            reason = ACCOUNT_FOLDER if _account_like(parts) else None
        files.append(FoundSettingsFile(found_file_id(fmt, candidate.base, relative), candidate.base, relative, fmt,
                                       reason, label))
    # The same file name in two folders (another platform's copy, a backup): which one the game reads is not known.
    # A copy left unread by the limits counts too.
    def name(f: FoundSettingsFile) -> str:
        return f.relative.rsplit("\\", 1)[-1].casefold()

    counts: dict[str, int] = {}
    for found in [name(f) for f in files if f.base is not None] + unread:
        counts[found] = counts.get(found, 0) + 1
    return tuple(replace(f, read_only=AMBIGUOUS) if f.base is not None and f.read_only is None and counts[name(f)] > 1
                 else f for f in files)


# game ids -> the registry keys of those games (see unity_prefs.found_prefs).
PrefsFinder = Callable[[Mapping[str, InstalledGame], Iterable[str]], Mapping[str, tuple[FoundSettingsFile, ...]]]


def with_settings_files(games: Mapping[str, InstalledGame], bases: Mapping[str, Path],
                        prefs: PrefsFinder | None = None) -> dict[str, InstalledGame]:
    """``games`` with the settings files found for every game that has no profile of its own, and with the
    registry key of each Unity game among them when ``prefs`` finds one."""
    wanted = {gid: g for gid, g in games.items() if g.profile_id is None}
    keys = prefs(games, wanted) if prefs is not None else {}
    owners: dict[str, set[str]] = {}
    for gid, game in wanted.items():
        for name in candidates(game):
            owners.setdefault(name, set()).add(gid)
    unique = {name: next(iter(ids)) for name, ids in owners.items() if len(ids) == 1}
    install_folders = [os.path.normcase(os.path.abspath(g.folder)) for g in games.values() if g.folder is not None]
    matched: dict[str, list[tuple[str, Path, Path]]] = {}
    for base in sorted(bases):
        if base not in USER_BASES:
            continue
        root = bases[base]
        for name, folders in index(root).items():
            gid = unique.get(name)
            if gid is None:
                continue
            for folder in folders:
                if _inside(folder, install_folders) or _not_a_settings_folder(folder):
                    continue
                matched.setdefault(gid, []).append((base, root, folder))
    result = dict(games)
    for gid, game in wanted.items():
        listing = _Listing()  # the install folder is listed once for both
        # The registry key joins before the anti-cheat marks what is never written.
        files = _files_of(game, matched.get(gid, []), install_folders, listing) + tuple(keys.get(gid, ()))
        anti_cheat = anti_cheat_of(Path(game.folder) if game.folder is not None else None, listing)
        if anti_cheat:
            files = tuple(replace(f, read_only=ANTI_CHEAT_FOUND) if f.read_only is None else f for f in files)
        if files or anti_cheat:
            result[gid] = replace(game, settings_files=files, anti_cheat=anti_cheat)
    return result

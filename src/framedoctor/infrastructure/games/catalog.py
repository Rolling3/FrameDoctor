"""Every game installed on this PC, from the stores' own records (read-only).

Sources: the Steam libraries (``appmanifest_*.acf``; Steam's app cache tells
games from applications and tools), the Epic Games launcher's manifests, the
GOG Galaxy, EA app and Ubisoft Connect registry keys, the Riot Client's
product settings, Battle.net's uninstall entries and the Xbox app's
``XboxGames`` folder. A game counts only when its folder exists. Paths from any
of these are used only when they are local absolute paths.

For each game the folder is looked at a few levels deep to tell its engine and
find its executables; for an Unreal Engine game the user settings file under
Local AppData is read (never written here) to see which shared keys it has.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import winreg
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from framedoctor.domain.catalog import InstalledGame, UnrealSettings
from framedoctor.domain.profiles import STORE_PROFILES
from framedoctor.infrastructure.formats.ini_lines import IniError, parse_ini
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.common import MAX_SETTINGS_BYTES, decode_settings
from framedoctor.infrastructure.games.steam_appinfo import read_app_types
from framedoctor.infrastructure.local_paths import local_absolute
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA, known_folder

LAUNCHERS = {
    "steam": ("steam.exe",),
    "epic": ("EpicGamesLauncher.exe",),
    "gog": ("GalaxyClient.exe",),
    "ea": ("EADesktop.exe",),
    "ubisoft": ("upc.exe", "UbisoftConnect.exe"),
    "riot": ("RiotClientServices.exe",),
    "battlenet": ("Battle.net.exe",),
    "xbox": (),
}
# Steam app ids of the games that have a profile of their own.
PROFILE_APPS = {app: pid for (store, app), pid in STORE_PROFILES.items() if store == "steam"}
STEAM_GAME_TYPES = {"game", "demo", "mod"}
NOT_GAMES = {"ea core", "ea desktop", "eadm", "ea app", "origin", "battle.net", "gamesave"}
UNREAL_PLATFORMS = ("WindowsClient", "Windows", "WindowsNoEditor")
# Executables that ship with games but are never the game: crash reporters, installers, redistributables.
# Matched against the whole name, so a game called "Crashlands" or "The Updater" stays a game.
HELPER = re.compile(
    r"unins\d*|uninstall(er)?|setup|install(er)?|vc_?redist.*|dxsetup|directx.*|dotnet.*|.*prereq.*|"
    r"crashreportclient|crashreporter|crashpad_handler|unitycrashhandler(32|64)?|bugsplat.*|"
    r"easyanticheat_(eos_)?setup|pythonw?\d*|7za?|updater|cefprocess|.*webhelper|uploader",
    re.IGNORECASE,
)
NOT_DRAWING = re.compile(r"launcher|bootstrap|download|broker|service|handler|dump|_be$|_eac$", re.IGNORECASE)
# Control and direction characters a store file could put in a game name to change how text around it reads.
_UNSAFE_RANGES = ((0x00, 0x1F), (0x7F, 0x9F), (0x61C, 0x61C), (0x200B, 0x200F), (0x202A, 0x202E),
                  (0x2060, 0x206F), (0xFEFF, 0xFEFF))
UNSAFE_TEXT = re.compile("[" + "".join(f"{re.escape(chr(a))}-{re.escape(chr(b))}" for a, b in _UNSAFE_RANGES) + "]")
SKIP_FOLDERS = {"engine", "_commonredist", "redist", "redistributables", "directx", "support", "__installer",
                "prereqs", "dotnet", "vcredist", "easyanticheat", "battleye", "content", "data", "mono", "monobleedingedge"}
MAX_DEPTH = 3
MAX_FOLDERS = 400
MAX_MAIN = 4
MAX_NAMES = 60
SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
MAX_ID = 80  # the change log's limit for a game id


def game_id_for(store: str, raw: str) -> str:
    """A stable id from the store and the store's own id: the same game gets the same id on every run,
    whatever else is installed. A store id that does not fit the id characters as it is gets a short hash
    of itself, so two such ids never meet."""
    plain = SAFE.sub("-", raw).strip("-.").lower()
    lossy = not plain or plain != raw.lower() or len(store) + 1 + len(plain) > MAX_ID
    if not lossy:
        return f"{store}-{plain}"
    digest = hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    room = MAX_ID - len(store) - len(digest) - 2
    return f"{store}-{plain[:room].strip('-.') or 'game'}-{digest}"


def display_name(raw: str, fallback: str) -> str:
    """A game name for lists and dialogs, without control or direction characters."""
    name = " ".join(UNSAFE_TEXT.sub("", raw).split())
    if _shows(name):
        return name
    name = " ".join(UNSAFE_TEXT.sub("", fallback).split())
    return name if _shows(name) else "?"


# Characters that draw nothing although they are not control characters (Braille blank, Hangul fillers).
_BLANK_LIKE = "\u115f\u1160\u2800\u3164\uffa0"
_NOT_DRAWN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zs", "Zl", "Zp"}


def _shows(text: str) -> bool:
    """The text has a character that is seen: a name of nothing else is as good as no name."""
    return any(unicodedata.category(ch) not in _NOT_DRAWN and ch not in _BLANK_LIKE for ch in text)


# ---- executables and engine ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Found:
    engine: str
    main: tuple[Path, ...]
    names: tuple[str, ...]
    projects: tuple[str, ...]


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return list(it)
    except OSError:
        return []


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False) and not entry.is_junction()
    except OSError:
        return False


def _is_file(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def _executables(folder: Path) -> Iterator[tuple[int, Path]]:
    """(depth, path) of every .exe up to MAX_DEPTH folders down, skipping folders that never hold the game."""
    queue: list[tuple[int, Path]] = [(0, folder)]
    seen = 0
    while queue and seen < MAX_FOLDERS:
        depth, current = queue.pop(0)
        seen += 1
        for entry in _entries(current):
            if _is_file(entry) and entry.name.lower().endswith(".exe"):
                yield depth, Path(entry.path)
            elif depth < MAX_DEPTH and _is_dir(entry) and entry.name.lower() not in SKIP_FOLDERS:
                queue.append((depth + 1, Path(entry.path)))


def _unreal_projects(folder: Path) -> tuple[str, ...]:
    return tuple(sorted(e.name for e in _entries(folder)
                        if _is_dir(e) and e.name.lower() != "engine" and (Path(e.path) / "Content" / "Paks").is_dir()))


def inspect_folder(folder: Path) -> _Found:
    """The engine, the game's own executables and every executable name, from the install folder."""
    top = _entries(folder)
    names = {e.name.lower() for e in top}
    projects = _unreal_projects(folder)
    if projects or (folder / "Engine" / "Binaries").is_dir():
        engine = "unreal"
    elif "unityplayer.dll" in names or any(n.endswith("_data") and (folder / n / "globalgamemanagers").exists()
                                           for n in names):
        engine = "unity"
    elif any(n.endswith(".vpk") for n in names) or (folder / "game" / "bin" / "win64").is_dir():
        engine = "source"
    else:
        engine = "other"
    every = list(_executables(folder))
    # Helpers are left out only when choosing the game's own executables; when nothing else is left,
    # every executable is a candidate.
    found = [(depth, path) for depth, path in every if not HELPER.fullmatch(path.stem)] or every
    main: list[Path] = []
    if engine == "unreal":
        for project in projects:
            binaries = folder / project / "Binaries" / "Win64"
            main += [p for _, p in found if p.parent == binaries]
        main += [p for depth, p in found if depth == 0 and p.stem.lower() in {x.lower() for x in projects}]
    elif engine == "unity":
        main = [p for depth, p in found if depth == 0 and f"{p.stem.lower()}_data" in names]
    if not main and found:
        shallowest = min(depth for depth, _ in found)
        main = [p for depth, p in found if depth == shallowest]
        # Starters, services and anti-cheat wrappers run next to the game but do not draw its frames.
        drawing = [p for p in main if not NOT_DRAWING.search(p.stem)]
        main = drawing or main
    main = list(dict.fromkeys(main))
    # Every executable in the folder means the game may be running (helpers too: an updater or a crash
    # reporter runs with the game); the game's own come first so no limit can drop them.
    names = tuple(dict.fromkeys([p.name for p in main] + [p.name for _, p in every]))
    return _Found(engine, tuple(main[:MAX_MAIN]), names[:max(MAX_NAMES, len(main))], projects)


# ---- Unreal user settings -------------------------------------------------------


def _shared_keys(text: str) -> frozenset[str]:
    """The scalability groups and every V-Sync switch of a GameUserSettings.ini."""
    keys = set()
    for name in parse_ini(text).values():
        lowered = name.lower()
        if lowered.startswith("scalabilitygroups/sg.") or lowered.endswith("/busevsync"):
            keys.add(name)
    return frozenset(keys)


_ACCOUNT_FOLDER = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?:-[A-Za-z]{2,6})?|[0-9]{17}",
                             re.ASCII)


def _per_account(config: Path) -> bool:
    """A Saved\\Config folder that holds a folder per account (named by an account id, as VALORANT's
    "<uuid>-eu"): which file the game reads then is not known, so no file there is changed."""
    return any(_is_dir(e) and _ACCOUNT_FOLDER.fullmatch(e.name) for e in _entries(config))


def _valid_folder_name(name: str) -> bool:
    # Braces would make the name read as an account placeholder ({riot_account}), which is filled in
    # with the signed-in account when the file is written: another folder than the one found.
    return bool(name) and name not in {".", ".."} and not any(ch in name for ch in '\\/:*?"<>|{}') and \
        all(ord(ch) >= 32 for ch in name)


# The log Unreal writes in Saved\Logs is named after the project: "<project>.log", and
# "<project>-backup-<date and time>.log" for an earlier run.
_PROJECT_LOG = re.compile(r"(?P<project>.+?)(?:-backup-[0-9][0-9.-]*)?\.log", re.IGNORECASE)


def _is_link(path: Path) -> bool:
    try:
        return path.is_symlink() or path.is_junction()
    except OSError:
        return True


def _written_by(folder: Path, projects: Iterable[str]) -> bool:
    """``folder`` (under Local AppData) holds a log Unreal named after one of ``projects``: one of them
    wrote there. A link or junction on the way to the logs ties nothing."""
    owners = {p.lower() for p in projects if _valid_folder_name(p)}
    logs = folder / "Saved" / "Logs"
    if not owners or any(_is_link(p) for p in (folder, folder / "Saved", logs)):
        return False
    for entry in _entries(logs):
        match = _PROJECT_LOG.fullmatch(entry.name)
        if match is not None and match.group("project").lower() in owners and _is_file(entry):
            return True
    return False


def unreal_settings(local_app_data: Path, projects: Iterable[str],
                    written_by: Iterable[str] | None = None) -> UnrealSettings | None:
    """The newest GameUserSettings.ini of the game's projects under Local AppData, with its shared keys.

    ``projects`` are the folder names to look for. The game's own Unreal project names are taken as
    they are. Other names (some games keep their settings under their install folder's or store's
    name) can be another game's folder, whose running game the closed-game check would not look for:
    they are passed with ``written_by``, the game's own project names, and such a folder counts only
    when Unreal's log in it was written under one of them."""
    owners = None if written_by is None else tuple(written_by)
    candidates: list[tuple[float, str, Path]] = []
    spellings: dict[str, str] = {}
    for name in projects:  # Windows reads "LORT" and "Lort" as one folder: look at it once, by its first spelling
        spellings.setdefault(os.path.normcase(name), name)
    for project in spellings.values():
        if not _valid_folder_name(project) or _per_account(local_app_data / project / "Saved" / "Config"):
            continue
        if owners is not None and not _written_by(local_app_data / project, owners):
            continue
        for platform in UNREAL_PLATFORMS:
            path = local_app_data / project / "Saved" / "Config" / platform / "GameUserSettings.ini"
            try:
                if path.is_file() and not path.is_symlink():
                    candidates.append((path.stat().st_mtime, f"{project}\\Saved\\Config\\{platform}\\"
                                       "GameUserSettings.ini", path))
            except OSError:
                continue
    if not candidates:
        return None
    _, relative, path = max(candidates)
    try:
        if path.stat().st_size > MAX_SETTINGS_BYTES:
            return None
        keys = _shared_keys(decode_settings(path.read_bytes()))
    except (OSError, UnicodeError, IniError):
        return None
    return UnrealSettings(relative=relative, keys=keys, other_files=len(candidates) - 1)


# ---- stores ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Listed:
    store: str
    raw_id: str
    name: str
    folder: Path
    profile_id: str | None = None


def _subkeys(path: str, hive: int = winreg.HKEY_LOCAL_MACHINE) -> list[str]:
    try:
        with winreg.OpenKey(hive, path) as key:
            out, index = [], 0
            while True:
                try:
                    out.append(winreg.EnumKey(key, index))
                except OSError:
                    return out
                index += 1
    except OSError:
        return []


def _value(path: str, name: str, hive: int = winreg.HKEY_LOCAL_MACHINE) -> object | None:
    try:
        with winreg.OpenKey(hive, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _folder(value: object) -> Path | None:
    path = local_absolute(value.rstrip("/\\ ") if isinstance(value, str) else value)
    return path if path is not None and path.is_dir() else None


def steam_games(root: Path | None) -> list[_Listed]:
    if root is None:
        return []
    listed: list[_Listed] = []
    for library in steam.library_folders(root):
        for manifest in sorted((library / "steamapps").glob("appmanifest_*.acf")):
            data = steam._read_vdf(manifest)  # noqa: SLF001 - the same bounded reader the profiles use
            state = data.child("AppState") if data else None
            if state is None:
                continue
            fields = {k: (state.child(k).value if state.child(k) is not None else "") for k in
                      ("appid", "name", "installdir")}
            app_id, installdir = fields["appid"] or "", fields["installdir"] or ""
            # Steam removes the manifest when a game is uninstalled; one that is updating still counts.
            # An app id is a 32-bit number: a longer digit string is no app, and int() refuses one over
            # 4300 digits.
            if not steam.is_app_id(app_id) or not steam._plain_name(installdir):  # noqa: SLF001
                continue
            folder = library / "steamapps" / "common" / installdir
            if folder.is_dir():
                listed.append(_Listed("steam", app_id, fields["name"] or installdir, folder,
                                    PROFILE_APPS.get(str(int(app_id)))))
    types = read_app_types(root, [int(g.raw_id) for g in listed])
    return [g for g in listed if types.get(int(g.raw_id), "game") in STEAM_GAME_TYPES]


def epic_games(program_data: Path) -> list[_Listed]:
    manifests = program_data / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    listed = []
    for item in sorted(manifests.glob("*.item")) if manifests.is_dir() else []:
        try:
            if item.stat().st_size > MAX_SETTINGS_BYTES:
                continue
            data = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or data.get("bIsIncompleteInstall") is True:
            continue
        categories = data.get("AppCategories")
        if isinstance(categories, list) and categories and "games" not in categories:
            continue
        folder = _folder(data.get("InstallLocation"))
        name, app = data.get("DisplayName"), data.get("AppName")
        if folder is not None and isinstance(name, str) and isinstance(app, str):
            listed.append(_Listed("epic", app, name, folder))
    return listed


def gog_games() -> list[_Listed]:
    listed = []
    for base in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        for sub in _subkeys(base):
            folder = _folder(_value(f"{base}\\{sub}", "path"))
            name = _value(f"{base}\\{sub}", "gameName")
            if folder is not None:
                listed.append(_Listed("gog", sub, name if isinstance(name, str) and name else folder.name, folder))
    return listed


def ea_games() -> list[_Listed]:
    listed = []
    for base in (r"SOFTWARE\WOW6432Node\EA Games", r"SOFTWARE\EA Games", r"SOFTWARE\WOW6432Node\Electronic Arts"):
        for sub in _subkeys(base):
            if sub.lower() in NOT_GAMES:
                continue
            folder = _folder(_value(f"{base}\\{sub}", "Install Dir"))
            if folder is not None:
                listed.append(_Listed("ea", sub, sub, folder))
    for base in apex_keys():
        folder = _folder(_value(base, "Install Dir"))
        if folder is not None:
            listed.append(_Listed("ea", "apex", "Apex Legends", folder, "apex"))
    return listed


def apex_keys() -> tuple[str, ...]:
    from framedoctor.infrastructure.games.installed import EA_APEX_KEYS

    return EA_APEX_KEYS


def ubisoft_games() -> list[_Listed]:
    base = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
    uninstall = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    listed = []
    for sub in _subkeys(base):
        folder = _folder(_value(f"{base}\\{sub}", "InstallDir"))
        if folder is None:
            continue
        name = _value(f"{uninstall}\\Uplay Install {sub}", "DisplayName")
        listed.append(_Listed("ubisoft", sub, name if isinstance(name, str) and name else folder.name, folder))
    return listed


_YAML_PATH = re.compile(r'^product_install_full_path:\s*"([^"\r\n]+)"\s*$', re.MULTILINE)


def riot_games(program_data: Path) -> list[_Listed]:
    metadata = program_data / "Riot Games" / "Metadata"
    listed = []
    for product in sorted(e.name for e in _entries(metadata)) if metadata.is_dir() else []:
        settings = metadata / product / f"{product}.product_settings.yaml"
        try:
            if settings.stat().st_size > MAX_SETTINGS_BYTES:
                continue
            match = _YAML_PATH.search(settings.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        folder = _folder(match.group(1).replace("/", "\\")) if match else None
        if folder is None:
            continue
        name = folder.name
        if name.lower() in {"live", "pbe"}:
            name = folder.parent.name + (" (PBE)" if name.lower() == "pbe" else "")
        listed.append(_Listed("riot", product, name, folder))
    return listed


def battlenet_games() -> list[_Listed]:
    base = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    listed = []
    for sub in _subkeys(base):
        if _value(f"{base}\\{sub}", "Publisher") != "Blizzard Entertainment":
            continue
        name = _value(f"{base}\\{sub}", "DisplayName")
        folder = _folder(_value(f"{base}\\{sub}", "InstallLocation"))
        if folder is not None and isinstance(name, str) and name.lower() not in NOT_GAMES:
            listed.append(_Listed("battlenet", sub, name, folder))  # the key name stays when the language changes
    return listed


def xbox_games(root: Path = Path("C:\\XboxGames")) -> list[_Listed]:
    listed = []
    for entry in _entries(root) if root.is_dir() else []:
        content = Path(entry.path) / "Content"
        if _is_dir(entry) and entry.name.lower() not in NOT_GAMES and content.is_dir():
            listed.append(_Listed("xbox", entry.name, entry.name, content))
    return listed


Source = Callable[[], list[_Listed]]


def default_sources() -> list[Source]:
    program_data = local_absolute(os.environ.get("ProgramData", "")) or Path("C:\\ProgramData")
    return [
        lambda: steam_games(steam.steam_root()),
        lambda: epic_games(program_data),
        gog_games,
        ea_games,
        ubisoft_games,
        lambda: riot_games(program_data),
        battlenet_games,
        xbox_games,
    ]


def find_games(sources: Iterable[Source] | None = None, local_app_data: Path | None | object = ...,
               inspect: Callable[[Path], _Found] = inspect_folder) -> dict[str, InstalledGame]:
    """Game id -> game, for every installed game the stores record; the same folder is listed once."""
    local = known_folder(FOLDERID_LOCAL_APPDATA) if local_app_data is ... else local_app_data
    games: dict[str, InstalledGame] = {}
    folders: set[str] = set()
    for source in default_sources() if sources is None else sources:
        try:
            listed = source()
        except (OSError, ValueError):  # one store whose records cannot be read never hides the others
            continue
        for item in listed:
            key = os.path.normcase(str(item.folder))
            if key in folders:
                continue
            folders.add(key)
            profile_id = item.profile_id or STORE_PROFILES.get((item.store, item.raw_id.lower()))
            item = _Listed(item.store, item.raw_id, item.name, item.folder, profile_id)
            found = inspect(item.folder)
            unreal = None
            if isinstance(local, Path) and found.engine == "unreal" and item.profile_id is None:
                # The game's own project names first; its install folder and store names only when no project
                # has a settings file, and only a folder this game's log shows it wrote: a folder of that name
                # can be another game's, which may run while this one is closed.
                unreal = (unreal_settings(local, found.projects)
                          or unreal_settings(local, (item.folder.name, item.name), written_by=found.projects))
            game_id = item.profile_id or game_id_for(item.store, item.raw_id)
            if game_id in games:
                continue  # the same game recorded twice by its store (two registry views, say): the first counts
            games[game_id] = InstalledGame(
                game_id=game_id, name=display_name(item.name, item.folder.name), store=item.store, folder=item.folder,
                engine=found.engine, executables=found.main, process_names=found.names,
                launcher_process_names=LAUNCHERS.get(item.store, ()), unreal=unreal, profile_id=item.profile_id,
                store_id=item.raw_id,
            )
    return games


def without_profiles(games: dict[str, InstalledGame]) -> dict[str, InstalledGame]:
    """The games that have no profile of their own (those are listed by their profile)."""
    return {gid: g for gid, g in games.items() if g.profile_id is None}

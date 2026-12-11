"""Games the player adds by choosing the game's executable (read-only towards the game).

A game no store lists (a portable copy, a game from another launcher) can be added by its
``.exe``. Nothing is ever started: the folder around the executable is looked at the same way
as a store's game folder (engine, the game's executables, an Unreal settings file under Local
AppData). The chosen paths are kept in ``custom_games.json`` in FrameDoctor's home folder; only
local absolute paths to an existing ``.exe`` are kept or read back.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path

from framedoctor.domain.catalog import InstalledGame
from framedoctor.domain.profiles import PROFILES
from framedoctor.infrastructure.atomic_file import write_text_atomic
from framedoctor.infrastructure.file_lock import exclusive
from framedoctor.infrastructure.games.catalog import display_name, game_id_for, inspect_folder, unreal_settings
from framedoctor.infrastructure.local_paths import local_absolute
from framedoctor.infrastructure.windows.known_folders import FOLDERID_LOCAL_APPDATA, known_folder

CUSTOM_FILE = "custom_games.json"
LIST_LOCK = "custom_games.lock"
DAMAGED_FILE = "custom_games.damaged{}.json"  # where a list that cannot be read is kept for the player
MAX_CUSTOM = 50
MAX_FILE_BYTES = 256 * 1024
READ_TRIES = 4  # a list in use by another program is read again this many times before it is given up on
READ_RETRY_SECONDS = 0.1
STORE = "custom"
SHIPPING = "-win64-shipping"


class GameListError(ValueError):
    """The list of added games cannot be changed this way."""


class NotAGameError(GameListError):
    """The chosen file cannot be a game's executable."""


def _as_opened(path: Path) -> Path:
    """The path spelled the way Windows opens it: without "." and ".." parts and with the trailing dot of a
    folder name dropped (Downloads.\\x.exe opens Downloads\\x.exe). Worked out from the text alone."""
    return Path(os.path.abspath(path))


def long_form(path: Path) -> Path:
    """The path of an existing file with its 8.3 short names (SOMELO~1) spelled out in full, so one executable
    has one spelling when it is added; the path itself when Windows gives no other form."""
    import ctypes

    try:
        size = 32768
        buffer = ctypes.create_unicode_buffer(size)
        length = ctypes.windll.kernel32.GetLongPathNameW(str(path), buffer, size)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return path
    return Path(buffer.value) if 0 < length < size else path


def require_keepable(path: Path) -> None:
    """NotAGameError when the path holds a character the list file cannot keep: Windows allows an unpaired
    surrogate in a name, UTF-8 does not, so the game would be added and then be missing from the list."""
    try:
        str(path).encode("utf-8")
    except UnicodeEncodeError:
        raise NotAGameError("the chosen file or one of its folders has a name with a character that cannot be "
                            "saved; rename it and choose the file again") from None


def checked_executable(value: object) -> Path | None:
    """``value`` as a path to an existing local .exe file, spelled as Windows opens it, or None."""
    path = local_absolute(value)
    if path is None or path.suffix.lower() != ".exe":
        return None
    path = _as_opened(path)
    try:
        return path if path.is_file() and not path.is_symlink() else None
    except OSError:
        return None


def executable_problem(exe: Path) -> str:
    """Why ``exe`` is not an existing local .exe file (``checked_executable`` gave None), in the player's words."""
    path = local_absolute(str(exe))
    if path is None:
        return f"{exe.name} is not on a local drive"
    if path.suffix.lower() != ".exe":
        return f"{exe.name} is not an .exe file"
    path = _as_opened(path)
    try:
        if path.is_symlink():
            return f"{exe.name} is a link; choose the file it points to"
        if path.is_dir():
            return f"{exe.name} is a folder, not an .exe file"
        if not path.exists():
            return f"{exe.name} was not found; it may have been moved or removed"
    except OSError:
        pass
    return f"{exe.name} cannot be read"


# Folder names that say where in a game an executable sits, not which game it is.
GENERIC_FOLDERS = {"bin", "bin64", "bin32", "binaries", "win64", "win32", "x64", "x86", "release", "retail",
                   "_retail_", "game", "client", "app", "build", "shipping", "windows", "windowsnoeditor", "live"}
MAX_UP = 3
# Folders that hold many games or a person's files: never one game's folder.
SHARED_FOLDERS = {"downloads", "desktop", "documents", "windows", "system32", "syswow64", "program files",
                  "program files (x86)", "programdata", "users", "common", "steamapps", "steamlibrary", "games",
                  "xboxgames", "epic games", "gog games", "riot games", "appdata", "local", "roaming", "temp"}


def _shared(folder: Path) -> bool:
    if folder.parent == folder or not folder.name:  # a drive root
        return True
    if folder.name.rstrip(". ").lower() in SHARED_FOLDERS:  # Windows drops a trailing dot or space
        return True
    if folder.parent.name.rstrip(". ").lower() == "users":  # a person's profile, whoever's it is
        return True
    profile = os.environ.get("USERPROFILE", "")
    return bool(profile) and os.path.normcase(str(folder)) == os.path.normcase(profile.rstrip("\\/"))


def _holds_game_data(folder: Path, exe: Path) -> bool:
    """The folder is clearly the game's own: its engine data sits next to the executable."""
    try:
        return (folder / f"{exe.stem}_Data").is_dir() or any(p.suffix.lower() == ".vpk" for p in folder.iterdir())
    except OSError:
        return False


def install_root(exe: Path) -> Path:
    """The game's folder: for an Unreal build in <project>\\Binaries\\Win64, the folder above the project
    when it holds the engine, else the project folder; for anything else, the executable's folder, or the
    folder a few levels above it while the names on the way are generic ones such as bin or x64. The
    climb never reaches a drive root or a folder that holds many games or a person's files."""
    exe = _as_opened(exe)  # Downloads\x\..\setup.exe is a file of Downloads itself
    folder = exe.parent
    if folder.name.lower() == "win64" and folder.parent.name.lower() == "binaries":
        project = folder.parent.parent
        above = project.parent
        return above if (above / "Engine").is_dir() and not _shared(above) else project
    for _ in range(MAX_UP):
        if folder.name.lower() not in GENERIC_FOLDERS or _holds_game_data(folder, exe) or _shared(folder.parent):
            break
        folder = folder.parent
    if _shared(folder):
        raise NotAGameError(f"{exe.name} is not inside a folder of its own; choose the executable in the game's "
                            "own folder")
    return folder


def custom_id(exe: Path, name: str) -> str:
    """A short id that stays the same for the same executable: the game's name and a hash of the path."""
    digest = hashlib.sha1(os.path.normcase(str(exe)).encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return game_id_for(STORE, name.lower())[: 60].rstrip("-.") + "-" + digest


def profile_of_executable(exe: Path) -> str | None:
    """The profile whose game this executable is, by the name of the executable that draws its frames
    (an anti-cheat or launcher name can belong to many games, so it never decides)."""
    name = exe.name.lower()
    for game_id, profile in PROFILES.items():
        if name in {n.lower() for n in profile.capture_names}:
            return game_id
    return None


def listed_game_of(exe: Path, games: Mapping[str, InstalledGame]) -> str | None:
    """The id of a game already in the list whose own folder holds this executable."""
    target = os.path.normcase(str(exe))
    for game_id, game in games.items():
        if game.folder is not None and not _shared(Path(game.folder)):
            folder = os.path.normcase(str(game.folder)).rstrip("\\/") + os.sep
            if target.startswith(folder):
                return game_id
    return None


def id_of_path(exe: Path) -> str:
    """The id an added executable has, worked out from its path alone (also while its drive is away)."""
    exe = _as_opened(exe)
    try:
        root = install_root(exe)
    except NotAGameError:
        root = exe.parent
    return custom_id(exe, display_name(root.name, exe.stem))


def game_from_executable(exe: Path, local_app_data: Path | None | object = ...) -> InstalledGame:
    checked = checked_executable(str(exe))
    if checked is None:
        raise NotAGameError(executable_problem(exe))
    root = install_root(checked)
    found = inspect_folder(root)
    local = known_folder(FOLDERID_LOCAL_APPDATA) if local_app_data is ... else local_app_data
    unreal = None
    if isinstance(local, Path) and found.engine == "unreal":
        stem = checked.stem
        shipping = stem.lower().endswith(SHIPPING)  # Unreal names a shipping build after its project
        own = (*found.projects, stem[: -len(SHIPPING)]) if shipping else found.projects
        # Any other name (the install folder's, a starter's) counts only for a folder this game's log is in.
        others = (root.name,) if shipping else (root.name, stem)
        unreal = unreal_settings(local, own) or unreal_settings(local, others, written_by=own)
    executables = tuple(dict.fromkeys((checked, *found.main)))
    names = tuple(dict.fromkeys((checked.name, *found.names)))
    name = display_name(root.name, checked.stem)
    return InstalledGame(
        game_id=custom_id(checked, name),
        name=name, store=STORE, folder=root, engine=found.engine,
        executables=executables, process_names=names, launcher_process_names=(), unreal=unreal,
    )


def _kept(home: Path, unreadable: bool = False) -> list[Path] | None:
    """The kept list: [] when there is no file, None when the file is there but is not a list this
    version reads. A BOM, line ends and NULs after the end (an editor, a cut-off save) are allowed.
    With ``unreadable`` a file that cannot be opened (in use, no access) raises OSError instead of
    counting as damaged."""
    path = home / CUSTOM_FILE
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        if unreadable:
            raise
        return None
    try:
        data = json.loads(raw.decode("utf-8-sig").rstrip("\x00 \t\r\n"))
    except (ValueError, RecursionError):
        return None
    items = data.get("executables") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    paths = [local_absolute(i) for i in items[:MAX_CUSTOM] if isinstance(i, str)]
    return list(dict.fromkeys(p for p in paths if p is not None and p.suffix.lower() == ".exe"))


def stored_paths(home: Path | None) -> list[Path]:
    """Every executable the player added, as kept: local absolute .exe paths, also those whose drive is
    away now (they come back when it does). A missing or damaged file means none."""
    return (_kept(home) or []) if home is not None else []


def list_lock(home: Path) -> AbstractContextManager[None]:
    """Held while the list changes, so two windows adding or removing at once both keep their entry."""
    return exclusive(home / LIST_LOCK, "the list of added games")


def paths_for_change(home: Path) -> list[Path]:
    """The kept list read again right before a change, under ``list_lock``. A file that is there but
    cannot be read is first kept aside under another name, so the new list never writes over entries
    the player can still recover from it. A file that cannot be opened (another program has it) is a
    healthy list, not a damaged one: it is read again a few times, then the change is refused."""
    if (home / CUSTOM_FILE).is_dir():  # reading it again never helps, and nothing else has it open
        raise GameListError(f"{CUSTOM_FILE} in FrameDoctor's folder is a folder, not the list of added games; "
                            "move it away and add the game again. Nothing was changed.")
    for attempt in range(READ_TRIES):
        try:
            found = _kept(home, unreadable=True)
            break
        except OSError as exc:
            if attempt == READ_TRIES - 1:
                raise GameListError("the list of added games cannot be opened right now (another program may be "
                                    f"using it); nothing was changed: {type(exc).__name__}") from None
            time.sleep(READ_RETRY_SECONDS)
    if found is not None:
        return found
    for number in range(1, 100):
        aside = home / DAMAGED_FILE.format("" if number == 1 else f"-{number}")
        try:
            (home / CUSTOM_FILE).rename(aside)  # never replaces a file kept aside before
        except FileExistsError:
            continue
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise GameListError(f"the list of added games cannot be read and could not be kept aside: {exc}") from exc
        return []
    raise GameListError(f"the list of added games cannot be read; move {CUSTOM_FILE} out of the home folder")


def load_paths(home: Path | None) -> list[Path]:
    """The executables the player added that are on disk now."""
    return [p for p in stored_paths(home) if checked_executable(str(p)) is not None]


def is_gone(path: Path) -> bool:
    """The executable's file is missing while its drive is there: the game was uninstalled. An entry whose drive
    is away is not gone (it comes back with the drive)."""
    try:
        return bool(path.drive) and Path(path.drive + "\\").exists() and not path.exists()
    except OSError:
        return False


def save_paths(home: Path, paths: Iterable[Path]) -> None:
    unique = list(dict.fromkeys(str(p) for p in paths))
    if len(unique) > MAX_CUSTOM:
        raise GameListError(f"the list of added games is full ({MAX_CUSTOM}); remove one first")
    write_text_atomic(home / CUSTOM_FILE, json.dumps({"executables": unique}, ensure_ascii=False, indent=2) + "\n")


def custom_games(home: Path | None, local_app_data: Path | None | object = ...) -> dict[str, InstalledGame]:
    games: dict[str, InstalledGame] = {}
    for exe in load_paths(home):
        try:
            game = game_from_executable(exe, local_app_data)
        except (NotAGameError, OSError):
            continue
        games.setdefault(game.game_id, game)
    return games

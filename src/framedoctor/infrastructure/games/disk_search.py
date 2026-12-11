"""Look for games on this PC's own drives that no store lists (read-only, nothing is started).

Only the usual places are searched, a few folders deep: the root of every fixed drive, both Program
Files folders, and the Desktop and Downloads folders. Network, removable and optical drives are never
touched. A folder is a game when its engine leaves an unmistakable mark next to the executable:

- Unity: ``UnityPlayer.dll`` and ``<name>.exe`` with ``<name>_Data``;
- Unreal Engine: an ``Engine`` folder and a project folder with ``Content\\Paks``;
- Godot: ``<name>.pck`` next to ``<name>.exe``;
- GameMaker: ``data.win`` next to an executable;
- Source: ``*_dir.vpk`` packages in a content folder next to the launcher (or next to it).

Folders of games already in the list, system folders and hidden folders are skipped, a game's own
folder is not searched further, and the search stops at a folder limit, a time limit, or when asked.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from framedoctor.infrastructure.games.catalog import HELPER, display_name
from framedoctor.infrastructure.local_paths import local_absolute

DRIVE_FIXED = 3
MAX_FOLDERS = 40_000
TIME_LIMIT_S = 90.0
SKIP = {"windows", "windows.old", "programdata", "users", "$recycle.bin", "system volume information", "recovery",
        "perflogs", "intel", "amd", "nvidia", "drivers", "msocache", "$windows.~bt", "$windows.~ws", "$sysreset",
        "onedrivetemp", "node_modules", ".git", "__pycache__", "appdata", "windowsapps", "windows defender",
        "windows kits", "microsoft", "microsoft office", "common files", "internet explorer", "dotnet",
        "windowspowershell", "reference assemblies", "installshield installation information", "package cache"}


@dataclass(frozen=True, slots=True)
class FoundOnDisk:
    name: str
    engine: str
    exe: Path
    folder: Path


@dataclass(frozen=True, slots=True)
class SearchResult:
    games: tuple[FoundOnDisk, ...]
    folders: int  # folders looked at
    complete: bool  # False when a limit or a stop request ended the search early


def fixed_drives() -> list[Path]:
    """The roots of the PC's own fixed drives."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return []
    mask = kernel32.GetLogicalDrives()
    roots = []
    for index in range(26):
        if mask & (1 << index):
            root = f"{chr(ord('A') + index)}:\\"
            if kernel32.GetDriveTypeW(root) == DRIVE_FIXED:
                roots.append(Path(root))
    return roots


def default_places() -> list[tuple[Path, int]]:
    """(folder, how many levels below it are searched)."""
    places: list[tuple[Path, int]] = [(drive, 3) for drive in fixed_drives()]
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        folder = local_absolute(os.environ.get(variable, ""))
        if folder is not None:
            places.append((folder, 2))
    profile = local_absolute(os.environ.get("USERPROFILE", ""))
    if profile is not None:
        places += [(profile / "Desktop", 2), (profile / "Downloads", 2)]
    return [(p, depth) for p, depth in places if p.is_dir()]


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return list(it)
    except OSError:
        return []


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        if not entry.is_dir(follow_symlinks=False) or entry.is_junction():
            return False
        attributes = entry.stat(follow_symlinks=False).st_file_attributes
        return not attributes & 0x2 and not attributes & 0x4  # not hidden, not system
    except (OSError, AttributeError):
        return False


def _is_link(path: Path) -> bool:
    try:
        return path.is_symlink() or path.is_junction()
    except OSError:
        return True


def _exe(folder: Path, names: dict[str, os.DirEntry[str]], stem: str) -> Path | None:
    entry = names.get(f"{stem.lower()}.exe")
    return Path(entry.path) if entry is not None else None


def recognise(folder: Path) -> FoundOnDisk | None:
    """The game in ``folder``, when its engine's mark is there."""
    entries = _entries(folder)
    names = {e.name.lower(): e for e in entries}
    exes = [Path(e.path) for e in entries if e.name.lower().endswith(".exe") and not HELPER.fullmatch(e.name[:-4])]
    name = display_name(folder.name, folder.name)
    if "unityplayer.dll" in names:
        for exe in exes:
            data = names.get(f"{exe.stem.lower()}_data")
            if data is not None and data.is_dir():
                return FoundOnDisk(name, "unity", exe, folder)
    if "engine" in names and names["engine"].is_dir():
        for entry in entries:
            if _is_dir(entry) and entry.name.lower() != "engine" and (Path(entry.path) / "Content" / "Paks").is_dir():
                binaries = Path(entry.path) / "Binaries" / "Win64"
                shipping = sorted(p for p in (binaries.glob("*.exe") if binaries.is_dir() else [])
                                  if not HELPER.fullmatch(p.stem))
                exe = _exe(folder, names, entry.name) or (shipping[0] if shipping else (exes[0] if exes else None))
                if exe is not None:
                    return FoundOnDisk(name, "unreal", exe, folder)
    for exe in exes:
        if f"{exe.stem.lower()}.pck" in names:
            return FoundOnDisk(name, "godot", exe, folder)
    if "data.win" in names and exes:
        return FoundOnDisk(name, "gamemaker", exes[0], folder)
    if exes:
        # Source keeps its packages ("pak01_dir.vpk") in a content folder next to the launcher (hl2\, csgo\...).
        content = [e for e in entries if _is_dir(e)][:60]
        for entry in content:
            if any(f.name.lower().endswith("_dir.vpk") for f in _entries(Path(entry.path))[:400]):
                match = next((e for e in exes if e.stem.lower() == entry.name.lower()), exes[0])
                return FoundOnDisk(name, "source", match, folder)
        if any(n.endswith("_dir.vpk") for n in names):
            return FoundOnDisk(name, "source", exes[0], folder)
    return None


def _inside(folder: Path, known: list[str]) -> bool:
    text = os.path.normcase(str(folder)).rstrip("\\/") + os.sep
    return any(text.startswith(k) for k in known)


def search(places: Iterable[tuple[Path, int]] | None = None, known_folders: Iterable[Path] = (),
           stop: threading.Event | None = None, time_limit_s: float = TIME_LIMIT_S,
           max_folders: int = MAX_FOLDERS, clock: Callable[[], float] = time.monotonic) -> SearchResult:
    """Games found in ``places`` outside ``known_folders`` (the games already in the list)."""
    known = [os.path.normcase(str(k)).rstrip("\\/") + os.sep for k in known_folders]
    deadline = clock() + time_limit_s
    found: dict[str, FoundOnDisk] = {}
    seen: set[str] = set()
    folders = 0
    complete = True
    # A place that is itself a link or junction (a moved Downloads folder, say) is not followed, as no
    # folder further down is: the folder it points to is searched under its own name, if at all.
    queue: list[tuple[Path, int]] = [(p, depth) for p, depth in (default_places() if places is None else places)
                                     if not _is_link(p)]
    while queue:
        if (stop is not None and stop.is_set()) or clock() > deadline or folders >= max_folders:
            complete = False
            break
        folder, depth = queue.pop(0)
        key = os.path.normcase(str(folder))
        if key in seen or _inside(folder, known):
            continue
        seen.add(key)
        folders += 1
        game = recognise(folder)
        if game is not None:
            found.setdefault(os.path.normcase(str(game.exe)), game)
            continue  # a game's own folder is not searched further
        if depth > 0:
            queue += [(Path(e.path), depth - 1) for e in _entries(folder)
                      if _is_dir(e) and e.name.lower() not in SKIP and not e.name.startswith(".")]
    games = sorted(found.values(), key=lambda g: (g.name.casefold(), str(g.exe)))
    return SearchResult(tuple(games), folders, complete)

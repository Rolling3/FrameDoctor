"""Games found on this PC, whatever store installed them.

A game FrameDoctor knows by name has its own profile (``profile_id``). Any
other game gets what can be done safely without knowing it:

- an Unreal Engine game whose ``GameUserSettings.ini`` is found gets the
  engine's standard quality levels (``sg.*``) and V-Sync, the keys every Unreal
  game shares;
- a game whose own settings files were found in the user's folders (Saved Games,
  Documents, AppData) can have the plain true/false and number settings in them
  changed by hand, and a few effects are suggested by their names;
- every other game gets the system checks and frame-time capture, and no write.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import PurePath


class Support(Enum):
    PROFILE = "profile"  # a profile written for this game
    UNREAL = "unreal"  # the engine's shared quality settings
    FILES = "files"  # settings found in the game's own files, changed by hand
    CHECKS = "checks"  # system checks and capture only


# Why a found settings file is shown but never written.
INSTALL_FOLDER = "install_folder"  # it is in the game's install folder
ACCOUNT_FOLDER = "account_folder"  # it is in a folder per account or player: which one the game reads is not known
AMBIGUOUS = "ambiguous"  # the same file is in more than one folder: which one the game reads is not known
# The registry key is named by more than one game, or the game names more than one: which one it reads is not known.
AMBIGUOUS_KEY = "ambiguous_key"
# The registry key's product is not the game's name, nor its folder's or program's: it may be another program's key.
FOREIGN_KEY = "foreign_key"
ANTI_CHEAT_FOUND = "anti_cheat"  # the game has an anti-cheat, whose rules about its settings were not checked


@dataclass(frozen=True, slots=True)
class UnrealSettings:
    """Where an Unreal Engine game keeps its user settings, and which shared keys the file has."""

    relative: str  # below Local AppData, e.g. "Wardogs\\Saved\\Config\\WindowsClient\\GameUserSettings.ini"
    keys: frozenset[str]  # "<section>/<key>" names present in the file, in the file's own spelling
    other_files: int = 0  # more GameUserSettings.ini files for other platforms (the newest is used)


@dataclass(frozen=True, slots=True)
class FoundSettingsFile:
    """A settings file of the game, found in the user's folders or in its install folder."""

    file_id: str  # "found-<format>-<10 hex digits>", from where the file is
    # known-folder id, or "unity_prefs" for a Unity game's registry key; None: in the install folder (``relative``
    # is below it)
    base: str | None
    relative: str
    format: str  # "ini", "cfg" or "json"; "reg" for a registry key
    read_only: str | None = None  # why it is never written (INSTALL_FOLDER ...); None: it may be written
    label: str = ""  # where it is, with the user folder replaced, for display

    @property
    def writable(self) -> bool:
        return self.read_only is None and self.base is not None


@dataclass(frozen=True, slots=True)
class InstalledGame:
    game_id: str  # stable: store and the store's id, e.g. "steam-1867240"
    name: str
    store: str  # steam, epic, gog, ea, ubisoft, riot, battlenet, xbox
    folder: PurePath | None
    engine: str = "other"  # unreal, unity, source, other
    executables: tuple[PurePath, ...] = ()  # the game's own executables, for checks and capture
    process_names: tuple[str, ...] = ()  # names that mean the game is running
    launcher_process_names: tuple[str, ...] = ()
    unreal: UnrealSettings | None = None
    profile_id: str | None = None  # a profile written for this game
    store_id: str = ""  # the store's own id for the game (a Steam app id), "" for a game the player added
    settings_files: tuple[FoundSettingsFile, ...] = ()  # the game's own settings files found on this PC
    anti_cheat: str = ""  # anti-cheat found in the install folder ("EasyAntiCheat", "BattlEye"); "" when none

    @property
    def support(self) -> Support:
        if self.profile_id is not None:
            return Support.PROFILE
        # Writing needs a way to tell that the game is running: without its process names, no write.
        named = any(name.strip() for name in self.process_names)  # a blank name never matches a process
        if self.unreal is not None and bool(self.unreal.keys) and named:
            return Support.UNREAL
        # Its own executables, not only helpers, so the closed-game check looks for the game itself.
        if named and self.executables and any(f.writable for f in self.settings_files):
            return Support.FILES
        return Support.CHECKS

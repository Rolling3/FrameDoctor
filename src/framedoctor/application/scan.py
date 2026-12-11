"""Use case: read-only scan of a game's settings files and the system.

Nothing is written to any game or system file. The result lists current
values next to the profile's recommendations and the system checks; writes
belong to a separate, explicitly approved step.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from framedoctor.domain.profiles import GameProfile, SettingComparison, compare_settings, proposed_changes
from framedoctor.domain.profiles.generic import with_name_suggestions
from framedoctor.domain.system import SystemCheck, SystemFacts, evaluate_system


class ReadNote(str):
    """A note about reading a game's settings: its text in English (the scan command and the saved scan show it
    as it is), plus a code and values a window in another language says it by. A plain ``str`` note has no code."""

    code: str
    values: dict[str, str]

    def __new__(cls, text: str, code: str, **values: str) -> ReadNote:
        note = super().__new__(cls, text)
        note.code = code
        note.values = dict(values)
        return note


# Codes of the notes CatalogSettingsReader writes.
NOTE_NO_SETTINGS = "no_settings"  # nothing FrameDoctor changes for this game: the summary already says so
NOTE_NO_LOCAL_APP_DATA = "no_local_app_data"
NOTE_OTHER_PLATFORMS = "other_platforms"
NOTE_NO_EXECUTABLE = "no_executable"


@dataclass(frozen=True, slots=True)
class FoundFile:
    file_id: str
    path: Path | None  # full path, used only on this machine
    label: str  # path shown to the user, with the user folder replaced
    exists: bool
    values: Mapping[str, str] | None = None  # None: not found or not readable
    size: int | None = None
    modified: datetime | None = None
    read_only: bool | None = None
    error: str | None = None
    notes: tuple[str, ...] = ()
    repeated: frozenset[str] = frozenset()  # names (lower case) the file holds more than once
    floats: frozenset[str] = frozenset()  # names (lower case) the game keeps as 32-bit floats (a Unity game's)


@dataclass(frozen=True, slots=True)
class GameFiles:
    files: tuple[FoundFile, ...]
    executables: tuple[Path, ...] = ()
    running: tuple[str, ...] = ()  # game or launcher processes running now
    notes: tuple[str, ...] = field(default=())


class GameSettingsReader(Protocol):
    def read(self, profile: GameProfile) -> GameFiles: ...


class SystemFactsReader(Protocol):
    def read(self, game_executables: tuple[Path, ...]) -> SystemFacts: ...


@dataclass(frozen=True, slots=True)
class ScanReport:
    # The profile the comparisons were made with: for a game without a profile of its own, the one given plus
    # the effects its files' setting names suggest. Plans and changes are built and checked with this one.
    profile: GameProfile
    game: GameFiles
    comparisons: tuple[SettingComparison, ...]
    proposed: tuple[SettingComparison, ...]
    checks: tuple[SystemCheck, ...]


def scan_game(profile: GameProfile, settings: GameSettingsReader, system: SystemFactsReader) -> ScanReport:
    game = settings.read(profile)
    values = {f.file_id: f.values for f in game.files if f.values is not None}
    profile = with_name_suggestions(profile, values, {f.file_id: f.repeated for f in game.files})
    comparisons = tuple(compare_settings(profile, values))
    facts = system.read(game.executables)
    paths = {f.file_id: str(f.path) for f in game.files if f.exists and f.path is not None}
    return ScanReport(
        profile=profile,
        game=game,
        comparisons=comparisons,
        proposed=tuple(proposed_changes(comparisons)),
        checks=tuple(evaluate_system(facts, paths)),
    )

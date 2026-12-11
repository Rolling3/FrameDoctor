"""Game settings profiles: which keys matter, what value is recommended, and
which values are acceptable to write."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum


class Impact(Enum):
    CPU = "cpu"
    GPU = "gpu"
    VRAM = "vram"
    LATENCY = "latency"
    PACING = "pacing"


@dataclass(frozen=True, slots=True)
class ValueRange:
    """Values a key may hold: an explicit list, or numeric bounds (inclusive)."""

    allowed: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None

    def accepts(self, value: str) -> bool:
        text = value.strip(_TRIM)
        if self.allowed:
            return any(_same(text, a) for a in self.allowed)
        number = _as_number(text)
        if number is None:
            return False
        if self.minimum is not None and number < self.minimum:
            return False
        return not (self.maximum is not None and number > self.maximum)


# A game's parser splits on ASCII blanks only; str.strip() would also drop
# no-break spaces and other Unicode separators, so values that differ for the
# game would compare equal.
_TRIM = " \t\r\n"

# What a game's own parser reads as a number: ASCII digits only.
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


def _as_number(text: str) -> Decimal | None:
    text = text.strip(_TRIM)
    if not _NUMBER.fullmatch(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        # The exponent is beyond Decimal's range. A zero mantissa is still zero;
        # any other such number is too large or small to compare, so it is text.
        mantissa = re.split("[eE]", text, maxsplit=1)[0]
        return Decimal(0) if not mantissa.strip("+-.0") else None


def _same(a: str, b: str) -> bool:
    """Equal as numbers ("0.600000" == "0.6") or, for text, equal after trimming."""
    x, y = _as_number(a), _as_number(b)
    if x is not None and y is not None:
        return x == y
    return a.strip(_TRIM) == b.strip(_TRIM)


@dataclass(frozen=True, slots=True)
class ProfileFile:
    file_id: str
    description: str
    format: str  # "keyvalues", "cfg", "ini", "json", "launch_options"
    game_writes_it: bool  # the game itself rewrites this file
    # Where FrameDoctor may write it: a known-folder id ("saved_games") and a path
    # below it. None means the file is never written (for example launcher files).
    # The file name may hold STEAM_ID64 once: the file of the Steam account that
    # signed in last.
    base: str | None = None
    relative: str | None = None
    # Why a file that is shown is never written (a found file in the install folder, say); None otherwise.
    read_only: str | None = None

    @property
    def writable(self) -> bool:
        return (self.base is not None and self.relative is not None and self.format in WRITABLE_FORMATS
                and self.read_only is None)


# "reg" is a Unity game's own registry values, carried as bytes the way a file is.
WRITABLE_FORMATS = frozenset({"keyvalues", "cfg", "ini", "json", "cst", "codtxt", "reg"})
# Stands for the 17-digit SteamID64 in a ProfileFile.relative file name.
STEAM_ID64 = "{steam_id64}"
# Stand for a whole folder name in ProfileFile.relative: the signed-in Ubisoft profile (a UUID), and the
# signed-in Riot account with its region ("<uuid>-eu").
UBISOFT_PROFILE = "{ubisoft_profile}"
RIOT_ACCOUNT = "{riot_account}"
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ACCOUNT_FORMS: dict[str, re.Pattern[str]] = {
    STEAM_ID64: re.compile(r"[0-9]{17}", re.ASCII),
    UBISOFT_PROFILE: re.compile(_UUID, re.ASCII),
    RIOT_ACCOUNT: re.compile(_UUID + r"-[a-z]{2,6}", re.ASCII),
}


def account_placeholder(relative: str) -> str | None:
    """The account placeholder in a relative path, when it holds exactly one; None otherwise."""
    found = [p for p in ACCOUNT_FORMS if p in relative]
    return found[0] if len(found) == 1 and relative.count(found[0]) == 1 else None


def with_account(relative: str, account: str) -> str | None:
    """``relative`` with its placeholder replaced by ``account``, when the account has that placeholder's form."""
    placeholder = account_placeholder(relative)
    if placeholder is None or not ACCOUNT_FORMS[placeholder].fullmatch(account):
        return None
    return relative.replace(placeholder, account)


@dataclass(frozen=True, slots=True)
class Recommendation:
    file: str
    key: str
    recommended: str
    menu_label: str  # how the in-game menu names this choice
    impact: tuple[Impact, ...]
    reason_ar: str
    allowed: ValueRange
    menu_producible: bool = True  # the in-game menu can produce this value
    mapping_verified: bool = False  # file value <-> menu label confirmed on a real install
    # Values lighter than the recommendation: they already do what it is for, so they
    # count as a match and are never raised to it.
    lighter: ValueRange | None = None
    # The value the game uses when the key is not in the file. Some games leave
    # out every option that is off or zero, so a missing key is that value, and a
    # change to another value adds the key (JSON files only).
    absent: str | None = None
    reason_en: str = ""
    # Where the row comes from: PROFILE (written for the game or its engine), BY_NAME (an effect the setting's
    # name tells, in a game without a profile) or BY_HAND (a value the player typed for that one setting).
    origin: str = "profile"


# Recommendation.origin
PROFILE = "profile"
BY_NAME = "name"
BY_HAND = "hand"

# The only values FrameDoctor writes into a settings file: plain ASCII letters, digits, ".", "+" and "-",
# so no quoting or escaping of the file can be broken by a new value.
PLAIN_VALUE = re.compile(r"[A-Za-z0-9.+-]{1,64}", re.ASCII)


@dataclass(frozen=True, slots=True)
class GameProfile:
    game_id: str
    name: str
    process_names: tuple[str, ...]
    launcher_process_names: tuple[str, ...]
    anti_cheat: str
    warning_ar: str
    files: tuple[ProfileFile, ...]
    recommendations: tuple[Recommendation, ...]
    # Executables that draw the game's frames, for "capture --game" (not the anti-cheat or launcher).
    capture_names: tuple[str, ...] = ()
    warning_en: str = ""
    # Set for a game without a profile of its own, to the mode's id: the player may change the plain settings
    # of its found files by hand, and setting names suggest values for that mode when the files are read.
    catalog_mode: str | None = None
    # Why no value of this game may be typed by hand or suggested by name (a reason id of profiles.generic), even
    # in a file the profile writes; None when they may. The profile's own recommendations are not affected.
    hand_edits_refused: str | None = None


class CompareStatus(Enum):
    MATCHES = "matches"
    DIFFERS = "differs"  # a proposed change
    MISSING = "missing"  # the file exists but does not have the key
    FILE_NOT_FOUND = "file_not_found"
    UNEXPECTED_VALUE = "unexpected_value"  # outside the range this profile knows


@dataclass(frozen=True, slots=True)
class SettingComparison:
    recommendation: Recommendation
    current: str | None
    status: CompareStatus
    # The key is not in the file and ``current`` is the value the game uses then
    # (``Recommendation.absent``); a change adds the key.
    from_default: bool = False


def compare_settings(
    profile: GameProfile, values_by_file: Mapping[str, Mapping[str, str]]
) -> list[SettingComparison]:
    """``values_by_file`` holds only the files that were found."""
    result = []
    for rec in profile.recommendations:
        values = values_by_file.get(rec.file)
        if values is None:
            result.append(SettingComparison(rec, None, CompareStatus.FILE_NOT_FOUND))
            continue
        current = _lookup(values, rec.key)
        from_default = current is None and rec.absent is not None
        if from_default:
            current = rec.absent
        if current is None:
            status = CompareStatus.MISSING
        elif _same(current, rec.recommended) or (rec.lighter is not None and rec.lighter.accepts(current)):
            status = CompareStatus.MATCHES
        elif not rec.allowed.accepts(current):
            status = CompareStatus.UNEXPECTED_VALUE
        else:
            status = CompareStatus.DIFFERS
        result.append(SettingComparison(rec, current, status, from_default))
    return result


def kept_as_chosen(comparison: SettingComparison) -> bool:
    """A match only because the player's own value is lighter than the recommendation (a resolution scale under
    100%): the value is left as the player chose it, not set to the recommendation."""
    rec = comparison.recommendation
    return (comparison.status is CompareStatus.MATCHES and comparison.current is not None
            and rec.lighter is not None and not _same(comparison.current, rec.recommended))


def _lookup(values: Mapping[str, str], key: str) -> str | None:
    """The value of the last spelling of ``key`` in file order, ignoring letter
    case, as the game and the editor read a key that appears twice."""
    lowered = key.lower()
    found = None
    for name, value in values.items():
        if name.lower() == lowered:
            found = value
    return found


def proposed_changes(comparisons: Sequence[SettingComparison]) -> list[SettingComparison]:
    return [c for c in comparisons if c.status is CompareStatus.DIFFERS and c.recommendation.menu_producible]


# Public names for other layers.
same_value = _same
lookup_value = _lookup

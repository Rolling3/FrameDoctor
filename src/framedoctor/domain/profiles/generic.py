"""Settings of a game without a profile of its own, read from the game's own files.

FrameDoctor does not know what such a game's settings mean, so it offers two
things, both limited to values that are already plain:

- a setting may be changed by hand when its value is a true/false word or a
  plain number, its name appears once in its file, and the file is one
  FrameDoctor may write; the new value keeps the kind of the old one (a
  true/false word in the file's own letter case, or a number);
- a few effects are recognised by the setting's exact name (motion blur, depth
  of field, film grain, chromatic aberration, vignette, lens flare, V-Sync), and
  the value that turns them off is suggested. The name is all that is known:
  what the game makes of the value was not checked.

Values that look like an account, a device or a secret are never shown or
changed.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import replace
from itertools import accumulate

from framedoctor.domain.catalog import (
    ACCOUNT_FOLDER,
    AMBIGUOUS,
    AMBIGUOUS_KEY,
    ANTI_CHEAT_FOUND,
    FOREIGN_KEY,
    INSTALL_FOLDER,
    InstalledGame,
)
from framedoctor.domain.profiles.model import (
    BY_NAME,
    PLAIN_VALUE,
    GameProfile,
    Impact,
    ProfileFile,
    Recommendation,
    ValueRange,
    same_value,
)
from framedoctor.domain.profiles.tuning import Mode

FOUND_FORMATS = ("ini", "cfg", "json")
# Known folders a found file may be written in: the user's own folders, never an install folder.
USER_BASES = frozenset({"saved_games", "documents", "local_app_data", "local_app_data_low", "roaming_app_data"})
BASE_LABELS = {
    "saved_games": "%USERPROFILE%\\Saved Games",
    "documents": "%USERPROFILE%\\Documents",
    "local_app_data": "%LOCALAPPDATA%",
    "local_app_data_low": "%USERPROFILE%\\AppData\\LocalLow",
    "roaming_app_data": "%APPDATA%",
}
FOUND_SUFFIXES = (".ini", ".cfg", ".local", ".json", ".txt", ".config")
# A Unity game's PlayerPrefs: the values of its own key below HKEY_CURRENT_USER\Software, named
# "<company>\<product>" as the game's app.info names them, and read, written and logged the way a found file is.
PREFS_BASE = "unity_prefs"
PREFS_FORMAT = "reg"
PREFS_LABEL = "HKCU\\Software"
# Places a found file or key may be written in.
FOUND_BASES = USER_BASES | {PREFS_BASE}
_FILE_ID = re.compile(r"found-(ini|cfg|json|reg)-[0-9a-f]{10}", re.ASCII)

# Value kinds a setting may be changed by hand from.
BOOL = "bool"
NUMBER = "number"
TRUE_FALSE = ("true", "false")
_NUMBER = re.compile(r"-?[0-9]{1,18}(?:\.[0-9]{1,9})?", re.ASCII)
_JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,9})?", re.ASCII)

# Why a setting cannot be changed by hand (presentation texts are keyed by these).
NOT_CATALOG = "has_profile"  # the game has a profile of its own, whose rules decide what is written
NOT_WRITABLE = "never_written"  # the file is never written (a launcher file)
REPEATED = "repeated"  # the name appears more than once in the file
HIDDEN = "hidden"  # the value looks like an account, a device or a secret
NOT_PLAIN = "not_plain"  # the value is not a true/false word or a plain number
# The game's own program is not known, so there is no way to tell that it is closed: nothing is written.
NO_PROCESS = "no_process"
# The game has an anti-cheat: only the values its menu writes are changed, never one typed by hand or guessed by name.
HAND_ANTI_CHEAT = "anti_cheat_hand"
# Why a typed value is refused.
NEED_TRUE_FALSE = "need_true_false"
NEED_NUMBER = "need_number"
# A whole number stays whole and a value that is not negative stays so: a game reading an integer may fail on "2.5".
NEED_WHOLE = "need_whole_number"
NEED_NOT_NEGATIVE = "need_not_negative"
# A typed number has fewer digits before the point than a value shown as "(hidden)" (_LONG_NUMBER): it stays within
# what a game reading a 32-bit integer can hold, and stays visible after it is written.
NEED_SMALLER = "need_smaller"
# A decimal number a Unity game keeps as a 32-bit float holds about 7 significant digits: one typed with more would
# read back as another number.
NEED_FEWER_DIGITS = "need_fewer_digits"
SAME = "same"
READ_ONLY_REASONS = (INSTALL_FOLDER, ACCOUNT_FOLDER, AMBIGUOUS, AMBIGUOUS_KEY, FOREIGN_KEY, ANTI_CHEAT_FOUND)
_FLOAT_PLACES = 9  # most places a decimal number of a Unity game is shown with

# Parts of a setting's name that mean its value identifies someone or something, or is a secret.
_HIDDEN_NAMES = ("password", "passwd", "token", "secret", "auth", "session", "cookie", "email", "steamid", "hwid",
                 "serial", "license", "licence", "apikey", "accountid", "userid", "playerid", "profileid",
                 "deviceid", "machineid", "guid", "uuid", "ipaddress")
_LONG_NUMBER = 9  # digits before the point: an id rather than a setting


def squash(text: str) -> str:
    """Letters and digits only, compatibility forms folded and letter case ignored: "r_motionBlur" ->
    "rmotionblur", "HELLDIVERS™ 2" -> "helldivers2" (symbols go first, so ™ does not become "TM")."""
    kept = "".join(ch for ch in text if not unicodedata.category(ch).startswith("S"))
    return "".join(ch for ch in unicodedata.normalize("NFKC", kept).casefold() if ch.isalnum())


def found_file_id(fmt: str, base: str | None, relative: str) -> str:
    """A found file's id: its format and a digest of where it is."""
    digest = hashlib.sha256(f"{base or 'install'}|{relative.casefold()}".encode()).hexdigest()[:10]
    return f"found-{fmt}-{digest}"


def found_profile_files(game: InstalledGame, skip: tuple[str, str] | None = None,
                        writable: bool = True) -> tuple[ProfileFile, ...]:
    """The game's found files as profile files: the writable ones with their place, the others shown only.
    ``skip`` (base, relative) is a file the profile already has (the Unreal settings file); ``writable`` False
    shows every file only (the game's own program is not known, so it cannot be checked to be closed)."""
    files = []
    for found in game.settings_files:
        if skip is not None and (found.base, found.relative.casefold()) == (skip[0], skip[1].casefold()):
            continue
        if found.writable and not writable:
            files.append(ProfileFile(found.file_id, found.label, found.format, True, read_only=NO_PROCESS))
        elif found.writable:
            files.append(ProfileFile(found.file_id, found.label, found.format, True, base=found.base,
                                     relative=found.relative))
        else:
            files.append(ProfileFile(found.file_id, found.label, found.format, True,
                                     read_only=found.read_only or NOT_WRITABLE))
    return tuple(files)


def value_kind(value: str | None) -> str | None:
    """BOOL for a true/false word in any letter case, NUMBER for a plain number; None for anything else."""
    if value is None or not value.isascii():
        return None
    if value.lower() in TRUE_FALSE:
        return BOOL
    return NUMBER if _NUMBER.fullmatch(value) else None


# A run of letters and digits that reads as a random id rather than as words. A Firebase or other base62 id
# ("Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G") is cut by letter case and digits into short pieces; a base36 id in one letter
# case ("k7x2q9m4t1v8b3n6z5r0wj") has digits all through it. A hex id or a long number is caught by the callers' own
# patterns. Some ids still pass (a short one with few digits), and a name made of short pieces and many digits is
# taken for one: it is then hidden, which never lets anything be written.
_ID_RUN = re.compile(r"[A-Za-z0-9]{16,}", re.ASCII)
_PIECES = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", re.ASCII)
_DIGIT_RUNS = re.compile(r"[0-9]+", re.ASCII)
_ID_PIECES = 6  # pieces in a random id, at least
_ID_PIECE = 2.5  # letters or digits per piece of a random id, at most on average; a name's words are longer
_ID36_LENGTH = 20  # a base36 id: at least this long, with at least _ID36_DIGITS digits in _ID36_RUNS places
_ID36_DIGITS = 4
_ID36_RUNS = 3
_ID36_SHARE = 0.15  # and at least this share of digits


def random_ids(text: str) -> list[str]:
    """The runs of ``text`` that read as a random account id rather than as words: "Xq7KpT2mWzR9bLc4NvH8sJd3Fy5G"
    and "k7x2q9m4t1v8b3n6z5r0wj" are; "ScreenmanagerResolutionWidth" and "Quality0Level1Shadow2" are not."""
    found = []
    for run in _ID_RUN.findall(text):
        pieces = _PIECES.findall(run)
        digits = sum(ch.isdigit() for ch in run)
        short_pieces = digits > 0 and len(pieces) >= _ID_PIECES and len(run) / len(pieces) <= _ID_PIECE
        digits_through = (len(run) >= _ID36_LENGTH and digits >= _ID36_DIGITS
                          and len(_DIGIT_RUNS.findall(run)) >= _ID36_RUNS and digits / len(run) >= _ID36_SHARE)
        if short_pieces or digits_through:
            found.append(run)
    return found


def hidden(key: str, value: str | None) -> bool:
    """The value looks like an account, a device or a secret: it is not shown or changed."""
    if _names_a_secret(key):
        return True
    if value is None:
        return False
    whole = value.strip().lstrip("+-").split(".", 1)[0]
    return whole.isascii() and whole.isdigit() and len(whole) >= _LONG_NUMBER


_ACROSS = 2  # letters a hidden name spelled across a "/" takes from each part, at least


def _names_a_secret(key: str) -> bool:
    """A hidden name inside one part of the key ("Section/Key"), or across parts when it takes at least two letters
    of each ("LocalUser/Id" is a user id); not one that ends a part with a single letter ("AudioMenu/uID7" holds no
    "uuid"). In doubt the value is hidden: a setting that is not shown only cannot be changed by hand."""
    parts = [squash(part) for part in key.split("/")]
    joined = "".join(parts)
    ends = list(accumulate(len(part) for part in parts))
    spans = list(zip([0, *ends[:-1]], ends))
    for name in _HIDDEN_NAMES:
        at = joined.find(name)
        while at != -1:
            end = at + len(name)
            taken = [min(end, stop) - max(at, start) for start, stop in spans if min(end, stop) > max(at, start)]
            if len(taken) == 1 or min(taken) >= _ACROSS:
                return True
            at = joined.find(name, at + 1)
    return False


def _spelled(word: str, like: str) -> str:
    """``word`` (true or false) in the letter case of ``like``, as the file writes it."""
    if like.isupper():
        return word.upper()
    if like[:1].isupper():
        return word.capitalize()
    return word.lower()


def edit_problem(profile: GameProfile, file_id: str, key: str, current: str | None,
                 repeated: Collection[str] = ()) -> str | None:
    """Why this setting cannot be changed by hand; None when it can."""
    if profile.catalog_mode is None:
        return NOT_CATALOG
    if not any(name.strip() for name in profile.process_names):
        return NO_PROCESS
    file = next((f for f in profile.files if f.file_id == file_id), None)
    if file is None or not file.writable:
        return (file.read_only if file is not None else None) or NOT_WRITABLE
    if profile.hand_edits_refused is not None:
        return profile.hand_edits_refused
    if key.lower() in {k.lower() for k in repeated}:
        return REPEATED
    if hidden(key, current):
        return HIDDEN
    return None if value_kind(current) is not None else NOT_PLAIN


def float32(number: float) -> float:
    """``number`` as a 32-bit float holds it (OverflowError past its range)."""
    return float(struct.unpack("<f", struct.pack("<f", number))[0])


def float32_kept(text: str) -> str | None:
    """How a game that keeps the number ``text`` as a 32-bit float shows it again ("0.8" for "0.800"), or None when
    the float gives back another number: more digits than it holds, or past its range."""
    try:
        number = float32(float(text))
    except (OverflowError, ValueError):
        return None
    kept = float32_text(number)
    return kept if kept is not None and float(kept) == float(text) else None


def float32_text(number: float) -> str | None:
    """A 32-bit float as a game's menu shows it: the fewest places (at least one) that read back as the same float,
    "0.565" rather than "0.5649999976158142". None for a number that is not a 32-bit float or needs more than
    _FLOAT_PLACES places."""
    if not math.isfinite(number):
        return None
    try:
        if float32(number) != number:
            return None
    except OverflowError:
        return None
    for places in range(1, _FLOAT_PLACES + 1):
        text = f"{number:.{places}f}"
        if float32(float(text)) == number:
            return text
    return None


def _with_places(typed: str, current: str) -> str:
    """``typed`` with at least as many digits after the point as ``current`` has: "1" for "0.80" is "1.00"."""
    if "." not in current:
        return typed
    places = len(current.split(".", 1)[1])
    whole, _, fraction = typed.partition(".")
    return f"{whole}.{fraction.ljust(places, '0')}"


def hand_value(fmt: str, current: str, typed: str, float32_value: bool = False) -> tuple[str | None, str | None]:
    """(the value to write, None) for what the player typed, or (None, why it is refused). ``float32_value``: the
    game keeps the value as a 32-bit float (a Unity game's decimal number), which holds about 7 digits."""
    typed = typed.strip(" \t")
    kind = value_kind(current)
    if kind == BOOL:
        if not typed.isascii() or typed.lower() not in TRUE_FALSE:
            return None, NEED_TRUE_FALSE
        value = _spelled(typed.lower(), current)
    elif kind == NUMBER:
        if not (_JSON_NUMBER if fmt == "json" else _NUMBER).fullmatch(typed):
            return None, NEED_NUMBER
        if same_value(typed, current):
            return None, SAME
        if "." in typed and "." not in current:
            return None, NEED_WHOLE
        if typed.startswith("-") and not current.startswith("-"):
            return None, NEED_NOT_NEGATIVE
        if len(typed.lstrip("+-").split(".", 1)[0].lstrip("0")) >= _LONG_NUMBER:
            return None, NEED_SMALLER
        value = _with_places(typed, current)
        if float32_value and float32_kept(value) is None:
            return None, NEED_FEWER_DIGITS
    else:
        return None, NOT_PLAIN
    if not PLAIN_VALUE.fullmatch(value):
        return None, NEED_NUMBER
    if value == current or (kind == NUMBER and same_value(value, current)):
        return None, SAME
    return value, None


# ---- suggestions by name ----------------------------------------------------------

# Effect (squashed) -> its name in the game menus.
_EFFECTS = {
    "motionblur": "Motion Blur",
    "depthoffield": "Depth of Field",
    "dof": "Depth of Field",
    "filmgrain": "Film Grain",
    "chromaticaberration": "Chromatic Aberration",
    "scenecolorfringe": "Chromatic Aberration",
    "vignette": "Vignette",
    "vignetting": "Vignette",
    "lensflare": "Lens Flare",
    "lensflares": "Lens Flare",
}
_VSYNC = ("vsync", "verticalsync", "swapinterval", "waitforvsync")
_PREFIXES = ("", "b", "r", "use", "buse", "enable", "benable", "is", "bis")
_SUFFIXES = ("", "enabled", "enable", "on", "quality", "amount", "intensity", "strength", "level", "mode")
_VSYNC_SUFFIXES = ("", "enabled", "enable", "on", "mode")
# Sections that hold another platform's or a tool's copy of a setting, not the player's.
_SKIP_SECTIONS = ("mobile", "appcompat", "compat", "bucket", "editor", "debug")


def _names() -> dict[str, str]:
    names: dict[str, str] = {}
    for prefix in _PREFIXES:
        for effect, label in _EFFECTS.items():
            for suffix in _SUFFIXES:
                names.setdefault(prefix + effect + suffix, label)
        for effect in _VSYNC:
            for suffix in _VSYNC_SUFFIXES:
                names.setdefault(prefix + effect + suffix, "V-Sync")
    return names


# Exact squashed name of a setting -> the effect it switches. Only these exact names count: "DisableMotionBlur",
# "MotionBlurPause" or "r.DepthOfField.FocalDistance" are other things and get no suggestion.
EFFECT_NAMES = _names()

_POST_AR = ("{label} من مؤثرات ما بعد المعالجة (post-processing): تضيف عملاً على كرت الشاشة في كل إطار وتجعل "
            "الصورة أقل وضوحاً في الحركة. ")
_POST_EN = ("{label} is a post-processing effect: extra GPU work every frame, and a less clear picture in "
            "motion. ")
_VSYNC_AR = ("V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف "
             "زمنه. ")
_VSYNC_EN = ("V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next one, "
             "doubling its time. ")
_BY_NAME_AR = ("اسم الإعداد وحده يدل على ذلك؛ لم نتحقق من معنى القيمة عند اللعبة، فتأكد من قائمتها بعد أول "
               "تشغيل.")
_BY_NAME_EN = ("Only the setting's name says so; what the game makes of the value was not checked, so look at its "
               "menu after the first start.")


def effect_of(key: str) -> str | None:
    """The effect a setting switches, by its exact name; None when the name is not one of them."""
    section, _, name = key.rpartition("/")
    lowered = squash(section)
    if any(word in lowered for word in _SKIP_SECTIONS):
        return None
    return EFFECT_NAMES.get(squash(name))


def name_suggestions(profile: GameProfile, values_by_file: Mapping[str, Mapping[str, str]],
                     repeated_by_file: Mapping[str, Collection[str]] | None = None) -> tuple[Recommendation, ...]:
    """The value that turns off each effect recognised by name in the writable found files (V-Sync only in
    Quality). A name in two files, or twice in one, gets no suggestion: which one the game reads is not known."""
    if profile.catalog_mode is None:
        return ()
    mode = Mode(profile.catalog_mode)
    repeated_by_file = repeated_by_file or {}
    have = {(r.file, r.key.lower()) for r in profile.recommendations}
    candidates: list[tuple[str, str, str, str, str]] = []  # file, key, current, effect, squashed name
    seen: dict[str, int] = {}
    for file in profile.files:
        values = values_by_file.get(file.file_id)
        if not file.writable or values is None:
            continue
        for key, current in values.items():
            effect = effect_of(key)
            if effect is None:
                continue
            name = squash(key.rpartition("/")[2])
            seen[name] = seen.get(name, 0) + 1
            if mode is Mode.QUALITY and effect != "V-Sync":
                continue
            candidates.append((file.file_id, key, current, effect, name))
    rows = []
    for file_id, key, current, effect, name in candidates:
        if seen[name] > 1 or (file_id, key.lower()) in have:
            continue
        if edit_problem(profile, file_id, key, current, repeated_by_file.get(file_id, ())) is not None:
            continue
        if value_kind(current) == BOOL:
            off = _spelled("false", current)
            allowed = ValueRange(allowed=(_spelled("true", current), off))
        elif not current.startswith("-"):  # a negative number means something the name does not tell
            off, allowed = "0", ValueRange(minimum=0)
        else:
            continue
        vsync = effect == "V-Sync"
        rows.append(Recommendation(
            file_id, key, off, f"{effect}: Off",
            (Impact.LATENCY, Impact.PACING) if vsync else (Impact.GPU,),
            (_VSYNC_AR if vsync else _POST_AR.format(label=effect)) + _BY_NAME_AR,
            allowed,
            reason_en=(_VSYNC_EN if vsync else _POST_EN.format(label=effect)) + _BY_NAME_EN,
            origin=BY_NAME))
    return tuple(rows)


def with_name_suggestions(profile: GameProfile, values_by_file: Mapping[str, Mapping[str, str]],
                          repeated_by_file: Mapping[str, Collection[str]] | None = None) -> GameProfile:
    rows = name_suggestions(profile, values_by_file, repeated_by_file)
    return replace(profile, recommendations=(*profile.recommendations, *rows)) if rows else profile


# ---- change records ---------------------------------------------------------------

_PART = re.compile(r'[^\\/:*?"<>|{}\x00-\x1f]+')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)
_MAX_PARTS = 8


def safe_relative(relative: str, min_parts: int = 2) -> bool:
    """A path below a known folder that names exactly one plain file: no drive, no "..", no link to another
    place by a placeholder ({steam_id64}), no stream (":"), no device name, no part ending in a dot or space."""
    parts = relative.split("\\")
    if not min_parts <= len(parts) <= _MAX_PARTS:
        return False
    for part in parts:
        if not _PART.fullmatch(part) or part.endswith((".", " ")) or part.startswith(" ") or _DEVICE.fullmatch(part):
            return False
    return parts[-1].lower().endswith(FOUND_SUFFIXES)


# Keys below HKEY_CURRENT_USER\Software that hold no game's own settings: Windows' and Unity's own (the Unity editor
# keeps its preferences below "Unity Technologies" in the same form as a game's).
_NOT_A_GAME = frozenset({"classes", "microsoft", "policies", "wow6432node", "wow3232node", "software", "unity",
                         "unity technologies", "appdatalow", "clients", "registeredapplications"})
_MAX_KEY_PART = 120


def safe_prefs_relative(relative: str) -> bool:
    """A Unity game's own key below HKEY_CURRENT_USER\\Software: "<company>\\<product>", two plain names with no
    separator, drive, wildcard or placeholder, and a company that is not Windows' or Unity's own."""
    parts = relative.split("\\")
    if len(parts) != 2:
        return False
    for part in parts:
        if (not _PART.fullmatch(part) or len(part) > _MAX_KEY_PART or part != part.strip() or not part.strip(".")
                or _DEVICE.fullmatch(part)):
            return False
    return parts[0].casefold() not in _NOT_A_GAME


def prefs_label(relative: str) -> str:
    return f"{PREFS_LABEL}\\{relative}"


def recorded_found_file(file_id: str, base: str, relative: str) -> ProfileFile | None:
    """The found file a change record names, when it is a plain file below one of the user's folders (or a Unity
    game's own registry key) and the id is the one that place gives; None for anything else. Lets Verify reach the
    file a change was made to after the game stopped listing it."""
    match = _FILE_ID.fullmatch(file_id)
    if match is None:
        return None
    if base == PREFS_BASE:
        if match.group(1) != PREFS_FORMAT or not safe_prefs_relative(relative):
            return None
        if found_file_id(PREFS_FORMAT, base, relative) != file_id:
            return None
        return ProfileFile(file_id, prefs_label(relative), PREFS_FORMAT, True, base=base, relative=relative)
    if match.group(1) == PREFS_FORMAT or base not in USER_BASES or not safe_relative(relative):
        return None
    if found_file_id(match.group(1), base, relative) != file_id:
        return None
    return ProfileFile(file_id, f"{BASE_LABELS[base]}\\{relative}", match.group(1), True, base=base,
                       relative=relative)

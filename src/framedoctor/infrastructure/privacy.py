"""Keep the Windows user name out of everything FrameDoctor prints or saves.

Paths are compared by component (never by string prefix, so ``C:\\Users\\Ann``
does not match ``C:\\Users\\Anna``), case-insensitively, against the long and
short (8.3) forms of the profile folder. Any remaining path component equal to
the user name becomes ``<user>``.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from functools import lru_cache
from pathlib import Path, PureWindowsPath

PROFILE_TOKEN = "%USERPROFILE%"
USER_TOKEN = "<user>"
STEAM_ID_TOKEN = "<steamid>"
# A SteamID64 of a person: 17 digits from 76561197960265728 (account 0) up; some
# games put it in settings file names. ASCII digits only, not inside a longer number.
_STEAM_ID64 = re.compile(r"(?<![0-9])7656(?:119[7-9]|12[0-9]{2})[0-9]{9}(?![0-9])", re.ASCII)
ACCOUNT_TOKEN = "<id>"
# A UUID, as Ubisoft profile folders and VALORANT account folders ("<uuid>-eu") are named; with the
# region of a Riot folder. Not inside a longer hex run.
_UUID = re.compile(
    r"(?<![0-9A-Fa-f-])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
    r"(?:-[a-z]{2,6}(?![A-Za-z0-9]))?(?![0-9A-Fa-f])",
    re.ASCII,
)


def _ids(text: str) -> str:
    return _UUID.sub(ACCOUNT_TOKEN, _STEAM_ID64.sub(STEAM_ID_TOKEN, text))
# Where a path component ends in free text: trailing dots and blanks (which
# Windows ignores in a folder name) before a separator or the end, or any
# character that cannot continue the name: not a letter, digit, "_" or "-",
# also not after a dot ("Ann.Smith" is another name). Listing the closers
# instead would miss the ones a localized error text uses (typographic
# quotes, CJK punctuation).
_END = r"(?:[. ]*+(?=[\\/]|$)|(?!\.?[\w-]))"
# Where a relative path's first component starts: not right after a name character.
_START = r"(?<![\w-])"


@lru_cache(maxsize=1)
def _kernel32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    from ctypes import wintypes

    for name in ("GetLongPathNameW", "GetShortPathNameW"):
        function = getattr(kernel32, name)
        function.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        function.restype = wintypes.DWORD
    return kernel32


@lru_cache(maxsize=16)
def _convert(path: str, function: str) -> str | None:
    if sys.platform != "win32":
        return None
    buffer = ctypes.create_unicode_buffer(32768)
    length = getattr(_kernel32(), function)(path, buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else None


def _component(part: str) -> str:
    """A path component as Windows compares it: case-insensitive, trailing dots and spaces ignored."""
    stripped = part.rstrip(". ")
    return (stripped or part).lower()


@lru_cache(maxsize=8)
def _profile_texts(profile: str) -> tuple[str, ...]:
    """The profile folder as given, in its long form and in its 8.3 short form."""
    forms = {profile.rstrip("\\/")}
    for function in ("GetLongPathNameW", "GetShortPathNameW"):
        converted = _convert(profile, function)
        if converted:
            forms.add(converted.rstrip("\\/"))
    return tuple(sorted((f for f in forms if f), key=len, reverse=True))


def _profile_forms(profile: str) -> tuple[tuple[str, ...], ...]:
    parts = {tuple(_component(p) for p in PureWindowsPath(f).parts) for f in _profile_texts(profile)}
    return tuple(sorted(parts, key=len, reverse=True))


def _user_names() -> set[str]:
    names = {os.environ.get("USERNAME", "")}
    profile = os.environ.get("USERPROFILE", "")
    if profile:
        names.update(PureWindowsPath(form).name for form in _profile_texts(profile))
    return {_component(n) for n in names if n and len(n) > 1}


def redact_path(path: Path | str) -> str:
    return _ids(_redact_path(path))


def _redact_path(path: Path | str) -> str:
    pure = PureWindowsPath(str(path))
    parts = list(pure.parts)
    lowered = [_component(p) for p in parts]
    profile = os.environ.get("USERPROFILE", "")
    if profile:
        for form in _profile_forms(profile):
            if tuple(lowered[: len(form)]) == form:
                rest = parts[len(form):]
                return "\\".join([PROFILE_TOKEN, *_mask(rest)])
    if not parts:
        return str(path)
    if not pure.anchor:  # a relative path: every component may be the user folder
        return str(PureWindowsPath(*_mask(parts)))
    anchor, *rest = parts
    return str(PureWindowsPath(anchor, *_mask(rest))) if rest else anchor


def _mask(parts: list[str]) -> list[str]:
    names = _user_names()
    return [USER_TOKEN if _component(p) in names else p for p in parts]


def redact_text(text: str) -> str:
    """Redact profile paths and user-name path components inside free text."""
    profile = os.environ.get("USERPROFILE", "")
    out = text
    if profile:
        for form in _profile_texts(profile):
            out = re.sub(re.escape(form) + _END, lambda _m: PROFILE_TOKEN, out, flags=re.IGNORECASE)
    for name in _user_names():
        # A path component after a separator or quote, also when quoted on its own (\"name"\) ...
        out = re.sub(r"(?<=[\\/\"'])" + re.escape(name) + _END, USER_TOKEN, out, flags=re.IGNORECASE)
        # ... or the first component of a relative path, after anything but a name character.
        # A bare word is not masked: a user name that is also an ordinary word would
        # otherwise be cut out of every message.
        pattern = _START + re.escape(name) + r"[. ]*+(?=[\\/])"  # Windows ignores trailing dots and blanks
        out = re.sub(pattern, USER_TOKEN, out, flags=re.IGNORECASE)
    return _ids(out)

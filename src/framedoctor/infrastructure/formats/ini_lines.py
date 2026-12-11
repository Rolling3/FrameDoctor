"""Unreal Engine style INI files (THE FINALS ``GameUserSettings.ini``).

    ;METADATA=(Diff=true, UseCommands=true)
    [ScalabilityGroups]
    sg.ShadowQuality=0

A setting is addressed as ``<section>/<key>`` (sections such as
``/Script/EmbarkUserSettings.EmbarkGameUserSettings`` contain slashes, keys do
not); sections and keys compare without letter case, as the engine does.
Comment lines (``;``, ``#``) and array operations (``+Key=``, ``-Key=``,
``.Key=``, ``!Key``) are never settings and are kept aside. Every value keeps
the character span of its text (quotes included when quoted), so an edit can
replace exactly that text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

# Lines end only at CR/LF, as in the cfg parser (str.splitlines also splits at VT, FF, U+2028).
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")
_BLANK = " \t"
_ARRAY_PREFIXES = ("+", "-", ".", "!")


class IniError(ValueError):
    pass


def last_spelling_wins(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Name -> value where names that differ only in letter case count as one
    setting: the last occurrence wins, under its own spelling, as the game reads it."""
    out: dict[str, str] = {}
    spelling: dict[str, str] = {}
    for name, value in pairs:
        previous = spelling.get(name.lower())
        if previous is not None:
            del out[previous]
        out[name] = value
        spelling[name.lower()] = name
    return out


def qualified(section: str, key: str) -> str:
    return f"{section}/{key}"


@dataclass(frozen=True, slots=True)
class IniEntry:
    section: str
    key: str
    value: str
    line: int  # 1-based
    span: tuple[int, int]  # source span of the value text, quotes included

    @property
    def name(self) -> str:
        return qualified(self.section, self.key)


@dataclass(slots=True)
class IniFile:
    entries: list[IniEntry] = field(default_factory=list)
    other_lines: list[str] = field(default_factory=list)  # array operations and lines without a key

    def entry(self, name: str) -> IniEntry | None:
        """Last entry with this ``section/key`` (letter case ignored)."""
        wanted = name.lower()
        found = None
        for item in self.entries:
            if item.name.lower() == wanted:
                found = item
        return found

    def values(self) -> dict[str, str]:
        return last_spelling_wins((e.name, e.value) for e in self.entries)


def _value(body: str, start: int, number: int) -> tuple[str, int, int]:
    """Value text and its span within ``body`` (blanks around it excluded)."""
    end = len(body)
    while start < end and body[start] in _BLANK:
        start += 1
    while end > start and body[end - 1] in _BLANK + "\x00":
        end -= 1
    raw = body[start:end]
    if raw.startswith('"'):
        if len(raw) < 2 or not raw.endswith('"') or raw.endswith('\\"') and not raw.endswith('\\\\"'):
            raise IniError(f"line {number}: unterminated quoted value")
        return raw[1:-1].replace('\\"', '"'), start, end
    return raw, start, end


def parse_ini(text: str) -> IniFile:
    result = IniFile()
    section = ""
    offset = 0
    lines = [m.group() for m in _LINES.finditer(text) if m.group()]
    for number, line in enumerate(lines, start=1):
        body = line.rstrip("\r\n")
        shift = len(body) - len(body.lstrip("\ufeff"))
        body = body[shift:]
        stripped = body.strip(_BLANK + "\x00")
        if not stripped or stripped.startswith((";", "#")):
            pass
        elif stripped.startswith("["):
            if not stripped.endswith("]"):
                raise IniError(f"line {number}: section header is not closed")
            section = stripped[1:-1].strip(_BLANK)
        elif stripped.startswith(_ARRAY_PREFIXES) or "=" not in stripped:
            result.other_lines.append(stripped)
        else:
            equal = body.index("=")
            key = body[:equal].strip(_BLANK)
            if not key:
                raise IniError(f"line {number}: value without a key")
            value, start, end = _value(body, equal + 1, number)
            base = offset + shift
            result.entries.append(IniEntry(section, key, value, number, (base + start, base + end)))
        offset += len(line)
    return result

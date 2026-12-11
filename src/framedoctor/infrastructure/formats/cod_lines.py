"""Call of Duty settings text files of the current games (``s.1.0.cod26.txt``): one setting per line.

    // Shadow quality level
    ShadowQuality@0;3981;58629 = Very_Low // one of Very_Low, Low, Medium, High, Very_High

A line is ``Name@<slot>;<id>;<id> = value``, optionally followed by `` // `` and the values the game
accepts (``one of a, b, c`` or ``<min> to <max>``). The value is written without quotes and may hold
spaces (``Enabled + boost``). A setting is addressed as ``Name@<slot>``: the same name can appear
with several slots, and the two numbers after the slot are the game's own ids, kept as they are. The
first line is a lone number. Comments, blank lines and lines of any other shape are never settings.
Every value keeps the span of its text, so an edit replaces exactly that text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from framedoctor.infrastructure.formats.ini_lines import last_spelling_wins

_LINE = re.compile(r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)@(?P<slot>[0-9]{1,3});[0-9]{1,10};[0-9]{1,10} = ", re.ASCII)
_ONE_OF = re.compile(r"^one of (?P<items>.+)$")
_RANGE = re.compile(r"^(?P<low>-?[0-9]+(?:\.[0-9]+)?) to (?P<high>-?[0-9]+(?:\.[0-9]+)?)$")
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")
COMMENT = " // "


@dataclass(frozen=True, slots=True)
class CodEntry:
    name: str  # "ShadowQuality@0"
    value: str
    options: tuple[str, ...]  # from "one of ...": the only values the game accepts
    bounds: tuple[float, float] | None  # from "<min> to <max>"
    line: int  # 1-based
    span: tuple[int, int]  # source span of the value text
    places: int = 0  # decimal places the bounds are written with (0: a whole-number setting)


@dataclass(slots=True)
class CodFile:
    entries: list[CodEntry] = field(default_factory=list)
    other: list[str] = field(default_factory=list)

    def values(self) -> dict[str, str]:
        return last_spelling_wins((e.name, e.value) for e in self.entries)


def _accepted(comment: str) -> tuple[tuple[str, ...], tuple[float, float] | None, int]:
    one_of = _ONE_OF.match(comment)
    if one_of:
        return tuple(item.strip() for item in one_of.group("items").split(",")), None, 0
    bounds = _RANGE.match(comment)
    if bounds:
        low = bounds.group("low")
        places = len(low.partition(".")[2])
        return (), (float(low), float(bounds.group("high"))), places
    return (), None, 0


def parse_cod(text: str) -> CodFile:
    result = CodFile()
    offset = 0
    lines = [m.group() for m in _LINES.finditer(text) if m.group()]
    for number, line in enumerate(lines, start=1):
        body = line.rstrip("\r\n").rstrip("\x00")  # a file saved by the game can end in a NUL
        stripped = body.strip(" \t")
        match = _LINE.match(body)
        if match:
            rest = body[match.end():]
            value, _, comment = rest.partition(COMMENT)
            value = value.rstrip(" ")
            options, bounds, places = _accepted(comment.strip())
            start = offset + match.end()
            result.entries.append(CodEntry(f"{match.group('name')}@{match.group('slot')}", value, options, bounds,
                                           number, (start, start + len(value)), places))
        elif stripped and not stripped.startswith("//"):
            result.other.append(stripped)
        offset += len(line)
    return result

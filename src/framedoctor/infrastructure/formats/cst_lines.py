"""Call of Duty options files (``options.<n>.cod<year>.cst``): one setting per line.

    // Set a target fraction of your PC's video memory to be used by the game
    VideoMemoryScale:1.0 = "0.900000" // 0.000000 to 2.000000

A line is ``Name:<version> = "value"``, optionally followed by a ``//`` comment that names the values
the game accepts. The first line of the file is a lone number. A setting is addressed by its name
(the version after the colon is the game's own revision of that setting and is kept as it is). Lines
that do not have this shape, comments and blank lines are never settings. Every value keeps the span
of its quoted token, so an edit replaces exactly that text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from framedoctor.infrastructure.formats.ini_lines import last_spelling_wins

_LINE = re.compile(
    r'^(?P<name>[A-Za-z_][A-Za-z0-9_]*):(?P<version>[0-9]+(?:\.[0-9]+)?)[ \t]*=[ \t]*(?P<value>"[^"\r\n]*")'
    r'[ \t]*(?://(?P<comment>[^\r\n]*))?$',
    re.ASCII,
)
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")


@dataclass(frozen=True, slots=True)
class CstEntry:
    name: str
    version: str
    value: str
    comment: str
    line: int  # 1-based
    span: tuple[int, int]  # source span of the value token, quotes included


@dataclass(slots=True)
class CstFile:
    entries: list[CstEntry] = field(default_factory=list)
    other: list[str] = field(default_factory=list)  # lines that are not settings, comments or blank

    def values(self) -> dict[str, str]:
        return last_spelling_wins((e.name, e.value) for e in self.entries)


def parse_cst(text: str) -> CstFile:
    result = CstFile()
    offset = 0
    lines = [m.group() for m in _LINES.finditer(text) if m.group()]
    for number, line in enumerate(lines, start=1):
        body = line.rstrip("\r\n").rstrip("\x00")  # a file saved by the game can end in a NUL
        lead = len(body) - len(body.lstrip("\ufeff"))
        stripped = body[lead:].strip(" \t")
        if stripped and not stripped.startswith("//"):
            match = _LINE.match(body[lead:])
            if match:
                raw = match.group("value")
                start = offset + lead + match.start("value")
                result.entries.append(CstEntry(match.group("name"), match.group("version"), raw[1:-1],
                                               (match.group("comment") or "").strip(), number,
                                               (start, start + len(raw))))
            else:
                result.other.append(stripped)
        offset += len(line)
    return result

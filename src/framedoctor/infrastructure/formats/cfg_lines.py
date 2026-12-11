"""Console-command settings files (Apex ``settings.cfg``, ``profile.cfg``,
``autoexec.cfg``): one ``name value`` or ``name "value"`` per line.

Lines with more than one argument (binds, ``exec``) are kept aside; they are
never interpreted as settings. Every value keeps its character span.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from framedoctor.infrastructure.formats.ini_lines import last_spelling_wins

# Only ASCII spaces and tabs separate tokens, as in the game's own console parser.
_LINE = re.compile(
    r'^[ \t]*(?P<name>[A-Za-z_][A-Za-z0-9_.+-]*)[ \t]+(?P<value>"(?:[^"\\]|\\.)*"|[^ \t\r\n"\x00]+)'
    r'[ \t\x00]*(?://.*)?$'
)
# Lines end only at CR/LF; str.splitlines would also split at VT, FF, U+2028 ...
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")


@dataclass(frozen=True, slots=True)
class CfgEntry:
    name: str
    value: str
    line: int  # 1-based
    span: tuple[int, int]  # source span of the value token, quotes included


@dataclass(slots=True)
class CfgFile:
    entries: list[CfgEntry] = field(default_factory=list)
    binds: list[str] = field(default_factory=list)  # bind lines and other multi-argument commands

    def entry(self, name: str) -> CfgEntry | None:
        found = None
        for item in self.entries:
            if item.name.lower() == name.lower():
                found = item
        return found

    def values(self) -> dict[str, str]:
        return last_spelling_wins((e.name, e.value) for e in self.entries)


def parse_cfg(text: str) -> CfgFile:
    result = CfgFile()
    offset = 0
    lines = [m.group() for m in _LINES.finditer(text) if m.group()]
    for number, line in enumerate(lines, start=1):
        body = line.rstrip("\r\n")
        stripped = body.strip(" \t\x00").lstrip("\ufeff")
        if stripped and not stripped.startswith("//"):
            match = _LINE.match(body.lstrip("\ufeff"))
            shift = len(body) - len(body.lstrip("\ufeff"))
            if match:
                raw = match.group("value")
                value = raw[1:-1].replace('\\"', '"') if raw.startswith('"') else raw
                start = offset + shift + match.start("value")
                result.entries.append(CfgEntry(match.group("name"), value, number, (start, start + len(raw))))
            else:
                result.binds.append(stripped)
        offset += len(line)
    return result

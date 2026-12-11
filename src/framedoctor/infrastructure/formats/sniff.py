"""Tell a settings file's format from its text, and read the settings of a found file.

A file a game was not written for is only read as settings when its text has
the plain shape of one of the formats FrameDoctor edits:

- ``json``: one JSON object with at least two true/false or number members
  (not counting bookkeeping such as ``version``);
- ``ini``: ``key=value`` lines, at least three or under a ``[section]``, that
  make up at least half of the lines that are not blank or comments;
- ``cfg``: console lines (``name value``), at least two with a true/false or
  number value, that with the binds and other console commands make up at
  least four fifths of the lines; no ``[section]`` and no ``key=value``.

Anything else is not a settings file. Console commands (``bind``, ``exec``,
``configVersion`` ...) are never settings.
"""

from __future__ import annotations

import re
from collections import Counter

from framedoctor.domain.profiles.generic import value_kind
from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.ini_lines import IniError, last_spelling_wins, parse_ini
from framedoctor.infrastructure.formats.json_object import JsonError, parse_json_object

# Console commands that are not settings, even with one argument ("bindset 19", "configVersion 9").
NOT_SETTINGS = frozenset({"bind", "bindsecondary", "bindset", "unbind", "unbindall", "exec", "alias", "echo",
                          "configversion", "seta", "set", "sets", "toggle", "say", "connect", "map", "quit"})
_COMMANDS = NOT_SETTINGS
_BOOKKEEPING = frozenset({"version", "timestamp", "schema", "schemaversion", "id", "configversion"})
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r|$)")
_NAME = re.compile(r"[A-Za-z0-9_.]")


def _meaningful(text: str) -> list[str]:
    """Lines that are not blank and not comments (``;``, ``#``, ``//``)."""
    lines = []
    for match in _LINES.finditer(text):
        line = match.group().strip(" \t\r\n\x00").lstrip("\ufeff")
        if line and not line.startswith((";", "#", "//")):
            lines.append(line)
    return lines


def sniff(text: str) -> str | None:
    """"ini", "cfg" or "json" when ``text`` has that format's plain shape; None otherwise."""
    if text.lstrip("\ufeff \t\r\n").startswith("{"):
        try:
            members = parse_json_object(text).members
        except JsonError:
            return None
        plain = [m for m in members if m.kind in {"bool", "number"} and m.name.lower() not in _BOOKKEEPING]
        return "json" if len(plain) >= 2 else None
    lines = _meaningful(text)
    if not lines:
        return None
    headers = sum(1 for line in lines if line.startswith("["))
    try:
        entries = [e for e in parse_ini(text).entries if _NAME.match(e.key)]
    except IniError:
        entries = None
    if entries and (len(entries) >= 3 or headers) and (len(entries) + headers) * 2 >= len(lines):
        return "ini"
    if headers or any("=" in line.split('"', 1)[0] for line in lines):
        return None
    cfg = parse_cfg(text)
    settings = [e for e in cfg.entries if e.name.lower() not in NOT_SETTINGS and value_kind(e.value) is not None]
    commands = [b for b in cfg.binds if b.split(None, 1)[0].lower() in _COMMANDS]
    if len(settings) >= 2 and (len(cfg.entries) + len(commands)) * 5 >= len(lines) * 4:
        return "cfg"
    return None


def read_found(text: str, fmt: str) -> tuple[dict[str, str], frozenset[str]]:
    """The settings of a found file (name -> value, the last spelling of a name winning) and the names, in lower
    case, the file holds more than once, which are never changed. Raises the format's parse error."""
    if fmt == "ini":
        pairs = [(e.name, e.value) for e in parse_ini(text).entries]
        names = [name for name, _ in pairs]
    elif fmt == "cfg":
        entries = parse_cfg(text).entries
        names = [e.name for e in entries]
        pairs = [(e.name, e.value) for e in entries if e.name.lower() not in NOT_SETTINGS]
    elif fmt == "json":
        members = parse_json_object(text).members
        names = [m.name for m in members]  # containers too: the editor counts them
        pairs = [(m.name, m.value) for m in members if m.scalar]
    else:
        raise ValueError(f"not a found-file format: {fmt}")
    counts = Counter(name.lower() for name in names)
    return last_spelling_wins(pairs), frozenset(name for name, count in counts.items() if count > 1)

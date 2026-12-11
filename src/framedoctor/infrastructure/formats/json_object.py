"""The top-level members of a settings file that holds one JSON object, with the
source span of each value, so a value can be replaced without touching any
other byte.

Unity games often save settings this way (one compact line, no whitespace).
Members whose value is an object or an array are kept in the order they
appear but are not addressable: only strings, numbers, ``true``, ``false``
and ``null`` are read as values. Text inside a string value (some games store
nested JSON there) is never looked into, so a key name inside it cannot be
mistaken for a member.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from json.decoder import scanstring

from framedoctor.infrastructure.formats.ini_lines import last_spelling_wins

# JSON whitespace is exactly these four characters; Python's str.isspace() is wider.
_BLANK = " \t\n\r"
_BOM = chr(0xFEFF)
JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", re.ASCII)


class JsonError(ValueError):
    pass


def _refuse_constant(name: str) -> object:
    raise JsonError(f"{name} is not JSON")


_DECODER = json.JSONDecoder(parse_constant=_refuse_constant, strict=True)


@dataclass(frozen=True, slots=True)
class JsonMember:
    name: str
    kind: str  # "string", "number", "bool", "null", "object", "array"
    value: str  # unquoted text of a string; the token itself for the other scalars; "" for containers
    span: tuple[int, int]  # source span of the value token, quotes included

    @property
    def scalar(self) -> bool:
        return self.kind not in {"object", "array"}


@dataclass(slots=True)
class JsonObjectFile:
    members: list[JsonMember] = field(default_factory=list)

    def values(self) -> dict[str, str]:
        """Scalar members by name; names that differ only in letter case count as
        one setting and the last one wins, as for the other formats."""
        return last_spelling_wins((m.name, m.value) for m in self.members if m.scalar)


def _skip(text: str, i: int) -> int:
    while i < len(text) and text[i] in _BLANK:
        i += 1
    return i


def _kind(value: object) -> str:
    if isinstance(value, bool):
        return "bool"
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    return "object" if isinstance(value, dict) else "array"


def _expect(text: str, i: int, what: str) -> None:
    if i >= len(text) or text[i] != what:
        found = "the end of the file" if i >= len(text) else repr(text[i])
        raise JsonError(f"expected {what!r} at offset {i}, found {found}")


def parse_json_object(text: str) -> JsonObjectFile:
    result = JsonObjectFile()
    i = _skip(text, 1 if text.startswith(_BOM) else 0)
    _expect(text, i, "{")
    i = _skip(text, i + 1)
    if i < len(text) and text[i] == "}":
        i += 1
    else:
        while True:
            _expect(text, i, '"')
            try:
                name, i = scanstring(text, i + 1, True)
                i = _skip(text, i)
                _expect(text, i, ":")
                start = _skip(text, i + 1)
                value, end = _DECODER.raw_decode(text, start)
            except json.JSONDecodeError as exc:
                raise JsonError(f"invalid JSON at offset {exc.pos}: {exc.msg}") from exc
            except (ValueError, RecursionError) as exc:  # digit limit, nesting depth, refused constants
                raise JsonError(f"invalid JSON value at offset {i}: {exc}") from exc
            kind = _kind(value)
            if kind == "number" and not JSON_NUMBER.fullmatch(text[start:end]):
                raise JsonError(f"invalid number at offset {start}")
            shown = value if kind == "string" else ("" if kind in {"object", "array"} else text[start:end])
            result.members.append(JsonMember(name, kind, shown, (start, end)))  # type: ignore[arg-type]
            i = _skip(text, end)
            if i < len(text) and text[i] == ",":
                i = _skip(text, i + 1)
                continue
            _expect(text, i, "}")
            i += 1
            break
    if _skip(text, i) != len(text):
        raise JsonError(f"text after the end of the object at offset {_skip(text, i)}")
    return result

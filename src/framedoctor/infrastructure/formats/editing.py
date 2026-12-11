"""Byte-exact edits of settings files.

The file is decoded as UTF-8 without dropping anything (a BOM stays as a
character, CRLF and a trailing NUL stay as they are), each value token is
replaced at the span the parser recorded, and the text is encoded back. Every
byte outside the replaced tokens is unchanged.

Only plain values are written (ASCII letters, digits, ``.``, ``+``, ``-``), so
no quoting or escaping can be broken by a new value.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from framedoctor.domain.profiles.generic import PREFS_FORMAT
from framedoctor.domain.profiles.model import PLAIN_VALUE
from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.cod_lines import parse_cod
from framedoctor.infrastructure.formats.cst_lines import parse_cst
from framedoctor.infrastructure.formats.ini_lines import IniError, parse_ini
from framedoctor.infrastructure.formats.json_object import JSON_NUMBER, JsonError, parse_json_object
from framedoctor.infrastructure.formats.keyvalues import KeyValuesError, KvNode, parse_keyvalues
from framedoctor.infrastructure.formats.prefs import edit_settings, read_settings

SAFE_VALUE = PLAIN_VALUE  # one definition, kept in the domain
# Call of Duty values are words separated by single spaces ("Enabled + boost", "aniso 16x", "Very_Low").
COD_VALUE = re.compile(r"(?=.{1,64}$)[A-Za-z0-9._%+-]+(?: [A-Za-z0-9._%+-]+)*", re.ASCII)
# Names of settings that may be added to a JSON file: written between quotes without escaping.
SAFE_KEY = re.compile(r"[A-Za-z0-9_.]{1,80}", re.ASCII)
UTF16_32_BOMS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")
VIDEOCONFIG_BLOCK = "VideoConfig"


class EditError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class _Slot:
    value: str
    span: tuple[int, int]
    kind: str = ""  # for typed formats (JSON): the kind of token a new value must keep
    options: tuple[str, ...] = ()  # for files that list the accepted values next to each setting
    bounds: tuple[float, float] | None = None
    places: int = 0  # decimal places a number in ``bounds`` is written with


def decode_exact(raw: bytes) -> str:
    """UTF-8 text that encodes back to exactly ``raw``."""
    body = raw.rstrip(b"\x00")
    if raw.startswith(UTF16_32_BOMS) or body.count(b"\x00") > len(body) // 10:
        raise EditError("unsupported encoding (UTF-16 or UTF-32)")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EditError("the file is not UTF-8 text") from exc


def _keyvalue_slots(text: str) -> dict[str, list[_Slot]]:
    try:
        root = parse_keyvalues(text)
    except KeyValuesError as exc:
        raise EditError(f"could not parse: {exc}") from exc
    if root.count(VIDEOCONFIG_BLOCK) > 1:
        raise EditError(f"more than one {VIDEOCONFIG_BLOCK} block; refusing to guess which one the game reads")
    block = root.child(VIDEOCONFIG_BLOCK)
    if block is None:
        raise EditError(f"no {VIDEOCONFIG_BLOCK} block")
    return _collect(block)


def _collect(block: KvNode) -> dict[str, list[_Slot]]:
    slots: dict[str, list[_Slot]] = {}
    for node in block.children:
        if node.value is not None and node.span is not None:
            slots.setdefault(node.key.lower(), []).append(_Slot(node.value, node.span))
    return slots


def _cfg_slots(text: str) -> dict[str, list[_Slot]]:
    slots: dict[str, list[_Slot]] = {}
    for entry in parse_cfg(text).entries:
        slots.setdefault(entry.name.lower(), []).append(_Slot(entry.value, entry.span))
    return slots


def _ini_slots(text: str) -> dict[str, list[_Slot]]:
    try:
        entries = parse_ini(text).entries
    except IniError as exc:
        raise EditError(f"could not parse: {exc}") from exc
    slots: dict[str, list[_Slot]] = {}
    for entry in entries:
        slots.setdefault(entry.name.lower(), []).append(_Slot(entry.value, entry.span))
    return slots


def _cst_slots(text: str) -> dict[str, list[_Slot]]:
    slots: dict[str, list[_Slot]] = {}
    for entry in parse_cst(text).entries:
        slots.setdefault(entry.name.lower(), []).append(_Slot(entry.value, entry.span))
    return slots


def _cod_slots(text: str) -> dict[str, list[_Slot]]:
    slots: dict[str, list[_Slot]] = {}
    for entry in parse_cod(text).entries:
        slots.setdefault(entry.name.lower(), []).append(
            _Slot(entry.value, entry.span, options=entry.options, bounds=entry.bounds, places=entry.places))
    return slots


def _cod_value_ok(slot: _Slot, value: str) -> bool:
    """A value for a Call of Duty text file: plain words, and one the file itself lists for that setting."""
    if not COD_VALUE.fullmatch(value):
        return False
    if slot.options:
        return value in slot.options
    if slot.bounds is not None:  # written as the file writes that setting: "1", or "0.900000" with its places
        whole = r"-?(?:0|[1-9][0-9]{0,8})"
        form = whole if slot.places == 0 else whole + r"\.[0-9]{" + str(slot.places) + "}"
        if not re.fullmatch(form, value, re.ASCII):
            return False
        return slot.bounds[0] <= float(value) <= slot.bounds[1]
    return value in {"true", "false"} and slot.value in {"true", "false"}


def _json_slots(text: str) -> dict[str, list[_Slot]]:
    try:
        members = parse_json_object(text).members
    except JsonError as exc:
        raise EditError(f"could not parse: {exc}") from exc
    slots: dict[str, list[_Slot]] = {}
    for member in members:
        # Containers are listed too, so a scalar spelled like one of them counts as a repeat.
        slots.setdefault(member.name.lower(), []).append(_Slot(member.value, member.span, member.kind))
    return slots


def _fits(kind: str, value: str) -> bool:
    """A new JSON value keeps the kind of token it replaces, so the game reads the same type."""
    if kind == "string":
        return True
    if kind == "number":
        return JSON_NUMBER.fullmatch(value) is not None
    if kind == "bool":
        return value in {"true", "false"}
    return False  # null, objects and arrays are never written


SLOT_READERS = {"keyvalues": _keyvalue_slots, "cfg": _cfg_slots, "ini": _ini_slots, "json": _json_slots,
                "cst": _cst_slots, "codtxt": _cod_slots}


def _new_kind(value: str) -> str | None:
    """The JSON kind of a value that is added as a new member: only true, false and numbers."""
    if value in {"true", "false"}:
        return "bool"
    return "number" if JSON_NUMBER.fullmatch(value) else None


def _insert_members(text: str, members: list[tuple[str, str]]) -> str:
    """Add ``"key":value`` members after the last member of the one JSON object in ``text``."""
    try:
        existing = parse_json_object(text).members
    except JsonError as exc:
        raise EditError(f"could not parse: {exc}") from exc
    tokens = [f'"{key}":{value}' for key, value in members]
    if existing:
        at = existing[-1].span[1]
        return text[:at] + "," + ",".join(tokens) + text[at:]
    at = text.index("{") + 1  # parse_json_object accepted the text, so it holds the opening brace
    return text[:at] + ",".join(tokens) + text[at:]


class SettingsEditor:
    def read_values(self, raw: bytes, fmt: str) -> dict[str, str]:
        if fmt == PREFS_FORMAT:
            return read_settings(raw)[0]
        slots = self._slots(decode_exact(raw), fmt)
        return {key: found[-1].value for key, found in slots.items()}

    def edit(self, raw: bytes, fmt: str, changes: Mapping[str, str], added: Collection[str] = ()) -> bytes:
        """Replace the values of ``changes``; keys named in ``added`` are not in the file
        and are added (JSON objects only, ``true``, ``false`` or a number)."""
        if fmt == PREFS_FORMAT:
            return edit_settings(raw, changes, added)
        text = decode_exact(raw)
        slots = self._slots(text, fmt)
        replacements: list[tuple[int, int, str]] = []
        insertions: list[tuple[str, str]] = []
        requested = [key.lower() for key in changes]
        if len(set(requested)) != len(requested):
            # Keys are matched without case; two requests for one token would be
            # applied to stale offsets and corrupt the file.
            raise EditError("a setting is named more than once in one change; refusing to edit")
        to_add = {key.lower() for key in added}
        if not to_add <= set(requested):
            raise EditError("a setting to add has no value; refusing to edit")
        for key, value in changes.items():
            if fmt != "codtxt" and not SAFE_VALUE.fullmatch(value):
                raise EditError(f"refusing to write {value!r} for {key}: only plain values are written")
            found = slots.get(key.lower())
            if key.lower() in to_add:
                if fmt != "json":
                    raise EditError(f"{key} is not in the file; settings are only added to JSON files")
                if found:
                    raise EditError(f"{key} is already in the file; refusing to add it again")
                if not SAFE_KEY.fullmatch(key) or _new_kind(value) is None:
                    raise EditError(f"refusing to add {key} = {value!r}: only plain names, true, false or numbers")
                insertions.append((key, value))
                continue
            if not found:
                raise EditError(f"{key} is not in the file")
            if len(found) > 1:
                raise EditError(f"{key} appears more than once; refusing to guess which one the game reads")
            if found[0].kind and not _fits(found[0].kind, value):
                raise EditError(f"refusing to write {value!r} for {key}: the file holds a {found[0].kind} there")
            if fmt == "codtxt" and not _cod_value_ok(found[0], value):
                raise EditError(f"refusing to write {value!r} for {key}: not one of the values the file lists for it")
            start, end = found[0].span
            quoted = fmt != "codtxt" and end > start and text[start] == '"'
            replacements.append((start, end, f'"{value}"' if quoted else value))
        for start, end, token in sorted(replacements, reverse=True):
            text = text[:start] + token + text[end:]
        if insertions:
            text = _insert_members(text, insertions)
        if fmt == "json":
            self._check_json(text, slots, changes, [key.lower() for key, _ in insertions])
        return text.encode("utf-8")

    @staticmethod
    def _check_json(text: str, before: dict[str, list[_Slot]], changes: Mapping[str, str],
                    added: list[str]) -> None:
        """The edited text is still one JSON object with the same members (plus the
        added ones, at the end), and only the requested values differ."""
        after = _json_slots(text)
        wanted = {key.lower(): value for key, value in changes.items()}
        if list(after) != list(before) + added:
            raise EditError("the edit changed the members of the file; refusing to write")
        for key, slots in after.items():
            if key in added:
                if [(s.value, s.kind) for s in slots] != [(wanted[key], _new_kind(wanted[key]))]:
                    raise EditError(f"the edit added {key} in an unexpected way; refusing to write")
                continue
            old = before[key]
            expected = [wanted[key]] if key in wanted else [s.value for s in old]
            if [s.value for s in slots] != expected or [s.kind for s in slots] != [s.kind for s in old]:
                raise EditError(f"the edit changed {key} in an unexpected way; refusing to write")

    @staticmethod
    def _slots(text: str, fmt: str) -> dict[str, list[_Slot]]:
        reader = SLOT_READERS.get(fmt)
        if reader is None:
            raise EditError(f"writing {fmt} files is not supported")
        return reader(text)

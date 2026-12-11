"""A Unity game's PlayerPrefs, as the Windows registry keeps them, and their settings.

Unity keeps a game's PlayerPrefs as the values of one registry key,
``HKCU\\Software\\<company>\\<product>``. Each value's name is the setting's
name followed by ``_h`` and the djb2 hash of the name's UTF-8 bytes
(``h = 5381``, then ``h = (h * 33) ^ byte`` for each byte, kept to 32 bits); the
type tells the kind of setting:

- ``REG_DWORD`` with 4 bytes: a whole number (a signed 32-bit integer);
- ``REG_DWORD`` with 8 bytes: a decimal number, a little-endian double that
  holds a 32-bit float exactly;
- ``REG_BINARY``: text, UTF-8 ending in one NUL byte.

The values of a key are carried as bytes in one canonical form (``serialize``),
so the key can be read, hashed, edited and compared the way a settings file
is. A value longer than MAX_INLINE bytes is carried as its SHA-256 only: it is
never a plain value, so it is never shown or written, and the bytes of a key
stay small.

The settings of a key are the values whose name ends in its own hash, shown
under the name without the suffix. Names of Unity's own services
(``unity.*``) and names holding an account's id are not settings and are left
out. A setting is changed only to a plain value of the same kind: a whole
number for a whole number, a decimal number for a decimal number, and for
text a true/false word for a true/false word or a number for a number. A
setting is never added or removed.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace

from framedoctor.domain.profiles.generic import float32, float32_kept, float32_text, random_ids, value_kind
from framedoctor.domain.profiles.model import PLAIN_VALUE

REG_BINARY = 3
REG_DWORD = 4
INT_BYTES = 4
FLOAT_BYTES = 8
# Bytes of a value carried whole: a plain value (PLAIN_VALUE, 64 characters) with its NUL fits. A longer one is
# carried as its hash.
MAX_INLINE = 128
MAX_VALUES = 5000  # values of a key read at most
_FORMAT = "unity-prefs-1"
_HASHED = re.compile(r"(.+)_h([0-9]{1,10})", re.DOTALL)
_DIGEST = re.compile(r"sha256:([0-9a-f]{64}):([0-9]{1,10})", re.ASCII)
_HEX = re.compile(r"(?:[0-9a-f]{2})*", re.ASCII)
# An id of an account, a player or a machine in a name (a UUID, a long hex id, a number of 8 digits or more), as
# the settings files found in the user's folders are judged: such a setting is kept per account, so it is not
# shown or changed.
_ACCOUNT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{16,}|[0-9]{8,}",
                         re.ASCII | re.IGNORECASE)
_WHOLE = re.compile(r"-?[0-9]{1,10}", re.ASCII)
_DECIMAL = re.compile(r"-?[0-9]{1,18}(?:\.[0-9]{1,9})?", re.ASCII)
_INT32 = (-(2 ** 31), 2 ** 31 - 1)


class PrefsError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RawValue:
    """One value of a registry key as Windows holds it. ``data`` is None for a value carried only as its hash
    (``digest``, ``size``)."""

    name: str
    kind: int
    data: bytes | None
    digest: str = ""
    size: int = 0


def djb2(name: str) -> int:
    """The hash Unity puts after a PlayerPrefs name."""
    h = 5381
    for byte in name.encode("utf-8"):
        h = ((h * 33) ^ byte) & 0xFFFFFFFF
    return h


def setting_name(name: str) -> str | None:
    """The setting a value name holds (the name without its ``_h<hash>``), or None for a value that is not a
    setting: no hash or a wrong one, a Unity service's value, or a name with an account's id."""
    match = _HASHED.fullmatch(name)
    if match is None or djb2(match.group(1)) != int(match.group(2)):
        return None
    setting = match.group(1)
    if setting.lower().startswith("unity.") or _ACCOUNT_ID.search(setting) or random_ids(setting):
        return None
    return setting


def carried(name: str, kind: int, data: bytes) -> RawValue:
    """A value as it is carried: whole, or as its hash when longer than MAX_INLINE bytes."""
    if len(data) > MAX_INLINE:
        return RawValue(name, kind, None, hashlib.sha256(data).hexdigest(), len(data))
    return RawValue(name, kind, bytes(data))


def serialize(values: Iterable[RawValue]) -> bytes:
    """The canonical bytes of a key's values: the same values always give the same bytes."""
    rows = []
    for value in sorted(values, key=lambda v: (v.name.casefold(), v.name)):
        field = value.data.hex() if value.data is not None else f"sha256:{value.digest}:{value.size}"
        rows.append([value.name, value.kind, field])
    if len(rows) > MAX_VALUES:
        raise PrefsError(f"more than {MAX_VALUES} values")
    return json.dumps({"format": _FORMAT, "values": rows}, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def deserialize(raw: bytes) -> list[RawValue]:
    """The values ``serialize`` wrote; PrefsError for anything else."""
    try:
        document = json.loads(raw.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PrefsError("not the values of a registry key") from exc
    if not isinstance(document, dict) or document.get("format") != _FORMAT or set(document) != {"format", "values"}:
        raise PrefsError("not the values of a registry key")
    rows = document["values"]
    if not isinstance(rows, list) or len(rows) > MAX_VALUES:
        raise PrefsError("not the values of a registry key")
    values: list[RawValue] = []
    seen: set[str] = set()
    for row in rows:
        # The key's unnamed (Default) value has an empty name; it is carried like any value that is not a setting.
        if (not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], str)
                or type(row[1]) is not int or not isinstance(row[2], str)):
            raise PrefsError("not the values of a registry key")
        name, kind, field = row
        if name.casefold() in seen:  # Windows keeps one value per name, letter case ignored
            raise PrefsError(f"the value {name!r} is there twice")
        seen.add(name.casefold())
        digest = _DIGEST.fullmatch(field)
        if digest is not None:
            values.append(RawValue(name, kind, None, digest.group(1), int(digest.group(2))))
        elif _HEX.fullmatch(field):
            values.append(RawValue(name, kind, bytes.fromhex(field)))
        else:
            raise PrefsError("not the values of a registry key")
    return values


def _decimal_text(data: bytes) -> str | None:
    """A decimal number as the game's menu would show it (see float32_text); None for a double that is not a
    32-bit float (Unity writes no such value) and for one too small or too precise to show plainly."""
    return float32_text(struct.unpack("<d", data)[0])


def _text(data: bytes) -> str | None:
    """The text of a string value: UTF-8 ending in exactly one NUL; None for anything else."""
    if not data.endswith(b"\x00") or b"\x00" in data[:-1]:
        return None
    try:
        return data[:-1].decode("utf-8")
    except UnicodeDecodeError:
        return None


def setting_value(value: RawValue) -> str | None:
    """The value of a setting as text, or None for a value that is not one of Unity's three kinds."""
    if value.kind == REG_DWORD and value.data is not None:
        if len(value.data) == INT_BYTES:
            return str(struct.unpack("<i", value.data)[0])
        if len(value.data) == FLOAT_BYTES:
            return _decimal_text(value.data)
        return None
    if value.kind == REG_BINARY:
        if value.data is None:
            return f"({value.size} bytes)"  # too long to carry whole: shown as text, never changed
        return _text(value.data)
    return None


def _settings(values: list[RawValue]) -> dict[str, list[int]]:
    """Setting name (lower case) -> the positions in ``values`` of the values holding it."""
    found: dict[str, list[int]] = {}
    for index, value in enumerate(values):
        name = setting_name(value.name)
        if name is not None and setting_value(value) is not None:
            found.setdefault(name.lower(), []).append(index)
    return found


def read_settings(raw: bytes) -> tuple[dict[str, str], frozenset[str], frozenset[str]]:
    """The settings of a key (name -> value as text), the names, in lower case, that two values hold (which one
    Unity reads is not known, so neither is changed), and the names, in lower case, kept as 32-bit floats."""
    values = deserialize(raw)
    settings: dict[str, str] = {}
    counts: Counter[str] = Counter()
    floats: set[str] = set()
    for value in values:
        name = setting_name(value.name)
        text = setting_value(value) if name is not None else None
        if name is None or text is None:
            continue
        settings[name] = text
        counts[name.lower()] += 1
        if value.kind == REG_DWORD and value.data is not None and len(value.data) == FLOAT_BYTES:
            floats.add(name.lower())
    return settings, frozenset(name for name, count in counts.items() if count > 1), frozenset(floats)


def _encoded(value: RawValue, new: str) -> bytes:
    """The bytes of ``new`` in the kind ``value`` already has."""
    if value.data is None:
        raise PrefsError(f"{new!r} is not written: the value there is too long to carry")
    if value.kind == REG_DWORD and len(value.data) == INT_BYTES:
        if not _WHOLE.fullmatch(new) or not _INT32[0] <= int(new) <= _INT32[1]:
            raise PrefsError(f"{new!r} is not a whole number the game can hold")
        return struct.pack("<i", int(new))
    if value.kind == REG_DWORD and len(value.data) == FLOAT_BYTES:
        if not _DECIMAL.fullmatch(new):
            raise PrefsError(f"{new!r} is not a decimal number")
        if float32_kept(new) is None:
            raise PrefsError(f"{new!r} has more digits than the game keeps, or is too large")
        return struct.pack("<d", float32(float(new)))
    old = setting_value(value)
    kind = value_kind(old)
    if value.kind != REG_BINARY or old is None or kind is None or value_kind(new) != kind:
        raise PrefsError(f"refusing to write {new!r}: the game keeps another kind of value there")
    return new.encode("ascii") + b"\x00"


def edit_settings(raw: bytes, changes: Mapping[str, str], added: Collection[str] = ()) -> bytes:
    """The key's values with the settings of ``changes`` set; every other value stays as it is."""
    if added:
        raise PrefsError("settings are never added to a game's registry values")
    values = deserialize(raw)
    settings = _settings(values)
    requested = [key.lower() for key in changes]
    if len(set(requested)) != len(requested):
        raise PrefsError("a setting is named more than once in one change; refusing to edit")
    for key, new in changes.items():
        if not PLAIN_VALUE.fullmatch(new):
            raise PrefsError(f"refusing to write {new!r} for {key}: only plain values are written")
        found = settings.get(key.lower())
        if not found:
            raise PrefsError(f"{key} is not among the game's registry values")
        if len(found) > 1:
            raise PrefsError(f"{key} is held by more than one value; refusing to guess which one the game reads")
        value = values[found[0]]
        values[found[0]] = replace(value, data=_encoded(value, new))
    return serialize(values)

"""Reading pieces shared by the per-game settings readers (read-only)."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from framedoctor.application.scan import FoundFile
from framedoctor.domain.profiles import GameProfile
from framedoctor.infrastructure.formats.ini_lines import IniError
from framedoctor.infrastructure.formats.json_object import JsonError
from framedoctor.infrastructure.formats.keyvalues import KeyValuesError
from framedoctor.infrastructure.privacy import redact_path, redact_text
from framedoctor.infrastructure.processes import running_names

MAX_SETTINGS_BYTES = 4 * 1024 * 1024
UTF16_32_BOMS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")


def decode_settings(raw: bytes) -> str:
    """Settings files are UTF-8 (optionally with a BOM) plus, for Source engine
    games, one trailing NUL. Anything else is refused rather than guessed."""
    body = raw.rstrip(b"\x00")
    if raw.startswith(UTF16_32_BOMS) or body.count(b"\x00") > len(body) // 10:
        raise UnicodeError("unsupported encoding (UTF-16 or UTF-32)")
    return raw.decode("utf-8-sig")


def read_settings_file(file_id: str, path: Path, parse: Callable[[str], Mapping[str, str]]) -> FoundFile:
    label = redact_path(path)
    if not path.is_file():
        return FoundFile(file_id, path, label, exists=False)
    try:
        stat = path.stat()
        if stat.st_size > MAX_SETTINGS_BYTES:
            return FoundFile(file_id, path, label, exists=True, size=stat.st_size, error="file is too large")
        raw = path.read_bytes()
        values = parse(decode_settings(raw))
        modified = datetime.fromtimestamp(stat.st_mtime).astimezone()
    except UnicodeError as exc:
        reason = str(exc) if "encoding" in str(exc) else "not UTF-8 text (unsupported encoding)"
        return FoundFile(file_id, path, label, exists=True, error=reason)
    except (KeyValuesError, IniError, JsonError) as exc:
        # The parser quotes the file's own text, which may hold a profile path; the error is saved with the scan.
        return FoundFile(file_id, path, label, exists=True, error=f"could not parse: {redact_text(str(exc))}")
    except (OSError, OverflowError, ValueError) as exc:
        # The OS message names the full path; the label already says which file.
        return FoundFile(file_id, path, label, exists=True, error=f"could not read: {redact_text(str(exc))}")
    return FoundFile(
        file_id,
        path,
        label,
        exists=True,
        values=values,
        size=stat.st_size,
        modified=modified,
        read_only=not os.access(path, os.W_OK),
        notes=("contains a UTF-8 BOM",) if raw.startswith(b"\xef\xbb\xbf") else (),
    )


def running_processes(profile: GameProfile) -> tuple[str, ...]:
    """Game, anti-cheat and launcher processes of this profile running now."""
    try:
        return tuple(running_names((*profile.process_names, *profile.launcher_process_names)))
    except OSError:
        return ()  # the scan only reports this; the write gate (RunningProcessNames) fails closed instead

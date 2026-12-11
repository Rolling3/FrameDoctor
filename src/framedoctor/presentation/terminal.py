"""The one filter between FrameDoctor and the terminal.

Everything the command line prints passes through it:
- the profile folder and user-name path components are masked
  (``infrastructure/privacy.py``), so pasted output does not carry the name;
- control characters (C0, DEL, C1), bidirectional-text controls and the
  invisible marks that break lines or hide text (line and paragraph
  separators, zero-width space, word joiners, tag characters) are shown as
  escapes. Process names, notes and values can come from files someone else
  made (a shared capture, a settings file), and an escape sequence in them
  must not retitle the terminal, move the cursor or overwrite earlier lines.
  The zero-width joiner and non-joiner are kept: Persian and Arabic words and
  emoji need them.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, TextIO

from framedoctor.infrastructure.privacy import redact_text


def command(words: str) -> str:
    """A FrameDoctor command as the player types it here: the console program next to the window in the built
    program, the source checkout's command otherwise."""
    program = "framedoctor-cli" if getattr(sys, "frozen", False) else "uv run framedoctor"
    return f"{program} {words}"

# Line feed and tab are kept; everything else in these ranges is shown as an escape.
_UNSAFE = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u180e\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064"
    r"\u2066-\u206f\ufeff\U000e0000-\U000e007f]"
)


def _escape_char(char: str) -> str:
    code = ord(char)
    if code < 0x100:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}"


def _escape(match: re.Match[str]) -> str:
    return _escape_char(match.group())


_KEPT_FORMAT = "\u200c\u200d"  # the joiners Persian and Arabic words and emoji need


def terminal_safe(text: str) -> str:
    text = _UNSAFE.sub(_escape, text)
    if text.isascii():
        return text
    # Every other format character (category Cf: soft hyphen, Arabic number signs, interlinear annotation,
    # musical formatting) is invisible too, so the list above need not name them one by one.
    return "".join(_escape_char(c) if unicodedata.category(c) == "Cf" and c not in _KEPT_FORMAT else c for c in text)


def for_terminal(text: str) -> str:
    # Escape first: a control character right after the profile path would
    # otherwise hide the path boundary from the redactor.
    return redact_text(terminal_safe(text))


def for_line(text: str) -> str:
    """:func:`for_terminal` for text shown on one line (a name in a list, a value in a cell): a line feed or
    tab in it would forge a second line or push text out of view, so each becomes a space."""
    return for_terminal(text).replace("\n", " ").replace("\t", " ")


class SafeTextStream:
    """Wraps a text stream; every write goes through :func:`for_terminal`."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def write(self, text: str) -> int:
        self._stream.write(for_terminal(text))
        return len(text)

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


@contextmanager
def safe_output() -> Iterator[None]:
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = SafeTextStream(out), SafeTextStream(err)  # type: ignore[assignment]
    try:
        yield
    finally:
        sys.stdout, sys.stderr = out, err

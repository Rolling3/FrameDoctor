"""Paths read from the registry or from other programs' files, accepted only when they are local.

Looking at a network path (``\\\\server\\share``) makes Windows contact that
server and offer the user's credentials, so a path that came from data any
program can write is used only when it is an absolute path on a local drive.
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath


def local_absolute(value: object) -> Path | None:
    """``value`` as a Path when it is an absolute local path; None for anything else."""
    if not isinstance(value, str) or not value or any(ord(ch) < 32 for ch in value):
        return None
    if value.startswith(("\\\\", "//", "\\/", "/\\")):
        return None  # UNC and device paths
    pure = PureWindowsPath(value)
    if not pure.drive or not pure.root or len(pure.drive) != 2 or pure.drive[1] != ":":
        return None
    return Path(value)

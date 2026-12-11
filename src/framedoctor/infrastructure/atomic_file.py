"""Atomic file replacement: write to a temporary file in the same folder, flush
it to disk, then rename it over the target in one step.

On Windows the rename fails while another process (an antivirus scanner, an
indexer) holds the target open without delete sharing; that usually clears
within milliseconds, so the rename is retried briefly before giving up.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

REPLACE_ATTEMPTS = 5
REPLACE_BACKOFF_S = 0.05


def _replace_with_retry(source: Path, target: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_BACKOFF_S * (attempt + 1))


# The name temp_beside gives a temporary file: ".<target name>.<8 random characters>.tmp" (tempfile's own alphabet).
TEMP_NAME = re.compile(r"\.(?P<target>.+)\.[a-z0-9_]{8}\.tmp", re.ASCII)


def temp_beside(path: Path, data: bytes) -> Path:
    """A new temporary file in ``path``'s folder (so on the same volume) holding ``data``, flushed to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)  # fdopen did not take the descriptor; Windows cannot delete an open file
            raise
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        remove_quietly(tmp)
        raise
    return tmp


def remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # the original error matters more than a leftover temp file


def write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = temp_beside(path, data)
    try:
        _replace_with_retry(tmp, path)
    except BaseException:
        remove_quietly(tmp)
        raise


def write_text_atomic(path: Path, text: str) -> None:
    """UTF-8 without BOM, LF line endings kept exactly as given.

    Text from the operating system (process, device or registry names) can hold
    an unpaired surrogate, which UTF-8 cannot encode; it is written as "?" so
    one odd name never stops a session or a scan from being saved.
    """
    write_bytes_atomic(path, text.encode("utf-8", errors="replace"))

"""A lock every FrameDoctor process shares: two windows, or the window and the command line.

The lock is a byte range of a small file next to the data it guards. Windows
drops a byte-range lock when its handle closes, so a process that ends while
holding it never leaves the data locked.
"""

from __future__ import annotations

import msvcrt
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from framedoctor.application.errors import BusyError, WriteBlockedError

WAIT_SECONDS = 10.0
_POLL_SECONDS = 0.05
_in_process: dict[str, threading.Lock] = {}
_in_process_guard = threading.Lock()


def _thread_lock(path: Path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(path))
    with _in_process_guard:
        return _in_process.setdefault(key, threading.Lock())


@contextmanager
def exclusive(path: Path, what: str, wait: float | None = None) -> Iterator[None]:
    """Hold the lock at ``path`` for the block; BusyError when another holder keeps it past ``wait`` seconds."""
    wait = WAIT_SECONDS if wait is None else wait
    busy = BusyError(f"another FrameDoctor window is changing {what} right now; try again when it finishes")
    local = _thread_lock(path)
    if not local.acquire(timeout=wait):
        raise busy
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_BINARY | os.O_NOINHERIT, 0o600)
        except OSError as exc:  # said without the path, as every message of a write is
            raise WriteBlockedError(f"the lock for {what} cannot be used ({type(exc).__name__}: "
                                    f"{exc.strerror or 'no reason given'}); nothing was changed") from None
        try:
            deadline = time.monotonic() + wait
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise busy from None
                    time.sleep(_POLL_SECONDS)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)
    finally:
        local.release()

"""Open a file so that nobody can modify, rename or delete it while we hold it.

Used to close the gap between "verify the PresentMon hash" and "run PresentMon":
the executable is hashed through a handle opened with read-only sharing, and
the handle stays open until the process has exited, so the file that runs is
the file that was verified.
"""

from __future__ import annotations

import ctypes
import hashlib
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CHUNK = 64 * 1024


def _kernel32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


@contextmanager
def locked_for_reading(path: Path) -> Iterator[str]:
    """Hold ``path`` open with read-only sharing and yield its SHA-256."""
    if sys.platform != "win32":
        raise OSError("file locking for execution is only implemented on Windows")
    kernel32 = _kernel32()
    handle = kernel32.CreateFileW(
        str(path), GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None
    )
    if handle in (None, INVALID_HANDLE_VALUE):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    try:
        digest = hashlib.sha256()
        buffer = ctypes.create_string_buffer(CHUNK)
        read = wintypes.DWORD(0)
        while True:
            if not kernel32.ReadFile(handle, buffer, CHUNK, ctypes.byref(read), None):
                raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
            if read.value == 0:
                break
            digest.update(buffer.raw[: read.value])
        yield digest.hexdigest()
    finally:
        kernel32.CloseHandle(handle)

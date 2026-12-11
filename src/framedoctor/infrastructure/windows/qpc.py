"""QueryPerformanceCounter: the clock PresentMon timestamps use.

Reading QPC directly (instead of relying on how a Python version maps
``time.perf_counter``) keeps frame and sensor timestamps on exactly the same
counter and epoch (ticks since boot).
"""

from __future__ import annotations

import ctypes
import functools
import sys


def _kernel32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    if sys.platform != "win32":
        raise OSError("QueryPerformanceCounter is only available on Windows")
    return ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]


@functools.cache
def qpc_frequency() -> int:
    value = ctypes.c_int64()
    if not _kernel32().QueryPerformanceFrequency(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return value.value


def qpc_ticks() -> int:
    value = ctypes.c_int64()
    if not _kernel32().QueryPerformanceCounter(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return value.value


def qpc_seconds() -> float:
    return qpc_ticks() / qpc_frequency()

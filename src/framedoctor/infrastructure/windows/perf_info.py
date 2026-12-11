"""System commit charge through ``GetPerformanceInfo`` (psapi)."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

MB = 1024 * 1024


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_uint32),
        ("ProcessCount", ctypes.c_uint32),
        ("ThreadCount", ctypes.c_uint32),
    ]


@dataclass(frozen=True, slots=True)
class CommitCharge:
    used_mb: float
    limit_mb: float
    peak_mb: float  # highest commit since boot


def read_commit_charge() -> CommitCharge:
    if sys.platform != "win32":
        raise OSError("GetPerformanceInfo is only available on Windows")
    info = _PerformanceInformation()
    info.cb = ctypes.sizeof(info)
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):  # type: ignore[attr-defined]
        raise ctypes.WinError()  # type: ignore[attr-defined]
    page = info.PageSize
    return CommitCharge(
        used_mb=info.CommitTotal * page / MB,
        limit_mb=info.CommitLimit * page / MB,
        peak_mb=info.CommitPeak * page / MB,
    )

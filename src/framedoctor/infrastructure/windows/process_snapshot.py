"""All processes' CPU time, page faults and memory in one system call.

``psutil`` opens every process separately; on Windows that costs about 2 ms
per process (over 600 ms for 300 processes), far too slow for a 250 ms
sampler. ``NtQuerySystemInformation(SystemProcessInformation)`` returns the
same counters for every process at once, the way Task Manager reads them, and
needs no access rights to the processes themselves.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

SYSTEM_PROCESS_INFORMATION_CLASS = 5
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
INITIAL_BUFFER = 1 << 20
MAX_BUFFER = 64 << 20


class _UnicodeString(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


class _SystemProcessInformation(ctypes.Structure):
    # Layout from the Windows SDK (winternl.h) and the documented extended fields.
    _fields_ = [
        ("NextEntryOffset", wintypes.ULONG),
        ("NumberOfThreads", wintypes.ULONG),
        ("WorkingSetPrivateSize", ctypes.c_int64),
        ("HardFaultCount", wintypes.ULONG),
        ("NumberOfThreadsHighWatermark", wintypes.ULONG),
        ("CycleTime", ctypes.c_uint64),
        ("CreateTime", ctypes.c_int64),
        ("UserTime", ctypes.c_int64),
        ("KernelTime", ctypes.c_int64),
        ("ImageName", _UnicodeString),
        ("BasePriority", wintypes.LONG),
        ("UniqueProcessId", ctypes.c_void_p),
        ("InheritedFromUniqueProcessId", ctypes.c_void_p),
        ("HandleCount", wintypes.ULONG),
        ("SessionId", wintypes.ULONG),
        ("UniqueProcessKey", ctypes.c_void_p),
        ("PeakVirtualSize", ctypes.c_size_t),
        ("VirtualSize", ctypes.c_size_t),
        ("PageFaultCount", wintypes.ULONG),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivatePageCount", ctypes.c_size_t),
    ]


@dataclass(frozen=True, slots=True)
class ProcessCounters:
    pid: int
    name: str
    cpu_time_100ns: int  # user + kernel, all threads
    hard_faults: int  # page faults that needed disk I/O, since process start
    private_bytes: int  # commit charge of the process
    working_set_bytes: int


def _ntdll() -> ctypes.WinDLL:  # type: ignore[name-defined]
    if sys.platform != "win32":
        raise OSError("NtQuerySystemInformation is only available on Windows")
    return ctypes.WinDLL("ntdll")  # type: ignore[attr-defined]


def _query(ntdll: ctypes.WinDLL, size: int) -> tuple[ctypes.Array[ctypes.c_char], int]:  # type: ignore[name-defined]
    buffer = ctypes.create_string_buffer(size)
    needed = wintypes.ULONG(0)
    status = ntdll.NtQuerySystemInformation(
        SYSTEM_PROCESS_INFORMATION_CLASS, buffer, size, ctypes.byref(needed)
    ) & 0xFFFFFFFF
    return buffer, status if status else 0


def snapshot() -> list[ProcessCounters]:
    ntdll = _ntdll()
    ntdll.NtQuerySystemInformation.restype = ctypes.c_long
    size = INITIAL_BUFFER
    while True:
        buffer, status = _query(ntdll, size)
        if status == 0:
            break
        if status != STATUS_INFO_LENGTH_MISMATCH or size >= MAX_BUFFER:
            raise OSError(f"NtQuerySystemInformation failed with status 0x{status:08X}")
        size *= 2
    return walk(buffer)


def _valid_text(name: str) -> str:
    """Windows names are UTF-16 and may hold an unpaired surrogate, which no
    UTF-8 file can store; it becomes U+FFFD so the name can still be saved."""
    return name.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def walk(buffer: ctypes.Array[ctypes.c_char]) -> list[ProcessCounters]:
    """Read the entries of a filled SystemProcessInformation buffer.

    The kernel writes the offsets, but every entry and name is still checked
    to lie inside the buffer, so an unexpected layout ends in OSError instead
    of a read outside it.
    """
    result: list[ProcessCounters] = []
    base, end = ctypes.addressof(buffer), ctypes.addressof(buffer) + len(buffer)
    entry_size = ctypes.sizeof(_SystemProcessInformation)
    offset = 0
    while True:
        if base + offset + entry_size > end:
            raise OSError("process list entry lies outside the buffer")
        info = _SystemProcessInformation.from_address(base + offset)
        pid = info.UniqueProcessId or 0
        if info.ImageName.Buffer and info.ImageName.Length:
            start = info.ImageName.Buffer
            if start < base or start + info.ImageName.Length > end:
                raise OSError("process name lies outside the buffer")
            name = _valid_text(ctypes.wstring_at(start, info.ImageName.Length // 2))
        else:
            name = "System Idle Process" if pid == 0 else ""
        result.append(
            ProcessCounters(
                pid=pid,
                name=name,
                cpu_time_100ns=info.UserTime + info.KernelTime,
                hard_faults=info.HardFaultCount,
                private_bytes=info.PagefileUsage,
                working_set_bytes=info.WorkingSetSize,
            )
        )
        if not info.NextEntryOffset:
            break
        if info.NextEntryOffset < entry_size:
            raise OSError("process list entries overlap")
        offset += info.NextEntryOffset
    return result

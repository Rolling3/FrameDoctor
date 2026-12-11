"""Full paths of the Windows programs FrameDoctor starts.

A program started by bare name (``powershell.exe``) is searched in the current
folder before PATH. FrameDoctor's default home is the current folder and a
capture may run from an elevated shell, so a file of that name there would run
with those rights. Helpers therefore start by full path from the system folder,
with the system folder as working folder. The system folder comes from
``GetSystemDirectoryW``, not from an environment variable.

Every helper is also started with ``NO_WINDOW``. Their output goes into pipes
that FrameDoctor reads, so none of them needs a window, and a console program
started from the window program (which has no console of its own) would
otherwise open a terminal window of its own on every scan.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# The variables Windows PowerShell gets from FrameDoctor's own environment; everything else is left out.
POWERSHELL_VARIABLES = (
    "SystemRoot", "SystemDrive", "windir", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "CommonProgramFiles", "COMPUTERNAME", "USERNAME",
    "USERDOMAIN", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "ComSpec", "PATHEXT",
)


@lru_cache(maxsize=1)
def system_directory() -> Path:
    if sys.platform != "win32":
        raise OSError("the Windows system folder exists only on Windows")
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    function = kernel32.GetSystemDirectoryW
    function.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    function.restype = wintypes.UINT
    buffer = ctypes.create_unicode_buffer(32768)
    length = function(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return Path(buffer.value)


def system_program(name: str) -> str:
    return str(system_directory() / name)


def powershell() -> str:
    return str(system_directory() / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def powershell_environment() -> dict[str, str]:
    """A small, fixed environment for Windows PowerShell.

    PowerShell loads a command's module from the first folder on PSModulePath
    that has one by that name. An inherited value can list other modules first:
    a PowerShell 7 window puts its own there, and Windows PowerShell cannot load
    them ("the module could not be loaded"), so every command from them fails.
    Only the system's own module folder and the system folders are given.
    """
    system = system_directory()
    env = {name: os.environ[name] for name in POWERSHELL_VARIABLES if name in os.environ}
    env.setdefault("SystemRoot", str(system.parent))  # PowerShell does not start without it
    env["PATH"] = f"{system};{system / 'WindowsPowerShell' / 'v1.0'}"
    env["PSModulePath"] = str(system / "WindowsPowerShell" / "v1.0" / "Modules")
    return env

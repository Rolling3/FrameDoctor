"""Who may start an ETW trace session: administrators and members of the
built-in "Performance Log Users" group (well-known SID S-1-5-32-559).

Only reads the current access token. Never changes group membership.
"""

from __future__ import annotations

import csv
import ctypes
import io
import subprocess
import sys
from dataclasses import dataclass

from framedoctor.domain.system import ADD_TO_GROUP_COMMAND, PERFORMANCE_LOG_USERS_SID
from framedoctor.infrastructure.windows.system_programs import NO_WINDOW, system_directory, system_program

__all__ = ["ADD_TO_GROUP_COMMAND", "PERFORMANCE_LOG_USERS_SID", "CapturePrivileges", "read_capture_privileges"]

HIGH_INTEGRITY_SID = "S-1-16-12288"


@dataclass(frozen=True, slots=True)
class CapturePrivileges:
    is_elevated: bool
    in_performance_log_users: bool

    @property
    def can_start_trace(self) -> bool:
        return self.is_elevated or self.in_performance_log_users


def token_group_sids(whoami_csv: str) -> set[str]:
    """SIDs from ``whoami /groups /fo csv /nh`` output (columns: name, type, SID, attributes)."""
    sids: set[str] = set()
    for row in csv.reader(io.StringIO(whoami_csv)):
        if len(row) >= 3 and row[2].startswith("S-1-"):
            sids.add(row[2].strip())
    return sids


def _is_user_an_admin() -> bool:
    if sys.platform != "win32":
        return False
    return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]


def read_capture_privileges() -> CapturePrivileges:
    result = subprocess.run(
        [system_program("whoami.exe"), "/groups", "/fo", "csv", "/nh"],
        capture_output=True,
        text=True,
        encoding="oem",  # console programs print in the OEM code page
        errors="replace",
        timeout=30,
        check=False,
        cwd=system_directory(),
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise OSError(f"whoami failed with exit code {result.returncode}")
    sids = token_group_sids(result.stdout)
    return CapturePrivileges(
        is_elevated=_is_user_an_admin() or HIGH_INTEGRITY_SID in sids,
        in_performance_log_users=PERFORMANCE_LOG_USERS_SID in sids,
    )

"""Open a page of Windows settings for the player (it only opens the page; nothing is changed).

Only the fixed targets below are accepted, so a note can never make the program
open an address or start a program of anyone's choosing.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from typing import Any

from framedoctor.infrastructure.windows.system_programs import NO_WINDOW, system_directory, system_program

PERFORMANCE_OPTIONS = "performance-options"
URI_TARGETS = frozenset({
    "ms-settings:gaming-gamemode",
    "ms-settings:display-advancedgraphics",
    "ms-settings:display",
    "windowsdefender://ransomwareprotection",
})
TARGETS = URI_TARGETS | {PERFORMANCE_OPTIONS}


def open_settings_page(target: str, startfile: Callable[[str], None] | None = None,
                       popen: Callable[..., Any] = subprocess.Popen) -> None:
    """Open ``target`` (one of TARGETS); anything else is a ValueError and opens nothing."""
    if target in URI_TARGETS:
        (startfile or os.startfile)(target)  # type: ignore[attr-defined]
    elif target == PERFORMANCE_OPTIONS:
        popen([system_program("SystemPropertiesPerformance.exe")], cwd=str(system_directory()), creationflags=NO_WINDOW)
    else:
        raise ValueError(f"not a settings page FrameDoctor opens: {target!r}")

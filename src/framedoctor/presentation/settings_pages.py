"""Which Windows settings page each system note can open.

A note's button only opens the page; the player changes the setting there.
``capture_permission`` has no page: its note carries the command to run.
"""

from __future__ import annotations

SETTINGS_PAGES: dict[str, str] = {
    "game_mode": "ms-settings:gaming-gamemode",
    "hags": "ms-settings:display-advancedgraphics",
    "gpu_preference": "ms-settings:display-advancedgraphics",
    "virtual_adapters": "ms-settings:display",
    "page_file": "performance-options",  # SystemPropertiesPerformance.exe
    "cfa": "windowsdefender://ransomwareprotection",
}

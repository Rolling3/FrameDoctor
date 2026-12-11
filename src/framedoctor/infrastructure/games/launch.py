"""Start a Steam game by asking Steam to run it (``steam://rungameid/<app id>``).

Steam starts the game itself, with its own launch options; FrameDoctor never starts a game program, and
the address is built here from digits only, so no other address can be opened through this module.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from framedoctor.infrastructure.games.steam import is_app_id

APP_ID = re.compile(r"[0-9]{1,10}", re.ASCII)  # a Steam app id is a 32-bit number
URI = re.compile(r"steam://rungameid/([0-9]{1,10})", re.ASCII)


def steam_uri(app_id: str) -> str:
    """The address that makes Steam run the game; a ValueError for anything but 1 to 10 ASCII digits that fit 32 bits."""
    if not (APP_ID.fullmatch(app_id) and is_app_id(app_id)):
        raise ValueError(f"not a Steam app id: {app_id!r}")
    return f"steam://rungameid/{app_id}"


def launch(uri: str, startfile: Callable[[str], None] | None = None) -> None:
    """Hand ``uri`` to Windows, which gives it to Steam. Only the address ``steam_uri`` builds is accepted."""
    match = URI.fullmatch(uri)
    if match is None or not is_app_id(match.group(1)):
        raise ValueError(f"not a Steam run address: {uri!r}")
    (startfile or os.startfile)(uri)  # type: ignore[attr-defined]

"""Profile modes: the same game tuned for frame rate, for a balance, or for picture quality.

Every mode keeps the rules that hold for all of them: the render resolution
stays at native, V-Sync stays off and latency options stay on. Only the
visual options move, and only to values the game's own menu writes. Texture
detail and memory budgets follow the GPU's video memory when it is known;
when it is not, the game's own preset value is used.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum

from framedoctor.domain.hardware import Hardware
from framedoctor.domain.profiles.model import Recommendation


class Mode(Enum):
    PERFORMANCE = "performance"  # highest, steadiest frame rate
    BALANCED = "balanced"  # medium visuals where they cost little
    QUALITY = "quality"  # high visuals, still at native resolution and without V-Sync


DEFAULT_MODE = Mode.PERFORMANCE
MODE_IDS = tuple(m.value for m in Mode)

Tuner = Callable[[Mode, Hardware], tuple[Recommendation, ...]]


def pick(mode: Mode, performance: str, balanced: str, quality: str) -> str:
    return {Mode.PERFORMANCE: performance, Mode.BALANCED: balanced, Mode.QUALITY: quality}[mode]

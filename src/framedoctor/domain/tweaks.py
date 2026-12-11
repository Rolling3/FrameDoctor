"""Tweaks: the setting changes a profile proposes and the user approved.

A tweak is only built from a proposed change (the file differs from the
profile, the value is one the in-game menu can produce, and the file is one
FrameDoctor may write). Launcher files are never written.

For a game without a profile of its own, ``hand_change`` also builds one tweak
from a value the user typed for a setting already in a found file: the profile
it returns holds a rule that accepts exactly that value, so the change passes
the same ``check_tweaks`` and apply steps as every other.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from framedoctor.domain.profiles import (
    GameProfile,
    Recommendation,
    SettingComparison,
    ValueRange,
    proposed_changes,
    same_value,
)
from framedoctor.domain.profiles.generic import NOT_PLAIN, edit_problem, hand_value
from framedoctor.domain.profiles.model import BY_HAND


def _same_number_or_text(a: str, b: str | None) -> bool:
    return b is not None and same_value(a, b)


class TweakError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Tweak:
    file_id: str
    key: str
    expected: str  # the value the file must still hold when the change is applied
    value: str  # the value to write
    menu_label: str
    # The key is not in the file (``expected`` is the value the game uses then) and the
    # change adds it; the file must still lack the key when the change is applied.
    added: bool = False


def writable_files(profile: GameProfile) -> set[str]:
    return {f.file_id for f in profile.files if f.writable}


def build_tweaks(
    profile: GameProfile,
    comparisons: Sequence[SettingComparison],
    only: Collection[str] | None = None,
) -> list[Tweak]:
    writable = writable_files(profile)
    candidates = [c for c in proposed_changes(comparisons) if c.recommendation.file in writable]
    if only is not None:  # letter case is ignored, as the game reads its keys and as 'set' takes one
        keys = {c.recommendation.key.lower() for c in candidates}
        unknown = sorted(key for key in only if key.lower() not in keys)
        if unknown:
            raise TweakError(f"not a proposed change: {', '.join(unknown)}")
        wanted = {key.lower() for key in only}
        candidates = [c for c in candidates if c.recommendation.key.lower() in wanted]
    return [
        Tweak(
            file_id=c.recommendation.file,
            key=c.recommendation.key,
            expected=c.current or "",
            value=c.recommendation.recommended,
            menu_label=c.recommendation.menu_label,
            added=c.from_default,
        )
        for c in candidates
    ]


def check_tweaks(profile: GameProfile, tweaks: Sequence[Tweak]) -> None:
    """Every tweak must match a menu-producible recommendation of this profile,
    target a writable file, and carry a value inside the recommendation's range."""
    if not tweaks:
        raise TweakError("nothing to apply")
    writable = writable_files(profile)
    recommendations = {(r.file, r.key): r for r in profile.recommendations}
    for tweak in tweaks:
        rec = recommendations.get((tweak.file_id, tweak.key))
        if rec is None or not rec.menu_producible:
            raise TweakError(f"{tweak.key} is not a setting this profile may change")
        if tweak.file_id not in writable:
            raise TweakError(f"{tweak.file_id} is never written by FrameDoctor")
        if not rec.allowed.accepts(tweak.value):
            raise TweakError(f"{tweak.value!r} is outside the allowed values for {tweak.key}")
        # Equal as a number is not enough: "1e2" or "+1" pass the range but are not what the menu writes.
        if tweak.value != rec.recommended:
            raise TweakError(f"{tweak.value!r} is not the value the game's menu writes for {tweak.key}")
        if tweak.added and (rec.absent is None or tweak.expected != rec.absent):
            raise TweakError(f"{tweak.key} cannot be added: the profile does not say what its absence means")
        if tweak.added and _same_number_or_text(tweak.value, rec.absent):
            raise TweakError(f"{tweak.key} already has this value while it is not in the file")
    keys = [(t.file_id, t.key.lower()) for t in tweaks]
    if len(keys) != len(set(keys)):
        raise TweakError("the same setting appears twice")


class HandEditError(TweakError):
    """A hand-typed value is refused; ``reason`` is one of the reason ids of ``profiles.generic``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def hand_change(profile: GameProfile, file_id: str, key: str, current: str | None, typed: str,
                repeated: Collection[str] = (), floats: Collection[str] = ()) -> tuple[GameProfile, Tweak]:
    """The change of one setting to a value the player typed, and the profile it is checked and applied with.

    Only a game without a profile of its own allows it, only for a plain value (see ``profiles.generic``), and
    the new value keeps the old one's kind. The rule built for it accepts that one value and nothing else, so
    ``check_tweaks`` and the apply step treat it like any other change: the file must still hold ``current``,
    the game and its launcher must be closed, and the change is recorded. ``floats`` are the names the game keeps
    as 32-bit floats (any letter case)."""
    problem = edit_problem(profile, file_id, key, current, repeated)
    if problem is not None or current is None:
        raise HandEditError(problem or NOT_PLAIN)
    fmt = next(f.format for f in profile.files if f.file_id == file_id)
    value, problem = hand_value(fmt, current, typed, key.lower() in {name.lower() for name in floats})
    if value is None:
        raise HandEditError(problem or NOT_PLAIN)
    rule = Recommendation(file_id, key, value, key, (), "", ValueRange(allowed=(value,)), origin=BY_HAND)
    kept = tuple(r for r in profile.recommendations if (r.file, r.key.lower()) != (file_id, key.lower()))
    return replace(profile, recommendations=(*kept, rule)), Tweak(file_id, key, current, value, key)

"""Will Windows let FrameDoctor write here? Controlled Folder Access blocks
unknown programs from protected folders; FrameDoctor reports that instead of
trying (and never turns it off or adds exceptions)."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path

from framedoctor.domain.system import CFA_ENABLED, SystemFacts, is_under


def this_program() -> tuple[str, ...]:
    """The image the writes come from, as Windows sees it, and as Python names it."""
    names = {sys.executable}
    try:
        import psutil

        names.add(psutil.Process().exe())
    except Exception:  # noqa: BLE001 - only one more spelling of the same program
        pass
    return tuple(n for n in names if n)


class CfaWriteGuard:
    def __init__(self, facts: Callable[[], SystemFacts] | None = None,
                 program: Callable[[], tuple[str, ...]] = this_program) -> None:
        if facts is None:
            from framedoctor.infrastructure.windows.system_facts import collect_system_facts

            facts = collect_system_facts
        self._facts_fn = facts
        self._facts: SystemFacts | None = None
        self._program = program

    def blocked_reason(self, path: Path | object) -> str | None:
        if not isinstance(path, Path):  # a registry key: Controlled Folder Access protects folders only
            return None
        if self._facts is None:
            self._facts = self._facts_fn()
        facts = self._facts
        if facts.cfa_mode != CFA_ENABLED:
            return None
        if not any(is_under(str(path), folder) for folder in facts.cfa_protected_paths):
            return None
        allowed = {os.path.normcase(os.path.normpath(a)) for a in facts.cfa_allowed_apps}
        if any(os.path.normcase(os.path.normpath(p)) in allowed for p in self._program()):
            return None  # the user allowed this program through Controlled Folder Access
        return ("Controlled Folder Access protects the folder of this file and this program is not on its list of "
                "allowed apps, so Windows would block the write")

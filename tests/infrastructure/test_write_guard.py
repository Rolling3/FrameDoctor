"""Controlled Folder Access: a protected folder blocks the write unless the user allowed this program."""

from __future__ import annotations

from pathlib import Path

from framedoctor.domain.system import CFA_ENABLED, SystemFacts
from framedoctor.infrastructure.privacy import redact_text
from framedoctor.infrastructure.write_guard import CfaWriteGuard

DOCS = r"C:\Users\someone\Documents"
TARGET = Path(DOCS) / "My Games" / "Rocket League" / "TASystemSettings.ini"
PROGRAM = r"C:\Tools\FrameDoctor\FrameDoctor.exe"


def guard(mode: int = CFA_ENABLED, allowed: tuple[str, ...] = ()) -> CfaWriteGuard:
    facts = SystemFacts(cfa_mode=mode, cfa_protected_paths=(DOCS,), cfa_allowed_apps=allowed)
    return CfaWriteGuard(lambda: facts, program=lambda: (PROGRAM,))


def test_a_protected_folder_blocks_an_unknown_program() -> None:
    reason = guard().blocked_reason(TARGET)
    assert reason is not None and "allowed apps" in reason


def test_a_program_the_user_allowed_may_write() -> None:
    assert guard(allowed=(PROGRAM.upper(),)).blocked_reason(TARGET) is None
    assert guard(allowed=(r"C:\Other\Tool.exe",)).blocked_reason(TARGET) is not None


def test_an_unprotected_folder_or_cfa_off_never_blocks() -> None:
    assert guard().blocked_reason(Path(r"D:\Games\x.ini")) is None
    assert guard(mode=0).blocked_reason(TARGET) is None


def test_account_ids_are_masked_in_any_printed_text() -> None:
    text = (r"[Errno 13] Permission denied: 'D:\My Games\Rainbow Six - Siege\12345678-1234-1234-1234-123456789abc"
            r"\GameSettings.ini' and 0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b-eu")
    out = redact_text(text)
    assert "123456789abc" not in out and "0f1e2d3c" not in out and out.count("<id>") == 2
    assert "-eu" not in out

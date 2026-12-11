"""Authenticode signature check through ``Get-AuthenticodeSignature``.

The path is handed to PowerShell through an environment variable, never pasted
into the script text, so no character in a path can change the script.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from framedoctor.infrastructure.windows.system_programs import (
    NO_WINDOW,
    powershell,
    powershell_environment,
    system_directory,
)

PATH_VARIABLE = "FRAMEDOCTOR_SIGNATURE_PATH"
SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    f"$s = Get-AuthenticodeSignature -LiteralPath $env:{PATH_VARIABLE}; "
    "[pscustomobject]@{ Status = [string]$s.Status; "
    "Subject = [string]$s.SignerCertificate.Subject } | ConvertTo-Json -Compress"
)


@dataclass(frozen=True, slots=True)
class SignatureInfo:
    status: str  # Valid, NotSigned, HashMismatch, UnknownError, ...
    subject: str

    @property
    def is_valid(self) -> bool:
        return self.status == "Valid"


def subject_fields(subject: str) -> dict[str, str]:
    """Parse ``CN=Intel Corporation, O=Intel Corporation, C=US`` into a dict.

    Quoted values (``O="Example, Inc."``) keep their commas.
    """
    fields: dict[str, str] = {}
    part, quoted, parts = "", False, []
    for char in subject:
        if char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            parts.append(part)
            part = ""
            continue
        part += char
    parts.append(part)
    for item in parts:
        key, sep, value = item.strip().partition("=")
        if sep:
            fields.setdefault(key.strip().upper(), value.strip().strip('"'))
    return fields


def _environment(path: Path) -> dict[str, str]:
    """Windows PowerShell's fixed environment (so Get-AuthenticodeSignature comes from the system's own
    module), plus the path to check."""
    env = powershell_environment()
    env[PATH_VARIABLE] = str(path)
    return env


def read_signature(path: Path) -> SignatureInfo:
    env = _environment(path)
    result = subprocess.run(
        [powershell(), "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
        env=env,
        cwd=system_directory(),
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return SignatureInfo(status="CheckFailed", subject=result.stderr.strip()[:200])
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):  # anything unexpected is a failed check, never a pass
        return SignatureInfo(status="CheckFailed", subject="unreadable answer from Get-AuthenticodeSignature")
    return SignatureInfo(status=str(data.get("Status") or ""), subject=str(data.get("Subject") or ""))

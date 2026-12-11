"""Repository text files stay clean: no raw invisible characters, no BOM, LF
line endings. Invisible characters belong in source only as escapes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INVISIBLE = re.compile("[\\u0080-\\u009f\\u00ad\\u061c\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2064\\u2066-\\u2069\\u2800\\ufeff]")
SUFFIXES = {".py", ".md", ".toml", ".txt", ".cfg", ".csv", ".json"}
SKIP_PARTS = {".venv", ".git", "data", "tools", "__pycache__", ".pytest_cache", ".hypothesis"}


def _candidates() -> list[Path]:
    """Tracked files plus new files git would pick up; ignored and excluded folders are local, not source."""
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, check=True,
            timeout=60,
        ).stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError):
        return list(ROOT.rglob("*"))  # not a git checkout
    return [ROOT / name for name in listed.split("\0") if name]


def _text_files() -> list[Path]:
    return [
        p for p in _candidates()
        if p.is_file() and p.suffix in SUFFIXES and not SKIP_PARTS.intersection(p.relative_to(ROOT).parts)
    ]


def test_there_are_files_to_check() -> None:
    assert len(_text_files()) > 20


@pytest.mark.parametrize("path", _text_files(), ids=lambda p: str(p.relative_to(ROOT)))
def test_no_raw_invisible_characters_bom_or_crlf(path: Path) -> None:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM"
    assert b"\r\n" not in raw, "CRLF line endings"
    text = raw.decode("utf-8")
    match = INVISIBLE.search(text)
    assert match is None, f"raw U+{ord(match.group()):04X} at offset {match.start()}; write it as an escape"


def test_the_build_ships_no_package_metadata() -> None:
    # The metadata of an editable install names the folder of the checkout (direct_url.json) and console
    # scripts the build does not have; nothing in the program reads it.
    root = Path(__file__).resolve().parents[1]
    spec = (root / "packaging" / "framedoctor.spec").read_text(encoding="utf-8")
    assert "copy_metadata" not in spec
    for path in (root / "src" / "framedoctor").rglob("*.py"):
        assert "importlib.metadata" not in path.read_text(encoding="utf-8"), path.name

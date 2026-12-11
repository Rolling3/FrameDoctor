"""Shared test fixtures."""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Iterator

import pytest

ANNOTATION_LINES = 40  # the end of a failure's report shown in a GitHub Actions annotation


def annotation_text(text: str, *, prop: bool = False) -> str:
    """Text escaped for a GitHub Actions workflow command (its properties escape ':' and ',' as well)."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """On GitHub Actions, each failing test also becomes an annotation, which the run page shows to everyone."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for report in terminalreporter.stats.get("failed", []) + terminalreporter.stats.get("error", []):
        path, line, _ = report.location
        tail = "\n".join(report.longreprtext.splitlines()[-ANNOTATION_LINES:])
        terminalreporter.write_line(
            f"::error file={annotation_text(path.replace(os.sep, '/'), prop=True)},line={(line or 0) + 1},"
            f"title={annotation_text(report.nodeid, prop=True)}::{annotation_text(tail)}")


@pytest.fixture(scope="session")
def tk_app() -> Iterator[tk.Tk]:
    """One Tcl interpreter for the whole run: creating several in one process can fail to read init.tcl."""
    try:
        main = tk.Tk()
    except tk.TclError as exc:  # no display
        pytest.skip(f"no display for tkinter: {exc}")
    main.withdraw()
    yield main
    main.destroy()


@pytest.fixture(autouse=True)
def no_settings_files_from_this_pc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Listing games never looks into the real Saved Games, Documents or AppData of the machine running the
    tests; a test that wants found settings files gives them itself."""
    from framedoctor.presentation import games

    monkeypatch.setattr(games, "find_settings_files", lambda listed: dict(listed))
    monkeypatch.setattr(games, "_WITH_FILES", None)

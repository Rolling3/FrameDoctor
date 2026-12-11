"""The notes' buttons open fixed Windows settings pages and nothing else."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from framedoctor.domain.system import evaluate_system
from framedoctor.infrastructure.windows import settings_pages as opener
from framedoctor.presentation.settings_pages import SETTINGS_PAGES
from tests.domain.test_system_checks import APEX_FILES, facts


def test_every_page_belongs_to_a_check_the_system_evaluation_produces() -> None:
    produced = {c.check_id for c in evaluate_system(facts(), APEX_FILES)}
    assert set(SETTINGS_PAGES) <= produced
    assert "capture_permission" in produced and "capture_permission" not in SETTINGS_PAGES  # its note has a command


def test_the_pages_are_the_agreed_ones() -> None:
    assert SETTINGS_PAGES == {
        "game_mode": "ms-settings:gaming-gamemode",
        "hags": "ms-settings:display-advancedgraphics",
        "gpu_preference": "ms-settings:display-advancedgraphics",
        "virtual_adapters": "ms-settings:display",
        "page_file": "performance-options",
        "cfa": "windowsdefender://ransomwareprotection",
    }


def test_the_opener_accepts_exactly_the_values_of_that_map() -> None:
    assert opener.TARGETS == set(SETTINGS_PAGES.values())


@pytest.mark.parametrize("target", sorted(set(SETTINGS_PAGES.values()) - {"performance-options"}))
def test_a_settings_address_goes_to_the_shell_alone(target: str) -> None:
    opened: list[str] = []

    def no_program(*_a: Any, **_k: Any) -> None:
        raise AssertionError("an address must not start a program")

    opener.open_settings_page(target, startfile=opened.append, popen=no_program)
    assert opened == [target]


def test_performance_options_starts_the_system_program_without_a_shell() -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def popen(cmd: list[str], **kw: Any) -> None:
        calls.append((cmd, kw))

    def no_address(_target: str) -> None:
        raise AssertionError("a program must not go through the shell's address handler")

    opener.open_settings_page("performance-options", startfile=no_address, popen=popen)
    [(cmd, kw)] = calls
    assert isinstance(cmd, list) and len(cmd) == 1 and Path(cmd[0]).name == "SystemPropertiesPerformance.exe"
    assert Path(cmd[0]).is_absolute() and "shell" not in kw
    assert Path(kw["cwd"]) == Path(cmd[0]).parent and kw["creationflags"] == subprocess.CREATE_NO_WINDOW


@pytest.mark.parametrize("target", ["", "ms-settings:", "ms-settings:privacy", "https://example.com", "calc.exe",
                                    "windowsdefender://other", "ms-settings:display ", "MS-SETTINGS:DISPLAY",
                                    "performance-options --x"])
def test_anything_else_is_refused_and_opens_nothing(target: str) -> None:
    def nothing(*_a: Any, **_k: Any) -> None:
        raise AssertionError("nothing may open")

    with pytest.raises(ValueError):
        opener.open_settings_page(target, startfile=nothing, popen=nothing)

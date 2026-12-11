"""Helper programs start from the Windows system folder, never by bare name: a
bare name is searched in the current folder before PATH, so a file there could
run instead (and with an elevated shell's rights)."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from framedoctor.infrastructure.windows import privileges, signature, system_facts, system_programs

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows system folder")


class Recorder:
    def __init__(self, stdout: str = "") -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.stdout = stdout

    def __call__(self, cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, self.stdout, "")


def assert_from_system_folder(cmd: list[str], kw: dict[str, Any], name: str) -> None:
    system = system_programs.system_directory()
    exe = Path(cmd[0])
    assert exe.is_absolute() and exe.name.lower() == name
    assert system in exe.parents
    assert Path(kw["cwd"]) == system
    # Started from the window program, a console helper would open a terminal window of its own.
    assert kw["creationflags"] == subprocess.CREATE_NO_WINDOW


SUBPROCESS_STARTERS = {"run", "Popen", "call", "check_call", "check_output"}
FORBIDDEN_STARTERS = {"system", "startfile", "popen", "spawnl", "spawnv", "execv", "execl"}
# The one module that hands a fixed Windows settings page to the shell (it accepts nothing else).
MAY_OPEN_SETTINGS_PAGES = {Path("infrastructure/windows/settings_pages.py")}
# The one module that hands a steam://rungameid/<digits> address to the shell (it accepts nothing else).
MAY_START_STEAM_GAMES = {Path("infrastructure/games/launch.py")}
MAY_USE_STARTFILE = MAY_OPEN_SETTINGS_PAGES | MAY_START_STEAM_GAMES


def process_starts(tree: ast.AST) -> list[ast.Call]:
    """subprocess calls, and ``self._run(command, ...)`` / ``self._popen(command, ...)``: the PresentMon tool's
    injected subprocess.run and subprocess.Popen."""
    starts = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = node.func.value
        owner_name = owner.id if isinstance(owner, ast.Name) else ""
        if owner_name == "subprocess" and node.func.attr in SUBPROCESS_STARTERS:
            starts.append(node)
        elif owner_name == "self" and node.func.attr in {"_run", "_popen"} and node.args:
            starts.append(node)
    return starts


def test_every_process_start_hides_its_window_and_names_its_folder() -> None:
    source = Path(system_programs.__file__).parents[2]
    checked = 0
    for path in sorted(source.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in process_starts(tree):
            names = {k.arg for k in call.keywords}
            where = f"{path.relative_to(source)}:{call.lineno}"
            assert "creationflags" in names, f"{where} starts a program that may open a window"
            assert "cwd" in names, f"{where} starts a program without a working folder"
            checked += 1
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os"
                    and node.attr in FORBIDDEN_STARTERS
                    and not (node.attr == "startfile" and path.relative_to(source) in MAY_USE_STARTFILE)):
                raise AssertionError(f"{path.relative_to(source)}:{node.lineno} uses os.{node.attr}")
    assert checked >= 6  # CIM query, powercfg, whoami, signature, PresentMon capture and its cleanup


def test_system_directory_is_the_real_system_folder() -> None:
    system = system_programs.system_directory()
    assert system.is_absolute() and (system / "kernel32.dll").is_file()
    assert Path(system_programs.powershell()).is_file()


def test_signature_check_runs_powershell_by_full_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    run = Recorder('{"Status": "Valid", "Subject": "CN=X"}')
    monkeypatch.setattr(signature.subprocess, "run", run)
    assert signature.read_signature(tmp_path / "x.exe").status == "Valid"
    assert_from_system_folder(*run.calls[0], "powershell.exe")


def test_the_signature_check_ignores_an_inherited_module_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # PowerShell would load Get-AuthenticodeSignature from the first module folder it is given.
    monkeypatch.setenv("PSModulePath", str(tmp_path / "planted-modules"))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("FRAMEDOCTOR_UNRELATED", "x")
    run = Recorder('{"Status": "Valid", "Subject": "CN=X"}')
    monkeypatch.setattr(signature.subprocess, "run", run)
    signature.read_signature(tmp_path / "x.exe")
    env = run.calls[0][1]["env"]
    system = system_programs.system_directory()
    assert env["PSModulePath"] == str(system / "WindowsPowerShell" / "v1.0" / "Modules")
    assert str(tmp_path) not in env["PATH"] and "FRAMEDOCTOR_UNRELATED" not in env
    assert env[signature.PATH_VARIABLE] == str(tmp_path / "x.exe")


@pytest.mark.skipif(sys.platform != "win32", reason="Authenticode")
def test_the_signature_check_still_reads_a_real_signature() -> None:
    info = signature.read_signature(Path(system_programs.powershell()))
    assert info.is_valid and "Microsoft" in info.subject


def test_cim_query_runs_powershell_by_full_path(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Recorder("{}")
    monkeypatch.setattr(system_facts.subprocess, "run", run)
    system_facts._cim()
    assert_from_system_folder(*run.calls[0], "powershell.exe")


def test_power_plan_query_runs_powercfg_by_full_path(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Recorder("Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)")
    monkeypatch.setattr(system_facts.subprocess, "run", run)
    system_facts._power_scheme()
    assert_from_system_folder(*run.calls[0], "powercfg.exe")


def test_group_query_runs_whoami_by_full_path(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Recorder('"BUILTIN\\Users","Alias","S-1-5-32-545","Mandatory group"\n')
    monkeypatch.setattr(privileges.subprocess, "run", run)
    privileges.read_capture_privileges()
    assert_from_system_folder(*run.calls[0], "whoami.exe")


@pytest.mark.parametrize("stdout", ["not json", "[1, 2]", '"text"'])
def test_malformed_signature_output_is_a_failed_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stdout: str
) -> None:
    monkeypatch.setattr(signature.subprocess, "run", Recorder(stdout))
    info = signature.read_signature(tmp_path / "x.exe")
    assert info.status == "CheckFailed" and not info.is_valid


def test_the_signature_check_finds_the_windows_folder_without_systemroot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # PowerShell and Windows itself need SystemRoot; take it from the system folder when it is missing.
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.delenv("SYSTEMROOT", raising=False)
    run = Recorder('{"Status": "Valid", "Subject": "CN=X"}')
    monkeypatch.setattr(signature.subprocess, "run", run)
    signature.read_signature(tmp_path / "x.exe")
    assert run.calls[0][1]["env"]["SystemRoot"] == str(system_programs.system_directory().parent)


# ---- started from a PowerShell 7 window ------------------------------------------------------------------------


def powershell_7_modules(folder: Path) -> str:
    """Modules named like PowerShell 7's own: Windows PowerShell finds them first on the path and cannot load them."""
    for name, commands in (("CimCmdlets", "'Get-CimInstance'"),
                           ("Microsoft.PowerShell.Security", "'Get-Acl', 'Get-AuthenticodeSignature'")):
        module = folder / name
        module.mkdir(parents=True)
        (module / f"{name}.psm1").write_text("throw 'this module is for PowerShell 7'\n", encoding="utf-8")
        (module / f"{name}.psd1").write_text(
            f"@{{ ModuleVersion = '7.0.0.0'; RootModule = '{name}.psm1'; FunctionsToExport = @({commands}) }}\n",
            encoding="utf-8")
    return str(folder)


@pytest.fixture
def powershell_7_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A PowerShell 7 window puts its own module folders first on PSModulePath, and programs it starts inherit it."""
    monkeypatch.setenv("PSModulePath", f"{powershell_7_modules(tmp_path)};{os.environ.get('PSModulePath', '')}")


@pytest.mark.usefixtures("powershell_7_window")
def test_the_system_check_still_reads_windows_from_a_powershell_7_window() -> None:
    facts = system_facts._cim()
    assert isinstance(facts.get("RamBytes"), int) and facts["RamBytes"] > 0


@pytest.mark.usefixtures("powershell_7_window")
def test_the_signature_check_still_works_from_a_powershell_7_window() -> None:
    assert signature.read_signature(Path(system_programs.powershell())).is_valid

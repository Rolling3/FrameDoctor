"""Collect read-only facts about this PC for the system checks.

Sources: the graphics kernel (HAGS, displays), the registry (Game Mode,
per-app GPU preference, windowed-game optimizations), powercfg, one PowerShell
CIM query (display adapters, page file, Defender's Controlled Folder Access),
GetPerformanceInfo (commit), and the access token (capture permission).
Nothing is changed. A fact that cannot be read stays ``None``.
"""

from __future__ import annotations

import json
import re
import subprocess
import winreg
from collections.abc import Iterable
from pathlib import Path

from framedoctor.domain.system import AdapterFact, DisplayFact, PageFileFact, SystemFacts
from framedoctor.infrastructure.local_paths import local_absolute
from framedoctor.infrastructure.windows.graphics import DisplayOutput, HagsState, list_displays, read_hags_state
from framedoctor.infrastructure.windows.known_folders import known_folder
from framedoctor.infrastructure.windows.perf_info import read_commit_charge
from framedoctor.infrastructure.windows.privileges import read_capture_privileges
from framedoctor.infrastructure.windows.system_programs import (
    NO_WINDOW,
    powershell,
    powershell_environment,
    system_directory,
    system_program,
)

GPU_PREFERENCES_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
GAME_BAR_KEY = r"Software\Microsoft\GameBar"
CFA_KEY = r"SOFTWARE\Microsoft\Windows Defender\Windows Defender Exploit Guard\Controlled Folder Access"
CFA_POLICY_KEY = (
    r"SOFTWARE\Policies\Microsoft\Windows Defender\Windows Defender Exploit Guard\Controlled Folder Access"
)

# Folders Controlled Folder Access always protects (Microsoft Defender docs).
CFA_DEFAULT_FOLDERS = (
    "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",  # Documents
    "{33E28130-4E1E-4676-835A-98395C3BC3BB}",  # Pictures
    "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",  # Videos
    "{4BD8D571-6D19-48D3-BE97-422220080E43}",  # Music
    "{1777F761-68AD-4D8A-87BD-30B759FA33DD}",  # Favorites
    "{ED4824AF-DCE4-45A8-81E2-FC7965083634}",  # Public Documents
    "{B6EBFB86-6907-413C-9AF7-4FC2ABF07CC5}",  # Public Pictures
    "{2400183A-6185-49FB-A2D8-4A392A602BA3}",  # Public Videos
    "{3214FAB5-9757-4298-BB61-92A9DEAA44FF}",  # Public Music
)

CIM_SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ErrorActionPreference = 'SilentlyContinue'; "
    "$vc = @(Get-CimInstance Win32_VideoController | ForEach-Object { "
    "[pscustomobject]@{ Name = $_.Name; Pnp = $_.PNPDeviceID; Status = $_.Status } }); "
    "$pf = @(Get-CimInstance Win32_PageFileSetting | ForEach-Object { "
    "[pscustomobject]@{ Name = $_.Name; Initial = $_.InitialSize; Maximum = $_.MaximumSize } }); "
    "$cs = Get-CimInstance Win32_ComputerSystem; $mp = Get-MpPreference; "
    "[pscustomobject]@{ Adapters = $vc; PageFiles = $pf; AutoPageFile = $cs.AutomaticManagedPagefile; "
    "RamBytes = $cs.TotalPhysicalMemory; CfaMode = $mp.EnableControlledFolderAccess; "
    "CfaFolders = @($mp.ControlledFolderAccessProtectedFolders); "
    "CfaAllowed = @($mp.ControlledFolderAccessAllowedApplications) } | ConvertTo-Json -Depth 4 -Compress"
)


def _reg_value(hive: int, key: str, name: str) -> object | None:
    try:
        with winreg.OpenKey(hive, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def _cim() -> dict[str, object]:
    try:
        result = subprocess.run(
            [powershell(), "-NoProfile", "-NonInteractive", "-Command", CIM_SCRIPT],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            env=powershell_environment(), cwd=system_directory(), creationflags=NO_WINDOW,
        )
        text = result.stdout.lstrip("\ufeff")  # Windows PowerShell can put a byte order mark before UTF-8 output
        data = json.loads(text) if text.strip() else {}
        return data if isinstance(data, dict) else {}
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return {}


def _as_list(value: object) -> list[dict[str, object]]:
    if isinstance(value, dict):
        return [value]
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _stored_gpu_preferences() -> dict[str, str]:
    """Per-app graphics preferences: executable path -> "GpuPreference=N;"."""
    stored: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GPU_PREFERENCES_KEY) as handle:
            index = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(handle, index)
                except OSError:
                    break
                if name != "DirectXUserGlobalSettings":
                    stored[str(name)] = str(value)
                index += 1
    except OSError:
        pass
    return stored


def registered_gpu_preference_paths() -> list[Path]:
    """Executables named in the per-app graphics preferences, local paths only: callers look at these
    files, and looking at a network path would make Windows contact that server."""
    return [path for path in map(local_absolute, _stored_gpu_preferences()) if path is not None]


def _gpu_preferences(executables: Iterable[Path]) -> dict[str, int | None]:
    prefs: dict[str, int | None] = {}
    stored = {name.lower(): value for name, value in _stored_gpu_preferences().items()}
    for exe in executables:
        match = re.search(r"GpuPreference=(\d+);", stored.get(str(exe).lower(), ""))
        prefs[str(exe)] = int(match.group(1)) if match else None
    return prefs


def _power_scheme() -> str | None:
    try:
        # Console programs print in the OEM code page, not the ANSI one.
        out = subprocess.run([system_program("powercfg.exe"), "/getactivescheme"], capture_output=True, text=True,
                             encoding="oem", errors="replace", timeout=30, check=False,
                             cwd=system_directory(), creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    match = re.search(r"\(([^)]+)\)\s*$", out.strip())
    return (match.group(1).strip() or None) if match else None  # "(  )" names no plan


def _windowed_optimizations() -> bool | None:
    value = _reg_value(winreg.HKEY_CURRENT_USER, GPU_PREFERENCES_KEY, "DirectXUserGlobalSettings")
    if not isinstance(value, str):
        return None
    match = re.search(r"SwapEffectUpgradeEnable=(\d)", value)
    return match.group(1) == "1" if match else None


def _hags() -> HagsState:
    try:
        return read_hags_state()
    except (OSError, ValueError):
        return HagsState(None, "", None, ())


def _displays() -> list[DisplayOutput]:
    try:
        return list_displays()
    except (OSError, ValueError):
        return []


def collect_system_facts(game_executables: Iterable[Path] = ()) -> SystemFacts:
    """Every fact the checks use. One that cannot be read stays unknown; none stops the others."""
    cim = _cim()
    hags = _hags()
    game_mode = _reg_value(winreg.HKEY_CURRENT_USER, GAME_BAR_KEY, "AutoGameModeEnabled")
    cfa_mode = cim.get("CfaMode")
    if not isinstance(cfa_mode, int):
        # Group Policy / MDM overrides the local value.
        for key in (CFA_POLICY_KEY, CFA_KEY):
            registry_mode = _reg_value(winreg.HKEY_LOCAL_MACHINE, key, "EnableControlledFolderAccess")
            if isinstance(registry_mode, int):
                cfa_mode = registry_mode
                break
        else:
            cfa_mode = None
    protected = [str(p) for p in (known_folder(f) for f in CFA_DEFAULT_FOLDERS) if p is not None]
    protected += [str(f) for f in cim.get("CfaFolders") or [] if isinstance(f, str)]
    try:
        commit = read_commit_charge()
    except OSError:
        commit = None
    ram = cim.get("RamBytes")
    adapters = _as_list(cim.get("Adapters"))  # a PC always has a display adapter: an empty list was not read
    try:
        permission: bool | None = read_capture_privileges().can_start_trace
    except (OSError, subprocess.SubprocessError, ValueError):
        permission = None
    return SystemFacts(
        capture_permission=permission,
        hags_effective=hags.enabled,
        hags_registry_mode=hags.registry_hw_sch_mode,
        game_mode_enabled=bool(game_mode) if isinstance(game_mode, int) else None,
        power_scheme_name=_power_scheme(),
        cfa_mode=cfa_mode,
        cfa_protected_paths=tuple(protected),
        # Entries that are not local absolute paths (Windows shows a notice instead when it hides the list)
        # are left out, so an unreadable list allows nothing.
        cfa_allowed_apps=tuple(str(p) for p in (local_absolute(a) for a in cim.get("CfaAllowed") or [])
                               if p is not None),
        adapters_known=bool(adapters),
        adapters=tuple(
            AdapterFact(str(a.get("Name") or ""), str(a.get("Pnp") or ""), str(a.get("Status") or ""),
                        virtual=str(a.get("Pnp") or "").upper().startswith("ROOT\\"))
            for a in adapters
        ),
        displays=tuple(
            DisplayFact(d.device, d.adapter, d.width, d.height, d.refresh_hz, d.primary) for d in _displays()
        ),
        gpu_preferences=_gpu_preferences(game_executables),
        page_file_automatic=cim.get("AutoPageFile") if isinstance(cim.get("AutoPageFile"), bool) else None,
        page_files=tuple(
            PageFileFact(str(p.get("Name") or ""), p.get("Initial") if isinstance(p.get("Initial"), int) else None,
                         p.get("Maximum") if isinstance(p.get("Maximum"), int) else None)
            for p in _as_list(cim.get("PageFiles"))
        ),
        commit_limit_mb=commit.limit_mb if commit else None,
        commit_peak_mb=commit.peak_mb if commit else None,
        ram_total_mb=ram / 2**20 if isinstance(ram, int) else None,
        windowed_optimizations=_windowed_optimizations(),
    )

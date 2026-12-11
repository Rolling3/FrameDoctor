"""Read-only graphics facts: hardware GPU scheduling (HAGS) as the kernel
reports it, and display refresh rates.

HAGS: the ``HwSchMode`` registry value only records the requested setting, so
the effective state is read from the graphics kernel with
``D3DKMTQueryAdapterInfo(KMTQAITYPE_WDDM_2_7_CAPS)``. Values and struct layout
are taken from the Windows SDK headers (shared/d3dkmthk.h, shared/d3dkmdt.h,
10.0.26100.0): KMTQAITYPE_ADAPTERREGISTRYINFO = 8, KMTQAITYPE_WDDM_2_7_CAPS =
70; D3DKMT_WDDM_2_7_CAPS bits 0..3 = HwSchSupported, HwSchEnabled,
HwSchEnabledByDefault, IndependentVidPnVSyncControl.
"""

from __future__ import annotations

import ctypes
import sys
import winreg
from ctypes import wintypes
from dataclasses import dataclass

KMTQAITYPE_ADAPTERREGISTRYINFO = 8
KMTQAITYPE_WDDM_2_7_CAPS = 70
MAX_PATH = 260
ENUM_CURRENT_SETTINGS = -1
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x4
GRAPHICS_DRIVERS_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"


class _Luid(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _AdapterInfo(ctypes.Structure):
    _fields_ = [
        ("hAdapter", wintypes.UINT),
        ("AdapterLuid", _Luid),
        ("NumOfSources", wintypes.ULONG),
        ("bPrecisePresentRegionsPreferred", wintypes.BOOL),
    ]


class _EnumAdapters2(ctypes.Structure):
    _fields_ = [("NumAdapters", wintypes.ULONG), ("pAdapters", ctypes.POINTER(_AdapterInfo))]


class _QueryAdapterInfo(ctypes.Structure):
    _fields_ = [
        ("hAdapter", wintypes.UINT),
        ("Type", ctypes.c_int),
        ("pPrivateDriverData", ctypes.c_void_p),
        ("PrivateDriverDataSize", wintypes.UINT),
    ]


class _AdapterRegistryInfo(ctypes.Structure):
    _fields_ = [
        ("AdapterString", wintypes.WCHAR * MAX_PATH),
        ("BiosString", wintypes.WCHAR * MAX_PATH),
        ("DacType", wintypes.WCHAR * MAX_PATH),
        ("ChipType", wintypes.WCHAR * MAX_PATH),
    ]


class _CloseAdapter(ctypes.Structure):
    _fields_ = [("hAdapter", wintypes.UINT)]


@dataclass(frozen=True, slots=True)
class AdapterScheduling:
    name: str
    hw_sch_supported: bool | None
    hw_sch_enabled: bool | None
    hw_sch_enabled_by_default: bool | None


@dataclass(frozen=True, slots=True)
class HagsState:
    enabled: bool | None  # effective state on the adapter that supports HAGS
    adapter: str
    registry_hw_sch_mode: int | None  # 2 = requested on, 1 = requested off
    adapters: tuple[AdapterScheduling, ...]


def _query(gdi32: ctypes.WinDLL, handle: int, kind: int, buffer: ctypes._CData) -> bool:  # type: ignore[name-defined]
    query = _QueryAdapterInfo(handle, kind, ctypes.cast(ctypes.byref(buffer), ctypes.c_void_p), ctypes.sizeof(buffer))
    return gdi32.D3DKMTQueryAdapterInfo(ctypes.byref(query)) == 0


def list_adapter_scheduling() -> list[AdapterScheduling]:
    if sys.platform != "win32":
        return []
    gdi32 = ctypes.WinDLL("gdi32")  # type: ignore[attr-defined]
    enum = _EnumAdapters2(0, None)
    if gdi32.D3DKMTEnumAdapters2(ctypes.byref(enum)) != 0 or enum.NumAdapters == 0:
        return []
    adapters = (_AdapterInfo * enum.NumAdapters)()
    enum.pAdapters = adapters
    if gdi32.D3DKMTEnumAdapters2(ctypes.byref(enum)) != 0:
        return []
    result = []
    for info in adapters[: enum.NumAdapters]:
        try:
            registry = _AdapterRegistryInfo()
            name = registry.AdapterString if _query(gdi32, info.hAdapter, KMTQAITYPE_ADAPTERREGISTRYINFO, registry) else ""
            caps = wintypes.UINT(0)
            if _query(gdi32, info.hAdapter, KMTQAITYPE_WDDM_2_7_CAPS, caps):
                bits = caps.value
                result.append(AdapterScheduling(name, bool(bits & 1), bool(bits & 2), bool(bits & 4)))
            else:
                result.append(AdapterScheduling(name, None, None, None))
        finally:
            gdi32.D3DKMTCloseAdapter(ctypes.byref(_CloseAdapter(info.hAdapter)))
    return result


def _registry_hw_sch_mode() -> int | None:
    """The HwSchMode DWORD, or None when it is missing or stored as another type (a tweak tool's text or binary)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, GRAPHICS_DRIVERS_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "HwSchMode")
    except OSError:
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def read_hags_state() -> HagsState:
    adapters = tuple(list_adapter_scheduling())
    capable = [a for a in adapters if a.hw_sch_supported]
    chosen = next((a for a in capable if "nvidia" in a.name.lower()), capable[0] if capable else None)
    return HagsState(
        enabled=chosen.hw_sch_enabled if chosen else None,
        adapter=chosen.name if chosen else "",
        registry_hw_sch_mode=_registry_hw_sch_mode(),
        adapters=adapters,
    )


class _DisplayDevice(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class _DevMode(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


@dataclass(frozen=True, slots=True)
class DisplayOutput:
    device: str  # \\.\DISPLAY1
    adapter: str  # the adapter that drives it
    width: int
    height: int
    refresh_hz: int
    primary: bool


def list_displays() -> list[DisplayOutput]:
    """Active desktop outputs and the adapter behind each (no admin needed)."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
    outputs = []
    index = 0
    while True:
        device = _DisplayDevice()
        device.cb = ctypes.sizeof(device)
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        index += 1
        if not device.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
            continue
        mode = _DevMode()
        mode.dmSize = ctypes.sizeof(mode)
        if not user32.EnumDisplaySettingsW(device.DeviceName, ENUM_CURRENT_SETTINGS, ctypes.byref(mode)):
            continue
        outputs.append(
            DisplayOutput(
                device=device.DeviceName,
                adapter=device.DeviceString,
                width=mode.dmPelsWidth,
                height=mode.dmPelsHeight,
                refresh_hz=mode.dmDisplayFrequency,
                primary=bool(device.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE),
            )
        )
    return outputs


def primary_refresh_hz() -> int | None:
    for output in list_displays():
        if output.primary:
            # EnumDisplaySettings reports 0 or 1 for "hardware default rate".
            return output.refresh_hz if output.refresh_hz > 1 else None
    return None

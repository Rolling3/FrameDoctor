"""Read the facts a profile is tuned for: the gaming GPU, its video memory, and the primary display.

Read-only and without admin rights. The GPU list comes from the display
adapter class key in the registry, where every installed driver records its
name (``DriverDesc``), the PCI vendor (``MatchingDeviceId``) and the dedicated
memory size (``HardwareInformation.qwMemorySize``, or the 32-bit
``HardwareInformation.MemorySize`` on older drivers). Virtual and software
adapters (Microsoft Basic Display, remote desktop and streaming drivers) have
no PCI vendor and are skipped. The GPU with the most dedicated memory is the
one games run on (on laptops the integrated GPU drives the screen, the
discrete one renders). Anything that cannot be read is left unknown.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

from framedoctor.domain.hardware import AMD, INTEL, NVIDIA, Hardware

DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
VENDORS = {"10de": NVIDIA, "1002": AMD, "1022": AMD, "8086": INTEL}
_VENDOR_ID = re.compile(r"ven_([0-9a-f]{4})", re.IGNORECASE)
MAX_ADAPTERS = 64
MAX_NAME = 200
MAX_VRAM_MB = 1024 * 1024  # 1 TiB: anything larger is a damaged value


@dataclass(frozen=True, slots=True)
class GpuInfo:
    name: str
    vendor: str | None
    vram_mb: int | None


def _clean(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    shown = "".join(ch for ch in text if ch.isprintable()).strip()[:MAX_NAME]
    return shown or None


def _memory_mb(value: object) -> int | None:
    """Bytes as a registry QWORD, DWORD or little-endian binary value, in MiB."""
    if isinstance(value, bytes) and 1 <= len(value) <= 8:
        value = int.from_bytes(value, "little")
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        return None
    mb = value // (1024 * 1024)
    return mb if 0 < mb <= MAX_VRAM_MB else None


def gpu_from_values(values: dict[str, object]) -> GpuInfo | None:
    """One adapter from its registry values, or None for a virtual or unreadable one."""
    name = _clean(values.get("DriverDesc"))
    device = values.get("MatchingDeviceId")
    match = _VENDOR_ID.search(device) if isinstance(device, str) else None
    if name is None or match is None:
        return None
    memory = _memory_mb(values.get("HardwareInformation.qwMemorySize"))
    if memory is None:
        memory = _memory_mb(values.get("HardwareInformation.MemorySize"))
    return GpuInfo(name, VENDORS.get(match.group(1).lower()), memory)


def gaming_gpu(gpus: list[GpuInfo]) -> GpuInfo | None:
    """The GPU with the most dedicated memory; a known size beats an unknown one."""
    if not gpus:
        return None
    return max(gpus, key=lambda g: (g.vram_mb is not None, g.vram_mb or 0))


def list_gpus() -> list[GpuInfo]:
    if sys.platform != "win32":
        return []
    import winreg

    found: list[GpuInfo] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS_KEY)
    except OSError:
        return []
    with root:
        for index in range(MAX_ADAPTERS):
            try:
                sub = winreg.EnumKey(root, index)
            except OSError:
                break
            if not (sub.isascii() and sub.isdigit()):
                continue  # "Properties" and similar are not adapters (and are not readable)
            values: dict[str, object] = {}
            try:
                with winreg.OpenKey(root, sub) as key:
                    for name in ("DriverDesc", "MatchingDeviceId", "HardwareInformation.qwMemorySize",
                                 "HardwareInformation.MemorySize"):
                        try:
                            values[name] = winreg.QueryValueEx(key, name)[0]
                        except OSError:
                            continue
            except OSError:
                continue
            gpu = gpu_from_values(values)
            if gpu is not None:
                found.append(gpu)
    return found


def read_hardware() -> Hardware:
    """GPU and primary display as Windows reports them now; unknown fields stay None."""
    try:
        gpu = gaming_gpu(list_gpus())
    except OSError:
        gpu = None
    width = height = refresh = None
    try:
        from framedoctor.infrastructure.windows.graphics import list_displays

        primary = next((d for d in list_displays() if d.primary), None)
    except OSError:
        primary = None
    if primary is not None:
        width = primary.width or None
        height = primary.height or None
        refresh = primary.refresh_hz if primary.refresh_hz > 1 else None
    return Hardware(
        gpu_name=gpu.name if gpu else None,
        gpu_vendor=gpu.vendor if gpu else None,
        vram_mb=gpu.vram_mb if gpu else None,
        width=width,
        height=height,
        refresh_hz=refresh,
    )

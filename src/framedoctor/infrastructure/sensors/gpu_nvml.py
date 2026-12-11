"""GPU readings through NVML (nvidia-ml-py, import name ``pynvml``).

Every query is attempted once; a query the driver reports as unsupported is
not asked again and its field stays ``None``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from framedoctor.domain.timeline import GpuReading

MB = 1024 * 1024
NVML_ERROR_NOT_SUPPORTED = 3
NVML_ERROR_FUNCTION_NOT_FOUND = 13
PERMANENT_ERRORS = frozenset({NVML_ERROR_NOT_SUPPORTED, NVML_ERROR_FUNCTION_NOT_FOUND})


class NvmlGpuReader:
    def __init__(self, device_index: int = 0, nvml: Any = None) -> None:
        if nvml is None:
            import pynvml as nvml_module

            nvml = nvml_module
        self._nvml = nvml
        self._index = device_index
        self._handle: Any = None
        self._unsupported: set[str] = set()
        self._transient_noted: set[str] = set()
        self._max_graphics_clock: float | None = None
        self._power_limit_w: float | None = None
        self.device_name = ""
        self.notes: list[str] = []

    def open(self) -> None:
        nvml = self._nvml
        nvml.nvmlInit()
        try:
            self._handle = nvml.nvmlDeviceGetHandleByIndex(self._index)
            name = nvml.nvmlDeviceGetName(self._handle)
            self.device_name = name.decode(errors="replace") if isinstance(name, bytes) else str(name)
            self._max_graphics_clock = self._query(
                "max_clock", lambda h: float(nvml.nvmlDeviceGetMaxClockInfo(h, nvml.NVML_CLOCK_GRAPHICS))
            )
            self._power_limit_w = self._query(
                "power_limit", lambda h: nvml.nvmlDeviceGetEnforcedPowerLimit(h) / 1000.0
            )
        except BaseException:
            # Anything failing after nvmlInit (an NVML error, a missing constant in an
            # older binding, an interrupt) releases it: the caller drops this reader.
            self._handle = None
            try:
                nvml.nvmlShutdown()
            except Exception:  # noqa: BLE001 - the error that made open() fail is the one to report
                pass
            raise

    def close(self) -> None:
        if self._handle is not None:
            self._nvml.nvmlShutdown()
            self._handle = None

    def _query(self, key: str, fn: Callable[[Any], Any]) -> Any:
        if key in self._unsupported:
            return None
        try:
            return fn(self._handle)
        except self._nvml.NVMLError as exc:
            code = getattr(exc, "value", None)
            if code is None or code in PERMANENT_ERRORS:
                self._unsupported.add(key)
                self.notes.append(f"NVML {key} unavailable: {exc}")
            elif key not in self._transient_noted:
                # Transient (timeout, GPU lost during a driver reset): skip this
                # sample only and keep asking afterwards.
                self._transient_noted.add(key)
                self.notes.append(f"NVML {key} failed at least once: {exc}")
            return None

    def read(self) -> GpuReading:
        nvml = self._nvml
        util = self._query("utilization", nvml.nvmlDeviceGetUtilizationRates)
        memory = self._query(
            "memory", lambda h: nvml.nvmlDeviceGetMemoryInfo(h, version=nvml.nvmlMemory_v2)
        )
        power_mw = self._query("power", nvml.nvmlDeviceGetPowerUsage)
        return GpuReading(
            utilization_pct=float(util.gpu) if util is not None else None,
            memory_controller_pct=float(util.memory) if util is not None else None,
            temperature_c=self._query(
                "temperature", lambda h: float(nvml.nvmlDeviceGetTemperature(h, nvml.NVML_TEMPERATURE_GPU))
            ),
            graphics_clock_mhz=self._query(
                "graphics_clock", lambda h: float(nvml.nvmlDeviceGetClockInfo(h, nvml.NVML_CLOCK_GRAPHICS))
            ),
            memory_clock_mhz=self._query(
                "memory_clock", lambda h: float(nvml.nvmlDeviceGetClockInfo(h, nvml.NVML_CLOCK_MEM))
            ),
            max_graphics_clock_mhz=self._max_graphics_clock,
            vram_used_mb=memory.used / MB if memory is not None else None,
            vram_total_mb=memory.total / MB if memory is not None else None,
            power_w=power_mw / 1000.0 if power_mw is not None else None,
            power_limit_w=self._power_limit_w,
            pstate=self._query("pstate", nvml.nvmlDeviceGetPerformanceState),
            clock_event_reasons=self._query("clock_event_reasons", nvml.nvmlDeviceGetCurrentClocksEventReasons),
        )

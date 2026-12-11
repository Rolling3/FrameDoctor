"""Timeline <-> JSON Lines. The first line describes the timeline, every
following line is one sensor sample."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from framedoctor.domain.timeline import GpuReading, ProcessActivity, SensorSample, Timeline
from framedoctor.infrastructure.atomic_file import write_text_atomic
from framedoctor.infrastructure.privacy import redact_text

FORMAT = "framedoctor-timeline"
VERSION = 1
MAX_TIMELINE_BYTES = 512 * 1024 * 1024  # hours of samples at 4 Hz stay far below this
MAX_MAGNITUDE = 1e18  # far beyond any time, rate, size or percentage a sample holds

_GPU_INTS = ("pstate", "clock_event_reasons")


def _reject_constant(name: str) -> float:
    raise ValueError(f"{name} is not a number the writer produces")


def _loads(text: str) -> Any:
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except RecursionError as exc:
        raise ValueError("nested too deeply") from exc


def _number(value: object, name: str) -> float:
    # bool is an int in Python; a writer never stores one where a number belongs.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} is not a finite number")
    try:
        number = float(value)  # an int beyond the float range raises OverflowError
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise ValueError(f"{name} is not a finite number")
    if abs(number) > MAX_MAGNITUDE:  # the writer never stores one; differences and sums would overflow
        raise ValueError(f"{name} is out of range")
    return number


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} is not a whole number")
    return value


def _optional(value: object, name: str) -> float | None:
    return None if value is None else _number(value, name)


def _gpu_from(data: object) -> GpuReading:
    if not isinstance(data, dict) or not set(data) <= {f.name for f in fields(GpuReading)}:
        raise ValueError("gpu is not a GPU reading")
    values: dict[str, Any] = {}
    for name, value in data.items():
        if value is None:
            values[name] = None
        elif name in _GPU_INTS:
            values[name] = _integer(value, f"gpu.{name}")
        else:
            values[name] = _number(value, f"gpu.{name}")
    return GpuReading(**values)


def _process_from(data: object) -> ProcessActivity:
    if not isinstance(data, dict) or set(data) != {f.name for f in fields(ProcessActivity)}:
        raise ValueError("top_processes entry is not a process")
    if not isinstance(data["name"], str):
        raise ValueError("process name is not text")
    return ProcessActivity(
        pid=_integer(data["pid"], "pid"),
        name=data["name"],
        cpu_pct=_number(data["cpu_pct"], "cpu_pct"),
        hard_faults_per_s=_number(data["hard_faults_per_s"], "hard_faults_per_s"),
        private_mb=_number(data["private_mb"], "private_mb"),
    )


def _list(value: object, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{name} is not a list")
    return value


def _sample_from(data: object) -> SensorSample:
    """A sample exactly as ``write_timeline`` stores it, or ValueError."""
    if not isinstance(data, dict):
        raise ValueError("sample is not a JSON object")
    gpu = data.get("gpu")
    return SensorSample(
        t_s=_number(data["t_s"], "t_s"),
        interval_s=_number(data["interval_s"], "interval_s"),
        cpu_per_core_pct=tuple(_number(v, "cpu_per_core_pct") for v in _list(data["cpu_per_core_pct"],
                                                                                "cpu_per_core_pct")),
        ram_used_pct=_number(data["ram_used_pct"], "ram_used_pct"),
        ram_available_mb=_number(data["ram_available_mb"], "ram_available_mb"),
        commit_used_mb=_number(data["commit_used_mb"], "commit_used_mb"),
        commit_limit_mb=_number(data["commit_limit_mb"], "commit_limit_mb"),
        gpu=_gpu_from(gpu) if gpu is not None else None,
        top_processes=tuple(_process_from(p) for p in _list(data.get("top_processes", []), "top_processes")),
        system_hard_faults_per_s=_optional(data.get("system_hard_faults_per_s"), "system_hard_faults_per_s"),
    )


def write_timeline(path: Path, timeline: Timeline) -> None:
    header = {
        "format": FORMAT,
        "version": VERSION,
        "period_s": timeline.period_s,
        # Sensor notes can quote OS error text; a session folder may be shared.
        "limitations": [redact_text(text) for text in timeline.limitations],
    }
    lines = [json.dumps(header, ensure_ascii=False, allow_nan=False)]
    lines += [json.dumps(asdict(s), ensure_ascii=False, allow_nan=False) for s in timeline.samples]
    write_text_atomic(path, "\n".join(lines) + "\n")


def read_timeline(path: Path) -> Timeline:
    """Read a timeline; anything ``write_timeline`` cannot produce is a ValueError.

    The file may come from someone else's capture (a shared session folder), so
    types, finiteness and size are checked instead of trusted.
    """
    if path.stat().st_size > MAX_TIMELINE_BYTES:
        raise ValueError(f"{path.name} is too large to be a FrameDoctor timeline")
    with path.open("r", encoding="utf-8") as handle:
        try:
            header = _loads(handle.readline())
        except ValueError as exc:
            raise ValueError(f"{path.name} line 1: not a timeline header ({exc})") from exc
        if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("version") != VERSION:
            raise ValueError(f"{path.name} is not a FrameDoctor timeline (version {VERSION})")
        try:
            period = _number(header.get("period_s"), "period_s")
            limitations = _list(header.get("limitations", []), "limitations")
        except ValueError as exc:
            raise ValueError(f"{path.name} line 1: {exc}") from exc
        if period <= 0:
            raise ValueError(f"{path.name} line 1: period_s must be positive")
        if not all(isinstance(note, str) for note in limitations):
            raise ValueError(f"{path.name} line 1: limitations must be text")
        samples = []
        for number, line in enumerate(handle, start=2):
            if not line.strip():
                continue
            try:
                samples.append(_sample_from(_loads(line)))
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{path.name} line {number}: damaged sample ({exc})") from exc
    return Timeline(samples=tuple(samples), period_s=period, limitations=tuple(limitations))

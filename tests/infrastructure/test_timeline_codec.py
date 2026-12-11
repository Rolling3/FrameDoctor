"""A timeline read back from disk may come from someone else's capture, so the
reader accepts only what the writer can produce."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from framedoctor.domain.timeline import GpuReading, ProcessActivity, SensorSample, Timeline
from framedoctor.infrastructure.timeline_codec import read_timeline, write_timeline

SAMPLE = SensorSample(
    t_s=100.0, interval_s=0.25, cpu_per_core_pct=(5.0, 90.0), ram_used_pct=40.0, ram_available_mb=19000.0,
    commit_used_mb=18000.0, commit_limit_mb=37000.0, gpu=GpuReading(utilization_pct=97.0, pstate=0),
    top_processes=(ProcessActivity(10, "game.exe", 180.0, 0.0, 4000.0),), system_hard_faults_per_s=12.0,
)
HEADER = {"format": "framedoctor-timeline", "version": 1, "period_s": 0.25, "limitations": ["no GPU"]}


def write_lines(path: Path, header: object, *samples: object) -> Path:
    lines = [header if isinstance(header, str) else json.dumps(header)]
    lines += [s if isinstance(s, str) else json.dumps(s) for s in samples]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def sample_with(**changes: object) -> dict[str, object]:
    return asdict(SAMPLE) | changes


def test_a_written_timeline_reads_back_equal(tmp_path: Path) -> None:
    timeline = Timeline(samples=(SAMPLE,), period_s=0.25, limitations=("no GPU",))
    write_timeline(tmp_path / "t.jsonl", timeline)
    assert read_timeline(tmp_path / "t.jsonl") == timeline


@pytest.mark.parametrize(
    "line",
    [
        json.dumps(sample_with(t_s=1.0)).replace("1.0", "1e999", 1),
        json.dumps(sample_with(interval_s=0.25)).replace('"interval_s": 0.25', '"interval_s": NaN'),
        json.dumps(sample_with(ram_used_pct=40.0)).replace('"ram_used_pct": 40.0', '"ram_used_pct": Infinity'),
        json.dumps(sample_with(t_s="100")),
        json.dumps(sample_with(t_s=True)),
        json.dumps(sample_with(cpu_per_core_pct="55")),
        json.dumps(sample_with(top_processes=[{"pid": "1", "name": "a", "cpu_pct": 1, "hard_faults_per_s": 0,
                                               "private_mb": 1}])),
        json.dumps(sample_with(top_processes=[{"pid": 1, "name": 5, "cpu_pct": 1, "hard_faults_per_s": 0,
                                               "private_mb": 1}])),
        json.dumps(sample_with(gpu={"utilization_pct": "97"})),
        json.dumps(sample_with(gpu={"pstate": 1.5})),
        json.dumps(sample_with(system_hard_faults_per_s="12")),
        json.dumps(sample_with(top_processes={"pid": 1})),
        "[" * 100000 + "]" * 100000,
        "null",
    ],
)
def test_values_the_writer_cannot_produce_are_rejected_with_a_line_number(tmp_path: Path, line: str) -> None:
    path = write_lines(tmp_path / "t.jsonl", HEADER, json.dumps(asdict(SAMPLE)), line)
    with pytest.raises(ValueError, match="line 3"):
        read_timeline(path)


@pytest.mark.parametrize(
    "header",
    [
        HEADER | {"limitations": 5},
        HEADER | {"limitations": "text"},
        HEADER | {"limitations": [1, 2]},
        HEADER | {"period_s": "0.25"},
        HEADER | {"period_s": 0},
        json.dumps(HEADER).replace("0.25", "NaN"),
        "[" * 100000 + "]" * 100000,
    ],
)
def test_a_bad_header_is_rejected(tmp_path: Path, header: object) -> None:
    path = write_lines(tmp_path / "t.jsonl", header, json.dumps(asdict(SAMPLE)))
    with pytest.raises(ValueError):
        read_timeline(path)


@pytest.mark.parametrize("field", ["t_s", "interval_s", "ram_used_pct"])
def test_an_integer_too_large_for_a_float_is_a_damaged_sample(tmp_path: Path, field: str) -> None:
    path = write_lines(tmp_path / "t.jsonl", HEADER, json.dumps(sample_with(**{field: 10**400})))
    with pytest.raises(ValueError, match="line 2"):
        read_timeline(path)


@pytest.mark.parametrize(("field", "value"), [("t_s", 1.7e308), ("t_s", -1.7e308), ("interval_s", 1e300),
                                              ("ram_used_pct", 1e200)])
def test_a_finite_but_absurd_number_is_a_damaged_sample(tmp_path: Path, field: str, value: float) -> None:
    # Differences and sums of such values overflow later (OverflowError in fsum, ceil, round).
    path = write_lines(tmp_path / "t.jsonl", HEADER, json.dumps(sample_with(**{field: value})))
    with pytest.raises(ValueError, match="line 2"):
        read_timeline(path)


def test_an_integer_too_large_for_a_float_in_the_header_is_rejected(tmp_path: Path) -> None:
    path = write_lines(tmp_path / "t.jsonl", HEADER | {"period_s": 10**400}, json.dumps(asdict(SAMPLE)))
    with pytest.raises(ValueError, match="line 1"):
        read_timeline(path)


def test_a_process_name_with_a_lone_surrogate_is_still_saved(tmp_path: Path) -> None:
    # Windows names are UTF-16 and may hold an unpaired surrogate, which UTF-8 cannot encode.
    odd = "ga" + chr(0xD800) + "me.exe"
    sample = SensorSample(
        t_s=1.0, interval_s=0.25, cpu_per_core_pct=(5.0,), ram_used_pct=1.0, ram_available_mb=1.0,
        commit_used_mb=1.0, commit_limit_mb=2.0, top_processes=(ProcessActivity(10, odd, 1.0, 0.0, 1.0),),
    )
    write_timeline(tmp_path / "t.jsonl", Timeline(samples=(sample,), period_s=0.25))
    name = read_timeline(tmp_path / "t.jsonl").samples[0].top_processes[0].name
    assert name.startswith("ga") and name.endswith("me.exe") and chr(0xD800) not in name


def test_an_oversized_timeline_is_refused_before_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure import timeline_codec

    monkeypatch.setattr(timeline_codec, "MAX_TIMELINE_BYTES", 100)
    path = write_lines(tmp_path / "t.jsonl", HEADER, json.dumps(asdict(SAMPLE)))
    with pytest.raises(ValueError, match="too large"):
        read_timeline(path)

"""Read a PresentMon CSV into the frames of one swap chain."""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath

from framedoctor.application.errors import CaptureError, CaptureFormatError
from framedoctor.application.ports import CaptureTarget, ParsedCapture
from framedoctor.domain.frame_stats import is_frame_time
from framedoctor.domain.frames import FrameSample
from framedoctor.infrastructure.presentmon.csv_layout import CsvLayout, detect_layout
from framedoctor.infrastructure.presentmon.time_alignment import TimeChoice, choose_time_column

MAX_FILE_BYTES = 2 * 1024**3
MAX_LISTED_PROCESSES = 10  # the note names a few; a long list only fills summary.json
MAX_MAGNITUDE = 1e18
REPLACEMENT = "\N{REPLACEMENT CHARACTER}"


def canonical_process_name(name: str) -> str:
    """Match PresentMon's own rule: no directory, no extension, lower case."""
    stem = PureWindowsPath(name.strip()).name
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return stem.lower()


def _number(value: str | None) -> float | None:
    """A finite number of a plausible size, or None.

    Every time stamp and counter PresentMon writes stays far below
    ``MAX_MAGNITUDE`` (QPC ticks at 10 MHz reach it after 3000 years); larger
    finite values only make differences and sums overflow later.
    """
    if value is None:
        return None
    text = value.strip()
    if not text or text.upper() == "NA":
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) and abs(number) <= MAX_MAGNITUDE else None


def _flag(value: str | None) -> bool | None:
    number = _number(value)
    return None if number is None else number != 0.0


@dataclass(slots=True)
class _Row:
    process: str
    pid: int | None
    swap_chain: str
    frame_time_ms: float | None
    times: dict[str, float | None]
    raw: dict[str, str]


def _rows(layout: CsvLayout, reader: Iterator[dict[str, str]]) -> Iterator[_Row]:
    col = layout.columns
    for raw in reader:
        pid_value = _number(raw.get(col["process_id"]))
        yield _Row(
            process=raw.get(col["application"], "") or "",
            pid=int(pid_value) if pid_value is not None else None,
            swap_chain=raw.get(col["swap_chain"], "") or "",
            frame_time_ms=_number(raw.get(col["frame_time"])),
            times={name: _number(raw.get(name)) for name, _ in layout.time_columns},
            raw=raw,
        )


def _one_row_per_present(rows: Sequence[_Row]) -> list[_Row]:
    """PresentMon 2.6 writes one row per display instance of a present (frame
    generation, repeated flips). Those rows repeat the present's timestamps and
    frame time; keep the first. Rows of one present need not be adjacent."""
    seen: set[tuple[object, ...]] = set()
    unique: list[_Row] = []
    for row in rows:
        key = (row.frame_time_ms, *row.times.values())
        if key in seen and row.frame_time_ms is not None:
            continue
        seen.add(key)
        unique.append(row)
    return unique


def _target_matches(row: _Row, target: CaptureTarget | None) -> bool:
    if target is None:
        return True
    if target.process_id is not None:
        return row.pid == target.process_id
    assert target.process_name is not None
    return canonical_process_name(row.process) in {canonical_process_name(n) for n in target.process_names}


class PresentMonCsvReader:
    def __init__(self, qpc_frequency: Callable[[], int] | None = None) -> None:
        if qpc_frequency is None:
            from framedoctor.infrastructure.windows.qpc import qpc_frequency as system_frequency

            qpc_frequency = system_frequency
        self._qpc_frequency = qpc_frequency

    def read(self, csv_path: Path, target: CaptureTarget | None) -> ParsedCapture:
        if not csv_path.is_file():
            raise CaptureError(f"capture file not found: {csv_path}")
        if csv_path.stat().st_size > MAX_FILE_BYTES:
            raise CaptureFormatError("capture file is larger than 2 GB")
        replaced = False
        # PresentMon writes UTF-8; a file re-saved in a legacy code page would otherwise be
        # unreadable as a whole, although only text columns (process names) are affected.
        with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise CaptureError("capture file is empty: PresentMon recorded no frames")
            # Layout detection matches stripped names, so rows must be keyed by them too
            # (a file re-saved by another tool may pad the header after each comma).
            reader.fieldnames = [name.strip() for name in reader.fieldnames]
            try:
                layout = detect_layout(reader.fieldnames)
            except ValueError as exc:
                raise CaptureFormatError(str(exc)) from exc
            groups: dict[tuple[int | None, str], list[_Row]] = defaultdict(list)
            other_processes: set[str] = set()
            total = 0
            for row in _rows(layout, reader):
                total += 1
                replaced = replaced or REPLACEMENT in row.process
                if _target_matches(row, target):
                    groups[(row.pid, row.swap_chain)].append(row)
                else:
                    other_processes.add(row.process)
        if not groups:
            who = target.describe() if target else "any process"
            raise CaptureError(f"no frames for {who} in the capture file ({total} rows in total)")
        parsed = self._build(layout, groups, other_processes)
        if replaced:
            note = "process names in the file are not valid UTF-8; unreadable characters were replaced"
            parsed = replace(parsed, notes=(*parsed.notes, note))
        return parsed

    def _build(
        self,
        layout: CsvLayout,
        groups: dict[tuple[int | None, str], list[_Row]],
        other_processes: set[str],
    ) -> ParsedCapture:
        notes = [f"format: {layout.name.value}"]
        key, rows = max(groups.items(), key=lambda item: len(item[1]))
        skipped_chains = [(k, len(v)) for k, v in groups.items() if k != key]
        if skipped_chains:
            frames = sum(n for _, n in skipped_chains)
            notes.append(f"ignored {len(skipped_chains)} other swap chain(s) with {frames} frame(s)")
        if other_processes:
            names = sorted(other_processes)
            more = f" and {len(names) - MAX_LISTED_PROCESSES} more" if len(names) > MAX_LISTED_PROCESSES else ""
            notes.append(f"ignored other processes: {', '.join(names[:MAX_LISTED_PROCESSES])}{more}")

        unique = _one_row_per_present(rows)
        if len(unique) != len(rows):
            notes.append(f"merged {len(rows) - len(unique)} repeated row(s) of presents shown more than once")
        valid = [r for r in unique if r.frame_time_ms is not None and is_frame_time(r.frame_time_ms)]
        if len(valid) != len(unique):
            notes.append(f"skipped {len(unique) - len(valid)} row(s) without a frame time")
        if len(valid) < 3:
            raise CaptureError(f"only {len(valid)} usable frame(s) in the capture file")

        choice = choose_time_column(
            layout.time_columns,
            {name: [r.times[name] for r in valid] for name, _ in layout.time_columns},
            [r.frame_time_ms for r in valid],  # type: ignore[misc]
            self._qpc_frequency,
        )
        notes.append(f"time column: {choice.column} (median mismatch {choice.residual_ms:.3f} ms)")
        if not choice.trustworthy:
            notes.append("warning: timestamps and frame times disagree; time alignment is approximate")
        stamped = [r for r in valid if r.times[choice.column] is not None]
        if len(stamped) != len(valid):
            notes.append(f"skipped {len(valid) - len(stamped)} row(s) without a timestamp")

        frames = [self._frame(r, layout, choice) for r in stamped]
        frames.sort(key=lambda f: f.t_s)
        return ParsedCapture(
            process_name=rows[0].process,
            process_id=key[0],
            frames=tuple(frames),
            notes=tuple(notes),
        )

    @staticmethod
    def _frame(row: _Row, layout: CsvLayout, choice: TimeChoice) -> FrameSample:
        col = layout.columns
        raw = row.raw
        ft = row.frame_time_ms
        assert ft is not None
        stamp = row.times[choice.column]
        assert stamp is not None
        t_s = stamp * choice.scale_to_s + (ft / 1000.0 if choice.starts_frame else 0.0)

        def num(field: str) -> float | None:
            return _number(raw.get(col[field])) if field in col else None

        displayed_time = num("displayed_time")
        if "dropped" in col:
            dropped = _flag(raw.get(col["dropped"]))
        elif "until_displayed" in col:
            dropped = _number(raw.get(col["until_displayed"])) is None
        elif "displayed_time" in col:
            dropped = displayed_time is None
        else:
            dropped = None
        sync = num("sync_interval")
        return FrameSample(
            t_s=t_s,
            frame_time_ms=ft,
            displayed_time_ms=None if dropped else displayed_time,
            gpu_busy_ms=num("gpu_busy"),
            gpu_wait_ms=num("gpu_wait"),
            cpu_busy_ms=num("cpu_busy"),
            cpu_wait_ms=num("cpu_wait"),
            display_latency_ms=num("display_latency"),
            present_mode=(raw.get(col["present_mode"]) or None) if "present_mode" in col else None,
            allows_tearing=_flag(raw.get(col["allows_tearing"])) if "allows_tearing" in col else None,
            sync_interval=int(sync) if sync is not None else None,
            dropped=dropped,
        )

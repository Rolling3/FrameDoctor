from __future__ import annotations

from pathlib import Path

import pytest

from framedoctor.application.errors import CaptureError, CaptureFormatError
from framedoctor.application.ports import CaptureTarget
from framedoctor.domain.frame_stats import compute_frame_stats
from framedoctor.domain.spikes import detect_spikes
from framedoctor.infrastructure.presentmon.csv_layout import LayoutName, detect_layout
from framedoctor.infrastructure.presentmon.csv_reader import (
    PresentMonCsvReader,
    canonical_process_name,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "presentmon"
QPC_FREQ = 10_000_000
GAME = CaptureTarget(process_name="game.exe")


def reader() -> PresentMonCsvReader:
    return PresentMonCsvReader(qpc_frequency=lambda: QPC_FREQ)


def table(name: str) -> tuple[list[str], list[dict[str, str]]]:
    import csv

    with (FIXTURES / name).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return list(rows[0].keys()), rows


def write_table(path: Path, header: list[str], rows: list[dict[str, str]], sep: str = ",",
                encoding: str = "utf-8") -> Path:
    import csv
    import io

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows([[r[h] for h in header] for r in rows])
    text = out.getvalue().replace(",", sep, len(header) - 1) if sep != "," else out.getvalue()
    path.write_bytes(text.encode(encoding))
    return path


def stamps(parsed: object) -> list[tuple[float, float]]:
    return [(round(f.t_s, 9), f.frame_time_ms) for f in parsed.frames]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("name", "layout"),
    [
        ("v2_6_default_qpc.csv", LayoutName.CURRENT),
        ("v2_metrics.csv", LayoutName.V2),
        ("v1_metrics.csv", LayoutName.V1),
    ],
)
def test_every_layout_yields_the_same_frames(name: str, layout: LayoutName) -> None:
    parsed = reader().read(FIXTURES / name, GAME)
    assert parsed.notes[0] == f"format: {layout.value}"
    assert parsed.process_name == "game.exe"
    assert parsed.process_id == 4242
    assert len(parsed.frames) == 600
    stats = compute_frame_stats([f.frame_time_ms for f in parsed.frames])
    assert stats.avg_fps == pytest.approx(600 / (599 * (1 / 300) + 0.009), rel=1e-3)
    spikes = detect_spikes(parsed.frames)
    assert len(spikes) == 1
    assert spikes[0].peak_frame_time_ms == pytest.approx(9.0, abs=0.001)
    # Frame 200 was never displayed in every fixture.
    assert parsed.frames[200].dropped is True
    assert parsed.frames[199].dropped is False
    assert parsed.frames[200].displayed_time_ms is None


def test_timestamps_follow_frame_times_whichever_column_is_used() -> None:
    for name in ("v2_6_default_qpc.csv", "v2_metrics.csv", "v1_metrics.csv"):
        frames = reader().read(FIXTURES / name, GAME).frames
        deltas = [(b.t_s - a.t_s) * 1000.0 for a, b in zip(frames, frames[1:])]
        for delta, frame in zip(deltas, frames[1:]):
            assert delta == pytest.approx(frame.frame_time_ms, abs=0.01), name


def test_qpc_timestamps_are_seconds_on_the_qpc_clock() -> None:
    parsed = reader().read(FIXTURES / "v2_6_default_qpc.csv", GAME)
    first = parsed.frames[0]
    assert first.t_s == pytest.approx((123_456_789_000 + 33_333) / QPC_FREQ, abs=1e-5)
    assert any(note.startswith("time column: TimeInQPC") for note in parsed.notes)


def test_dominant_swap_chain_is_chosen_and_the_other_is_reported() -> None:
    parsed = reader().read(FIXTURES / "v2_6_default_qpc.csv", GAME)
    assert all(f.present_mode == "Hardware: Independent Flip" for f in parsed.frames)
    assert "ignored 1 other swap chain(s) with 30 frame(s)" in parsed.notes


def test_gpu_and_cpu_columns_are_read() -> None:
    frame = reader().read(FIXTURES / "v2_6_default_qpc.csv", GAME).frames[10]
    assert frame.gpu_busy_ms == pytest.approx(2.4)
    assert frame.gpu_wait_ms == pytest.approx(0.2)
    assert frame.cpu_wait_ms == pytest.approx(0.4)
    assert frame.allows_tearing is True
    assert frame.sync_interval == 0


def test_other_processes_are_filtered_by_name_or_pid() -> None:
    by_name = reader().read(FIXTURES / "two_processes.csv", CaptureTarget(process_name="OVERLAY"))
    assert by_name.process_id == 777
    assert len(by_name.frames) == 120
    by_pid = reader().read(FIXTURES / "two_processes.csv", CaptureTarget(process_id=4242))
    assert len(by_pid.frames) == 300
    assert "ignored other processes: overlay.exe" in by_pid.notes


def test_header_names_padded_with_spaces_are_read(tmp_path: Path) -> None:
    header, rows = table("v2_6_default_qpc.csv")
    plain = reader().read(write_table(tmp_path / "plain.csv", header, rows), GAME)
    padded = reader().read(write_table(tmp_path / "padded.csv", header, rows, sep=", "), GAME)
    assert stamps(padded) == stamps(plain)


def test_a_file_that_is_not_utf8_keeps_its_frames(tmp_path: Path) -> None:
    header, rows = table("v2_6_default_qpc.csv")
    for row in rows:
        row["Application"] = "caf" + chr(0xE9) + ".exe"
    ansi = reader().read(write_table(tmp_path / "ansi.csv", header, rows, encoding="cp1252"), None)
    utf8 = reader().read(write_table(tmp_path / "utf8.csv", header, rows), None)
    assert stamps(ansi) == stamps(utf8)
    assert any("not valid UTF-8" in note for note in ansi.notes)
    assert not any("not valid UTF-8" in note for note in utf8.notes)


def test_absurd_timestamps_cost_their_rows_not_an_overflow(tmp_path: Path) -> None:
    # Finite but huge values pass float(); their differences overflow later (fsum, ceil, int).
    header, rows = table("v1_metrics.csv")
    rows[0]["TimeInSeconds"], rows[1]["TimeInSeconds"] = "-1.7e308", "1.7e308"
    parsed = reader().read(write_table(tmp_path / "huge.csv", header, rows), GAME)
    assert len(parsed.frames) == 598
    assert all(abs(f.t_s) < 1e6 for f in parsed.frames)


def test_one_missing_timestamp_costs_one_frame_not_the_capture(tmp_path: Path) -> None:
    header, rows = table("v1_metrics.csv")  # TimeInSeconds is its only timestamp column
    rows[300]["TimeInSeconds"] = "NA"
    parsed = reader().read(write_table(tmp_path / "gap.csv", header, rows), GAME)
    assert len(parsed.frames) == 599
    assert "skipped 1 row(s) without a timestamp" in parsed.notes


def test_a_repeated_present_time_keeps_the_present_time_column(tmp_path: Path) -> None:
    header, rows = table("v2_6_default_qpc.csv")
    rows[300]["TimeInQPC"] = rows[299]["TimeInQPC"]  # a stuck or coarse clock for one row
    parsed = reader().read(write_table(tmp_path / "stuck.csv", header, rows), GAME)
    assert any(note.startswith("time column: TimeInQPC") for note in parsed.notes), parsed.notes


def test_rows_written_out_of_order_give_the_same_times(tmp_path: Path) -> None:
    import random

    header, rows = table("v2_6_default_qpc.csv")
    chain = rows[0]["SwapChainAddress"]
    rows = [r for r in rows if r["Application"] == "game.exe" and r["SwapChainAddress"] == chain]
    sorted_read = reader().read(write_table(tmp_path / "sorted.csv", header, rows), GAME)
    for i in sorted(random.Random(1).sample(range(10, 590, 2), 40)):
        rows[i], rows[i + 1] = rows[i + 1], rows[i]
    swapped = reader().read(write_table(tmp_path / "swapped.csv", header, rows), GAME)
    assert stamps(swapped) == stamps(sorted_read)


def test_the_list_of_ignored_processes_is_capped(tmp_path: Path) -> None:
    lines = (FIXTURES / "v2_6_default_qpc.csv").read_text(encoding="utf-8").splitlines()
    first = lines[1].split(",")
    extra = []
    for i in range(15):
        row = list(first)
        row[0], row[1] = f"p{i:02d}.exe", str(9000 + i)
        extra.append(",".join(row))
    path = tmp_path / "many.csv"
    path.write_text("\n".join(lines + extra) + "\n", encoding="utf-8")
    note = next(n for n in reader().read(path, GAME).notes if n.startswith("ignored other processes"))
    assert note.count(".exe") == 10 and note.endswith("and 5 more")


def test_a_target_with_several_names_matches_any_of_them() -> None:
    target = CaptureTarget(process_name="missing.exe", other_names=("OVERLAY.exe",))
    parsed = reader().read(FIXTURES / "two_processes.csv", target)
    assert parsed.process_id == 777


def test_without_a_target_the_busiest_swap_chain_wins() -> None:
    parsed = reader().read(FIXTURES / "two_processes.csv", None)
    assert parsed.process_id == 4242


def test_missing_target_is_an_explained_error() -> None:
    with pytest.raises(CaptureError, match="no frames for nothere.exe"):
        reader().read(FIXTURES / "v2_metrics.csv", CaptureTarget(process_name="nothere.exe"))


def test_empty_and_foreign_files_are_rejected(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(CaptureError, match="empty"):
        reader().read(empty, GAME)
    foreign = tmp_path / "foreign.csv"
    foreign.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(CaptureFormatError, match="missing Application"):
        reader().read(foreign, GAME)
    with pytest.raises(CaptureError, match="not found"):
        reader().read(tmp_path / "missing.csv", GAME)


def test_header_only_file_has_no_frames(tmp_path: Path) -> None:
    header = (FIXTURES / "v2_metrics.csv").read_text(encoding="utf-8").splitlines()[0]
    path = tmp_path / "header_only.csv"
    path.write_text(header + "\n", encoding="utf-8")
    with pytest.raises(CaptureError, match="no frames"):
        reader().read(path, GAME)


def test_rows_with_na_or_garbage_frame_time_are_skipped_and_counted(tmp_path: Path) -> None:
    lines = (FIXTURES / "v1_metrics.csv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    ft_index = header.index("msBetweenPresents")
    broken = []
    for i, line in enumerate(lines[1:]):
        cells = line.split(",")
        if i in (5, 6):
            cells[ft_index] = "NA" if i == 5 else "abc"
        broken.append(",".join(cells))
    path = tmp_path / "broken.csv"
    path.write_text("\n".join([lines[0], *broken]) + "\n", encoding="utf-8")
    parsed = reader().read(path, GAME)
    assert len(parsed.frames) == 598
    assert "skipped 2 row(s) without a frame time" in parsed.notes


def test_utf8_bom_header_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "bom.csv"
    path.write_bytes(b"\xef\xbb\xbf" + (FIXTURES / "v1_metrics.csv").read_bytes())
    assert len(reader().read(path, GAME).frames) == 600


def test_layout_detection_reports_missing_columns() -> None:
    with pytest.raises(ValueError, match="MsBetweenPresents"):
        detect_layout(["Application", "ProcessID", "SwapChainAddress", "TimeInMs"])
    with pytest.raises(ValueError, match="a time column"):
        detect_layout(["Application", "ProcessID", "SwapChainAddress", "MsBetweenPresents"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Game.EXE", "game"), (r"C:\Games\r5apex.exe", "r5apex"), ("cs2", "cs2"), (" x.y.exe ", "x.y")],
)
def test_canonical_process_name(raw: str, expected: str) -> None:
    assert canonical_process_name(raw) == expected


def test_rows_repeated_for_one_present_count_as_one_frame(tmp_path: Path) -> None:
    # PresentMon 2.6 writes one row per display instance of a present (for
    # example with frame generation); they share the present time and frame time.
    lines = (FIXTURES / "v2_6_default_qpc.csv").read_text(encoding="utf-8").splitlines()
    doubled = [lines[0]]
    for line in lines[1:]:
        doubled.append(line)
        if "0x000001A2B3C4D5E0" in line and len(doubled) % 3 == 0:
            doubled.append(line)
    path = tmp_path / "doubled.csv"
    path.write_text("\n".join(doubled) + "\n", encoding="utf-8")
    parsed = reader().read(path, GAME)
    assert len(parsed.frames) == 600
    assert any(note.startswith("merged") and "repeated row" in note for note in parsed.notes)
    assert not any(note.startswith("warning") for note in parsed.notes)

"""HTML report: content, comparison, and that nothing from a capture can run in the page."""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
from pathlib import Path

import pytest

from framedoctor.application.report import build_report, per_second, thin_series
from framedoctor.domain.comparison import Verdict
from framedoctor.presentation.cli import main

FIXTURES = Path(__file__).parent / "fixtures" / "presentmon"


def session(tmp_path: Path, name: str, scale: float = 1.0, app: str = "game.exe") -> Path:
    """A session folder whose frames are the fixture's, slower by ``scale`` and renamed to ``app``."""
    rows = list(csv.DictReader(io.StringIO((FIXTURES / "v2_6_default_qpc.csv").read_text(encoding="utf-8"))))
    header = list(rows[0].keys())
    for row in rows:
        row["MsBetweenPresents"] = f"{float(row['MsBetweenPresents']) * scale:.4f}"
        if row["Application"] == "game.exe":
            row["Application"] = app
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    folder = tmp_path / name
    folder.mkdir()
    (folder / "frames.csv").write_text(out.getvalue(), encoding="utf-8")
    return folder


def test_thinning_keeps_the_slowest_frame_and_time_order() -> None:
    points = [(i / 1000, 3.3) for i in range(20000)]
    points[12345] = (12.345, 250.0)
    thin = thin_series(points, max_points=400)
    assert len(thin) <= 400
    assert (12.345, 250.0) in thin
    assert [t for t, _ in thin] == sorted(t for t, _ in thin)


def test_per_second_counts_frames_and_average_fps() -> None:
    rows = per_second([(0.1, 10.0), (0.5, 10.0), (1.2, 20.0)])
    assert rows == ((0, 2, 100.0, 10.0), (1, 1, 50.0, 20.0))


def test_report_command_writes_one_self_contained_page(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = session(tmp_path, "20261123-120000")
    assert main(["report", str(folder), "--process", "game.exe"]) == 0
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "<html lang='ar' dir='rtl'>" in page
    assert "تقرير FrameDoctor" in page and "زمن الإطار عبر الالتقاط" in page
    assert "<svg" in page and "<polyline" in page
    assert not re.search(r"<(link|img|iframe)\b|\bsrc=|https?://", page)  # nothing is loaded from outside
    assert "Saved:" in capsys.readouterr().out


def test_before_and_after_runs_are_compared(tmp_path: Path) -> None:
    before = [session(tmp_path, f"before-{i}", scale=1.25 + i * 0.01) for i in range(3)]
    after = [session(tmp_path, f"after-{i}", scale=1.0 + i * 0.01) for i in range(3)]
    out = tmp_path / "compare.html"
    args = ["report", *map(str, after), "--before", *map(str, before), "--out", str(out), "--process", "game.exe"]
    assert main(args) == 0
    page = out.read_text(encoding="utf-8")
    assert "قبل وبعد" in page and "أفضل" in page


def test_the_comparison_verdict_follows_the_runs(tmp_path: Path) -> None:
    from framedoctor.presentation.commands import load_capture
    import argparse

    args = argparse.Namespace(game=None, process="game.exe", pid=None, spike_ratio=2.0, spike_window=1.0,
                              dip_drop=0.05, target_fps=None)
    before = [(f"b{i}", load_capture(session(tmp_path, f"b{i}", scale=1.3 + i / 100), args)) for i in range(3)]
    after = [(f"a{i}", load_capture(session(tmp_path, f"a{i}", scale=1.0 + i / 100), args)) for i in range(3)]
    model = build_report(after, before)
    assert model.comparison is not None
    avg = next(m for m in model.comparison.metrics if m.metric.key == "avg_fps")
    assert avg.verdict is Verdict.BETTER
    single = build_report(after[:1], before[:1])
    assert single.comparison is not None and single.comparison.repeat_advice


def test_text_from_a_capture_cannot_become_markup_or_script(tmp_path: Path) -> None:
    hostile = '</script><img src=x onerror=alert(1)>"\'.exe'
    folder = session(tmp_path, "hostile", app=hostile)
    assert main(["report", str(folder)]) == 0
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "<img" not in page and "onerror=alert(1)>" not in page
    assert page.count("</script>") == 2  # only the page's own two script elements end
    data = re.search(r"<script type='application/json' id='fd-data'>(.*?)</script>", page, re.S)
    assert data is not None and "<" not in data.group(1)
    json.loads(data.group(1))


def test_the_page_shows_no_user_name_from_a_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A note or label can quote a path under the profile; the page may be shared.
    monkeypatch.setenv("USERPROFILE", r"C:\Users\someone")
    monkeypatch.setenv("USERNAME", "someone")
    folder = session(tmp_path, "run", app=r"C:\Users\someone\game.exe")
    assert main(["report", str(folder), "--process", "game.exe"]) == 0
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "someone" not in page


def test_a_comparison_of_different_games_carries_a_warning(tmp_path: Path) -> None:
    out = tmp_path / "mixed.html"
    first = session(tmp_path, "one", app="game.exe")
    second = session(tmp_path, "two", app="other.exe")
    assert main(["report", str(second), "--before", str(first), "--out", str(out)]) == 0
    assert "عمليات مختلفة" in out.read_text(encoding="utf-8")


def test_a_csv_outside_a_session_folder_gets_its_report_next_to_it(tmp_path: Path) -> None:
    csv_path = tmp_path / "capture.csv"
    shutil.copy(FIXTURES / "v2_6_default_qpc.csv", csv_path)
    assert main(["report", str(csv_path), "--process", "game.exe"]) == 0
    assert (tmp_path / "report.html").is_file()


@pytest.mark.parametrize("count", [1601, 1606, 2003, 4801, 29999])
def test_the_last_frame_is_always_kept_when_thinning(count: int) -> None:
    points = [(i / 1000, 1.0) for i in range(count)]
    points[-1] = (points[-1][0], 99.0)
    assert points[-1] in thin_series(points)


def test_several_runs_without_before_are_all_listed(tmp_path: Path) -> None:
    folders = [session(tmp_path, name, scale=s) for name, s in (("run-a", 1.0), ("run-b", 1.1), ("run-c", 1.2))]
    out = tmp_path / "runs.html"
    assert main(["report", *map(str, folders), "--out", str(out), "--process", "game.exe"]) == 0
    page = out.read_text(encoding="utf-8")
    assert "كل الالتقاطات" in page and all(name in page for name in ("run-a", "run-b", "run-c"))


def test_a_session_given_as_dot_is_labelled_by_its_folder_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = session(tmp_path, "20261123-130000")
    monkeypatch.chdir(folder)
    assert main(["report", ".", "--process", "game.exe"]) == 0
    assert "20261123-130000" in (folder / "report.html").read_text(encoding="utf-8")


def test_direction_controls_and_long_names_cannot_spoof_or_widen_the_page(tmp_path: Path) -> None:
    spoof = "game" + chr(0x202E) + "exe.txt" + "x" * 300
    folder = session(tmp_path, "spoof", app=spoof)
    assert main(["report", str(folder)]) == 0
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert chr(0x202E) not in page and "\\u202e" in page
    assert "overflow-wrap: anywhere" in page


def test_builds_of_one_game_are_not_called_different_processes(tmp_path: Path) -> None:
    after = session(tmp_path, "after", app="Discovery-e.exe")
    before = session(tmp_path, "before", app="Discovery-d.exe")
    out = tmp_path / "same.html"
    assert main(["report", str(after), "--before", str(before), "--out", str(out), "--game", "thefinals"]) == 0
    assert "عمليات مختلفة" not in out.read_text(encoding="utf-8")


def test_an_output_path_that_is_a_folder_is_explained(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = session(tmp_path, "s")
    assert main(["report", str(folder), "--out", str(tmp_path), "--process", "game.exe"]) == 2
    assert "is a folder" in capsys.readouterr().err


@pytest.mark.parametrize(("pct", "shown"), [(-0.004, "0.0%"), (0.04, "0.0%"), (0.0, "0.0%"), (-0.05, "-0.1%"),
                                            (12.345, "+12.3%"), (-7.0, "-7.0%")])
def test_a_change_that_rounds_to_nothing_has_no_sign(pct: float, shown: str) -> None:
    from framedoctor.presentation.report_html import signed_pct

    assert signed_pct(pct) == shown


def test_a_single_run_is_not_marked_with_a_question_mark() -> None:
    from framedoctor.presentation.report_html import VERDICT_AR

    assert VERDICT_AR[Verdict.SINGLE_RUN][1] != "?"

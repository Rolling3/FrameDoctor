"""Use case: everything the HTML report shows, without any HTML.

One ``ReportRun`` per analysed capture: headline statistics, a frame-time
series thinned for drawing (the slowest frame of every slice is kept, so no
spike disappears), and each spike or dip with its explained cause in Arabic.
With runs on both sides, a before/after comparison is added.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from framedoctor.application.capture import CaptureReport
from framedoctor.application.explain_ar import explain
from framedoctor.domain.comparison import Comparison, compare_runs, run_metrics
from framedoctor.domain.diagnosis import CapKind
from framedoctor.domain.frame_stats import FrameStats

MAX_POINTS = 1600


@dataclass(frozen=True, slots=True)
class ReportEvent:
    kind: str  # "spike" or "dip"
    start_s: float
    end_s: float
    peak_s: float  # when the slowest frame of the event ended
    peak_ms: float
    title_ar: str
    confidence_ar: str
    explanation_ar: str
    fix_ar: str


@dataclass(frozen=True, slots=True)
class ReportRun:
    label: str
    process_name: str
    stats: FrameStats
    spikes: int
    dips: int
    frame_cap: str | None
    series: tuple[tuple[float, float], ...]  # (seconds since the first frame, frame time ms)
    events: tuple[ReportEvent, ...]
    notes: tuple[str, ...]
    seconds: tuple[tuple[int, int, float, float], ...] = ()  # (second, frames, average FPS, slowest frame ms)


@dataclass(frozen=True, slots=True)
class ReportModel:
    runs: tuple[ReportRun, ...]  # the "after" runs (or the only runs)
    before: tuple[ReportRun, ...]
    comparison: Comparison | None
    warnings: tuple[str, ...]


def thin_series(points: Sequence[tuple[float, float]], max_points: int = MAX_POINTS) -> tuple[tuple[float, float], ...]:
    """At most ``max_points`` points: the fastest and the slowest frame of each slice, in time order."""
    if len(points) <= max_points:
        return tuple(points)
    slices = max(1, max_points // 2)
    out: list[tuple[float, float]] = []
    for i in range(slices):
        chunk = points[i * len(points) // slices:(i + 1) * len(points) // slices]
        if not chunk:
            continue
        low = min(chunk, key=lambda p: p[1])
        high = max(chunk, key=lambda p: p[1])
        out.extend(sorted({low, high}))
    return tuple(out)


def per_second(points: Sequence[tuple[float, float]]) -> tuple[tuple[int, int, float, float], ...]:
    """Each whole second: frame count, average FPS (frames / their summed time) and the slowest frame."""
    buckets: dict[int, list[float]] = {}
    for t, ms in points:
        buckets.setdefault(int(t), []).append(ms)
    return tuple((s, len(v), len(v) * 1000.0 / sum(v), max(v)) for s, v in sorted(buckets.items()))


def _cap_text(report: CaptureReport) -> str | None:
    cap = report.analysis.diagnosis.frame_cap
    if cap is None:
        return None
    kind = "V-Sync" if cap.kind is CapKind.VSYNC else "frame limiter"
    return f"{kind} {cap.fps:.0f} FPS"


def build_run(label: str, report: CaptureReport) -> ReportRun:
    frames = report.session.frames
    origin = frames[0].start_t_s
    points = [(f.t_s - origin, f.frame_time_ms) for f in frames]
    series = thin_series(points)
    events = []
    for item in report.analysis.diagnosis.diagnoses:
        window = item.event
        text = explain(item.primary, window)
        inside = frames[window.start_index:window.end_index + 1] or frames[-1:]
        slowest = max(inside, key=lambda f: f.frame_time_ms)
        events.append(ReportEvent(
            kind=window.kind, start_s=window.start_t_s - origin, end_s=window.end_t_s - origin,
            peak_s=slowest.t_s - origin, peak_ms=slowest.frame_time_ms,
            title_ar=text.title, confidence_ar=text.confidence, explanation_ar=text.explanation, fix_ar=text.fix,
        ))
    return ReportRun(
        label=label,
        process_name=report.session.process_name,
        stats=report.analysis.stats,
        spikes=len(report.analysis.spikes),
        dips=len(report.analysis.dips),
        frame_cap=_cap_text(report),
        series=series,
        events=tuple(events),
        notes=report.session.notes,
        seconds=per_second(points),
    )


def _warnings(runs: Sequence[ReportRun], before: Sequence[ReportRun], same_game: Collection[str]) -> list[str]:
    warnings = []
    alias = {name.lower() for name in same_game}
    names = {"<game>" if r.process_name.lower() in alias else r.process_name.lower() for r in (*runs, *before)}
    if len(names) > 1:
        warnings.append("الالتقاطات من عمليات مختلفة؛ المقارنة لا تعني شيئاً إلا لنفس اللعبة ونفس المشهد.")
    durations = [r.stats.duration_s for r in (*runs, *before)]
    if durations and max(durations) > 2 * min(durations):
        warnings.append("مدد الالتقاط مختلفة كثيراً؛ التقط نفس المدة في كل مرة.")
    caps = {r.frame_cap for r in (*runs, *before)}
    if len(caps) > 1:
        warnings.append("حدّ الإطارات تغيّر بين الالتقاطات؛ الفرق في المتوسط قد يكون من الحد لا من الإعدادات.")
    return warnings


def build_report(
    after: Sequence[tuple[str, CaptureReport]],
    before: Sequence[tuple[str, CaptureReport]] = (),
    same_game: Collection[str] = (),
) -> ReportModel:
    """``same_game``: executable names that are builds of one game (from its profile)."""
    if not after:
        raise ValueError("the report needs at least one capture")
    runs = tuple(build_run(label, report) for label, report in after)
    previous = tuple(build_run(label, report) for label, report in before)
    comparison = None
    if previous:
        comparison = compare_runs(
            [run_metrics(r.stats, r.spikes) for r in previous], [run_metrics(r.stats, r.spikes) for r in runs]
        )
    many = len(runs) + len(previous) > 1
    return ReportModel(runs=runs, before=previous, comparison=comparison,
                       warnings=tuple(_warnings(runs, previous, same_game)) if many else ())

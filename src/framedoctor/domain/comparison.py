"""Before/after comparison of capture runs.

A difference counts as a measured change only when (a) every "after" run is on
the better side of every "before" run, so the ranges do not overlap, and (b)
the means differ by at least ``MIN_CHANGE_PCT``. With one run on a side the
noise between runs is unknown, so only the direction is reported and the
advice is to repeat each capture (three runs per side is the usual minimum).
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from framedoctor.domain.frame_stats import FrameStats

MIN_CHANGE_PCT = 2.0


class Verdict(Enum):
    BETTER = "better"
    WORSE = "worse"
    UNCLEAR = "unclear"  # ranges overlap or the change is below the noise floor
    SINGLE_RUN = "single_run"  # one run on a side: no verdict possible


@dataclass(frozen=True, slots=True)
class Metric:
    key: str
    label_ar: str
    unit: str
    higher_is_better: bool


METRICS = (
    Metric("avg_fps", "متوسط الإطارات", "FPS", True),
    Metric("low_1pct_fps", "أدنى 1%", "FPS", True),
    Metric("low_01pct_fps", "أدنى 0.1%", "FPS", True),
    Metric("p99_ms", "زمن الإطار p99", "ms", False),
    Metric("max_ms", "أطول إطار", "ms", False),
    Metric("spikes", "عدد القفزات", "", False),
)


@dataclass(frozen=True, slots=True)
class RunMetrics:
    values: dict[str, float]


def run_metrics(stats: FrameStats, spikes: int) -> RunMetrics:
    return RunMetrics({
        "avg_fps": stats.avg_fps,
        "low_1pct_fps": stats.low_1pct_fps,
        "low_01pct_fps": stats.low_01pct_fps,
        "p99_ms": stats.percentiles_ms.get(99.0, stats.max_frame_time_ms),
        "max_ms": stats.max_frame_time_ms,
        "spikes": float(spikes),
    })


@dataclass(frozen=True, slots=True)
class MetricComparison:
    metric: Metric
    before: tuple[float, ...]
    after: tuple[float, ...]
    before_mean: float
    after_mean: float
    change_pct: float | None  # None when the before mean is zero
    verdict: Verdict


@dataclass(frozen=True, slots=True)
class Comparison:
    metrics: tuple[MetricComparison, ...]
    before_runs: int
    after_runs: int

    @property
    def repeat_advice(self) -> bool:
        return min(self.before_runs, self.after_runs) < 3


def _verdict(metric: Metric, before: Sequence[float], after: Sequence[float], change_pct: float | None) -> Verdict:
    if len(before) < 2 or len(after) < 2:
        return Verdict.SINGLE_RUN
    sign = 1.0 if metric.higher_is_better else -1.0
    improved = all(sign * a > sign * b for a in after for b in before)
    regressed = all(sign * a < sign * b for a in after for b in before)
    big_enough = change_pct is None or abs(change_pct) >= MIN_CHANGE_PCT
    if improved and big_enough:
        return Verdict.BETTER
    if regressed and big_enough:
        return Verdict.WORSE
    return Verdict.UNCLEAR


def compare_runs(before: Sequence[RunMetrics], after: Sequence[RunMetrics]) -> Comparison:
    if not before or not after:
        raise ValueError("a comparison needs at least one run on each side")
    results = []
    for metric in METRICS:
        b = tuple(run.values[metric.key] for run in before)
        a = tuple(run.values[metric.key] for run in after)
        b_mean, a_mean = statistics.fmean(b), statistics.fmean(a)
        change = (a_mean - b_mean) / b_mean * 100.0 if b_mean else None
        results.append(MetricComparison(metric, b, a, b_mean, a_mean, change, _verdict(metric, b, a, change)))
    return Comparison(tuple(results), len(before), len(after))

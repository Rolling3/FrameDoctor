"""Plain-text rendering for the terminal.

Terminal output stays in English: most Windows terminals do not lay out
right-to-left text, so Arabic explanations go to the HTML report instead.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable

from framedoctor.application.capture import CaptureReport
from framedoctor.application.errors import (
    CapturePermissionError,
    FrameDoctorError,
    NoFramesError,
    TargetNotRunningError,
    ToolIntegrityError,
    ToolMissingError,
)
from framedoctor.domain.diagnosis import Cause, Confidence, SessionDiagnosis, Verdict
from framedoctor.domain.timeline import SensorSample, Timeline
from framedoctor.infrastructure.windows.privileges import ADD_TO_GROUP_COMMAND, CapturePrivileges
from framedoctor.presentation.terminal import command

MAX_LISTED = 20


def _rows(pairs: Iterable[tuple[str, str]]) -> list[str]:
    return [f"  {label:<16}{value}" for label, value in pairs]


def render_report(report: CaptureReport) -> str:
    session, config = report.session, report.config
    stats, spikes, dips = report.analysis.stats, report.analysis.spikes, report.analysis.dips
    origin = session.frames[0].start_t_s
    pid = f" (pid {session.process_id})" if session.process_id is not None else ""
    pct = "  ".join(f"p{p:g} {v:.2f}" for p, v in stats.percentiles_ms.items())
    lines = [
        f"{session.process_name}{pid}  -  {session.source}",
        f"{stats.frame_count} frames in {stats.duration_s:.1f} s",
        *_rows(
            [
                ("Average FPS", f"{stats.avg_fps:.1f}"),
                ("1% low FPS", f"{stats.low_1pct_fps:.1f}   (FPS at p99 frame time: {stats.p99_fps:.1f})"),
                ("0.1% low FPS", f"{stats.low_01pct_fps:.1f}"),
                ("Frame time ms", f"{pct}  max {stats.max_frame_time_ms:.2f}"),
            ]
        ),
        "",
        f"Spikes (frame time > {config.spikes.threshold_ratio:g}x the median of the previous "
        f"{config.spikes.window_s:g} s): {len(spikes)}",
    ]
    for spike in spikes[:MAX_LISTED]:
        lines.append(
            f"  t={spike.start_t_s - origin:8.3f}s  peak {spike.peak_frame_time_ms:6.2f} ms  "
            f"baseline {spike.baseline_ms:5.2f} ms  x{spike.ratio:4.1f}  frames {spike.frame_count}"
        )
    where = "in summary.json" if report.summary_path else "not listed"
    if len(spikes) > MAX_LISTED:
        lines.append(f"  ... {len(spikes) - MAX_LISTED} more {where}")
    reference = (
        f"{config.dips.reference_fps:g} FPS target"
        if config.dips.reference_fps
        else "the capture's median FPS"
    )
    lines.append(
        f"Dips (FPS over {config.dips.window_s:g} s more than {config.dips.drop_fraction:.0%} below "
        f"{reference}, at least {config.dips.min_duration_s:g} s): {len(dips)}"
    )
    for dip in dips[:MAX_LISTED]:
        lines.append(
            f"  t={dip.start_t_s - origin:8.3f}s  for {dip.duration_s:5.2f} s  "
            f"min {dip.min_fps:6.1f} FPS  mean {dip.mean_fps:6.1f} FPS  (reference {dip.reference_fps:.1f})"
        )
    if len(dips) > MAX_LISTED:
        lines.append(f"  ... {len(dips) - MAX_LISTED} more {where}")
    lines += ["", render_diagnosis(report.analysis.diagnosis, origin, report.summary_path is not None)]
    if session.notes:
        lines += ["", "Notes:"] + [f"  - {note}" for note in session.notes]
    if report.summary_path:
        lines += ["", f"Saved: {report.summary_path.parent}"]
    return "\n".join(lines)


CAUSE_LABELS = {
    Cause.FRAME_CAP: "frame cap / sync",
    Cause.CPU_BOUND: "CPU-bound",
    Cause.GPU_BOUND: "GPU-bound",
    Cause.VRAM_NEAR_FULL: "VRAM near full",
    Cause.GPU_CLOCK_DROP: "GPU clock drop",
    Cause.BACKGROUND_PROCESS: "background process",
    Cause.MEMORY_PRESSURE: "RAM/commit pressure",
    Cause.UNKNOWN: "unknown",
}


def _verdict_label(verdict: Verdict) -> str:
    subject = f" {verdict.subject}" if verdict.subject else ""
    return f"{CAUSE_LABELS[verdict.cause]}{subject} ({verdict.confidence.name.lower()})"


def render_diagnosis(diagnosis: SessionDiagnosis, origin_s: float, summary_saved: bool) -> str:
    lines = []
    cap = diagnosis.frame_cap
    if cap is not None:
        lines.append(f"Frame cap: {cap.kind.value} at {cap.fps:.1f} FPS ({cap.confidence.name.lower()})")
    if not diagnosis.diagnoses:
        lines.append("Diagnosis: no spikes or dips to explain")
        return "\n".join(lines)
    counts = ", ".join(
        f"{CAUSE_LABELS[cause]} {n}" for cause, n in sorted(diagnosis.counts.items(), key=lambda kv: -kv[1])
    )
    lines.append(f"Diagnosis (most likely cause per event): {counts}")
    for item in diagnosis.diagnoses[:MAX_LISTED]:
        extra = [v for v in item.others if v.confidence >= Confidence.MEDIUM]
        also = ("  also: " + "; ".join(_verdict_label(v) for v in extra)) if extra else ""
        lines.append(
            f"  t={item.event.start_t_s - origin_s:8.3f}s {item.event.kind:<5} {_verdict_label(item.primary)}{also}"
        )
    if len(diagnosis.diagnoses) > MAX_LISTED:
        lines.append(f"  ... {len(diagnosis.diagnoses) - MAX_LISTED} more")
    if summary_saved:
        lines.append("Arabic explanations, evidence and suggested fixes are in summary.json.")
    return "\n".join(lines)


MAX_TIMELINE_ROWS = 120


def _fmt(value: float | None, spec: str) -> str:
    return "-" if value is None else format(value, spec)


def render_timeline(timeline: Timeline, origin_s: float) -> str:
    """One row per bucket of samples; times are relative to ``origin_s``."""
    samples = timeline.samples
    if not samples:
        return "\n".join(["Sensor timeline: no samples"] + [f"  - {note}" for note in timeline.limitations])
    span = samples[-1].t_s - samples[0].start_t_s
    bucket_s = max(1.0, math.ceil(span / MAX_TIMELINE_ROWS))
    buckets: dict[int, list[SensorSample]] = {}
    for sample in samples:
        buckets.setdefault(math.floor((sample.t_s - origin_s) / bucket_s), []).append(sample)
    lines = [
        f"Sensor timeline ({len(samples)} samples every {timeline.period_s:g} s, rows of {bucket_s:g} s)",
        "      t   CPU%  maxcore%  GPU%   GPU MHz  VRAM MB  commit%  hardflt/s  busiest process",
    ]
    for index in sorted(buckets):
        group = buckets[index]
        gpus = [s.gpu for s in group if s.gpu is not None]
        util = [g.utilization_pct for g in gpus if g.utilization_pct is not None]
        clock = [g.graphics_clock_mhz for g in gpus if g.graphics_clock_mhz is not None]
        vram = [g.vram_used_mb for g in gpus if g.vram_used_mb is not None]
        faults = [s.system_hard_faults_per_s for s in group if s.system_hard_faults_per_s is not None]
        procs = [p for s in group for p in s.top_processes]
        busiest = max(procs, key=lambda p: p.cpu_pct, default=None)
        lines.append(
            f"  {index * bucket_s:5.0f}s "
            f"{statistics.fmean(s.cpu_total_pct for s in group):6.1f} "
            f"{max(s.cpu_max_core_pct for s in group):9.1f} "
            f"{_fmt(max(util) if util else None, '5.0f')} "
            f"{_fmt(min(clock) if clock else None, '9.0f')} "
            f"{_fmt(max(vram) if vram else None, '8.0f')} "
            f"{max(s.commit_used_fraction for s in group) * 100:8.1f} "
            f"{_fmt(max(faults) if faults else None, '10.0f')}  "
            + (f"{busiest.name} {busiest.cpu_pct:.0f}%" if busiest else "-")
        )
    lines.append("Limits: " + "; ".join(timeline.limitations[:4]))
    extra = timeline.limitations[4:]
    lines += [f"  - {note}" for note in extra]
    return "\n".join(lines)


def render_privileges(privileges: CapturePrivileges) -> str:
    lines = [
        f"  elevated:                 {'yes' if privileges.is_elevated else 'no'}",
        f"  Performance Log Users:    {'yes' if privileges.in_performance_log_users else 'no'}",
    ]
    if not privileges.can_start_trace:
        lines += ["", *permission_help()]
    return "\n".join(lines)


def permission_help() -> list[str]:
    return [
        "PresentMon needs the 'Performance Log Users' group (or an elevated shell) to start",
        "an ETW trace. FrameDoctor never changes this itself. To allow captures without",
        "elevation, run this once in an elevated PowerShell, then sign out and back in:",
        "",
        f"    {ADD_TO_GROUP_COMMAND}",
    ]


def render_error(error: FrameDoctorError) -> str:
    lines = [f"error: {error}"]
    if isinstance(error, CapturePermissionError):
        lines += ["", *permission_help()]
    elif isinstance(error, TargetNotRunningError):
        lines.append("Start the game first and stay in a match or the firing range while capturing.")
    elif isinstance(error, NoFramesError):
        lines.append("Keep the game in front and in a match while capturing.")
    elif isinstance(error, ToolMissingError):
        lines.append(f"Install it with:  {command('tools install-presentmon')}")
    elif isinstance(error, ToolIntegrityError):
        lines.append(f"Nothing was run. Reinstall with:  {command('tools install-presentmon')}")
    if error.detail:
        lines += ["", "details:", *[f"  {line}" for line in error.detail.splitlines()]]
    return "\n".join(lines)

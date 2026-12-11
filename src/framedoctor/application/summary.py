"""Plain-data summary of a capture, written next to the raw CSV."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from framedoctor import __version__
from framedoctor.application.analysis import AnalysisConfig, FrameAnalysis, MachineFacts
from framedoctor.application.explain_ar import explain
from framedoctor.domain.diagnosis import Diagnosis, EventWindow, FrameCap, SessionDiagnosis, Verdict
from framedoctor.domain.frame_stats import FrameStats
from framedoctor.domain.frames import CaptureSession
from framedoctor.domain.timeline import Timeline

# 3: every event time is seconds since the first frame started ("start_s"/"end_s");
#    the QPC clock origin is stored once as "clock_origin_s".
SUMMARY_SCHEMA_VERSION = 3


def _stats_dict(stats: FrameStats) -> dict[str, Any]:
    data = asdict(stats)
    data["percentiles_ms"] = {f"p{p:g}": v for p, v in stats.percentiles_ms.items()}
    return data


def _timeline_dict(timeline: Timeline) -> dict[str, Any]:
    samples = timeline.samples
    gpu = [s.gpu for s in samples if s.gpu is not None]
    return {
        "samples": len(samples),
        "period_s": timeline.period_s,
        "limitations": list(timeline.limitations),
        "cpu_max_core_pct_max": max((s.cpu_max_core_pct for s in samples), default=None),
        "commit_used_fraction_max": max((s.commit_used_fraction for s in samples), default=None),
        "gpu_utilization_pct_max": max(
            (g.utilization_pct for g in gpu if g.utilization_pct is not None), default=None
        ),
        "vram_used_mb_max": max((g.vram_used_mb for g in gpu if g.vram_used_mb is not None), default=None),
    }


def _relative(event: dict[str, Any], origin_s: float) -> dict[str, Any]:
    start, end = event.pop("start_t_s"), event.pop("end_t_s")
    return {"start_s": start - origin_s, "end_s": end - origin_s, **event}


def _verdict_dict(verdict: Verdict, event: EventWindow) -> dict[str, Any]:
    text = explain(verdict, event)
    return {
        "cause": verdict.cause.value,
        "confidence": verdict.confidence.name.lower(),
        "subject": verdict.subject,
        "evidence": {e.key: e.value for e in verdict.evidence},
        "caveats": [c.value for c in verdict.caveats],
        "ar": {
            "title": text.title,
            "confidence": text.confidence,
            "explanation": text.explanation,
            "fix": text.fix,
            "caveats": list(text.caveats),
        },
    }


def _event_dict(diagnosis: Diagnosis, origin_s: float) -> dict[str, Any]:
    event = diagnosis.event
    return {
        "kind": event.kind,
        "start_s": event.start_t_s - origin_s,
        "end_s": event.end_t_s - origin_s,
        "primary": _verdict_dict(diagnosis.primary, event),
        "others": [_verdict_dict(v, event) for v in diagnosis.others],
    }


def _cap_dict(cap: FrameCap | None) -> dict[str, Any] | None:
    if cap is None:
        return None
    return {
        "kind": cap.kind.value,
        "fps": cap.fps,
        "confidence": cap.confidence.name.lower(),
        "evidence": {e.key: e.value for e in cap.evidence},
    }


def diagnosis_dict(diagnosis: SessionDiagnosis, origin_s: float) -> dict[str, Any]:
    return {
        "frame_cap": _cap_dict(diagnosis.frame_cap),
        "counts": {cause.value: n for cause, n in diagnosis.counts.items()},
        "events": [_event_dict(d, origin_s) for d in diagnosis.diagnoses],
    }


def build_summary(
    session: CaptureSession,
    analysis: FrameAnalysis,
    config: AnalysisConfig,
    timeline: Timeline | None = None,
    facts: MachineFacts | None = None,
) -> dict[str, Any]:
    facts = facts or MachineFacts()
    origin = session.frames[0].start_t_s if session.frames else 0.0
    summary: dict[str, Any] = {
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "framedoctor_version": __version__,
        "process": {"name": session.process_name, "pid": session.process_id},
        "started_at": session.started_at.isoformat(timespec="seconds"),
        "source": session.source,
        "notes": list(session.notes),
        "clock_origin_s": origin,
        # tool_pids: FrameDoctor's own processes during the capture, so a later
        # re-analysis does not blame the sampler as a background process.
        "machine": {"hags_enabled": facts.hags_enabled, "refresh_hz": facts.refresh_hz,
                    "tool_pids": sorted(facts.tool_pids)},
        "stats": _stats_dict(analysis.stats),
        "spikes": [_relative(asdict(s), origin) | {"ratio": s.ratio} for s in analysis.spikes],
        "dips": [_relative(asdict(d), origin) | {"duration_s": d.duration_s} for d in analysis.dips],
        "diagnosis": diagnosis_dict(analysis.diagnosis, origin),
        "config": {
            "spikes": asdict(config.spikes),
            "dips": asdict(config.dips),
            "diagnosis": asdict(config.diagnosis),
        },
    }
    if timeline is not None:
        summary["timeline"] = _timeline_dict(timeline)
    return summary

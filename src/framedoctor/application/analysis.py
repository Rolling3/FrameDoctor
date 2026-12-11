"""Frame analysis shared by every use case that has a capture in hand:
statistics, spikes, dips, and the diagnosis of each spike and dip."""

from __future__ import annotations

from dataclasses import dataclass, field

from framedoctor.application.errors import CaptureError
from framedoctor.domain.diagnosis import DiagnosisConfig, DiagnosisContext, SessionDiagnosis, diagnose_session
from framedoctor.domain.dips import Dip, DipConfig, detect_dips
from framedoctor.domain.frame_stats import FrameStats, compute_frame_stats
from framedoctor.domain.frames import CaptureSession
from framedoctor.domain.spikes import Spike, SpikeConfig, detect_spikes
from framedoctor.domain.timeline import Timeline

MIN_FRAMES = 2


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    spikes: SpikeConfig = SpikeConfig()
    dips: DipConfig = DipConfig()
    diagnosis: DiagnosisConfig = DiagnosisConfig()


@dataclass(frozen=True, slots=True)
class MachineFacts:
    """What the diagnosis should know about the machine. ``None`` = not known."""

    hags_enabled: bool | None = None
    refresh_hz: float | None = None
    tool_pids: frozenset[int] = field(default=frozenset())


@dataclass(frozen=True, slots=True)
class FrameAnalysis:
    stats: FrameStats
    spikes: tuple[Spike, ...]
    dips: tuple[Dip, ...]
    diagnosis: SessionDiagnosis


def analyse_frames(
    session: CaptureSession,
    config: AnalysisConfig,
    timeline: Timeline | None = None,
    facts: MachineFacts | None = None,
) -> FrameAnalysis:
    if len(session.frames) < MIN_FRAMES:
        raise CaptureError(
            f"only {len(session.frames)} frame(s) captured for {session.process_name}; "
            "is the game in the foreground and rendering?"
        )
    facts = facts or MachineFacts()
    spikes = tuple(detect_spikes(session.frames, config.spikes))
    dips = tuple(detect_dips(session.frames, config.dips))
    context = DiagnosisContext(
        game_process=session.process_name,
        hags_enabled=facts.hags_enabled,
        refresh_hz=facts.refresh_hz,
        tool_pids=facts.tool_pids,
    )
    return FrameAnalysis(
        stats=compute_frame_stats(session.frame_times_ms()),
        spikes=spikes,
        dips=dips,
        diagnosis=diagnose_session(session.frames, spikes, dips, timeline, context, config.diagnosis),
    )

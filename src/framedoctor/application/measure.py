"""Use case: measure a running game for a short time and compare the result with an earlier measurement.

One number pair (average FPS and 1% low) is kept per measurement, so the next
one can be set beside it: the measurement from before the last applied change,
or the previous one when nothing was changed in between.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from framedoctor.application.apply_ports import ChangeLog
from framedoctor.application.capture import SHORT_CAPTURE_FRACTION, CaptureServices, capture_session
from framedoctor.application.errors import NotMeasurableError
from framedoctor.application.ports import CaptureTarget, MeasurementHistory, StopSignal
from framedoctor.domain.measurements import Measurement, baseline
from framedoctor.domain.profiles import GameProfile

DEFAULT_SECONDS = 60.0
SHORT_NOTE = "warning: frames cover"  # capture_session's note when the frames cover less than was asked


@dataclass(frozen=True, slots=True)
class MeasureServices:
    capture: CaptureServices
    history: MeasurementHistory
    changes: ChangeLog


@dataclass(frozen=True, slots=True)
class MeasureResult:
    measurement: Measurement
    baseline: Measurement | None
    basis: str  # "before_change", "previous" or "first"
    notes: tuple[str, ...]


def target_of(profile: GameProfile) -> CaptureTarget:
    names = profile.capture_names
    if not names:
        raise NotMeasurableError(f"{profile.name} has no known executable, so it cannot be measured")
    return CaptureTarget(process_name=names[0], other_names=tuple(names[1:]))


def measure_game(profile: GameProfile, services: MeasureServices, seconds: float = DEFAULT_SECONDS,
                 stop: StopSignal | None = None) -> MeasureResult:
    """Capture ``seconds`` of the running game and keep the numbers. Stopped by ``stop``: nothing is kept
    (CaptureCancelledError). Only the frame rate is read: no sensors are sampled."""
    target = target_of(profile)
    report = capture_session(target, seconds, replace(services.capture, sampler=None), stop=stop)
    stats = report.analysis.stats
    session = report.summary_path.parent.name if report.summary_path is not None else "unknown"
    latest = Measurement(
        game_id=profile.game_id,
        started_at=report.session.started_at.isoformat(timespec="seconds"),
        duration_s=stats.duration_s,
        avg_fps=stats.avg_fps,
        low_1pct_fps=stats.low_1pct_fps,
        frame_count=stats.frame_count,
        session=session,
    )
    if stats.duration_s >= SHORT_CAPTURE_FRACTION * seconds:
        services.history.add(latest)  # a run cut short (game closed) must not become the next baseline
    earlier, basis = baseline(services.history.history(profile.game_id), latest, _last_change_at(profile, services))
    notes = tuple(n for n in report.session.notes if n.startswith("warning"))
    return MeasureResult(latest, earlier, basis, notes)


def _last_change_at(profile: GameProfile, services: MeasureServices) -> str | None:
    """When the newest applied change was made; a log that cannot be read means no known change."""
    try:
        records = services.changes.records(profile.game_id)
    except (OSError, ValueError):
        return None
    return next((r.created_at for r in records if r.state == "applied"), None)

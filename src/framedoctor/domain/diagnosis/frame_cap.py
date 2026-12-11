"""Frame cap detection.

A cap (in-game limiter, driver limiter, Reflex, V-Sync) leaves both CPU and
GPU partly idle, which can look like "the GPU is not the limit, so it must be
the CPU". It is detected first so the rest of the diagnosis is not fooled.

- V-Sync: most frames present with sync interval >= 1.
- Limiter: frame times sit tightly on one value while neither the CPU nor the
  GPU is busy for most of the frame, and the CPU spends the rest waiting.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from framedoctor.domain.diagnosis.model import Confidence, Evidence
from framedoctor.domain.frames import FrameSample

MIN_FRAMES = 60
TIGHT_BAND = 0.03  # +-3 % around the median frame time
TIGHT_SHARE_LIMITER = 0.7
TIGHT_SHARE_VSYNC = 0.6
VSYNC_SHARE = 0.8
BUSY_LIMIT = 0.75  # a side busy for this share of the frame is the limit, not a cap
CPU_BUSY_LIMIT = 0.8
WAIT_SHARE_STRONG = 0.2
VSYNC_FPS_MATCH = 0.03


class CapKind(Enum):
    VSYNC = "vsync"
    LIMITER = "limiter"


@dataclass(frozen=True, slots=True)
class FrameCap:
    kind: CapKind
    fps: float
    confidence: Confidence
    evidence: tuple[Evidence, ...]


def _median_share(frames: Sequence[FrameSample], attr: str) -> float | None:
    shares = [getattr(f, attr) / f.frame_time_ms for f in frames if getattr(f, attr) is not None]
    return statistics.median(shares) if shares else None


def detect_frame_cap(frames: Sequence[FrameSample], refresh_hz: float | None = None) -> FrameCap | None:
    if len(frames) < MIN_FRAMES:
        return None
    times = [f.frame_time_ms for f in frames]
    median_ft = statistics.median(times)
    tight = sum(1 for t in times if abs(t - median_ft) <= TIGHT_BAND * median_ft) / len(times)
    evidence = [Evidence("median_frame_time_ms", median_ft), Evidence("pacing_tightness", tight)]

    sync_values = [f.sync_interval for f in frames if f.sync_interval is not None]
    if sync_values:
        sync, count = Counter(sync_values).most_common(1)[0]
        median_fps = 1000.0 / median_ft
        synced = sync >= 1 and count / len(frames) >= VSYNC_SHARE
        # With a known refresh rate, the scene must actually run at refresh / sync;
        # a V-Synced game that misses most refreshes is limited by something else.
        if synced and refresh_hz is not None:
            target = refresh_hz / sync
            at_refresh = abs(median_fps - target) <= VSYNC_FPS_MATCH * target
        else:
            at_refresh = synced
        if synced and at_refresh:
            fps = refresh_hz / sync if refresh_hz else median_fps
            evidence.append(Evidence("sync_interval", float(sync)))
            confidence = Confidence.HIGH if tight >= TIGHT_SHARE_VSYNC else Confidence.MEDIUM
            return FrameCap(CapKind.VSYNC, fps, confidence, tuple(evidence))

    if tight < TIGHT_SHARE_LIMITER:
        return None
    gpu_share = _median_share(frames, "gpu_busy_ms")
    cpu_share = _median_share(frames, "cpu_busy_ms")
    wait_share = _median_share(frames, "cpu_wait_ms")
    if gpu_share is not None and gpu_share >= BUSY_LIMIT:
        return None  # steady because the GPU is saturated
    if cpu_share is not None and cpu_share >= CPU_BUSY_LIMIT:
        return None  # steady because the CPU is saturated
    for key, value in (("gpu_busy_ratio", gpu_share), ("cpu_busy_ratio", cpu_share), ("cpu_wait_ratio", wait_share)):
        if value is not None:
            evidence.append(Evidence(key, value))
    if wait_share is not None and wait_share >= WAIT_SHARE_STRONG:
        confidence = Confidence.HIGH
    elif gpu_share is None and cpu_share is None:
        confidence = Confidence.LOW  # steady pacing is the only sign
    else:
        confidence = Confidence.MEDIUM
    return FrameCap(CapKind.LIMITER, 1000.0 / median_ft, confidence, tuple(evidence))

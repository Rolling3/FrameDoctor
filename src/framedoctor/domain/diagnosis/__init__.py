"""Spike and dip diagnosis: frame caps, CPU/GPU limits and sensor-based causes."""

from framedoctor.domain.diagnosis.config import DiagnosisConfig, DiagnosisContext
from framedoctor.domain.diagnosis.engine import SessionDiagnosis, diagnose_event, diagnose_session
from framedoctor.domain.diagnosis.frame_cap import CapKind, FrameCap, detect_frame_cap
from framedoctor.domain.diagnosis.model import (
    MECHANISMS,
    ROOT_CAUSES,
    Cause,
    Caveat,
    Confidence,
    Diagnosis,
    EventWindow,
    Evidence,
    Verdict,
)

__all__ = [
    "MECHANISMS",
    "ROOT_CAUSES",
    "CapKind",
    "Cause",
    "Caveat",
    "Confidence",
    "Diagnosis",
    "DiagnosisConfig",
    "DiagnosisContext",
    "EventWindow",
    "Evidence",
    "FrameCap",
    "SessionDiagnosis",
    "Verdict",
    "detect_frame_cap",
    "diagnose_event",
    "diagnose_session",
]

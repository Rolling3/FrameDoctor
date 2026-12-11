"""Shared checks for configuration values."""

from __future__ import annotations

import math


def require_finite(**values: float | None) -> None:
    """Raise ``ValueError`` for any value that is NaN or infinite (``None`` is allowed)."""
    for name, value in values.items():
        if value is not None and not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number, got {value}")

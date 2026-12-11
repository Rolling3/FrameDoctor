"""What is known about the PC a profile is tuned for.

Every field may be unknown (None). A profile tuned for unknown hardware gives
the same values as its published table, so nothing depends on a guess.
"""

from __future__ import annotations

from dataclasses import dataclass

NVIDIA, AMD, INTEL = "nvidia", "amd", "intel"
# A card sold as "8 GB" reports a little less to Windows (8 GiB minus reserved memory).
GB = 1024


@dataclass(frozen=True, slots=True)
class Hardware:
    gpu_name: str | None = None
    gpu_vendor: str | None = None  # NVIDIA, AMD, INTEL or None
    vram_mb: int | None = None  # dedicated video memory of the GPU games run on
    width: int | None = None  # primary display, in pixels
    height: int | None = None
    refresh_hz: int | None = None  # primary display refresh rate

    def vram_at_least(self, gigabytes: float) -> bool | None:
        """True or False when the video memory is known, None when it is not."""
        if self.vram_mb is None:
            return None
        return self.vram_mb >= gigabytes * GB * 0.94

    @property
    def not_nvidia(self) -> bool:
        """True only when the GPU is known and is not an NVIDIA card (Reflex needs one)."""
        return self.gpu_vendor is not None and self.gpu_vendor != NVIDIA


UNKNOWN = Hardware()

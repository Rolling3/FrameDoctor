"""The PresentMon release this version of FrameDoctor is pinned to.

Pinned values were read from the official GitHub release API
(repos/GameTechDev/PresentMon/releases/tags/v2.6.0). The download is accepted
only when its size and SHA-256 match these values and the digest the release
API reports at install time.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PinnedRelease:
    version: str
    tag: str
    asset_name: str
    size: int
    sha256: str

    @property
    def api_url(self) -> str:
        return f"https://api.github.com/repos/GameTechDev/PresentMon/releases/tags/{self.tag}"

    @property
    def download_url(self) -> str:
        return (
            f"https://github.com/GameTechDev/PresentMon/releases/download/{self.tag}/{self.asset_name}"
        )


PRESENTMON = PinnedRelease(
    version="2.6.0",
    tag="v2.6.0",
    asset_name="PresentMon-2.6.0-x64.exe",
    size=980_320,
    sha256="b2a706bc6ad475749e3b7e3409263aa1e6906d45bdcf993f6dbc0f660188f1af",
)

# Redirect targets GitHub uses for release assets.
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)

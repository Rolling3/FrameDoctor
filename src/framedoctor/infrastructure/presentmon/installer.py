"""Download, verify and locate the PresentMon console application.

Layout under the FrameDoctor home folder::

    tools/presentmon/<version>/PresentMon-<version>-x64.exe
    tools/presentmon/<version>/manifest.json
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import stat
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol

from framedoctor.application.errors import ToolDownloadError, ToolIntegrityError, ToolMissingError
from framedoctor.infrastructure.atomic_file import write_text_atomic
from framedoctor.infrastructure.presentmon.release import (
    ALLOWED_DOWNLOAD_HOSTS,
    PRESENTMON,
    PinnedRelease,
)
from framedoctor.infrastructure.windows.locked_file import locked_for_reading
from framedoctor.infrastructure.windows.signature import SignatureInfo, read_signature, subject_fields

USER_AGENT = "framedoctor-installer"
CHUNK = 64 * 1024
MAX_API_BYTES = 4 * 1024 * 1024
MANIFEST = "manifest.json"
PUBLISHER = "Intel Corporation"


class HttpResponse(Protocol):
    def geturl(self) -> str: ...

    def read(self, amt: int = ..., /) -> bytes: ...

    def __enter__(self) -> HttpResponse: ...

    def __exit__(self, *args: object) -> None: ...


Opener = Callable[[str], HttpResponse]


class CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Check every redirect target before it is requested, not only the last one."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def, override]
        _check_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(CheckedRedirects())


def _default_open(url: str) -> HttpResponse:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    return _OPENER.open(request, timeout=60)  # type: ignore[no-any-return]  # https only, every hop checked


def _check_publisher(signature: SignatureInfo) -> None:
    if not signature.is_valid:
        raise ToolIntegrityError(f"Authenticode check failed: {signature.status}")
    fields = subject_fields(signature.subject)
    if fields.get("O") != PUBLISHER or fields.get("CN") != PUBLISHER:
        raise ToolIntegrityError(f"signed by an unexpected publisher: {signature.subject}")


def _check_host(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise ToolIntegrityError(f"refusing to download from {parsed.scheme}://{parsed.hostname}")


@dataclass(frozen=True, slots=True)
class InstalledTool:
    version: str
    exe_path: Path
    sha256: str
    signature_status: str
    signer: str
    source_url: str
    installed_at: str


def sha256_of(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(CHUNK), b""):
        digest.update(chunk)
    return digest.hexdigest()


def tool_dir(home: Path, release: PinnedRelease = PRESENTMON) -> Path:
    return home / "tools" / "presentmon" / release.version


def _is_reparse_point(path: Path) -> bool:
    """Symbolic links and junctions (Windows reparse points)."""
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(getattr(os.lstat(path), "st_file_attributes", 0) & flag) or path.is_symlink()


def verify_tool_folder(folder: Path, exe_name: str) -> None:
    """Only the pinned exe and its manifest may sit in the tool folder.

    Windows loads a program's DLLs from the program's own folder first, so a
    file placed next to PresentMon would run inside it; the exe hash alone
    does not cover that. Links are refused too, so the folder is the one that
    was checked.
    """
    try:
        if _is_reparse_point(folder):
            raise ToolIntegrityError(f"{folder.name} is a link, not a folder; nothing was run. Reinstall PresentMon")
        entries = sorted(folder.iterdir())
    except OSError as exc:
        raise ToolMissingError(f"cannot read the PresentMon folder: {exc}") from exc
    extra = [p.name for p in entries if p.name not in {exe_name, MANIFEST}]
    if extra:
        shown = ", ".join(extra[:5]) + (f" and {len(extra) - 5} more" if len(extra) > 5 else "")
        raise ToolIntegrityError(
            f"unexpected files next to PresentMon ({shown}); nothing was run. Windows would load a DLL from "
            "that folder into PresentMon. Remove them, or delete the folder and reinstall"
        )
    linked = [p.name for p in entries if _is_reparse_point(p)]
    if linked:
        raise ToolIntegrityError(f"{', '.join(linked)} is a link; nothing was run. Reinstall PresentMon")


class PresentMonInstaller:
    def __init__(
        self,
        home: Path,
        release: PinnedRelease = PRESENTMON,
        opener: Opener = _default_open,
        signature_reader: Callable[[Path], SignatureInfo] = read_signature,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        lock: Callable[[Path], AbstractContextManager[str]] = locked_for_reading,
    ) -> None:
        self._lock = lock
        self.home = home
        self.release = release
        self._open = opener
        self._read_signature = signature_reader
        self._now = now

    @property
    def folder(self) -> Path:
        return tool_dir(self.home, self.release)

    def published_digest(self) -> str:
        """SHA-256 the release API reports for the pinned asset."""
        _check_host(self.release.api_url)
        try:
            with self._open(self.release.api_url) as response:
                _check_host(response.geturl())
                data: dict[str, Any] = json.loads(response.read(MAX_API_BYTES).decode("utf-8"))
        # URLError and timeouts are OSError subclasses; a broken HTTP answer is an HTTPException.
        except (OSError, http.client.HTTPException) as exc:
            raise ToolDownloadError(f"could not reach the GitHub release API: {exc}") from exc
        except (ValueError, RecursionError) as exc:  # RecursionError: JSON nested too deeply
            raise ToolIntegrityError("the release API answer is not valid JSON") from exc
        assets = data.get("assets") if isinstance(data, dict) else None
        if not isinstance(assets, list):
            raise ToolIntegrityError("the release API answer has no list of assets")
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == self.release.asset_name:
                digest = asset.get("digest")
                if not isinstance(digest, str) or not digest.startswith("sha256:"):
                    raise ToolIntegrityError("release API does not publish a sha256 digest")
                size = asset.get("size")
                if isinstance(size, bool) or not isinstance(size, int) or size != self.release.size:
                    raise ToolIntegrityError("release API reports a different file size")
                return digest.removeprefix("sha256:").lower()
        raise ToolIntegrityError(f"{self.release.asset_name} is not part of release {self.release.tag}")

    def install(self) -> InstalledTool:
        published = self.published_digest()
        if published != self.release.sha256:
            raise ToolIntegrityError(
                "the published digest differs from the pinned one; the release was changed "
                "after it was pinned, so nothing was installed"
            )
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / self.release.asset_name
        partial = target.with_name(target.name + ".part")
        earlier = target.with_name(target.name + ".earlier")  # an install of the same version, kept until this one is
        placed = kept = False
        try:
            self._download(partial)
            # Re-hash and check the signature while nobody else can write the file.
            with self._lock(partial) as digest:
                if digest != self.release.sha256:
                    raise ToolIntegrityError("downloaded file changed after it was verified")
                signature = self._read_signature(partial)
                _check_publisher(signature)
            if target.exists():
                earlier.unlink(missing_ok=True)  # left by an install that stopped part-way
                target.replace(earlier)
                kept = True
            partial.replace(target)
            placed = True
            # Nobody held the file between the check and the rename: what is installed must still be what was
            # checked, or nothing is reported as installed and verified.
            with target.open("rb") as installed:
                if sha256_of(installed) != self.release.sha256:
                    raise ToolIntegrityError("the file changed between its check and its install; nothing was "
                                             "installed")
            tool = InstalledTool(
                version=self.release.version,
                exe_path=target,
                sha256=self.release.sha256,
                signature_status=signature.status,
                signer=signature.subject,
                source_url=self.release.download_url,
                installed_at=self._now().isoformat(timespec="seconds"),
            )
            manifest = asdict(tool) | {"exe_path": target.name}
            write_text_atomic(self.folder / MANIFEST, json.dumps(manifest, indent=2) + "\n")
        except BaseException:
            partial.unlink(missing_ok=True)
            if placed:  # without its manifest the exe is not installed: it does not stay behind on its own
                target.unlink(missing_ok=True)
            if kept:  # an earlier install of this version comes back as it was, next to its own manifest
                earlier.replace(target)
            try:
                self.folder.rmdir()  # only when nothing else is in it
            except OSError:
                pass
            raise
        if kept:
            earlier.unlink(missing_ok=True)
        return tool

    def _download(self, partial: Path) -> None:
        _check_host(self.release.download_url)
        digest = hashlib.sha256()
        size = 0
        try:
            with self._open(self.release.download_url) as response, partial.open("wb") as out:
                _check_host(response.geturl())
                for chunk in iter(lambda: response.read(CHUNK), b""):
                    size += len(chunk)
                    if size > self.release.size:
                        raise ToolIntegrityError("download is larger than the pinned file size")
                    digest.update(chunk)
                    out.write(chunk)
        except ToolIntegrityError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise ToolDownloadError(f"download failed: {exc}") from exc
        if size != self.release.size:
            raise ToolIntegrityError(f"download size {size} != pinned size {self.release.size}")
        if digest.hexdigest() != self.release.sha256:
            raise ToolIntegrityError("downloaded file does not match the pinned SHA-256")


def locate_presentmon(home: Path, release: PinnedRelease = PRESENTMON) -> InstalledTool:
    """Return the installed tool after re-checking its hash; raise if missing or altered."""
    folder = tool_dir(home, release)
    manifest_path = folder / MANIFEST
    if not manifest_path.is_file():
        raise ToolMissingError(f"PresentMon {release.version} is not installed under {folder}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        exe_name = str(data["exe_path"])
        version = str(data["version"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ToolIntegrityError(f"{manifest_path} is damaged; reinstall PresentMon") from exc
    exe = folder / exe_name
    if exe.parent != folder or not exe.is_file():
        raise ToolMissingError(f"{exe} is missing")
    verify_tool_folder(folder, exe.name)
    with exe.open("rb") as handle:
        actual = sha256_of(handle)
    if actual != release.sha256 or data.get("sha256") != release.sha256:
        raise ToolIntegrityError(f"{exe.name} no longer matches the pinned SHA-256")
    return InstalledTool(
        version=version,
        exe_path=exe,
        sha256=actual,
        signature_status=data.get("signature_status", ""),
        signer=data.get("signer", ""),
        source_url=data.get("source_url", ""),
        installed_at=data.get("installed_at", ""),
    )

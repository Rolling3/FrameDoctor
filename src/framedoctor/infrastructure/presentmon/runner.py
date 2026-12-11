"""Run the PresentMon console application for a timed capture.

Flags are taken from README-ConsoleApplication.md of PresentMon v2.6.0. The
capture is external (ETW); PresentMon never touches the game process.

Safety around the launch:
- the installed executable is hashed through a handle that blocks writers,
  and its folder must hold nothing but the exe and the manifest;
- it is then copied into a new folder that only the current user (plus
  SYSTEM and Administrators) can open, the copy is hashed through a handle
  that blocks writers, and that copy runs with its own folder as working
  folder. Windows looks for a program's DLLs in the program's folder first;
  the installed folder can only be listed, not held, so a file added there
  after the check would still be loaded, while the private folder holds
  nothing else for the whole run (cleanup run included);
- only one FrameDoctor capture runs at a time (the ETW session name is fixed,
  and a second start would stop the first);
- if PresentMon has to be killed, its ETW session is stopped explicitly;
- the capture runs as a child process that is polled about every 0.2 s, so a
  stop request ends it at once (its ETW session is stopped the same way) and
  the partial file is removed.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from framedoctor.application.errors import (
    CaptureCancelledError,
    CaptureError,
    CapturePermissionError,
    NoFramesError,
    ToolIntegrityError,
)
from framedoctor.application.ports import CaptureTarget, StopSignal, ToolRun
from framedoctor.infrastructure.atomic_file import remove_quietly
from framedoctor.infrastructure.presentmon.installer import InstalledTool, verify_tool_folder
from framedoctor.infrastructure.privacy import redact_text
from framedoctor.infrastructure.windows.locked_file import locked_for_reading
from framedoctor.infrastructure.windows.system_programs import NO_WINDOW

SESSION_NAME = "FrameDoctor"
EXTRA_TIMEOUT_S = 60.0
CLEANUP_TIMEOUT_S = 30.0
ACCESS_DENIED_MARKERS = ("access denied", "access is denied")
LOCK_PATH = Path(tempfile.gettempdir()) / "framedoctor-capture.lock"
PRIVATE_PREFIX = "framedoctor-presentmon-"
POLL_S = 0.2  # how often a running capture looks for a stop request
CLEANUP_RETRY_S = 2.0  # how long a scanner may hold the copy after PresentMon exits
PATH_TOO_LONG = (206, 267)  # ERROR_FILENAME_EXCED_RANGE, ERROR_DIRECTORY: program path or folder over MAX_PATH

Runner = Callable[..., subprocess.CompletedProcess[str]]
Launcher = Callable[..., subprocess.Popen[str]]


def build_command(exe: Path, target: CaptureTarget, duration_s: float, csv_path: Path) -> list[str]:
    if target.process_name is not None:
        # --process_name may be repeated (README-ConsoleApplication.md, v2.6.0).
        selector = [part for name in target.process_names for part in ("--process_name", name)]
    else:
        selector = ["--process_id", str(target.process_id)]
    return [
        str(exe),
        *selector,
        "--output_file", str(csv_path),
        "--timed", str(max(1, round(duration_s))),
        "--terminate_after_timed",
        "--terminate_on_proc_exit",
        # Raw QueryPerformanceCounter timestamps: the same clock the sensor sampler uses.
        "--qpc_time",
        # Input timing is not needed for diagnosis; do not collect it.
        "--no_track_input",
        "--no_console_stats",
        "--session_name", SESSION_NAME,
        "--stop_existing_session",
    ]


@contextmanager
def single_capture_lock(path: Path = LOCK_PATH) -> Iterator[None]:
    """Refuse to start while another FrameDoctor capture is running.

    Uses a byte-range lock, which Windows releases if the process dies, so a
    crashed capture never leaves a stale lock behind.
    """
    import msvcrt

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise CaptureError("another FrameDoctor capture is already running") from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


@contextmanager
def private_copy(exe: Path) -> Iterator[Path]:
    """A copy of ``exe`` alone in a new folder, removed afterwards.

    ``tempfile.mkdtemp`` creates the folder with an access list for the
    current user, SYSTEM and Administrators only (Python 3.12.4 and later on
    Windows), so another user or a lower-integrity process cannot add a DLL
    next to the copy. The caller hashes the copy before it runs.
    """
    _remove_leftovers()
    folder = Path(tempfile.mkdtemp(prefix=PRIVATE_PREFIX))
    try:
        copy = folder / exe.name
        with exe.open("rb") as source, copy.open("xb") as target:
            shutil.copyfileobj(source, target)
        yield copy
    finally:
        _remove(folder)


def _remove(folder: Path) -> None:
    """Delete a private folder; an outside reader (a virus scanner) may hold the copy for a moment.

    A folder still held after that is removed by the next capture.
    """
    deadline = time.monotonic() + CLEANUP_RETRY_S
    shutil.rmtree(folder, ignore_errors=True)
    while folder.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
        shutil.rmtree(folder, ignore_errors=True)


def _remove_leftovers() -> None:
    """Folders an earlier run could not delete. Runs under the capture lock, so none is in use."""
    for folder in Path(tempfile.gettempdir()).glob(PRIVATE_PREFIX + "*"):
        if folder.is_dir() and not folder.is_symlink() and not folder.is_junction():
            shutil.rmtree(folder, ignore_errors=True)


def _tail(text: str, lines: int = 8) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


class PresentMonTool:
    def __init__(
        self,
        tool: InstalledTool,
        run: Runner = subprocess.run,
        lock_exe: Callable[[Path], AbstractContextManager[str]] = locked_for_reading,
        capture_lock: Callable[[], AbstractContextManager[None]] = single_capture_lock,
        copy_exe: Callable[[Path], AbstractContextManager[Path]] = private_copy,
        popen: Launcher = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
        poll_s: float = POLL_S,
    ) -> None:
        self.tool = tool
        self._run = run  # the short helper runs (stopping an ETW session)
        self._popen = popen  # the capture itself
        self._clock = clock
        self._poll_s = poll_s
        self._lock_exe = lock_exe
        self._capture_lock = capture_lock
        self._copy_exe = copy_exe

    def capture(self, target: CaptureTarget, duration_s: float, csv_path: Path,
                stop: StopSignal | None = None) -> ToolRun:
        name = self.tool.exe_path.name
        with self._capture_lock(), self._lock_exe(self.tool.exe_path) as digest:
            if digest != self.tool.sha256:
                raise ToolIntegrityError(f"{name} changed since it was verified; not run")
            # Checked again before copying: nothing may have been added next to the installed exe.
            verify_tool_folder(self.tool.exe_path.parent, name)
            with self._copy_exe(self.tool.exe_path) as exe, self._lock_exe(exe) as copied:
                if copied != self.tool.sha256:
                    raise ToolIntegrityError(f"the copy of {name} made for this run does not match; not run")
                command = build_command(exe, target, duration_s, csv_path)
                result = self._run_capture(command, duration_s, exe, csv_path, stop)
        output = redact_text(f"{result.stdout}\n{result.stderr}")
        if any(marker in output.lower() for marker in ACCESS_DENIED_MARKERS):
            raise CapturePermissionError(
                "PresentMon could not start an ETW trace session (access denied)",
                detail=_tail(output),
            )
        if result.returncode == 0 and not csv_path.is_file():
            # PresentMon writes its file at the first frame of the target: none came.
            raise NoFramesError(
                f"PresentMon recorded no frames from {target.describe()}: it drew nothing while it was "
                "captured, or it runs as administrator or under another account, which PresentMon cannot "
                "see without administrator rights",
                detail=_tail(output),
            )
        if result.returncode != 0 or not csv_path.is_file():
            raise CaptureError(
                f"PresentMon exited with code {result.returncode} and no capture file",
                detail=_tail(output),
            )
        return ToolRun(
            csv_path=csv_path,
            tool_name="PresentMon",
            tool_version=self.tool.version,
            messages=tuple(_messages(output)),
        )

    def _run_capture(self, command: list[str], duration_s: float, exe: Path, csv_path: Path,
                     stop: StopSignal | None) -> subprocess.CompletedProcess[str]:
        if stop is not None and stop.is_set():
            raise CaptureCancelledError("the capture was stopped before it started")
        try:
            proc = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                # The private folder, so no DLL is looked up in whatever folder FrameDoctor was started from.
                cwd=exe.parent,
                creationflags=NO_WINDOW,
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) in PATH_TOO_LONG:
                raise CaptureError(
                    f"could not start PresentMon: its copy at {exe} is {len(str(exe))} characters long and Windows "
                    "starts programs only from paths under 260 characters; set TEMP to a shorter folder"
                ) from exc
            raise CaptureError(f"could not start PresentMon: {exc}") from exc
        limit_s = duration_s + EXTRA_TIMEOUT_S
        deadline = self._clock() + limit_s
        try:
            while True:
                try:
                    out, err = proc.communicate(timeout=self._poll_s)
                    return subprocess.CompletedProcess(command, proc.returncode, out, err)
                except subprocess.TimeoutExpired:
                    pass  # still capturing
                if stop is not None and stop.is_set():
                    self._end(proc, exe)
                    remove_quietly(csv_path)  # a capture cut short is not kept
                    raise CaptureCancelledError("the capture was stopped")
                if self._clock() >= deadline:
                    self._end(proc, exe)
                    raise CaptureError(f"PresentMon did not stop within {limit_s:.0f} s")
        except KeyboardInterrupt:
            self._end(proc, exe)  # PresentMon would be left running with its ETW session registered
            raise
        except (OSError, ValueError) as exc:  # waiting for the child failed: it may still be running
            self._end(proc, exe)
            raise CaptureError(f"could not wait for PresentMon: {exc}") from exc

    def _end(self, proc: subprocess.Popen[str], exe: Path) -> None:
        """Stop a running PresentMon: its ETW session first, then the process itself if it does not follow."""
        self._stop_session(exe)
        try:
            proc.communicate(timeout=CLEANUP_TIMEOUT_S)
            return
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass  # it did not follow the session stop, or waiting for it failed: kill it
        try:
            proc.kill()
            proc.communicate(timeout=CLEANUP_TIMEOUT_S)
        except (subprocess.SubprocessError, OSError, ValueError):
            pass
        self._stop_session(exe)  # a killed PresentMon leaves its session registered

    def _stop_session(self, exe: Path) -> None:
        """Stop the ETW session a killed PresentMon leaves behind (best effort), with the same verified copy."""
        try:
            self._run(
                [str(exe), "--terminate_existing_session", "--session_name", SESSION_NAME],
                capture_output=True,
                text=True,
                timeout=CLEANUP_TIMEOUT_S,
                check=False,
                cwd=exe.parent,
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            pass


MESSAGE_CHARS = 500  # longest note kept from one PresentMon warning


def _messages(output: str) -> Sequence[str]:
    """Warnings worth keeping in the session notes.

    PresentMon wraps a long warning over several lines and indents the lines that continue it; those lines
    are part of the warning, so the note keeps the whole sentence."""
    keep: list[str] = []
    current = False  # the line before belongs to a kept warning
    for line in output.splitlines():
        text = " ".join(line.split())
        if text.lower().startswith(("warning", "error")):
            keep.append(f"PresentMon: {text}"[:MESSAGE_CHARS])
            current = True
        elif current and text and line[:1].isspace():
            if len(keep[-1]) < MESSAGE_CHARS:
                keep[-1] = f"{keep[-1]} {text}"[:MESSAGE_CHARS]
        else:
            current = False
    return keep[:20]

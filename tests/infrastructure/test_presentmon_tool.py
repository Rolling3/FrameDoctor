from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from framedoctor.application.errors import (
    CaptureCancelledError,
    CaptureError,
    ToolDownloadError,
    CapturePermissionError,
    NoFramesError,
    ToolIntegrityError,
    ToolMissingError,
)
from framedoctor.application.ports import CaptureTarget
from framedoctor.infrastructure.presentmon.installer import (
    InstalledTool,
    PresentMonInstaller,
    locate_presentmon,
)
from framedoctor.infrastructure.presentmon.release import PinnedRelease
from framedoctor.infrastructure.presentmon.runner import PresentMonTool, build_command
from framedoctor.infrastructure.windows.signature import SignatureInfo

PAYLOAD = b"MZ fake console application" * 100
RELEASE = PinnedRelease(
    version="9.9.9",
    tag="v9.9.9",
    asset_name="PresentMon-9.9.9-x64.exe",
    size=len(PAYLOAD),
    sha256=hashlib.sha256(PAYLOAD).hexdigest(),
)


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str) -> None:
        super().__init__(data)
        self._url = url

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> FakeResponse:
        return self


def make_opener(
    *, digest: str | None = None, payload: bytes = PAYLOAD, size: int | None = None,
    final_url: str = "https://release-assets.githubusercontent.com/x",
) -> Any:
    api = {
        "assets": [
            {
                "name": RELEASE.asset_name,
                "size": RELEASE.size if size is None else size,
                "digest": "sha256:" + (digest or RELEASE.sha256),
            }
        ]
    }

    def opener(url: str) -> FakeResponse:
        if url == RELEASE.api_url:
            return FakeResponse(json.dumps(api).encode(), url)
        assert url == RELEASE.download_url
        return FakeResponse(payload, final_url)

    return opener


INTEL = "CN=Intel Corporation, O=Intel Corporation, S=California, C=US"


@contextmanager
def plain_lock(path: Path) -> Iterator[str]:
    yield hashlib.sha256(path.read_bytes()).hexdigest()


def installer(tmp_path: Path, signature: str = "Valid", subject: str = INTEL, **kw: Any) -> PresentMonInstaller:
    return PresentMonInstaller(
        tmp_path,
        release=RELEASE,
        opener=make_opener(**kw),
        signature_reader=lambda _p: SignatureInfo(signature, subject),
        now=lambda: datetime(2026, 1, 1),
        lock=plain_lock,
    )


def test_install_verifies_and_writes_manifest(tmp_path: Path) -> None:
    tool = installer(tmp_path).install()
    assert tool.exe_path.read_bytes() == PAYLOAD
    assert tool.signature_status == "Valid"
    located = locate_presentmon(tmp_path, RELEASE)
    assert located.exe_path == tool.exe_path
    assert sorted(p.name for p in tool.exe_path.parent.iterdir()) == [RELEASE.asset_name, "manifest.json"]




@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"digest": "0" * 64}, "differs from the pinned"),
        ({"payload": PAYLOAD[:-1] + b"X"}, "does not match the pinned SHA-256"),
        ({"payload": PAYLOAD + b"extra"}, "larger than the pinned"),
        ({"size": 1}, "different file size"),
        ({"final_url": "https://evil.example.com/x"}, "refusing to download"),
        ({"signature": "HashMismatch"}, "Authenticode check failed"),
        ({"signature": "NotSigned", "subject": ""}, "Authenticode check failed"),
        ({"subject": "CN=Someone Else"}, "unexpected publisher"),
        ({"subject": "CN=Not Intel Corporation Ltd, O=Evil"}, "unexpected publisher"),
        ({"subject": "CN=Intel Corporation, OU=x, O=Intel Corporation Fake"}, "unexpected publisher"),
    ],
)
def test_install_refuses_anything_that_does_not_verify(tmp_path: Path, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ToolIntegrityError, match=message):
        installer(tmp_path, **kwargs).install()
    assert not (tmp_path / "tools" / "presentmon" / RELEASE.version).exists()


def test_locate_detects_missing_and_altered_tool(tmp_path: Path) -> None:
    with pytest.raises(ToolMissingError):
        locate_presentmon(tmp_path, RELEASE)
    tool = installer(tmp_path).install()
    tool.exe_path.write_bytes(PAYLOAD + b"tampered")
    with pytest.raises(ToolIntegrityError):
        locate_presentmon(tmp_path, RELEASE)


def fake_tool(tmp_path: Path) -> InstalledTool:
    exe = tmp_path / "pm" / "PresentMon.exe"
    exe.parent.mkdir(exist_ok=True)
    exe.write_bytes(PAYLOAD)
    return InstalledTool("2.6.0", exe, "x", "Valid", "Intel", "u", "t")


@contextmanager
def fake_exe_lock(path: Path) -> Iterator[str]:
    yield "x"


@contextmanager
def no_capture_lock() -> Iterator[None]:
    yield


class FakeProcess:
    """A PresentMon child process. It ends after ``polls`` polls (None: it runs until it is ended), when the
    ETW session is stopped, or when it is killed; ``stubborn`` ignores the session stop."""

    def __init__(self, command: list[str], kwargs: dict[str, Any], *, polls: int | None = 0, out: str = "",
                 err: str = "", code: int = 0, start: Any = None, interrupt: bool = False,
                 stubborn: bool = False) -> None:
        self.command, self.kwargs = command, kwargs
        self.polls, self.out, self.err, self.code = polls, out, err, code
        self.interrupt, self.stubborn = interrupt, stubborn
        self.returncode: int | None = None
        self.ended = False
        self.killed = False
        if start is not None:
            start(self)

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if self.interrupt:
            self.interrupt = False
            raise KeyboardInterrupt
        finished = self.killed or (self.ended and not self.stubborn)
        if not finished and (self.polls is None or self.polls > 0):
            if self.polls:
                self.polls -= 1
            raise subprocess.TimeoutExpired(self.command, timeout or 0)
        self.returncode = -9 if self.killed else self.code
        return self.out, self.err

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


class Launcher:
    """Stands in for subprocess.Popen: every process it starts is kept in ``procs``."""

    def __init__(self, **behaviour: Any) -> None:
        self.behaviour = behaviour
        self.procs: list[FakeProcess] = []

    def __call__(self, command: list[str], **kwargs: Any) -> FakeProcess:
        proc = FakeProcess(command, kwargs, **self.behaviour)
        self.procs.append(proc)
        return proc


class Helpers:
    """Stands in for the short helper runs (stopping an ETW session): it records them and, like
    PresentMon's own --terminate_existing_session, ends the capture."""

    def __init__(self, launcher: Launcher) -> None:
        self.launcher = launcher
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if "--terminate_existing_session" in cmd:
            for proc in self.launcher.procs:
                proc.ended = True
        return subprocess.CompletedProcess(cmd, 0, "", "")


def ticking_clock(step: float = 1.0) -> Any:
    now = [0.0]

    def clock() -> float:
        now[0] += step
        return now[0]

    return clock


class Rig:
    """A PresentMon tool wired to fakes: it never starts a real process."""

    def __init__(self, tmp_path: Path, launcher: Any = None, **kw: Any) -> None:
        self.launcher = launcher if launcher is not None else Launcher()
        self.helpers = Helpers(self.launcher) if isinstance(self.launcher, Launcher) else None
        self.tool = PresentMonTool(fake_tool(tmp_path), self.helpers, lock_exe=kw.pop("lock_exe", fake_exe_lock),
                                   capture_lock=no_capture_lock, popen=self.launcher, poll_s=0, **kw)

    def capture(self, tmp_path: Path, seconds: float = 10, csv_path: Path | None = None, stop: Any = None) -> Any:
        return self.tool.capture(CaptureTarget(process_name="g.exe"), seconds, csv_path or tmp_path / "f.csv", stop)

    @property
    def procs(self) -> list[FakeProcess]:
        return self.launcher.procs

    @property
    def helper_calls(self) -> list[list[str]]:
        return self.helpers.calls if self.helpers is not None else []


class StopAfter:
    """A stop request that arrives on the n-th look."""

    def __init__(self, looks: int) -> None:
        self.looks = looks

    def is_set(self) -> bool:
        self.looks -= 1
        return self.looks < 0


def writes_csv(path: Path, text: str = "Application\n") -> Any:
    return lambda proc: path.write_text(text, encoding="utf-8")


def test_command_uses_documented_flags_only(tmp_path: Path) -> None:
    command = build_command(Path("pm.exe"), CaptureTarget(process_name="r5apex.exe"), 60, tmp_path / "f.csv")
    assert command[:3] == ["pm.exe", "--process_name", "r5apex.exe"]
    for flag in ("--timed", "--terminate_after_timed", "--qpc_time", "--output_file", "--no_console_stats"):
        assert flag in command
    assert command[command.index("--timed") + 1] == "60"
    by_pid = build_command(Path("pm.exe"), CaptureTarget(process_id=42), 10, tmp_path / "f.csv")
    assert by_pid[1:3] == ["--process_id", "42"]


def test_a_game_with_several_executables_repeats_the_process_name_flag(tmp_path: Path) -> None:
    target = CaptureTarget(process_name="Discovery-e.exe", other_names=("Discovery-d.exe", "Discovery.exe"))
    command = build_command(Path("pm.exe"), target, 30, tmp_path / "f.csv")
    assert command[1:7] == ["--process_name", "Discovery-e.exe", "--process_name", "Discovery-d.exe",
                            "--process_name", "Discovery.exe"]
    assert target.describe() == "Discovery-e.exe or Discovery-d.exe or Discovery.exe"


@pytest.mark.parametrize("kwargs", [{"process_id": 5, "other_names": ("a.exe",)},
                                    {"process_name": "a.exe", "other_names": (" ",)}])
def test_other_names_need_a_name_and_must_not_be_empty(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        CaptureTarget(**kwargs)


def test_access_denied_becomes_a_permission_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(code=5, err="error: failed to start trace session (access denied)."))
    with pytest.raises(CapturePermissionError) as exc:
        rig.capture(tmp_path)
    assert "access denied" in exc.value.detail


# What PresentMon 2.6.0 prints, as seen on a real run and in its source (MainThread.cpp, Privilege.cpp).
NOT_ELEVATED = (
    "warning: PresentMon requires elevated privilege in order to query processes that are\n"
    "         short-running or started on another account.  Without it, those processes will\n"
    "         be listed as '<unknown>' and they can't be targeted by --process_name nor trigger\n"
    "         --terminate_on_proc_exit.\n")
TRACE_DENIED = (
    "error: failed to start trace session: access denied.\n"
    "       PresentMon requires either administrative privileges or to be run by a user in the\n"
    "       \"Performance Log Users\" user group.  View the readme for more details.\n")


def test_the_real_trace_start_refusal_is_a_permission_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(code=6, err=TRACE_DENIED))
    with pytest.raises(CapturePermissionError):
        rig.capture(tmp_path)


def test_the_warning_every_run_without_elevation_prints_keeps_the_capture(tmp_path: Path) -> None:
    """A member of Performance Log Users gets this warning on every run; the capture is good and is kept."""
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(out="Started recording.\nStopped recording.\n", err=NOT_ELEVATED,
                                 start=writes_csv(csv_path), polls=3))
    assert rig.capture(tmp_path, csv_path=csv_path).csv_path == csv_path


def test_a_warning_spread_over_several_lines_is_kept_whole(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(out="Started recording.\nStopped recording.\n", err=NOT_ELEVATED,
                                 start=writes_csv(csv_path), polls=3))
    assert rig.capture(tmp_path, csv_path=csv_path).messages == (
        "PresentMon: warning: PresentMon requires elevated privilege in order to query processes that are "
        "short-running or started on another account. Without it, those processes will be listed as "
        "'<unknown>' and they can't be targeted by --process_name nor trigger --terminate_on_proc_exit.",)


def test_each_warning_keeps_only_its_own_indented_lines(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    out = "warning: first\n   goes on\nStarted recording.\n   not part of a warning\nwarning: second\n\n  after a blank\n"
    rig = Rig(tmp_path, Launcher(out=out, start=writes_csv(csv_path), polls=3))
    assert rig.capture(tmp_path, csv_path=csv_path).messages == (
        "PresentMon: warning: first goes on", "PresentMon: warning: second")


def test_a_warning_with_endless_indented_lines_stays_short(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(out="warning: w\n" + "   more text here\n" * 5000, start=writes_csv(csv_path),
                                 polls=3))
    (message,) = rig.capture(tmp_path, csv_path=csv_path).messages
    assert message.startswith("PresentMon: warning: w more text here") and len(message) <= 600


def test_missing_output_is_a_capture_error(tmp_path: Path) -> None:
    with pytest.raises(CaptureError, match="no capture file") as exc:
        Rig(tmp_path, Launcher(code=3)).capture(tmp_path)
    assert not isinstance(exc.value, NoFramesError)


def test_a_finished_run_without_frames_says_why(tmp_path: Path) -> None:
    """PresentMon ends normally and writes no file when the program drew nothing, or runs as administrator
    or under another account (seen on a real run with dwm.exe and an idle msedgewebview2.exe)."""
    with pytest.raises(NoFramesError) as exc:
        Rig(tmp_path, Launcher(code=0, err=NOT_ELEVATED)).capture(tmp_path)
    message = str(exc.value)
    assert isinstance(exc.value, CaptureError)  # still a capture that produced nothing usable
    assert "g.exe" in message and "no frames" in message
    assert "administrator" in message and "another account" in message
    assert "elevated privilege" in exc.value.detail  # PresentMon's own words stay in the details


def test_successful_run_returns_the_csv(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(out="warning: something odd\n", start=writes_csv(csv_path), polls=3))
    result = rig.capture(tmp_path, csv_path=csv_path)
    assert result.csv_path == csv_path
    assert result.tool_version == "2.6.0"
    assert result.messages == ("PresentMon: warning: something odd",)
    kwargs = rig.procs[0].kwargs
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no terminal window
    assert kwargs["stdin"] is subprocess.DEVNULL


def test_timeout_is_a_capture_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(polls=None), clock=ticking_clock(30.0))
    with pytest.raises(CaptureError, match="did not stop"):
        rig.capture(tmp_path)
    assert rig.procs[0].returncode is not None  # the process is gone, not left running


def test_network_failure_is_a_download_error(tmp_path: Path) -> None:
    def offline(url: str) -> Any:
        raise OSError("no route to host")

    inst = PresentMonInstaller(tmp_path, release=RELEASE, opener=offline, lock=plain_lock)
    with pytest.raises(ToolDownloadError, match="no route"):
        inst.install()


@pytest.mark.parametrize(
    "answer",
    [
        [1, 2],
        {"assets": 5},
        {"assets": ["text"]},
        {"assets": [{"name": "PresentMon.exe", "size": "big", "digest": "sha256:" + "0" * 64}]},
        {"assets": [{"name": "PresentMon.exe", "size": [1], "digest": "sha256:" + "0" * 64}]},
        {"assets": [{"name": "PresentMon.exe", "size": 1, "digest": 5}]},
    ],
)
def test_an_odd_release_api_answer_is_an_integrity_error(tmp_path: Path, answer: Any) -> None:
    def opener(url: str) -> FakeResponse:
        data = json.loads(json.dumps(answer).replace("PresentMon.exe", RELEASE.asset_name))
        return FakeResponse(json.dumps(data).encode(), url)

    inst = PresentMonInstaller(tmp_path, release=RELEASE, opener=opener, lock=plain_lock)
    with pytest.raises(ToolIntegrityError):
        inst.published_digest()


def test_a_deeply_nested_release_api_answer_is_an_integrity_error(tmp_path: Path) -> None:
    def opener(url: str) -> FakeResponse:
        return FakeResponse(b"[" * 100000 + b"]" * 100000, url)

    inst = PresentMonInstaller(tmp_path, release=RELEASE, opener=opener, lock=plain_lock)
    with pytest.raises(ToolIntegrityError):
        inst.published_digest()


@pytest.mark.parametrize("where", ["open", "read"])
def test_a_broken_http_answer_is_a_download_error(tmp_path: Path, where: str) -> None:
    import http.client

    class Broken(FakeResponse):
        def read(self, *args: Any) -> bytes:
            raise http.client.IncompleteRead(b"{")

    def opener(url: str) -> FakeResponse:
        if where == "open":
            raise http.client.BadStatusLine("HTTP/9")
        return Broken(b"", url)

    inst = PresentMonInstaller(tmp_path, release=RELEASE, opener=opener, lock=plain_lock)
    with pytest.raises(ToolDownloadError):
        inst.published_digest()


def test_a_download_cut_off_mid_answer_is_a_download_error(tmp_path: Path) -> None:
    import http.client

    api = make_opener()

    class CutOff(FakeResponse):
        def read(self, *args: Any) -> bytes:
            raise http.client.IncompleteRead(b"MZ")

    def opener(url: str) -> FakeResponse:
        return CutOff(b"", url) if url == RELEASE.download_url else api(url)

    inst = PresentMonInstaller(tmp_path, release=RELEASE, opener=opener,
                               signature_reader=lambda _p: SignatureInfo("Valid", INTEL), lock=plain_lock)
    with pytest.raises(ToolDownloadError):
        inst.install()
    assert not any(tmp_path.rglob("*.part"))


def test_damaged_manifest_is_reported_not_a_traceback(tmp_path: Path) -> None:
    tool = installer(tmp_path).install()
    manifest = tool.exe_path.parent / "manifest.json"
    manifest.write_text('{"exe_path": 1', encoding="utf-8")
    with pytest.raises(ToolIntegrityError, match="damaged"):
        locate_presentmon(tmp_path, RELEASE)
    manifest.write_text(json.dumps({"exe_path": "..\\evil.exe", "version": "1"}), encoding="utf-8")
    with pytest.raises(ToolMissingError):
        locate_presentmon(tmp_path, RELEASE)


def test_signature_subject_parsing_keeps_quoted_commas() -> None:
    from framedoctor.infrastructure.windows.signature import subject_fields

    fields = subject_fields('CN=Intel Corporation, O="Intel, Corporation", C=US')
    assert fields == {"CN": "Intel Corporation", "O": "Intel, Corporation", "C": "US"}


def test_altered_exe_is_never_run(tmp_path: Path) -> None:
    @contextmanager
    def tampered(path: Path) -> Iterator[str]:
        yield "different"

    rig = Rig(tmp_path, lock_exe=tampered)
    with pytest.raises(ToolIntegrityError, match="changed since"):
        rig.capture(tmp_path)
    assert rig.procs == [] and rig.helper_calls == []


def test_timeout_stops_the_leftover_etw_session(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(polls=None), clock=ticking_clock(30.0))
    with pytest.raises(CaptureError, match="did not stop"):
        rig.capture(tmp_path)
    assert rig.helper_calls[-1][1:] == ["--terminate_existing_session", "--session_name", "FrameDoctor"]


def test_a_capture_that_ignores_the_session_stop_is_killed(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(polls=None, stubborn=True), clock=ticking_clock(30.0))
    with pytest.raises(CaptureError, match="did not stop"):
        rig.capture(tmp_path)
    assert rig.procs[0].killed
    assert rig.helper_calls[-1][1:] == ["--terminate_existing_session", "--session_name", "FrameDoctor"]
    assert len(rig.helper_calls) == 2  # once before the kill, once after it: the killed process left its session


def test_missing_exe_at_launch_is_a_capture_error(tmp_path: Path) -> None:
    def launch(cmd: list[str], **kw: Any) -> Any:
        raise FileNotFoundError(cmd[0])

    with pytest.raises(CaptureError, match="could not start"):
        Rig(tmp_path, launch).capture(tmp_path)


def test_a_stop_request_ends_the_capture_and_removes_the_partial_file(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(polls=None, start=writes_csv(csv_path, "Application\nhalf")))
    with pytest.raises(CaptureCancelledError):
        rig.capture(tmp_path, 60, csv_path, StopAfter(2))
    proc = rig.procs[0]
    assert proc.ended and not proc.killed and proc.returncode is not None  # its ETW session was stopped
    assert rig.helper_calls[-1][1:] == ["--terminate_existing_session", "--session_name", "FrameDoctor"]
    assert not csv_path.exists()
    assert not Path(proc.command[0]).parent.exists()  # the private copy is removed too


def test_a_stop_request_works_with_a_real_event(tmp_path: Path) -> None:
    stop = threading.Event()

    class SetsStop(Launcher):
        def __call__(self, command: list[str], **kwargs: Any) -> FakeProcess:
            stop.set()  # the player pressed Stop just as PresentMon started
            return super().__call__(command, **kwargs)

    with pytest.raises(CaptureCancelledError):
        Rig(tmp_path, SetsStop(polls=None)).capture(tmp_path, 60, stop=stop)


def test_a_stop_request_made_before_the_start_never_starts_it(tmp_path: Path) -> None:
    stop = threading.Event()
    stop.set()
    rig = Rig(tmp_path)
    with pytest.raises(CaptureCancelledError):
        rig.capture(tmp_path, 60, stop=stop)
    assert rig.procs == [] and rig.helper_calls == []


def test_a_capture_that_ignores_the_stop_request_is_killed(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(polls=None, stubborn=True))
    with pytest.raises(CaptureCancelledError):
        rig.capture(tmp_path, 60, stop=StopAfter(1))
    assert rig.procs[0].killed


def test_a_capture_that_finishes_is_not_cancelled_by_a_late_stop(tmp_path: Path) -> None:
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(polls=2, start=writes_csv(csv_path)))
    result = rig.capture(tmp_path, csv_path=csv_path, stop=StopAfter(5))
    assert result.csv_path == csv_path and csv_path.exists()


SECOND_CAPTURE = """\
import sys
from pathlib import Path

from framedoctor.infrastructure.presentmon.runner import single_capture_lock

try:
    with single_capture_lock(Path(sys.argv[1])):
        print("got")
except Exception:
    print("refused")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locking")
def test_only_one_capture_at_a_time(tmp_path: Path) -> None:
    from framedoctor.infrastructure.presentmon.runner import single_capture_lock

    lock = tmp_path / "capture.lock"
    helper = tmp_path / "second_capture.py"
    helper.write_text(SECOND_CAPTURE, encoding="utf-8")
    with single_capture_lock(lock):
        out = subprocess.run(
            [sys.executable, str(helper), str(lock)], capture_output=True, text=True, timeout=60, check=False
        )
        assert out.stdout.strip() == "refused", out.stderr
    with single_capture_lock(lock):
        pass  # released after use


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locking")
def test_locked_exe_cannot_be_overwritten_while_held(tmp_path: Path) -> None:
    from framedoctor.infrastructure.windows.locked_file import locked_for_reading

    exe = tmp_path / "tool.exe"
    exe.write_bytes(PAYLOAD)
    with locked_for_reading(exe) as digest:
        assert digest == RELEASE.sha256
        with pytest.raises(PermissionError):
            exe.write_bytes(b"swapped")
        assert exe.read_bytes() == PAYLOAD  # readers are still allowed
    exe.write_bytes(b"free again")


def test_extra_files_next_to_presentmon_block_locate_and_launch(tmp_path: Path) -> None:
    tool = installer(tmp_path).install()
    planted = tool.exe_path.parent / "version.dll"
    planted.write_bytes(b"MZ not ours")
    with pytest.raises(ToolIntegrityError, match="version.dll"):
        locate_presentmon(tmp_path, RELEASE)

    launcher = Launcher()
    pm = PresentMonTool(tool, Helpers(launcher), lock_exe=plain_lock, capture_lock=no_capture_lock, popen=launcher)
    with pytest.raises(ToolIntegrityError, match="version.dll"):
        pm.capture(CaptureTarget(process_name="g.exe"), 10, tmp_path / "f.csv")
    assert launcher.procs == []
    planted.unlink()
    assert locate_presentmon(tmp_path, RELEASE).exe_path == tool.exe_path


def test_presentmon_runs_from_a_private_copy_alone_in_its_folder(tmp_path: Path) -> None:
    # Windows loads DLLs from the program's folder first; the installed folder can
    # only be listed, not held, so the program runs from a folder made for this run.
    seen: dict[str, Any] = {}

    def look(proc: FakeProcess) -> None:
        seen.update(proc.kwargs, exe=Path(proc.command[0]),
                    listing=sorted(p.name for p in Path(proc.kwargs["cwd"]).iterdir()))
        seen["bytes"] = Path(proc.command[0]).read_bytes()

    rig = Rig(tmp_path, Launcher(start=look))
    with pytest.raises(CaptureError):
        rig.capture(tmp_path)
    installed = rig.tool.tool.exe_path
    assert Path(seen["cwd"]) == seen["exe"].parent != installed.parent
    assert seen["listing"] == [installed.name] and seen["bytes"] == PAYLOAD
    assert not seen["exe"].parent.exists()  # removed after the run


@pytest.mark.skipif(sys.platform != "win32", reason="Windows access lists")
def test_the_private_folder_is_closed_to_other_users(tmp_path: Path) -> None:
    from framedoctor.infrastructure.presentmon.runner import private_copy
    from framedoctor.infrastructure.windows.system_programs import (
        powershell,
        powershell_environment,
        system_directory,
    )

    exe = tmp_path / "PresentMon.exe"
    exe.write_bytes(PAYLOAD)
    with private_copy(exe) as copy:
        folder = copy.parent
        result = subprocess.run(
            [powershell(), "-NoProfile", "-NonInteractive", "-Command", f"(Get-Acl -LiteralPath '{folder}').Sddl"],
            capture_output=True, text=True, timeout=60, check=False, env=powershell_environment(),
            cwd=system_directory(),
        )
        assert copy.read_bytes() == PAYLOAD
    sddl = result.stdout.strip()
    assert "D:" in sddl, f"Get-Acl gave no access list (exit {result.returncode}): {result.stderr.strip()[-600:]}"
    assert sddl.split("D:", 1)[1].startswith("P"), sddl  # not inherited from the temp folder
    aces = sddl.split("D:", 1)[1]
    # Only SYSTEM, Administrators and the owner; never Users, Everyone or Authenticated Users.
    assert ";;;SY)" in aces and ";;;BA)" in aces and ";;;OW)" in aces, sddl
    assert not any(f";;;{sid})" in aces for sid in ("BU", "WD", "AU", "IU")), sddl
    assert not folder.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing rules")
def test_a_private_folder_left_by_a_held_copy_is_removed_by_the_next_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A scanner that still has the copy open (no delete sharing) when the run ends keeps
    # the folder alive; it must not stay in TEMP for good.
    import tempfile

    from framedoctor.infrastructure.presentmon import runner

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(runner, "CLEANUP_RETRY_S", 0.05, raising=False)
    exe = tmp_path / "PresentMon.exe"
    exe.write_bytes(PAYLOAD)
    with runner.private_copy(exe) as copy:
        held = copy.open("rb")  # Python opens without delete sharing
    try:
        assert [p.name for p in tmp_path.glob("framedoctor-presentmon-*")] == [copy.parent.name]
    finally:
        held.close()
    with runner.private_copy(exe) as second:
        assert not copy.parent.exists() and second.parent.exists()
    assert list(tmp_path.glob("framedoctor-presentmon-*")) == []


@pytest.mark.parametrize("winerror", [206, 267])
def test_a_copy_path_too_long_for_windows_says_what_to_change(tmp_path: Path, winerror: int) -> None:
    # CreateProcess limits the program path and working folder to 259 characters.
    def launch(cmd: list[str], **kw: Any) -> Any:
        raise OSError(22, "The filename or extension is too long", None, winerror)

    with pytest.raises(CaptureError, match="TEMP"):
        Rig(tmp_path, launch).capture(tmp_path)


def test_a_file_planted_after_the_check_is_not_next_to_the_program_that_runs(tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def look(proc: FakeProcess) -> None:
        (tmp_path / "pm" / "version.dll").write_bytes(b"MZ planted")  # between the check and the loader
        seen.append(sorted(p.name for p in Path(proc.kwargs["cwd"]).iterdir()))

    rig = Rig(tmp_path, Launcher(start=look))
    with pytest.raises(CaptureError):
        rig.capture(tmp_path)
    assert seen == [[rig.tool.tool.exe_path.name]]


def test_a_copy_that_does_not_match_the_pinned_hash_is_never_run(tmp_path: Path) -> None:
    @contextmanager
    def copy_differs(path: Path) -> Iterator[str]:
        yield "x" if path.parent.name == "pm" else "different"

    rig = Rig(tmp_path, lock_exe=copy_differs)
    with pytest.raises(ToolIntegrityError):
        rig.capture(tmp_path)
    assert rig.procs == []


def test_an_interrupted_capture_stops_the_leftover_etw_session(tmp_path: Path) -> None:
    rig = Rig(tmp_path, Launcher(polls=None, interrupt=True))
    with pytest.raises(KeyboardInterrupt):
        rig.capture(tmp_path)
    assert rig.helper_calls[-1][1:] == ["--terminate_existing_session", "--session_name", "FrameDoctor"]
    assert rig.helper_calls[-1][0] == rig.procs[0].command[0]  # the same verified copy


def test_presentmon_messages_keep_no_user_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / "Users" / "dummyuser"
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("USERNAME", "dummyuser")
    csv_path = tmp_path / "f.csv"
    rig = Rig(tmp_path, Launcher(out=f"warning: cannot open {profile}\\x.etl\n", start=writes_csv(csv_path)))
    result = rig.capture(tmp_path, csv_path=csv_path)
    assert result.messages and all("dummyuser" not in m.lower() for m in result.messages)


@pytest.mark.parametrize(
    ("target", "allowed"),
    [
        ("https://release-assets.githubusercontent.com/a", True),
        ("https://evil.example.com/a", False),
        ("http://github.com/a", False),
    ],
)
def test_every_redirect_hop_is_checked_before_it_is_followed(target: str, allowed: bool) -> None:
    import urllib.request

    from framedoctor.infrastructure.presentmon.installer import CheckedRedirects

    request = urllib.request.Request("https://github.com/x")
    handler = CheckedRedirects()
    if allowed:
        assert handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, target) is not None
    else:
        with pytest.raises(ToolIntegrityError, match="refusing to download"):
            handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, target)


def test_an_exe_whose_manifest_cannot_be_written_does_not_stay_behind(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.presentmon import installer as module

    def disk_full(path: Path, text: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(module, "write_text_atomic", disk_full)
    with pytest.raises(OSError):
        installer(tmp_path).install()
    assert not any(tmp_path.rglob("*.exe")) and not any(tmp_path.rglob("*.part"))
    monkeypatch.undo()
    assert installer(tmp_path).install().exe_path.read_bytes() == PAYLOAD  # and a later install works


def test_bytes_changed_between_the_check_and_the_install_are_never_reported_as_installed(tmp_path: Path) -> None:
    @contextmanager
    def changed_after_the_check(path: Path) -> Iterator[str]:
        yield hashlib.sha256(path.read_bytes()).hexdigest()
        path.write_bytes(b"MZ another program's bytes" * 10)  # nobody holds the file until the rename

    inst = installer(tmp_path)
    inst._lock = changed_after_the_check  # type: ignore[assignment]
    with pytest.raises(ToolIntegrityError, match="between its check and its install"):
        inst.install()
    assert not any(tmp_path.rglob("*.exe")) and not any(tmp_path.rglob("manifest.json"))



def test_a_failed_reinstall_keeps_the_earlier_install_working(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.presentmon import installer as module

    first = installer(tmp_path).install()

    def disk_full(path: Path, text: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(module, "write_text_atomic", disk_full)
    with pytest.raises(OSError):
        installer(tmp_path).install()
    monkeypatch.undo()
    assert first.exe_path.read_bytes() == PAYLOAD and not any(tmp_path.rglob("*.earlier"))
    assert locate_presentmon(tmp_path, RELEASE).exe_path == first.exe_path


class OsErrorOnFirstEndWait(FakeProcess):
    """communicate() fails with an OSError the first time it is called after the capture was ended."""

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if self.ended:
            self.ended = False
            self.stubborn = True  # it ignores the session stop
            raise OSError(6, "The handle is invalid")
        return super().communicate(timeout)


class OsErrorOnFirstEndLauncher(Launcher):
    def __call__(self, command: list[str], **kwargs: Any) -> FakeProcess:
        proc = OsErrorOnFirstEndWait(command, kwargs, **self.behaviour)
        self.procs.append(proc)
        return proc


def test_an_os_error_while_waiting_after_the_stop_does_not_leave_presentmon_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path, OsErrorOnFirstEndLauncher(polls=None))
    with pytest.raises(CaptureCancelledError):
        rig.capture(tmp_path, 60, stop=StopAfter(1))
    proc = rig.procs[0]
    assert proc.killed or proc.returncode is not None


class OsErrorWhilePolling(FakeProcess):
    """communicate() fails with an OSError during the normal wait, before any stop request."""

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if not self.ended and not self.killed:
            raise OSError(6, "The handle is invalid")
        return super().communicate(timeout)


class OsErrorWhilePollingLauncher(Launcher):
    def __call__(self, command: list[str], **kwargs: Any) -> FakeProcess:
        proc = OsErrorWhilePolling(command, kwargs, **self.behaviour)
        self.procs.append(proc)
        return proc


def test_an_os_error_while_waiting_for_a_capture_ends_presentmon_and_its_session(tmp_path: Path) -> None:
    rig = Rig(tmp_path, OsErrorWhilePollingLauncher(polls=None))
    with pytest.raises(CaptureError):
        rig.capture(tmp_path, 60)
    proc = rig.procs[0]
    assert proc.ended or proc.killed
    assert rig.helper_calls[-1][1:] == ["--terminate_existing_session", "--session_name", "FrameDoctor"]

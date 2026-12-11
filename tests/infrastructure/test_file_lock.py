"""The lock two FrameDoctor windows share."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from framedoctor.application.errors import BusyError, WriteBlockedError
from framedoctor.infrastructure.file_lock import exclusive


def test_a_second_holder_waits_then_is_told_another_window_is_busy(tmp_path: Path) -> None:
    lock = tmp_path / "game" / ".lock"
    held, release = threading.Event(), threading.Event()

    def other_window() -> None:
        with exclusive(lock, "x"):
            held.set()
            release.wait(10)

    worker = threading.Thread(target=other_window)
    worker.start()
    try:
        assert held.wait(10)
        with pytest.raises(BusyError, match="another FrameDoctor window"), exclusive(lock, "x", wait=0.2):
            pass
    finally:
        release.set()
        worker.join(10)
    with exclusive(lock, "x", wait=0.2):  # free again once the other window is done
        pass


def test_the_lock_holds_against_another_process(tmp_path: Path) -> None:
    lock = tmp_path / ".lock"
    script = ("import sys\nfrom pathlib import Path\nfrom framedoctor.infrastructure.file_lock import exclusive\n"
              "with exclusive(Path(sys.argv[1]), 'x'):\n    print('held', flush=True)\n    sys.stdin.read()\n")
    with subprocess.Popen([sys.executable, "-c", script, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, creationflags=subprocess.CREATE_NO_WINDOW, cwd=tmp_path) as child:
        assert child.stdin is not None and child.stdout is not None
        try:
            assert child.stdout.readline().strip() == "held"
            with pytest.raises(BusyError), exclusive(lock, "x", wait=0.3):
                pass
        finally:
            child.stdin.close()  # the other process lets go and ends
            child.wait(20)
    with exclusive(lock, "x", wait=2):
        pass


def test_a_holder_that_fails_releases_the_lock(tmp_path: Path) -> None:
    lock = tmp_path / ".lock"
    with pytest.raises(RuntimeError), exclusive(lock, "x"):
        raise RuntimeError("boom")
    with exclusive(lock, "x", wait=0.2):
        pass


@pytest.mark.parametrize("damage", ["the lock is a folder", "its folder is a file"])
def test_a_lock_that_cannot_be_used_is_a_plain_refusal_without_the_path(tmp_path: Path, damage: str) -> None:
    lock = tmp_path / "data" / "changes" / "game" / ".lock"
    if damage == "the lock is a folder":
        lock.mkdir(parents=True)
    else:
        lock.parent.parent.mkdir(parents=True)
        lock.parent.write_bytes(b"")
    for _ in range(2):  # and the failure does not keep the lock held within the process
        with pytest.raises(WriteBlockedError) as caught, exclusive(lock, "the settings of this game", wait=0.2):
            pass
        assert str(tmp_path) not in str(caught.value) and "nothing was changed" in str(caught.value)

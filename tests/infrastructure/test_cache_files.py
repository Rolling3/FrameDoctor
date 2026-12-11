"""Clear cache removes only the exact files FrameDoctor can rebuild, and never follows a link out of data/.

Every test works on real temporary folders; the single-capture lock and the temp folder are the test's own."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from framedoctor.application.errors import CaptureError
from framedoctor.infrastructure import cache_files
from framedoctor.infrastructure.cache_files import CacheContents, cache_contents, clear_cache
from framedoctor.infrastructure.presentmon.runner import single_capture_lock

SCAN = "20260102-030405-apex.json"
SCAN_TEMP = ".20260102-030405-apex.json.ab12cd34.tmp"
SESSION_FILES = ("frames.csv", "timeline.jsonl", "summary.json", "report.html")


def put(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


@contextmanager
def no_lock() -> Iterator[None]:
    yield


class Home:
    """A FrameDoctor home with one of everything that may be cleared, and a decoy next to each of them."""

    def __init__(self, base: Path) -> None:
        self.home = base / "home"
        self.temp = base / "temp"
        self.temp.mkdir()
        data = self.home / "data"
        scans, sessions = data / "scans", data / "sessions"
        # what may go
        self.targets = [put(scans / SCAN, 100), put(scans / SCAN_TEMP, 5)]
        self.session = sessions / "20260102-030405"
        self.targets += [put(self.session / "frames.csv", 1000), put(self.session / "summary.json", 20)]
        self.second = sessions / "20260102-030406-2"
        self.targets += [put(self.second / name, 7) for name in SESSION_FILES]
        self.targets.append(put(self.second / ".frames.csv.abcdefgh.tmp", 3))
        self.presentmon = self.temp / "framedoctor-presentmon-abc12345"
        self.targets += [put(self.presentmon / "PresentMon.exe", 500), put(self.presentmon / "sub" / "x.dll", 50)]
        # what must stay
        self.decoys = [
            put(scans / "notes.json"), put(scans / "20260102-030405-apex.txt"), put(scans / "20260102-030405.json"),
            put(scans / ".other.json.ab12cd34.tmp"), put(scans / ".x.tmp"), put(scans / "keep" / SCAN),
            put(sessions / "my-notes" / "frames.csv"), put(sessions / "20260102-030408.json"),
            put(sessions / ".20260102-030405.abcdefgh.tmp"),
            put(data / "changes" / "apex" / "20260102T030405-videoconfig.json"), put(data / "changes" / "apex" / ".lock"),
            put(data / "measurements" / "apex.json"), put(data / "custom_games.json"), put(data / "custom_games.json.bak"),
            put(self.home / "preferences.json"), put(self.home / "tools" / "presentmon" / "PresentMon.exe"),
            put(self.temp / "framedoctor-other" / "x.exe"), put(self.temp / "framedoctor-presentmon-a-file"),
            put(self.temp / "framedoctor-capture.lock"), put(self.temp / "unrelated.txt"),
        ]
        # a session folder with an unknown file keeps every file it has
        self.unknown = sessions / "20260102-030407"
        self.decoys += [put(self.unknown / "frames.csv"), put(self.unknown / "my-notes.txt"),
                        put(self.unknown / "summary.json")]
        # so does one with a folder in it
        self.nested = sessions / "20260102-030409"
        self.decoys += [put(self.nested / "frames.csv"), put(self.nested / "extra" / "a.txt")]
        self.expected = CacheContents(scans=(1, 100), sessions=(2, 1020 + 28 + 3), temp=(2, 5 + 550))


@pytest.fixture(autouse=True)
def nothing_is_recent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests build their files just now; for them nothing counts as recent."""
    monkeypatch.setattr(cache_files, "RECENT_S", 0.0)


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path)


def clear(h: Home):  # type: ignore[no-untyped-def]
    return clear_cache(h.home, h.temp, no_lock)


def test_the_contents_count_exactly_the_listed_files(home: Home) -> None:
    assert cache_contents(home.home, home.temp) == home.expected
    assert home.expected.count == 5 and home.expected.size == 100 + 1051 + 555


def test_clearing_removes_the_targets_and_nothing_next_to_them(home: Home) -> None:
    result = clear(home)
    assert result.failed == 0 and result.removed_bytes == home.expected.size
    assert not any(p.exists() for p in home.targets)
    assert not home.session.exists() and not home.second.exists() and not home.presentmon.exists()
    assert all(p.exists() for p in home.decoys), [p for p in home.decoys if not p.exists()]
    assert cache_contents(home.home, home.temp) == CacheContents()


def test_a_second_clearing_finds_nothing(home: Home) -> None:
    clear(home)
    assert clear(home).removed_bytes == 0 and clear(home).failed == 0


def test_a_session_folder_with_an_unknown_file_or_folder_is_left_whole(home: Home) -> None:
    clear(home)
    for folder in (home.unknown, home.nested):
        assert folder.is_dir() and any(folder.iterdir())
    assert (home.unknown / "my-notes.txt").is_file() and (home.nested / "extra" / "a.txt").is_file()


def test_an_empty_home_has_nothing_to_clear(tmp_path: Path) -> None:
    (tmp_path / "temp").mkdir()
    assert cache_contents(tmp_path / "nothing", tmp_path / "temp") == CacheContents()
    assert clear_cache(tmp_path / "nothing", tmp_path / "temp", no_lock).removed_bytes == 0
    assert not (tmp_path / "nothing").exists()  # clearing never creates folders


def test_only_regular_names_of_the_documented_patterns_count(tmp_path: Path) -> None:
    (tmp_path / "temp").mkdir()
    scans = tmp_path / "home" / "data" / "scans"
    names = ["20260102-030405-apex.json", "20260102-030405-steam-1867240.json", "20260102-030405-a_b.c-d.json"]
    for name in names:
        put(scans / name)
    decoys = ["2026010-030405-apex.json", "20260102-03040-apex.json", "20260102-030405-.json",
              "20260102-030405-apex.json.bak", "20260102-030405-ap ex.json", "x20260102-030405-apex.json",
              "٢٠٢٦٠١٠٢-٠٣٠٤٠٥-apex.json"]  # Arabic-Indic digits are not digits here
    for name in decoys:
        put(scans / name)
    assert cache_contents(tmp_path / "home", tmp_path / "temp").scans[0] == len(names)
    clear_cache(tmp_path / "home", tmp_path / "temp", no_lock)
    assert sorted(p.name for p in scans.iterdir()) == sorted(decoys)


def test_a_file_that_cannot_be_removed_is_counted_and_the_rest_still_goes(home: Home) -> None:
    pytest.importorskip("msvcrt")
    held = home.targets[0]  # a scan result: open files cannot be deleted on Windows
    with held.open("rb"):
        result = clear(home)
    assert result.failed == 1 and held.exists()
    assert not home.session.exists() and not home.presentmon.exists()
    assert result.removed_bytes == home.expected.size - 100


def test_nothing_is_removed_while_a_capture_holds_the_lock(home: Home, tmp_path: Path) -> None:
    pytest.importorskip("msvcrt")
    lock = tmp_path / "capture.lock"
    with single_capture_lock(lock):
        with pytest.raises(CaptureError, match="a measurement is running; clear the cache after it ends"):
            clear_cache(home.home, home.temp, lambda: single_capture_lock(lock))
    assert all(p.exists() for p in home.targets + home.decoys)
    clear_cache(home.home, home.temp, lambda: single_capture_lock(lock))  # the lock is free again
    assert not any(p.exists() for p in home.targets)


# ---- links: never followed, never removed ------------------------------------------------------------------


def junction(link: Path, target: Path) -> None:
    """A directory junction ``link`` -> ``target`` (no privilege needed), or skip the test."""
    if sys.platform != "win32":
        pytest.skip("junctions are a Windows feature")
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True,
                            check=False, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode != 0 or not link.exists():
        pytest.skip(f"a junction could not be made here: {result.stdout.strip()} {result.stderr.strip()}")


def file_link(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("a symbolic link is not permitted here")


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder outside data/ that looks exactly like what would be cleared."""
    folder = tmp_path / "outside"
    put(folder / SCAN)
    put(folder / SCAN_TEMP)
    for name in SESSION_FILES:
        put(folder / name)
    put(folder / "PresentMon.exe")
    return folder


def untouched(folder: Path) -> bool:
    return sorted(p.name for p in folder.iterdir()) == sorted([SCAN, SCAN_TEMP, *SESSION_FILES, "PresentMon.exe"])


def test_a_session_folder_that_is_a_junction_is_not_followed(home: Home, outside: Path) -> None:
    junction(home.home / "data" / "sessions" / "20260102-030499", outside)
    assert cache_contents(home.home, home.temp) == home.expected
    clear(home)
    assert untouched(outside) and (home.home / "data" / "sessions" / "20260102-030499").exists()


def test_a_scans_folder_that_is_a_junction_is_not_followed(tmp_path: Path, outside: Path) -> None:
    (tmp_path / "temp").mkdir()
    (tmp_path / "home" / "data").mkdir(parents=True)
    junction(tmp_path / "home" / "data" / "scans", outside)
    assert cache_contents(tmp_path / "home", tmp_path / "temp") == CacheContents()
    clear_cache(tmp_path / "home", tmp_path / "temp", no_lock)
    assert untouched(outside) and (tmp_path / "home" / "data" / "scans").exists()


def test_a_data_folder_that_is_a_junction_is_not_followed(tmp_path: Path) -> None:
    (tmp_path / "temp").mkdir()
    real = tmp_path / "elsewhere"
    scan = put(real / "scans" / SCAN)
    (tmp_path / "home").mkdir()
    junction(tmp_path / "home" / "data", real)
    assert cache_contents(tmp_path / "home", tmp_path / "temp") == CacheContents()
    clear_cache(tmp_path / "home", tmp_path / "temp", no_lock)
    assert scan.exists()


def test_a_session_folder_holding_a_junction_is_left_whole(home: Home, outside: Path) -> None:
    junction(home.session / "frames-copy", outside)  # unknown entry, and a link: the folder is not ours to empty
    assert cache_contents(home.home, home.temp).sessions == (1, 31)  # only the other session folder is taken
    clear(home)
    assert untouched(outside) and (home.session / "frames.csv").exists() and (home.session / "frames-copy").exists()


def test_a_junction_named_like_a_capture_file_is_not_removed(home: Home, outside: Path) -> None:
    (home.session / "frames.csv").unlink()
    junction(home.session / "frames.csv", outside)
    clear(home)
    assert untouched(outside) and (home.session / "frames.csv").exists() and (home.session / "summary.json").exists()


def test_a_temp_folder_that_is_a_junction_or_holds_one_is_not_followed(home: Home, outside: Path) -> None:
    junction(home.temp / "framedoctor-presentmon-linked1", outside)
    junction(home.presentmon / "inner", outside)  # a junction inside a real copy folder: the copy stays too
    contents = cache_contents(home.home, home.temp)
    assert contents.temp == (1, 5)  # only the scan leftover; neither temp folder is taken
    clear(home)
    assert untouched(outside) and (home.temp / "framedoctor-presentmon-linked1").exists()
    assert (home.presentmon / "PresentMon.exe").exists() and (home.presentmon / "inner").exists()


def test_a_file_symlink_is_not_removed_and_its_target_stays(tmp_path: Path) -> None:
    (tmp_path / "temp").mkdir()
    target = put(tmp_path / "precious.txt")
    scans = tmp_path / "home" / "data" / "scans"
    scans.mkdir(parents=True)
    file_link(scans / SCAN, target)
    assert cache_contents(tmp_path / "home", tmp_path / "temp") == CacheContents()
    clear_cache(tmp_path / "home", tmp_path / "temp", no_lock)
    assert target.exists() and os.path.lexists(scans / SCAN)


def test_a_folder_that_turns_into_a_junction_after_it_was_listed_is_left_alone(tmp_path: Path, outside: Path) -> None:
    folder = tmp_path / "temp" / "framedoctor-presentmon-zzzz1111"
    put(folder / "PresentMon.exe")
    (folder / "sub").mkdir()
    item = cache_files._tree(folder)
    assert item is not None
    (folder / "sub").rmdir()
    junction(folder / "sub", outside)
    _, whole = cache_files._remove(item)
    assert not whole and untouched(outside) and (folder / "sub").exists()


def test_a_file_that_turns_into_a_link_after_it_was_listed_is_left_alone(tmp_path: Path) -> None:
    target = put(tmp_path / "precious.txt")
    scans = tmp_path / "scans"
    path = put(scans / SCAN)
    item = cache_files._scan_items(scans)[0]
    path.unlink()
    file_link(path, target)
    removed, whole = cache_files._remove(item)
    assert not whole and removed == 0 and target.exists() and os.path.lexists(path)


class FakeStatus:
    def __init__(self, mode: int, attributes: int = 0, size: int = 1) -> None:
        self.st_mode, self.st_file_attributes, self.st_size = mode, attributes, size


@pytest.mark.parametrize(("status", "folder", "plain"), [
    (FakeStatus(stat.S_IFREG | 0o644), False, True),
    (FakeStatus(stat.S_IFDIR | 0o755), True, True),
    (FakeStatus(stat.S_IFLNK | 0o777), False, False),  # a symbolic link to a file
    (FakeStatus(stat.S_IFLNK | 0o777), True, False),
    (FakeStatus(stat.S_IFDIR | 0o755, stat.FILE_ATTRIBUTE_REPARSE_POINT), True, False),  # a junction
    (FakeStatus(stat.S_IFREG | 0o644, stat.FILE_ATTRIBUTE_REPARSE_POINT), False, False),  # any other reparse point
    (FakeStatus(stat.S_IFDIR | 0o755), False, False),  # the wrong kind of entry
    (FakeStatus(stat.S_IFREG | 0o644), True, False),
])
def test_only_a_real_file_or_folder_is_plain(monkeypatch: pytest.MonkeyPatch, status: FakeStatus, folder: bool,
                                             plain: bool) -> None:
    monkeypatch.setattr(cache_files.os, "lstat", lambda _path: status)
    assert (cache_files._plain(Path("x"), folder) is not None) is plain


def test_an_entry_that_cannot_be_read_is_not_plain(tmp_path: Path) -> None:
    assert cache_files._plain(tmp_path / "missing", False) is None


def test_a_session_a_capture_may_still_be_using_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache_files, "RECENT_S", 300.0)
    sessions = tmp_path / "home" / "data" / "sessions"
    fresh = sessions / "20260102-030405"
    fresh.mkdir(parents=True)  # created before the capture took the lock
    finished = put(sessions / "20260102-030406" / "frames.csv")  # lock released, summary not written yet
    scans = tmp_path / "home" / "data" / "scans"
    fresh_tmp = put(scans / SCAN_TEMP)
    assert cache_contents(tmp_path / "home", tmp_path) == CacheContents()
    result = clear_cache(tmp_path / "home", tmp_path, no_lock)
    assert result.removed_bytes == 0 and fresh.is_dir() and finished.is_file() and fresh_tmp.is_file()
    old = os.stat(finished).st_mtime - cache_files.RECENT_S - 10
    for path in (fresh, finished.parent, finished, fresh_tmp):
        os.utime(path, (old, old))
    assert cache_contents(tmp_path / "home", tmp_path).count == 3
    clear_cache(tmp_path / "home", tmp_path, no_lock)
    assert not fresh.exists() and not finished.exists() and not fresh_tmp.exists()


def _age(paths: list[Path], seconds: float) -> None:
    stamp = time.time() - seconds
    for path in paths:
        os.utime(path, (stamp, stamp))


def test_a_file_rewritten_after_the_list_was_made_is_not_removed(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache_files, "RECENT_S", 300.0)
    session = tmp_path / "home" / "data" / "sessions" / "20260102-030405"
    frames, report = put(session / "frames.csv"), put(session / "report.html")
    _age([frames, report, session], 3600)
    real_plan = cache_files._plan

    def plan_then_rewrite(home: Path, temp_dir: Path):
        items = real_plan(home, temp_dir)
        report.write_text("fresh", encoding="utf-8")  # a capture writes it after the folder was judged old
        return items

    monkeypatch.setattr(cache_files, "_plan", plan_then_rewrite)
    clear_cache(tmp_path / "home", tmp_path, no_lock)
    assert report.read_text(encoding="utf-8") == "fresh" and frames.is_file()


def test_files_dated_in_the_future_are_cleared_unless_only_a_little_ahead(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache_files, "RECENT_S", 300.0)
    scans = tmp_path / "home" / "data" / "scans"
    far = put(scans / ".20260102-030405-apex.json.ab12cd34.tmp")
    near = put(scans / ".20260102-030405-apex.json.ab12cd35.tmp")
    session = tmp_path / "home" / "data" / "sessions" / "20260102-030405"
    frames = put(session / "frames.csv")
    _age([far, frames, session], -86400)  # the clock was set back: a day ahead
    _age([near], -60)  # a little ahead: could still be being written
    assert cache_contents(tmp_path / "home", tmp_path).count == 2
    clear_cache(tmp_path / "home", tmp_path, no_lock)
    assert not far.exists() and not frames.exists() and not session.exists() and near.is_file()


def test_a_second_clearing_at_the_same_time_is_not_told_a_measurement_runs(tmp_path: Path) -> None:
    pytest.importorskip("msvcrt")
    for i in range(3):
        put(tmp_path / "home" / "data" / "scans" / f"20260102-030405-g{i}.json")
    lock = tmp_path / "x.lock"
    inside, release = threading.Event(), threading.Event()

    @contextmanager
    def held() -> Iterator[None]:
        with single_capture_lock(lock):
            inside.set()
            release.wait(10)
            yield

    first = threading.Thread(target=lambda: clear_cache(tmp_path / "home", tmp_path, held))
    first.start()
    assert inside.wait(10)
    try:
        with pytest.raises(CaptureError) as caught:
            clear_cache(tmp_path / "home", tmp_path, lambda: single_capture_lock(lock))
    finally:
        release.set()
        first.join(10)
    assert "measurement" not in str(caught.value) and "cleared" in str(caught.value)

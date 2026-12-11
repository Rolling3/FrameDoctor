"""Replacing a settings file never writes over a save another program makes at the same moment (real ReplaceFileW)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import stat
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from framedoctor.application.errors import ChangedDuringWriteError
from framedoctor.infrastructure import checked_replace
from framedoctor.infrastructure.checked_replace import replace_bytes_checked

OLD, NEW = b"[Video]\r\nShadows=3\r\n", b"[Video]\r\nShadows=0\r\n"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checked_replace, "SWAP_BACKOFF_S", 0.001)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    path = tmp_path / "game" / "GameUserSettings.ini"
    path.parent.mkdir()
    path.write_bytes(OLD)
    return path


def beside(path: Path) -> list[str]:
    return sorted(p.name for p in path.parent.iterdir() if p != path)


def before_each_swap(monkeypatch: pytest.MonkeyPatch, *actions: Callable[[Path], None]) -> list[int]:
    """Run ``actions[n]`` on the file right before the n-th swap (another program saving it), then swap for real."""
    real, calls = checked_replace.swap, [0]

    def swap(replaced: Path, replacement: Path, backup: Path) -> None:
        if calls[0] < len(actions):
            actions[calls[0]](replaced)
        calls[0] += 1
        real(replaced, replacement, backup)

    monkeypatch.setattr(checked_replace, "swap", swap)
    return calls


def saves(data: bytes) -> Callable[[Path], None]:
    return lambda path: path.write_bytes(data)


def test_the_file_is_replaced_and_nothing_is_left_beside_it(target: Path) -> None:
    replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == NEW and beside(target) == []


def test_the_file_keeps_its_attributes_and_creation_time(target: Path) -> None:
    ctypes.windll.kernel32.SetFileAttributesW(str(target), stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_ARCHIVE)
    born = os.stat(target).st_birthtime
    replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    info = os.stat(target)
    assert info.st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN and info.st_birthtime == born


def test_a_save_made_right_before_the_swap_is_put_back(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved = OLD + b"FrameRateLimit=144\r\n"
    before_each_swap(monkeypatch, saves(saved))
    with pytest.raises(ChangedDuringWriteError, match="left as it was before"):
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == saved and beside(target) == []


def test_a_save_made_while_the_first_is_put_back_is_the_one_kept(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = OLD + b"A=1\r\n", OLD + b"A=2\r\n"
    before_each_swap(monkeypatch, saves(first), saves(second))
    with pytest.raises(ChangedDuringWriteError, match="it holds the save another program made") as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == second and beside(target) == []
    assert "as it was before" not in str(caught.value)


def test_a_put_back_that_leaves_the_file_out_of_its_place_names_both_kept_files(
        target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The put-back gives up half-way (ERROR_UNABLE_TO_MOVE_REPLACEMENT_2) and the file cannot go back."""
    saved = OLD + b"FrameRateLimit=144\r\n"
    real, calls = checked_replace.swap, [0]

    def half_way_on_the_put_back(replaced: Path, replacement: Path, backup: Path) -> None:
        calls[0] += 1
        if calls[0] == 1:
            replaced.write_bytes(saved)
            real(replaced, replacement, backup)
            return
        os.replace(replaced, backup)
        raise OSError(None, f"Could not move. The file is kept beside its place as {backup.name}", None,
                      checked_replace.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2)

    monkeypatch.setattr(checked_replace, "swap", half_way_on_the_put_back)
    with pytest.raises(ChangedDuringWriteError, match="not in its place") as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert not caught.value.left_in_file and not target.exists()
    kept = {name: (target.parent / name).read_bytes() for name in beside(target)}
    assert sorted(kept.values()) == sorted([saved, NEW]) and all(name in str(caught.value) for name in kept)


def test_saves_that_keep_coming_are_kept_beside_the_file(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    versions = [OLD + f"A={n}\r\n".encode() for n in range(1, 6)]
    calls = before_each_swap(monkeypatch, *(saves(v) for v in versions))
    with pytest.raises(ChangedDuringWriteError, match="kept beside the file as") as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert calls[0] == 1 + checked_replace.PUT_BACK_ROUNDS
    kept = [target.parent / name for name in beside(target)]
    newest = versions[checked_replace.PUT_BACK_ROUNDS]
    assert [k.read_bytes() for k in kept] == [newest] and kept[0].name in str(caught.value)
    assert target.read_bytes() != NEW


def test_bytes_that_cannot_be_checked_after_the_swap_are_put_back(target: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    real, calls = checked_replace._hash_of, [0]

    def unreadable_once(path: Path) -> str | None:
        calls[0] += 1
        return None if calls[0] == 1 else real(path)

    monkeypatch.setattr(checked_replace, "_hash_of", unreadable_once)
    with pytest.raises(ChangedDuringWriteError, match="could not be checked"):
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == OLD and beside(target) == []


def test_a_file_removed_right_before_the_swap_is_not_made_again(target: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    before_each_swap(monkeypatch, lambda path: path.unlink())
    with pytest.raises(ChangedDuringWriteError, match="removed"):
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert not target.exists() and beside(target) == []


def test_without_a_check_a_missing_file_is_made(target: Path) -> None:
    target.unlink()
    replace_bytes_checked(target, NEW, None)
    assert target.read_bytes() == NEW and beside(target) == []


def test_without_a_check_any_bytes_are_replaced(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before_each_swap(monkeypatch, saves(b"anything"))
    replace_bytes_checked(target, NEW, None)
    assert target.read_bytes() == NEW and beside(target) == []


@pytest.fixture
def held_open(target: Path) -> Iterator[None]:
    with target.open("rb"):  # Python shares the file for reading and writing, not for deleting
        yield


def test_a_file_held_open_without_delete_sharing_is_reported_and_left_alone(target: Path, held_open: None) -> None:
    with pytest.raises(PermissionError):
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == OLD and beside(target) == []


def test_a_file_held_for_a_moment_is_written_once_it_is_free(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, calls = checked_replace.swap, [0]

    def busy_once(replaced: Path, replacement: Path, backup: Path) -> None:
        calls[0] += 1
        if calls[0] == 1:
            raise ctypes.WinError(checked_replace.ERROR_SHARING_VIOLATION)
        real(replaced, replacement, backup)

    monkeypatch.setattr(checked_replace, "swap", busy_once)
    replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == NEW and calls[0] == 2 and beside(target) == []


def test_a_read_only_file_is_not_written(target: Path) -> None:
    os.chmod(target, stat.S_IREAD)
    try:
        with pytest.raises(PermissionError):
            replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
        assert target.read_bytes() == OLD and beside(target) == []
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def test_the_one_failure_that_moves_the_file_away_is_undone(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ERROR_UNABLE_TO_MOVE_REPLACEMENT_2: the file is already under the backup name when ReplaceFileW gives up."""

    def gives_up_half_way(replaced: str, replacement: str, backup: str, flags: int, a: object, b: object) -> int:
        os.rename(replaced, backup)
        ctypes.set_last_error(checked_replace.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2)
        return 0

    monkeypatch.setattr(checked_replace, "_replace_file", gives_up_half_way)
    with pytest.raises(OSError) as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert caught.value.winerror == checked_replace.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2
    assert target.read_bytes() == OLD and beside(target) == []


def test_a_path_longer_than_max_path_is_written(tmp_path: Path) -> None:
    folder = tmp_path.joinpath(*["x" * 60] * 5)
    try:
        folder.mkdir(parents=True)
    except OSError:
        pytest.skip("long paths are switched off on this PC")
    path = folder / "GameUserSettings.ini"
    path.write_bytes(OLD)
    assert len(str(path)) > checked_replace.MAX_PATH
    replace_bytes_checked(path, NEW, frozenset({sha(OLD)}))
    assert path.read_bytes() == NEW and beside(path) == []


def test_what_comes_out_of_a_put_back_unchecked_is_kept_never_taken_for_a_newer_save(
        target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved = OLD + b"FrameRateLimit=144\r\n"
    before_each_swap(monkeypatch, saves(saved))
    real, calls = checked_replace._hash_of, [0]

    def third_read_fails(path: Path) -> str | None:  # 1: the first check, 2: what goes back in, 3: what came out
        calls[0] += 1
        return None if calls[0] == 3 else real(path)

    monkeypatch.setattr(checked_replace, "_hash_of", third_read_fails)
    with pytest.raises(ChangedDuringWriteError, match="could not be checked, so it is kept") as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert target.read_bytes() == saved and not caught.value.left_in_file
    kept = [target.parent / name for name in beside(target)]
    assert [k.read_bytes() for k in kept] == [NEW] and kept[0].name in str(caught.value)


def test_a_put_back_that_fails_keeps_the_other_save_beside_and_says_the_change_is_in(
        target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved = OLD + b"FrameRateLimit=144\r\n"
    real, calls = checked_replace.swap, [0]

    def held_after_the_first(replaced: Path, replacement: Path, backup: Path) -> None:
        calls[0] += 1
        if calls[0] == 1:
            replaced.write_bytes(saved)
            real(replaced, replacement, backup)
        else:
            raise ctypes.WinError(checked_replace.ERROR_SHARING_VIOLATION)

    monkeypatch.setattr(checked_replace, "swap", held_after_the_first)
    with pytest.raises(ChangedDuringWriteError, match="kept beside the file as") as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert caught.value.left_in_file and target.read_bytes() == NEW
    kept = [target.parent / name for name in beside(target)]
    assert [k.read_bytes() for k in kept] == [saved] and kept[0].name in str(caught.value)


def test_a_file_that_cannot_go_back_under_its_name_is_named_in_the_error(
        target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def gives_up_half_way(replaced: str, replacement: str, backup: str, flags: int, a: object, b: object) -> int:
        os.replace(replaced, backup)
        ctypes.set_last_error(checked_replace.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2)
        return 0

    def refused(source: object, destination: object) -> None:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(checked_replace, "_replace_file", gives_up_half_way)
    monkeypatch.setattr(checked_replace.os, "rename", refused)
    with pytest.raises(OSError) as caught:
        replace_bytes_checked(target, NEW, frozenset({sha(OLD)}))
    assert caught.value.winerror == checked_replace.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2
    kept = beside(target)
    assert not target.exists() and len(kept) == 1 and kept[0] in str(caught.value)
    assert (target.parent / kept[0]).read_bytes() == OLD


def test_a_long_path_on_a_network_share_gets_the_unc_form() -> None:
    head = r"\\server\share" + "\\"
    share = head + "\\".join(["x" * 60] * 5) + r"\GameUserSettings.ini"
    assert checked_replace._win_path(share) == r"\\?\UNC\server\share" + "\\" + share[len(head):]
    local = "C:\\" + "\\".join(["x" * 60] * 5)
    assert checked_replace._win_path(local) == r"\\?" + "\\" + local
    assert checked_replace._win_path(r"C:\Games\a.ini") == r"C:\Games\a.ini"


def test_a_long_file_name_still_fits_with_its_backup(tmp_path: Path) -> None:
    path = tmp_path / ("s" * 232 + ".ini")  # 236 characters: the temp name still fits in 255, and so does the backup
    path.write_bytes(OLD)
    replace_bytes_checked(path, NEW, frozenset({sha(OLD)}))
    assert path.read_bytes() == NEW and beside(path) == []

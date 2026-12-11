"""Replacing a game's settings file without losing a save another program makes at the same moment.

A rename over the file (``os.replace``) cannot tell what it replaces: a save by another program (a sync client, the
game's own helper) that lands after the last check and before the rename is gone without a trace. Here the file is
swapped with ``ReplaceFileW``, which moves the bytes it held to a backup file next to it; their hash is compared with
the hashes the change was planned against *after* the swap, so no save can slip in between. When they differ, the
other program's bytes go back into the file with the same swap, and ``ChangedDuringWriteError`` is raised.

At every moment each version exists in a file on disk: the other program's save is never only in memory. The file
keeps its creation time, attributes and permissions (``ReplaceFileW`` carries them over from the replaced file).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import secrets
import time
from ctypes import wintypes
from pathlib import Path

from framedoctor.application.errors import ChangedDuringWriteError
from framedoctor.infrastructure.atomic_file import remove_quietly, temp_beside

REPLACEFILE_IGNORE_MERGE_ERRORS = 0x2  # permissions that cannot be carried over are not a reason to fail
REPLACEFILE_IGNORE_ACL_ERRORS = 0x4
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_UNABLE_TO_REMOVE_REPLACED = 1175
ERROR_UNABLE_TO_MOVE_REPLACEMENT_2 = 1177
# A scanner or indexer holding a file for a moment: these clear within milliseconds, so the swap is tried again.
RETRIED = {ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_UNABLE_TO_REMOVE_REPLACED}
SWAP_ATTEMPTS = 5
SWAP_BACKOFF_S = 0.05
PUT_BACK_ROUNDS = 3  # each round puts back a save that came in while the previous one was being put back
MAX_PATH = 260
_CHUNK = 1 << 20

_replace_file = None


def _api():  # type: ignore[no-untyped-def]
    global _replace_file
    if _replace_file is None:
        function = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        function.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                             wintypes.LPVOID, wintypes.LPVOID)
        function.restype = wintypes.BOOL
        _replace_file = function
    return _replace_file


def _win_path(path: Path | str) -> str:
    text = os.path.abspath(path)
    # A long path works without the prefix only where long paths are switched on; with it, everywhere.
    if len(text) < MAX_PATH or text.startswith("\\\\?\\"):
        return text
    if text.startswith("\\\\"):  # a network share: \\server\share\... becomes \\?\UNC\server\share\...
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def swap(replaced: Path, replacement: Path, backup: Path) -> None:
    """``replaced`` takes the bytes of ``replacement`` (which is consumed); the bytes it held move to ``backup``.

    OSError when it fails, with every file where it was. The one documented failure that moves a file
    (ERROR_UNABLE_TO_MOVE_REPLACEMENT_2: the replaced file is already under the backup name) is undone first.
    """
    if _api()(_win_path(replaced), _win_path(replacement), _win_path(backup),
              REPLACEFILE_IGNORE_MERGE_ERRORS | REPLACEFILE_IGNORE_ACL_ERRORS, None, None):
        return
    code = ctypes.get_last_error()
    if code == ERROR_UNABLE_TO_MOVE_REPLACEMENT_2 and backup.exists() and not replaced.exists():
        try:
            os.rename(backup, replaced)  # the file goes back under its own name
        except OSError:  # it stays under the backup name, and the error says so
            raise OSError(None, f"{ctypes.FormatError(code).strip()} The file is kept beside its place as "
                                f"{backup.name}", None, code) from None
    raise ctypes.WinError(code)


def _swap_with_retry(replaced: Path, replacement: Path, backup: Path) -> None:
    for attempt in range(SWAP_ATTEMPTS):
        try:
            swap(replaced, replacement, backup)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in RETRIED or attempt == SWAP_ATTEMPTS - 1:
                raise
            time.sleep(SWAP_BACKOFF_S * (attempt + 1))


def _free_name(path: Path) -> Path:
    """A name next to ``path`` that no file has: ReplaceFileW overwrites an existing backup without a word."""
    while True:
        candidate = path.with_name(f".framedoctor-{secrets.token_hex(6)}.previous")  # short at any name length
        if not candidate.exists():
            return candidate


def _hash_of(path: Path) -> str | None:
    """SHA-256 of a file's bytes, read in pieces (another program's save can be of any size); None if unreadable."""
    for attempt in range(SWAP_ATTEMPTS):
        try:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(_CHUNK), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except PermissionError:  # a scanner looking at the new file for a moment
            time.sleep(SWAP_BACKOFF_S * (attempt + 1))
        except OSError:
            return None
    return None


def _remove(path: Path) -> None:
    for attempt in range(SWAP_ATTEMPTS):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(SWAP_BACKOFF_S * (attempt + 1))
        except OSError:
            return
    # Still held: it is only a leftover swap name; its bytes are also what the file held or what was written, so it can stay.


def replace_bytes_checked(path: Path, data: bytes, expected: frozenset[str] | None) -> None:
    """Replace the file at ``path`` with ``data``, but only over bytes whose SHA-256 is in ``expected``.

    ``expected`` None replaces whatever the file holds (and creates it when it is missing). Otherwise a file that
    holds anything else at the moment of the swap, or that is gone, is left as the other program saved it, and
    ChangedDuringWriteError is raised. OSError when the file cannot be written at all (read-only, protected, held
    open by a program that does not share it).
    """
    tmp = temp_beside(path, data)
    backup = _free_name(path)
    try:
        _swap_with_retry(path, tmp, backup)
    except FileNotFoundError:
        if path.exists():
            remove_quietly(tmp)
            raise
        if expected is not None:
            remove_quietly(tmp)
            raise ChangedDuringWriteError(f"{path.name} was removed by another program while it was written; "
                                          "nothing was written") from None
        try:
            os.replace(tmp, path)  # nothing to keep: the file is created
        except BaseException:
            remove_quietly(tmp)
            raise
        return
    except BaseException:
        remove_quietly(tmp)
        raise
    if expected is None:
        _remove(backup)
        return
    found = _hash_of(backup)
    if found in expected:
        _remove(backup)
        return
    what = ("was saved by another program while it was written" if found is not None
            else "could not be checked after it was written")
    _put_back(path, backup, hashlib.sha256(data).hexdigest(), what)


def _put_back(path: Path, saved: Path, ours: str, what: str) -> None:
    """The file holds ``ours``; ``saved`` holds what was in it just before. Swap that back in.

    If yet another save lands while it is being put back, that one is the newest and goes in instead, round by
    round. A file is deleted only when its hash was read and is the hash of what was swapped in; any version that
    cannot be put back or checked stays beside the file, and the message names it.
    """
    at_path: str | None = ours
    for round_ in range(PUT_BACK_ROUNDS):
        # What is in the file once this round's swap is done: its previous bytes, or (from the second round on)
        # a save another program made while the previous one was being put back.
        now_in = "its previous bytes are back in it" if round_ == 0 else \
            "it holds the save another program made while it was written"
        going_in = _hash_of(saved)
        moved_out = _free_name(path)
        try:
            _swap_with_retry(path, saved, moved_out)
        except OSError as exc:
            if not path.exists():  # the swap gave up half-way and the file could not go back under its name
                raise ChangedDuringWriteError(
                    f"{path.name} {what}, and putting its previous bytes back failed, so the file is not in its "
                    f"place now: its previous bytes are kept beside it as {saved.name} ({exc.strerror})"
                ) from exc
            raise ChangedDuringWriteError(
                f"{path.name} {what}, and putting its previous bytes back failed ({type(exc).__name__}); they are "
                f"kept beside the file as {saved.name}",
                left_in_file=round_ == 0,  # the first round failed: this change is still in the file
            ) from exc
        out = _hash_of(moved_out)
        if out is not None and out == at_path:
            _remove(moved_out)  # what came out is what was put in: nothing that went out is lost
            raise ChangedDuringWriteError(
                f"{path.name} {what}; it was left as it was before, and nothing of this change is in it"
                if round_ == 0 else f"{path.name} {what}; {now_in}, and nothing of this change is in it"
            )
        if out is None or at_path is None:
            raise ChangedDuringWriteError(  # what came out cannot be told apart from a newer save: it is kept
                f"{path.name} {what}; {now_in}, and what was in it a moment ago could not be checked, so it is "
                f"kept beside the file as {moved_out.name}"
            )
        at_path, saved = going_in, moved_out  # a newer save came in meanwhile: it goes back in next
    raise ChangedDuringWriteError(
        f"{path.name} kept being saved by another program while it was written; its latest save is kept beside "
        f"the file as {saved.name}"
    )

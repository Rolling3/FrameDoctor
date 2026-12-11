"""Use cases: apply approved tweaks, and check after a game launch that they stayed.

Order of every write:
1. the tweaks are checked against the profile (range, menu-producible, writable);
2. no game, anti-cheat or launcher process may be running (checked before
   planning and again right before each write);
3. the file must still hold the planned values, be writable, and not sit in a
   folder Controlled Folder Access protects;
4. the change is logged (state pending) with the old and new values and the
   original file's SHA-256; no copy of the file is kept;
5. the file is re-read: if it changed meanwhile, nothing is written;
6. the new bytes replace the file in one swap that is checked again at the
   swap itself: a save another program made after step 5 is put back and
   nothing is written;
7. the file is read back; if it does not match, the original is put back,
   again only over what is known to be in the file; if it matches, the log
   marks the change applied.
If a later file fails, or anything fails or is interrupted after a write and
before its record says applied, the files of the same run are put back from the
bytes this run holds in memory, only while they still hold exactly what this
run wrote.
Verify reads the files again and says, value by value, whether the applied
values are still there.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath

from framedoctor.application.errors import (
    ApplyVerificationError,
    ChangedDuringWriteError,
    FrameDoctorError,
    GameRunningError,
    NothingRecordedError,
    StaleFileError,
    WriteBlockedError,
)
from framedoctor.application.apply_ports import (
    ApplyResult,
    MAX_SETTINGS_BYTES,
    ApplyServices,
    ChangeRecord,
    KeyLocation,
    Location,
    VerifyCheck,
    VerifyResult,
    sha256,
)
from framedoctor.domain.profiles import (
    ACCOUNT_FORMS,
    STEAM_ID64,
    GameProfile,
    ProfileFile,
    account_placeholder,
    lookup_value,
    same_value,
    with_account,
)
from framedoctor.domain.tweaks import Tweak, check_tweaks

__all__ = [
    "ApplyResult",
    "ApplyServices",
    "ApplyVerificationError",
    "ChangeRecord",
    "GameRunningError",
    "StaleFileError",
    "VerifyResult",
    "WriteBlockedError",
    "apply_tweaks",
    "recorded_changes",
    "verify_latest",
]


FAILED_RESTORE = "write_mismatch_restore_failed"


def _require_closed(profile: GameProfile, services: ApplyServices) -> None:
    running = services.processes.running(profile.process_names + profile.launcher_process_names)
    if running:
        raise GameRunningError(
            f"close {', '.join(sorted(set(running)))} first; nothing is written while the game, its "
            "anti-cheat, its launcher or another game using the same settings file is running"
        )


def _is_closed(profile: GameProfile, services: ApplyServices) -> bool:
    try:
        _require_closed(profile, services)
    except (GameRunningError, OSError):  # a failed process check is not known to be closed
        return False
    return True


def _profile_file(profile: GameProfile, file_id: str) -> ProfileFile:
    for f in profile.files:
        if f.file_id == file_id and f.writable:
            return f
    raise WriteBlockedError(f"{file_id} is never written by FrameDoctor")


def _account_of(pf: ProfileFile, path: Location) -> str:
    """The account in the path of a per-account file (a SteamID64 in its name, or the profile folder
    it sits in), or "" for other files."""
    assert pf.relative is not None
    placeholder = account_placeholder(pf.relative)
    if placeholder is None:
        return ""
    parts = PureWindowsPath(pf.relative).parts
    index = next(i for i, part in enumerate(parts) if placeholder in part)
    from_end = len(parts) - index
    if not isinstance(path, Path):  # a key's name holds no account
        raise WriteBlockedError(f"{pf.description} has an unexpected name")
    actual = path.parts[-from_end] if len(path.parts) >= from_end else ""
    prefix, _, suffix = parts[index].partition(placeholder)
    account = actual[len(prefix): len(actual) - len(suffix)] if len(actual) > len(prefix) + len(suffix) else ""
    if not (actual.startswith(prefix) and actual.endswith(suffix) and ACCOUNT_FORMS[placeholder].fullmatch(account)):
        raise WriteBlockedError(f"{pf.description} has an unexpected name")
    return account


def _record_relative(pf: ProfileFile, record: ChangeRecord) -> str | None:
    """Where a record's file is: for a per-account file, the account the apply wrote,
    never the one signed in now; None when the record does not name one."""
    assert pf.relative is not None
    # The file a profile names can move (a game found on this PC may start writing another platform's
    # file); a record only ever reaches the file it was made for.
    if record.base != pf.base or PureWindowsPath(record.relative) != PureWindowsPath(pf.relative):
        return None
    if account_placeholder(pf.relative) is None:
        return pf.relative
    return with_account(pf.relative, record.account)


def _record_path(services: ApplyServices, pf: ProfileFile, record: ChangeRecord) -> Location | None:
    assert pf.base is not None
    relative = _record_relative(pf, record)
    return None if relative is None else services.files.resolve(pf.base, relative)


def _not_found(pf: ProfileFile, record: ChangeRecord | None = None) -> WriteBlockedError:
    if record is not None and (record.base != pf.base
                               or PureWindowsPath(record.relative) != PureWindowsPath(pf.relative or "")):
        return WriteBlockedError(
            f"the change {record.change_id} was made to {record.relative}, but the game now uses "
            f"{pf.relative}; FrameDoctor cannot check it in either file"
        )
    if record is not None and pf.relative is not None and account_placeholder(pf.relative) is not None:
        store = "Steam account" if STEAM_ID64 in pf.relative else "account"
        return WriteBlockedError(
            f"{pf.description} of the {store} the change was made for was not found; "
            "the files of other accounts are not checked instead"
        )
    return WriteBlockedError(f"{pf.description} was not found")


def _writable_path(services: ApplyServices, pf: ProfileFile) -> Location:
    assert pf.base is not None and pf.relative is not None
    path = services.files.resolve(pf.base, pf.relative)
    if path is None:
        raise _not_found(pf)
    reason = services.guard.blocked_reason(path)
    if reason:
        raise WriteBlockedError(
            f"{reason}. FrameDoctor does not change security settings; allowing it is your decision"
        )
    if services.files.is_read_only(path):
        if isinstance(path, KeyLocation):
            raise WriteBlockedError(f"{pf.description} cannot be changed by this Windows user")
        raise WriteBlockedError(f"{pf.description} is marked read-only; FrameDoctor leaves that choice alone")
    return path


@dataclass(slots=True)
class _Plan:
    pf: ProfileFile
    path: Location
    original: bytes
    new: bytes
    tweaks: list[Tweak]
    account: str = ""


def _plan(profile: GameProfile, tweaks: Sequence[Tweak], services: ApplyServices) -> list[_Plan]:
    plans: list[_Plan] = []
    for file_id in dict.fromkeys(t.file_id for t in tweaks):
        pf = _profile_file(profile, file_id)
        path = _writable_path(services, pf)
        account = _account_of(pf, path)
        original = services.files.read(path)
        file_tweaks = [t for t in tweaks if t.file_id == file_id]
        try:
            values = services.editor.read_values(original, pf.format)
            for tweak in file_tweaks:
                current = lookup_value(values, tweak.key)
                if tweak.added and current is not None:
                    raise StaleFileError(f"{tweak.key} is now in the file ({current!r}); scan again before applying")
                if not tweak.added and (current is None or not same_value(current, tweak.expected)):
                    raise StaleFileError(
                        f"{tweak.key} is now {current!r}, not {tweak.expected!r}; scan again before applying"
                    )
            new = _edited(services, pf, original, file_tweaks)
            if len(new) > MAX_SETTINGS_BYTES:  # it could not be read back, so it is not written
                raise StaleFileError(
                    f"{pf.description} would be larger than a settings file can be; nothing was written")
        except ValueError as exc:  # EditError and friends: the file cannot be edited safely
            if isinstance(exc, StaleFileError):
                raise
            raise StaleFileError(f"{pf.description} cannot be edited safely: {exc}") from exc
        plans.append(_Plan(pf, path, original, new, file_tweaks, account))
    return plans


def _edited(services: ApplyServices, pf: ProfileFile, original: bytes, tweaks: Sequence[Tweak]) -> bytes:
    """The bytes an apply of ``tweaks`` writes: values replaced in place, missing keys added."""
    return services.editor.edit(
        original, pf.format, {t.key: t.value for t in tweaks}, added=[t.key for t in tweaks if t.added]
    )


def _restore(services: ApplyServices, path: Location, original: bytes, expected: frozenset[str] | None) -> bool:
    """Put ``original`` back over a file that holds one of ``expected`` (None: whatever it holds).

    True when it reads back byte-identical, False when it could not be written or read back. A file that holds
    something else at the moment of the swap is left alone: ChangedDuringWriteError goes to the caller."""
    try:
        services.files.write_atomic(path, original, expected)
        return services.files.read(path) == original
    except OSError:
        return False


def apply_tweaks(profile: GameProfile, tweaks: Sequence[Tweak], services: ApplyServices) -> ApplyResult:
    check_tweaks(profile, tweaks)
    # Planned and written under the lock: a second window then plans against the file the first one wrote.
    with services.changes.exclusive(profile.game_id):
        return _apply(profile, tweaks, services)


def _apply(profile: GameProfile, tweaks: Sequence[Tweak], services: ApplyServices) -> ApplyResult:
    _require_closed(profile, services)
    plans = _plan(profile, tweaks, services)
    stamp = services.clock.now().isoformat(timespec="seconds")
    done: list[tuple[_Plan, ChangeRecord]] = []
    try:
        for plan in plans:
            record = services.changes.create(
                ChangeRecord(
                    change_id="",
                    game_id=profile.game_id,
                    file_id=plan.pf.file_id,
                    base=plan.pf.base or "",
                    relative=plan.pf.relative or "",
                    original_sha256=sha256(plan.original),
                    tweaks=tuple(plan.tweaks),
                    created_at=stamp,
                    state="pending",
                    account=plan.account,
                )
            )
            done.append((plan, record))
            done[-1] = (plan, _write_one(profile, plan, record, services, done))
    except BaseException as exc:
        left = _undo(profile, services, done)
        if left and isinstance(exc, Exception):
            # No copy of the file exists to put back later: the error says where the change may still be.
            advice = "check these settings in the game's menu"
            if advice in str(exc):  # a failed restore already said so
                note = f"{exc}; {', '.join(left)} may still hold this change"
            else:
                note = f"{exc}; {', '.join(left)} may still hold this change: {advice}"
            if isinstance(exc, FrameDoctorError):
                raise type(exc)(note, detail=exc.detail) from exc
            raise WriteBlockedError(note, detail=str(exc)) from exc
        raise
    return ApplyResult(records=tuple(record for _, record in done))


def _undo(profile: GameProfile, services: ApplyServices, done: list[tuple[_Plan, ChangeRecord]]) -> list[str]:
    """Put back the files this run changed, newest first, from the bytes this run holds in memory; return
    the files that may still hold this run's bytes because they could not be read or put back.

    Only a file that still holds exactly what this run wrote is put back:
    anything newer is kept. Nothing is put back while the game, its anti-cheat or its launcher runs: the file
    is named as one that may still hold the change. A record still in state pending had its write
    interrupted somewhere after it was logged (the write itself, the read-back,
    or marking the record applied), so its file is put back if the new bytes
    landed.
    """
    left: list[str] = []
    for plan, record in reversed(done):
        if record.state == "pending":
            written = sha256(plan.new)
            if written == record.original_sha256:
                continue  # nothing of this run is in the file
            current = _current_hash(services, plan.path)
            if current is None:
                left.append(plan.pf.description)
                continue  # unreadable just now: the new bytes may be there, and the error names the file
            if current != written:
                continue  # nothing of this run is in the file
            applied = replace(record, applied_sha256=written)
        elif record.state == "applied":
            applied = record
            current = _current_hash(services, plan.path)
            if current is None:
                left.append(plan.pf.description)
                continue  # unreadable just now: the record still says applied, and the error names the file
            if current != record.applied_sha256:
                _note(services, replace(record, state="changed_after_partial_failure"))
                continue
        else:
            continue
        if not _is_closed(profile, services):  # the game started since the write: no game file is written now
            left.append(plan.pf.description)
            _note(services, replace(applied, state="applied"))
            continue
        try:
            restored = _restore(services, plan.path, plan.original, frozenset({sha256(plan.new)}))
        except ChangedDuringWriteError as exc:  # another program saved it just now: its save is kept
            state = "restored_after_partial_failure" if exc.left_in_file else "changed_after_partial_failure"
            _note(services, replace(applied, state=state, note=str(exc)))
            continue
        if restored:
            _note(services, replace(applied, state="restored_after_partial_failure"))
        else:  # still holds this run's bytes: the record says applied, and the error names the file
            left.append(plan.pf.description)
            _note(services, replace(applied, state="applied"))
    return left


def _note(services: ApplyServices, record: ChangeRecord) -> None:
    """Record the outcome of an undo; a failure here must not stop the undo of the other files."""
    try:
        services.changes.update(record)
    except OSError:
        pass


def _current_hash(services: ApplyServices, path: Location) -> str | None:
    try:
        return sha256(services.files.read(path))
    except OSError:
        return None


def _describe(exc: OSError) -> str:
    """The OS error without the file name: records and messages never hold a path."""
    reason = exc.strerror or type(exc).__name__
    code = f" (Windows error {exc.winerror})" if getattr(exc, "winerror", None) else ""
    return f"{type(exc).__name__}: {reason}{code}"


def _settle(services: ApplyServices, done: list[tuple[_Plan, ChangeRecord]], plan: _Plan,
            record: ChangeRecord) -> None:
    """Log the outcome of the write in progress (the last entry of ``done``) and keep the entry in step with
    the log, so the undo never treats a record the log says was aborted or put back as still pending."""
    done[-1] = (plan, record)
    services.changes.update(record)


def _write_one(profile: GameProfile, plan: _Plan, record: ChangeRecord, services: ApplyServices,
               done: list[tuple[_Plan, ChangeRecord]]) -> ChangeRecord:
    try:
        _require_closed(profile, services)  # again right before the write: the game may have started meanwhile
    except GameRunningError:
        _settle(services, done, plan, replace(record, state="aborted_game_running"))
        raise
    except OSError as exc:  # the check itself failed: not known to be closed, so nothing is written
        _settle(services, done, plan, replace(record, state="aborted_write_failed", note=_describe(exc)))
        raise
    try:
        held = sha256(services.files.read(plan.path))
    except OSError as exc:  # nothing was written yet: the log must not keep a change that never happened
        _settle(services, done, plan, replace(record, state="aborted_write_failed", note=_describe(exc)))
        raise
    if held != record.original_sha256:
        _settle(services, done, plan, replace(record, state="aborted_file_changed"))
        raise StaleFileError(f"{plan.pf.description} changed while the change was prepared; nothing was written")
    try:
        # Judged again at the swap itself: a save another program makes after the check above is not written over.
        services.files.write_atomic(plan.path, plan.new, frozenset({record.original_sha256}))
    except ChangedDuringWriteError as exc:
        if not exc.left_in_file:  # else the change is in the file: the record stays pending, so it is undone
            _settle(services, done, plan, replace(record, state="aborted_file_changed"))
        raise StaleFileError(f"{plan.pf.description} changed while the change was written; {exc}") from exc
    except OSError as exc:
        reason = _describe(exc)
        _settle(services, done, plan, replace(record, state="aborted_write_failed", note=reason))
        if isinstance(plan.path, KeyLocation):
            raise WriteBlockedError(f"could not write {plan.pf.description}: {reason}; nothing of this change is "
                                    "in it") from exc
        raise WriteBlockedError(
            f"could not write {plan.pf.description}: {reason}. If Controlled Folder Access is on, Windows blocks "
            "unknown programs from protected folders"
        ) from exc
    try:
        written: bytes | None = services.files.read(plan.path)
        problem = "did not read back as written"
    except OSError as exc:
        written, problem = None, f"could not be read back ({_describe(exc)})"
    if written != plan.new:
        # Put back over this change's bytes or over what was just read back; anything else that lands before the
        # swap is kept. A save made between the write and the read-back cannot be told from a write the disk
        # changed, and is treated as the latter: the original goes back over it.
        known = {sha256(plan.new)} | ({sha256(written)} if written is not None else set())
        try:
            # Not while the game runs: it then counts as not put back, and the message says so.
            restored = _is_closed(profile, services) and _restore(
                services, plan.path, plan.original, frozenset(known))
        except ChangedDuringWriteError as exc:
            state = "restored_after_failed_write" if exc.left_in_file else "changed_after_failed_write"
            _settle(services, done, plan, replace(record, state=state))
            raise ApplyVerificationError(
                f"{plan.pf.description} {problem}, and another program saved it right after; {exc}"
            ) from exc
        if restored:
            _settle(services, done, plan, replace(record, state="restored_after_failed_write"))
        else:
            # The hash of what is in the file now lets Verify tell a rewrite from this change.
            now_in_file = _current_hash(services, plan.path)
            # Kept pending in memory: if the run goes on to fail, the undo tries once more to put it back.
            services.changes.update(replace(record, state=FAILED_RESTORE, applied_sha256=now_in_file))
        failed = "putting the original back FAILED; check these settings in the game's menu"
        raise ApplyVerificationError(
            f"{plan.pf.description} {problem}; " + ("the original was put back" if restored else failed)
        )
    applied = replace(record, state="applied", applied_sha256=sha256(written))
    _settle(services, done, plan, applied)
    return applied


def _holds_new_values(services: ApplyServices, pf: ProfileFile, record: ChangeRecord) -> bool:
    """The file of ``record`` reads every key of the change as its new value and is not the original bytes."""
    path = _record_path(services, pf, record)
    if path is None:
        return False
    try:
        raw = services.files.read(path)
        if sha256(raw) == record.original_sha256:
            return False
        values = services.editor.read_values(raw, pf.format)
    except (OSError, ValueError):
        return False
    return all((current := lookup_value(values, t.key)) is not None and same_value(current, t.value)
               for t in record.tweaks)


def _latest_changed(profile: GameProfile, services: ApplyServices) -> list[tuple[ChangeRecord, frozenset[str]]]:
    """Per file, the newest change that is in effect, with the hashes the file can have since the apply.

    A record in state applied says so itself. A newer record still in state
    pending (the process stopped between the write and marking it applied)
    counts instead while the file holds every key of it as its new value; it
    has no hash to compare, so the file counts as unchanged since. Records for
    files the profile never writes cannot come from an apply and are passed
    over, so one such record cannot hide the others.
    """
    writable = {f.file_id: f for f in profile.files if f.writable}
    records = [r for r in services.changes.records(profile.game_id) if r.file_id in writable]  # newest first
    found: dict[str, tuple[int, ChangeRecord, frozenset[str]]] = {}
    for index, record in enumerate(records):
        if record.file_id in found:
            continue
        if record.state == "applied":
            found[record.file_id] = (index, record,
                                     frozenset({record.applied_sha256} if record.applied_sha256 else ()))
        elif record.state == "pending" and _holds_new_values(services, writable[record.file_id], record):
            found[record.file_id] = (index, record, frozenset())
    # A later apply plans only the settings that differed, so it can hold just a few keys of an earlier one:
    # each key stays tracked through the newest applied record of the same file that names it.
    merged: list[tuple[ChangeRecord, frozenset[str]]] = []
    for index, newest, hashes in found.values():
        seen = {t.key.lower() for t in newest.tweaks}
        tweaks = list(newest.tweaks)
        for older in records[index + 1:]:
            if older.file_id != newest.file_id or older.state != "applied":
                continue
            if (older.base, older.relative, older.account) != (newest.base, newest.relative, newest.account):
                continue
            for t in older.tweaks:
                if t.key.lower() not in seen:
                    seen.add(t.key.lower())
                    tweaks.append(t)
        merged.append((replace(newest, tweaks=tuple(tweaks)) if len(tweaks) != len(newest.tweaks) else newest, hashes))
    return merged


def verify_latest(profile: GameProfile, services: ApplyServices) -> VerifyResult:
    """After the game ran: are the applied values still in the file?"""
    found = _latest_changed(profile, services)
    if not found:
        raise NothingRecordedError(f"no change is recorded for {profile.name}")
    checks: list[VerifyCheck] = []
    changed = False
    for record, hashes in found:
        pf = _profile_file(profile, record.file_id)
        path = _record_path(services, pf, record)
        if path is None:
            raise _not_found(pf, record)
        raw = services.files.read(path)
        changed = changed or (bool(hashes) and sha256(raw) not in hashes)
        values = services.editor.read_values(raw, pf.format)
        absent = {(r.file, r.key.lower()): r.absent for r in profile.recommendations}
        for tweak in record.tweaks:
            current = lookup_value(values, tweak.key)
            default = absent.get((tweak.file_id, tweak.key.lower()))
            if current is None and tweak.added:
                status = "reverted"  # the game left the key out again: back to the value its absence means
            elif current is None and default is not None and same_value(default, tweak.value):
                status = "kept"  # the game leaves out a key that holds the value its absence means
            elif current is None and default is not None and same_value(default, tweak.expected):
                status = "reverted"  # left out again, so back to the old value its absence means
            elif current is None:
                status = "missing"
            elif same_value(current, tweak.value):
                status = "kept"
            elif same_value(current, tweak.expected):
                status = "reverted"
            else:
                status = "changed"
            checks.append(VerifyCheck(record.file_id, tweak.key, tweak.value, tweak.expected, current, status))
    return VerifyResult(checks=tuple(checks), file_changed_since_apply=changed, records=tuple(r for r, _ in found))


def recorded_changes(profile: GameProfile, services: ApplyServices) -> VerifyResult | None:
    """What Verify would show, or None when no change is recorded (the window's alert after a game update)."""
    try:
        return verify_latest(profile, services)
    except NothingRecordedError:
        return None

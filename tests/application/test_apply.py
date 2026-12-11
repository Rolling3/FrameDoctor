from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from framedoctor.application.apply import (
    ApplyServices,
    ApplyVerificationError,
    GameRunningError,
    StaleFileError,
    WriteBlockedError,
    apply_tweaks,
    recorded_changes,
    verify_latest,
)
from framedoctor.application.errors import NothingRecordedError
from framedoctor.domain.profiles import APEX
from framedoctor.domain.tweaks import Tweak
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.settings_files import KnownFolderFiles

VIDEO = (
    '"VideoConfig"\r\n{\r\n\t"setting.csm_coverage"\t\t"1"\r\n\t"setting.particle_cpu_level"\t\t"2"\r\n}\r\n\x00'
).encode("utf-8")
TWEAK = Tweak("videoconfig", "setting.csm_coverage", expected="1", value="0", menu_label="Sun Shadow Coverage: Low")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeProcesses:
    def __init__(self, running: list[str] | None = None) -> None:
        self.names = running or []

    def running(self, names: tuple[str, ...]) -> list[str]:
        wanted = {n.lower() for n in names}
        return [n for n in self.names if n.lower() in wanted]


class NoGuard:
    def blocked_reason(self, path: Path) -> str | None:
        return None


class Clock:
    def now(self) -> datetime:
        return datetime(2026, 1, 2, 3, 4, 5)


def setup(tmp_path: Path, **kw: object) -> tuple[ApplyServices, Path]:
    saved = tmp_path / "Saved Games"
    target = saved / "Respawn" / "Apex" / "local" / "videoconfig.txt"
    target.parent.mkdir(parents=True)
    target.write_bytes(VIDEO)
    files = KnownFolderFiles({"saved_games": saved})
    services = ApplyServices(
        files=files,
        editor=SettingsEditor(),
        changes=FileChangeLog(tmp_path / "data"),
        processes=kw.get("processes", FakeProcesses()),  # type: ignore[arg-type]
        guard=kw.get("guard", NoGuard()),  # type: ignore[arg-type]
        clock=Clock(),
    )
    return services, target


def test_nothing_is_written_while_the_game_or_launcher_runs(tmp_path: Path) -> None:
    services, target = setup(tmp_path, processes=FakeProcesses(["steam.exe"]))
    with pytest.raises(GameRunningError, match="steam.exe"):
        apply_tweaks(APEX, [TWEAK], services)
    assert target.read_bytes() == VIDEO
    assert services.changes.records(APEX.game_id) == []


def test_a_file_changed_since_the_scan_is_not_touched(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    stale = replace(TWEAK, expected="2")
    with pytest.raises(StaleFileError):
        apply_tweaks(APEX, [stale], services)
    assert target.read_bytes() == VIDEO


def test_a_protected_folder_is_reported_not_forced(tmp_path: Path) -> None:
    class CfaGuard:
        def blocked_reason(self, path: Path) -> str | None:
            return "Controlled Folder Access protects this folder"

    services, target = setup(tmp_path, guard=CfaGuard())
    with pytest.raises(WriteBlockedError, match="Controlled Folder Access"):
        apply_tweaks(APEX, [TWEAK], services)
    assert target.read_bytes() == VIDEO


def test_a_read_only_file_is_respected(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    target.chmod(0o444)
    try:
        with pytest.raises(WriteBlockedError, match="read-only"):
            apply_tweaks(APEX, [TWEAK], services)
        assert target.read_bytes() == VIDEO
    finally:
        target.chmod(0o666)


def test_out_of_range_value_is_refused_before_anything_happens(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    with pytest.raises(ValueError):
        apply_tweaks(APEX, [replace(TWEAK, value="7")], services)
    assert services.changes.records(APEX.game_id) == []


def test_a_write_that_does_not_read_back_is_undone(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class LyingFiles(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            super().write_atomic(path, data.replace(b'"0"', b'"9"') if data != VIDEO else data, expected)

    lying = replace(services, files=LyingFiles({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(ApplyVerificationError):
        apply_tweaks(APEX, [TWEAK], lying)
    assert target.read_bytes() == VIDEO  # the original was put back
    assert services.changes.records(APEX.game_id)[0].state == "restored_after_failed_write"


def test_verify_after_launch_reports_kept_and_reverted_values(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    kept = verify_latest(APEX, services)
    assert [(c.key, c.status) for c in kept.checks] == [("setting.csm_coverage", "kept")]
    target.write_bytes(VIDEO)  # the game rewrote the file with the old value
    reverted = verify_latest(APEX, services)
    assert [(c.key, c.status) for c in reverted.checks] == [("setting.csm_coverage", "reverted")]
    assert reverted.file_changed_since_apply


def test_a_file_that_changes_between_plan_and_write_is_left_alone(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class ChangesUnderneath(KnownFolderFiles):
        reads = 0

        def read(self, path: Path) -> bytes:
            ChangesUnderneath.reads += 1
            if ChangesUnderneath.reads == 2:  # the game saved its settings just now
                path.write_bytes(VIDEO.replace(b'"2"', b'"1"'))
            return super().read(path)

    moving = replace(services, files=ChangesUnderneath({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(StaleFileError, match="changed while"):
        apply_tweaks(APEX, [TWEAK], moving)
    assert target.read_bytes() == VIDEO.replace(b'"2"', b'"1"')  # the game's version is kept
    assert services.changes.records(APEX.game_id)[0].state == "aborted_file_changed"


CFG = b"gfx_nvnUseLowLatency \"0\"\r\nbind \"F1\" \"x\"\r\n"
CFG_TWEAK = Tweak("settings_cfg", "gfx_nvnUseLowLatency", expected="0", value="1", menu_label="NVIDIA Reflex: Enabled")


def test_a_game_started_after_planning_stops_the_write(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class StartsLater(FakeProcesses):
        calls = 0

        def running(self, names: tuple[str, ...]) -> list[str]:
            StartsLater.calls += 1
            return ["r5apex_dx12.exe"] if StartsLater.calls > 1 else []

    late = replace(services, processes=StartsLater())
    with pytest.raises(GameRunningError):
        apply_tweaks(APEX, [TWEAK], late)
    assert target.read_bytes() == VIDEO


def test_undo_after_a_partial_failure_keeps_a_file_that_changed_meanwhile(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)
    changed_by_game = VIDEO.replace(b'"2"', b'"1"')

    class SecondWriteFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if path.name == "settings.cfg":
                video.write_bytes(changed_by_game)  # someone saved the first file in between
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    failing = replace(services, files=SecondWriteFails({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError):
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert video.read_bytes() == changed_by_game  # not overwritten with the old bytes
    states = {r.file_id: r.state for r in services.changes.records(APEX.game_id)}
    assert states == {"videoconfig": "changed_after_partial_failure", "settings_cfg": "aborted_write_failed"}


def test_undo_after_a_partial_failure_restores_an_unchanged_file(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class SecondWriteFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if path.name == "settings.cfg" and data != CFG:
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    failing = replace(services, files=SecondWriteFails({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError):
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert video.read_bytes() == VIDEO and cfg.read_bytes() == CFG
    states = {r.file_id: r.state for r in services.changes.records(APEX.game_id)}
    assert states == {"videoconfig": "restored_after_partial_failure", "settings_cfg": "aborted_write_failed"}


class FailsOnce(FileChangeLog):
    """A record update that fails once, for the given state."""

    def __init__(self, root: Path, state: str, error: BaseException) -> None:
        super().__init__(root)
        self.state, self.error = state, error

    def update(self, record) -> None:  # type: ignore[no-untyped-def]
        if record.state == self.state and self.error is not None:
            error, self.error = self.error, None
            raise error
        super().update(record)


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError(28, "No space left on device")])
def test_a_failure_after_the_write_puts_the_original_back(tmp_path: Path, error: BaseException) -> None:
    # Marking the record applied failed, so Verify would never see this file: undo the write now.
    services, target = setup(tmp_path)
    failing = replace(services, changes=FailsOnce(tmp_path / "data", "applied", error))
    with pytest.raises(type(error)):
        apply_tweaks(APEX, [TWEAK], failing)
    assert target.read_bytes() == VIDEO
    assert [r.state for r in services.changes.records(APEX.game_id)] == ["restored_after_partial_failure"]


def test_a_read_back_that_fails_puts_the_original_back(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class ReadBackFails(KnownFolderFiles):
        reads = 0

        def read(self, path: Path) -> bytes:
            ReadBackFails.reads += 1
            if ReadBackFails.reads == 3:  # plan, re-check before the write, read-back
                raise PermissionError(32, "The process cannot access the file", str(path))
            return super().read(path)

    failing = replace(services, files=ReadBackFails({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(ApplyVerificationError, match="original was put back"):
        apply_tweaks(APEX, [TWEAK], failing)
    assert target.read_bytes() == VIDEO
    assert services.changes.records(APEX.game_id)[0].state == "restored_after_failed_write"


def test_verify_ignores_a_write_that_never_completed(tmp_path: Path) -> None:
    from framedoctor.application.errors import NothingRecordedError

    services, target = setup(tmp_path)

    class GarbageFiles(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            super().write_atomic(path, data + b"garbage", expected)

    with pytest.raises(ApplyVerificationError):
        apply_tweaks(APEX, [TWEAK], replace(services, files=GarbageFiles({"saved_games": tmp_path / "Saved Games"})))
    with pytest.raises(NothingRecordedError):
        verify_latest(APEX, services)


class Disk:
    """A disk that fills up right after the settings file was written, until emptied."""

    full = False


class FullChanges(FileChangeLog):
    def update(self, record) -> None:  # type: ignore[no-untyped-def]
        if Disk.full:
            raise OSError(28, "No space left on device")
        super().update(record)


class FillsAfterTheFirstWrite(KnownFolderFiles):
    def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
        if Disk.full:
            raise OSError(28, "No space left on device")
        super().write_atomic(path, data, expected)
        Disk.full = True


def apply_until_the_disk_fills(tmp_path: Path) -> tuple[ApplyServices, Path]:
    services, target = setup(tmp_path)
    Disk.full = False
    failing = replace(services, changes=FullChanges(tmp_path / "data"),
                      files=FillsAfterTheFirstWrite({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError, match="may still hold this change") as caught:
        apply_tweaks(APEX, [TWEAK], failing)
    assert isinstance(caught.value.__cause__, OSError)
    Disk.full = False
    assert target.read_bytes() != VIDEO  # the new bytes stayed and the record could not be updated
    assert services.changes.records(APEX.game_id)[0].state == "pending"
    return services, target


def test_verify_sees_a_change_whose_record_was_left_pending(tmp_path: Path) -> None:
    services, _ = apply_until_the_disk_fills(tmp_path)
    assert [(c.key, c.status) for c in verify_latest(APEX, services).checks] == [("setting.csm_coverage", "kept")]


EFFECTS = Tweak("videoconfig", "setting.particle_cpu_level", expected="2", value="0", menu_label="Effects Detail: Low")


def test_two_windows_applying_the_same_change_at_once_change_the_file_once(tmp_path: Path) -> None:
    """Both plans read the original, and both reach the write together, unless the lock keeps them apart."""
    import threading

    from framedoctor.application.errors import FrameDoctorError

    services, target = setup(tmp_path)
    planned, writing = threading.Barrier(2, timeout=1), threading.Barrier(2, timeout=1)
    seen = threading.local()

    def meet(barrier: threading.Barrier) -> None:
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass  # the other window is held back by the lock

    class TogetherFiles(KnownFolderFiles):
        def read(self, path: Path) -> bytes:
            data = super().read(path)
            if not getattr(seen, "planned", False):
                seen.planned = True
                meet(planned)
            return data

        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            meet(writing)
            super().write_atomic(path, data, expected)

    together = replace(services, files=TogetherFiles({"saved_games": tmp_path / "Saved Games"}))
    results: list[object] = []

    def window() -> None:
        try:
            results.append(apply_tweaks(APEX, [TWEAK], together))
        except FrameDoctorError as exc:
            results.append(exc)

    threads = [threading.Thread(target=window) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(type(r).__name__ for r in results) == ["ApplyResult", "StaleFileError"]
    assert [r.state for r in services.changes.records(APEX.game_id)].count("applied") == 1
    assert target.read_bytes() == VIDEO.replace(b'"1"', b'"0"', 1)


SAVED_BY_GAME = VIDEO.replace(b'"2"', b'"1"')  # another program (the game, a sync client) saves the file


def saving_right_before_the_swap(tmp_path: Path, when: Callable[[Path, bytes], bool]) -> KnownFolderFiles:
    """Files whose swap is preceded by another program's save, after every check FrameDoctor makes itself."""

    class SavesFirst(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, *rest: Any) -> None:
            if when(path, data):
                path.write_bytes(SAVED_BY_GAME)
            super().write_atomic(path, data, *rest)

    return SavesFirst({"saved_games": tmp_path / "Saved Games"})


def test_a_save_made_right_before_the_swap_is_kept_and_nothing_is_written(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    racing = replace(services, files=saving_right_before_the_swap(tmp_path, lambda path, data: True))
    with pytest.raises(StaleFileError):
        apply_tweaks(APEX, [TWEAK], racing)
    assert target.read_bytes() == SAVED_BY_GAME
    assert [r.state for r in services.changes.records(APEX.game_id)] == ["aborted_file_changed"]
    with pytest.raises(NothingRecordedError):
        verify_latest(APEX, services)


def test_undo_after_a_partial_failure_keeps_a_save_made_right_before_its_swap(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class SecondWriteFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, *rest: Any) -> None:
            if path.name == "settings.cfg":
                raise PermissionError(13, "Access is denied", str(path))
            if data == VIDEO:  # the undo of the first file: the game saves it a moment before the swap
                path.write_bytes(SAVED_BY_GAME)
            super().write_atomic(path, data, *rest)

    failing = replace(services, files=SecondWriteFails({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError):
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert video.read_bytes() == SAVED_BY_GAME
    records = {r.file_id: r for r in services.changes.records(APEX.game_id)}
    assert {k: r.state for k, r in records.items()} == {"videoconfig": "changed_after_partial_failure",
                                                        "settings_cfg": "aborted_write_failed"}
    assert "videoconfig.txt" in records["videoconfig"].note and "\\" not in records["videoconfig"].note


def test_a_save_that_cannot_be_put_back_is_kept_beside_the_file_and_named(tmp_path: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The game saves right before the swap and then holds the file while it is put back: its save is kept
    beside the file, the run is undone, and the message says where the save is."""
    from framedoctor.infrastructure import checked_replace

    monkeypatch.setattr(checked_replace, "SWAP_BACKOFF_S", 0.001)
    services, target = setup(tmp_path)
    real, calls = checked_replace.swap, [0]

    def held_while_put_back(replaced: Path, replacement: Path, backup: Path) -> None:
        calls[0] += 1
        if calls[0] == 1:
            replaced.write_bytes(SAVED_BY_GAME)
        elif calls[0] <= 1 + checked_replace.SWAP_ATTEMPTS:
            raise PermissionError(None, "held", None, checked_replace.ERROR_SHARING_VIOLATION)
        real(replaced, replacement, backup)

    monkeypatch.setattr(checked_replace, "swap", held_while_put_back)
    with pytest.raises(StaleFileError, match="kept beside the file as") as caught:
        apply_tweaks(APEX, [TWEAK], services)
    kept = [p for p in target.parent.iterdir() if p != target]
    assert [p.read_bytes() for p in kept] == [SAVED_BY_GAME] and kept[0].name in str(caught.value)
    assert target.read_bytes() == VIDEO  # the run was undone: the change is not left in the file
    assert [r.state for r in services.changes.records(APEX.game_id)] == ["restored_after_partial_failure"]


def test_the_restore_after_a_bad_read_back_keeps_a_save_made_right_before_its_swap(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class LyingThenSaved(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, *rest: Any) -> None:
            if data == VIDEO:  # putting the original back: the game saves a moment before the swap
                path.write_bytes(SAVED_BY_GAME)
                super().write_atomic(path, data, *rest)
            else:
                super().write_atomic(path, data.replace(b'"0"', b'"9"'), *rest)  # lands other bytes

    lying = replace(services, files=LyingThenSaved({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(ApplyVerificationError, match="another program saved it"):
        apply_tweaks(APEX, [TWEAK], lying)
    assert target.read_bytes() == SAVED_BY_GAME
    assert services.changes.records(APEX.game_id)[0].state == "changed_after_failed_write"


def test_apply_writes_only_the_value_and_logs_the_change_without_a_copy(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    result = apply_tweaks(APEX, [TWEAK], services)
    assert target.read_bytes() == VIDEO.replace(b'"1"', b'"0"', 1)
    record = result.records[0]
    assert record.original_sha256 == sha(VIDEO)
    assert record.applied_sha256 == sha(target.read_bytes())
    assert record.state == "applied" and record.change_id == "20260102T030405-videoconfig"
    assert services.changes.records(APEX.game_id) == [record]
    files = sorted(p for p in (tmp_path / "data").rglob("*") if p.is_file())
    assert [p.name for p in files] == [".lock", record.change_id + ".json"]
    assert not any(b'"VideoConfig"' in p.read_bytes() for p in files)  # no copy of the settings file is kept


def test_change_records_hold_no_absolute_path(tmp_path: Path) -> None:
    services, _ = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "data").rglob("*.json"))
    assert str(tmp_path) not in text and str(tmp_path).replace("\\", "\\\\") not in text


def test_change_ids_work_with_time_zone_aware_clocks(tmp_path: Path) -> None:
    from datetime import timedelta, timezone

    class AwareClock:
        def now(self) -> datetime:
            return datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=3)))

    services, target = setup(tmp_path)
    aware = replace(services, clock=AwareClock())
    record = apply_tweaks(APEX, [TWEAK], aware).records[0]
    assert record.change_id.startswith("20260102T030405")
    assert [c.status for c in verify_latest(APEX, aware).checks] == ["kept"]


def test_a_failed_write_records_no_path_in_the_log(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class DeniedFiles(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            raise PermissionError(13, "Access is denied", str(path))

    denied = replace(services, files=DeniedFiles({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError):
        apply_tweaks(APEX, [TWEAK], denied)
    record = services.changes.records(APEX.game_id)[0]
    assert record.state == "aborted_write_failed"
    assert "Access is denied" in record.note
    assert str(target) not in record.note and "Saved Games" not in record.note


def test_a_write_whose_undo_also_failed_says_which_settings_to_check(tmp_path: Path) -> None:
    services, target = setup(tmp_path)

    class GarbageFiles(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            super().write_atomic(path, data + b"garbage", expected)

    garbage = replace(services, files=GarbageFiles({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(ApplyVerificationError) as caught:
        apply_tweaks(APEX, [TWEAK], garbage)
    assert str(caught.value).endswith("putting the original back FAILED; check these settings in the game's menu")
    assert "rollback" not in str(caught.value).lower()
    record = services.changes.records(APEX.game_id)[0]
    assert record.state == "write_mismatch_restore_failed" and record.applied_sha256 == sha(target.read_bytes())
    with pytest.raises(NothingRecordedError):  # a write that never completed is not a change to verify
        verify_latest(APEX, services)


def test_a_file_the_undo_could_not_put_back_is_named_and_stays_verifiable(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class BothFail(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if path.name == "settings.cfg" or data == VIDEO:  # the second write, then the undo of the first
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    failing = replace(services, files=BothFail({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError) as caught:
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    message = str(caught.value)
    assert message.endswith(f"; {APEX.files[0].description} may still hold this change: check these settings in "
                            "the game's menu")
    assert video.read_bytes() != VIDEO
    assert [(c.key, c.status) for c in verify_latest(APEX, services).checks] == [("setting.csm_coverage", "kept")]


def test_a_state_folder_error_with_a_failed_undo_still_names_the_file(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    video.with_name("settings.cfg").write_bytes(CFG)

    class UndoFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if data == VIDEO:  # the undo of the first file
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    class SecondCreateFails(FileChangeLog):
        calls = 0

        def create(self, record: Any) -> Any:
            type(self).calls += 1
            if type(self).calls == 2:
                raise OSError(28, "No space left on device")
            return super().create(record)

    failing = replace(services, files=UndoFails({"saved_games": tmp_path / "Saved Games"}),
                      changes=SecondCreateFails(tmp_path / "data"))
    with pytest.raises(WriteBlockedError) as caught:
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert str(caught.value).endswith(f"; {APEX.files[0].description} may still hold this change: check these "
                                      "settings in the game's menu")
    assert "No space left" in str(caught.value) and isinstance(caught.value.__cause__, OSError)


def test_undo_does_not_write_a_game_file_once_the_game_has_started(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class GameStartsAfterTheFirstWrite(FakeProcesses):
        def running(self, names: tuple[str, ...]) -> list[str]:
            if services.changes.records(APEX.game_id) and video.read_bytes() != VIDEO:
                self.names = ["r5apex.exe"]  # the player starts the game right after the first file was written
            return super().running(names)

    failing = replace(services, processes=GameStartsAfterTheFirstWrite())
    with pytest.raises(GameRunningError) as caught:
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert video.read_bytes() != VIDEO and cfg.read_bytes() == CFG  # nothing was written while the game ran
    assert f"; {APEX.files[0].description} may still hold this change" in str(caught.value)
    states = {r.file_id: r.state for r in services.changes.records(APEX.game_id)}
    assert states == {"videoconfig": "applied", "settings_cfg": "aborted_game_running"}


def test_a_failed_restore_does_not_repeat_the_advice_in_the_menu_note(tmp_path: Path) -> None:
    services, video = setup(tmp_path)

    class ReadBackFailsOnceAndNothingIsPutBack(KnownFolderFiles):
        reads = 0

        def read(self, path: Path) -> bytes:
            data = super().read(path)
            if data != VIDEO and type(self).reads == 0:
                type(self).reads += 1
                raise PermissionError(13, "locked", str(path))
            return data

        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if data == VIDEO:
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    failing = replace(services, files=ReadBackFailsOnceAndNothingIsPutBack({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(ApplyVerificationError) as caught:
        apply_tweaks(APEX, [TWEAK], failing)
    message = str(caught.value)
    assert "may still hold this change" in message
    assert message.count("check these settings in the game's menu") == 1


def test_a_failure_with_everything_put_back_adds_nothing_to_the_message(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class SecondWriteFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if path.name == "settings.cfg" and data != CFG:
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    failing = replace(services, files=SecondWriteFails({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(WriteBlockedError) as caught:
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert "may still hold" not in str(caught.value)


def put_record(tmp_path: Path, record: Any, **changes: Any) -> Any:
    """A record written into the change log by hand, as another program (or an interrupted run) could leave it."""
    import json
    from dataclasses import asdict

    made = replace(record, **changes)
    folder = tmp_path / "data" / "changes" / made.game_id
    (folder / f"{made.change_id}.json").write_text(json.dumps(asdict(made)), encoding="utf-8")
    return made


def test_a_record_for_a_file_the_profile_never_writes_does_not_block_verify(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    record = apply_tweaks(APEX, [TWEAK], services).records[0]
    put_record(tmp_path, record, change_id="20990101T000000-launch", file_id="launch_options",
               created_at="2099-01-01T00:00:00")
    assert [r.file_id for r in verify_latest(APEX, services).records] == ["videoconfig"]


def test_verify_keeps_following_the_keys_of_older_applied_changes_of_a_file(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    apply_tweaks(APEX, [EFFECTS], replace(services, clock=LaterClock()))
    result = verify_latest(APEX, services)
    assert [(c.key, c.status) for c in result.checks] == [
        ("setting.particle_cpu_level", "kept"), ("setting.csm_coverage", "kept")]
    assert not result.file_changed_since_apply
    # The game reverts only the key the newest change does not mention: it is still noticed.
    target.write_bytes(target.read_bytes().replace(b'"setting.csm_coverage"		"0"', b'"setting.csm_coverage"		"1"'))
    after = recorded_changes(APEX, services)
    assert after is not None
    assert {c.key: c.status for c in after.checks} == {
        "setting.particle_cpu_level": "kept", "setting.csm_coverage": "reverted"}


def test_a_newer_change_of_the_same_key_replaces_the_older_one(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    target.write_bytes(VIDEO)  # an update put the old value back
    apply_tweaks(APEX, [TWEAK], replace(services, clock=LaterClock()))
    result = verify_latest(APEX, services)
    assert [(c.key, c.applied, c.status) for c in result.checks] == [("setting.csm_coverage", "0", "kept")]


class LaterClock:
    def now(self) -> datetime:
        return datetime(2026, 1, 2, 3, 5, 5)



def test_a_newer_pending_record_counts_only_while_the_file_holds_its_new_values(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    first = apply_tweaks(APEX, [TWEAK], services).records[0]
    effects = Tweak("videoconfig", "setting.particle_cpu_level", expected="2", value="1", menu_label="Effects Detail")
    put_record(tmp_path, first, change_id="20990101T000000-videoconfig", created_at="2099-01-01T00:00:00",
               state="pending", applied_sha256=None, original_sha256=sha(target.read_bytes()), tweaks=(effects,))
    # The file still holds the old effects value: the pending attempt wrote nothing, the applied change decides.
    assert [c.key for c in verify_latest(APEX, services).checks] == ["setting.csm_coverage"]
    target.write_bytes(target.read_bytes().replace(b'"2"', b'"1"'))  # the new bytes did land
    result = verify_latest(APEX, services)
    assert [(c.key, c.status) for c in result.checks] == [
        ("setting.particle_cpu_level", "kept"), ("setting.csm_coverage", "kept")]
    assert not result.file_changed_since_apply  # a pending record has no hash to compare


def test_a_pending_record_over_the_original_bytes_is_not_a_change(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    first = apply_tweaks(APEX, [TWEAK], services).records[0]
    put_record(tmp_path, first, change_id="20990101T000000-videoconfig", created_at="2099-01-01T00:00:00",
               state="pending", applied_sha256=None, original_sha256=sha(target.read_bytes()))  # same tweak, same file
    assert [r.change_id for r in verify_latest(APEX, services).records] == [first.change_id]


def test_recorded_changes_is_none_when_nothing_is_recorded(tmp_path: Path) -> None:
    services, _ = setup(tmp_path)
    assert recorded_changes(APEX, services) is None


def test_recorded_changes_reports_values_the_game_put_back(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    kept = recorded_changes(APEX, services)
    assert kept is not None and [c.status for c in kept.checks] == ["kept"]
    target.write_bytes(VIDEO)  # an update reset the file to the old values
    back = recorded_changes(APEX, services)
    assert back is not None and [(c.key, c.status) for c in back.checks] == [("setting.csm_coverage", "reverted")]
    target.write_bytes(VIDEO.replace(b'\t"setting.csm_coverage"\t\t"1"\r\n', b""))  # the key is gone
    gone = recorded_changes(APEX, services)
    assert gone is not None and [c.status for c in gone.checks] == ["missing"]


def test_recorded_changes_only_answers_none_for_an_empty_log(tmp_path: Path) -> None:
    services, target = setup(tmp_path)
    apply_tweaks(APEX, [TWEAK], services)
    target.unlink()  # a missing file is an error the caller sees, not "nothing recorded"
    with pytest.raises(WriteBlockedError):
        recorded_changes(APEX, services)


class SnapshotFails(FakeProcesses):
    """The process snapshot answers the first checks, then fails (NtQuerySystemInformation can)."""

    def __init__(self, ok_calls: int) -> None:
        super().__init__()
        self.calls = 0
        self.ok_calls = ok_calls

    def running(self, names: tuple[str, ...]) -> list[str]:
        self.calls += 1
        if self.calls > self.ok_calls:
            raise OSError("the process snapshot failed")
        return super().running(names)


def test_undo_names_the_files_it_could_not_check_when_the_process_snapshot_fails(tmp_path: Path) -> None:
    services, video = setup(tmp_path)
    cfg = video.with_name("settings.cfg")
    cfg.write_bytes(CFG)

    class SecondWriteFails(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            if path.name == "settings.cfg":
                raise PermissionError(13, "Access is denied", str(path))
            super().write_atomic(path, data, expected)

    # Calls: the gate in _apply, then one before each write; the check inside the undo is the fourth.
    failing = replace(services, files=SecondWriteFails({"saved_games": tmp_path / "Saved Games"}),
                      processes=SnapshotFails(3))
    with pytest.raises(WriteBlockedError) as caught:
        apply_tweaks(APEX, [TWEAK, CFG_TWEAK], failing)
    assert f"; {APEX.files[0].description} may still hold this change" in str(caught.value)
    assert video.read_bytes() != VIDEO  # nothing was written once the check failed


def test_an_unreadable_file_after_a_failed_record_update_is_named_by_the_undo(tmp_path: Path) -> None:
    """The write landed, marking the record applied failed, and the undo cannot read the file either: the
    error is the only warning that the file may hold the change."""
    services, target = setup(tmp_path)
    Disk.full = False

    class UnreadableAfterTheWrite(KnownFolderFiles):
        def read(self, path: Path) -> bytes:
            if Disk.full:
                raise PermissionError(13, "Access is denied", str(path))
            return super().read(path)

    class FailsToMark(FullChanges):
        def update(self, record) -> None:  # type: ignore[no-untyped-def]
            if record.state == "applied":  # creating the record is fine; marking it applied is not
                Disk.full = True  # from here the file cannot be read and the log cannot be written
            super().update(record)

    failing = replace(services, changes=FailsToMark(tmp_path / "data"),
                      files=UnreadableAfterTheWrite({"saved_games": tmp_path / "Saved Games"}))
    try:
        with pytest.raises(WriteBlockedError) as caught:
            apply_tweaks(APEX, [TWEAK], failing)
    finally:
        Disk.full = False
    assert str(caught.value).endswith(f"; {APEX.files[0].description} may still hold this change: check these "
                                      "settings in the game's menu")
    assert services.changes.records(APEX.game_id)[0].state == "pending"
    assert target.read_bytes() != VIDEO


def test_undo_does_not_overwrite_a_save_identical_to_the_planned_bytes_that_stopped_the_write(
        tmp_path: Path) -> None:
    """The write was refused because another program saved the file; that save is kept even when it is
    byte-for-byte what this run planned to write (the same single change made in the game's menu)."""
    services, target = setup(tmp_path)
    planned = VIDEO.replace(b'"setting.csm_coverage"\t\t"1"', b'"setting.csm_coverage"\t\t"0"')

    class SavesBeforeTheWrite(KnownFolderFiles):
        reads = 0

        def read(self, path: Path) -> bytes:
            type(self).reads += 1
            if type(self).reads == 2:  # the re-read right before the write
                path.write_bytes(planned)
            return super().read(path)

    SavesBeforeTheWrite.reads = 0
    moving = replace(services, files=SavesBeforeTheWrite({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(StaleFileError):
        apply_tweaks(APEX, [TWEAK], moving)
    assert target.read_bytes() == planned
    assert [r.state for r in services.changes.records(APEX.game_id)] == ["aborted_file_changed"]


class FailsAtTheCheckBeforeTheWrite(FakeProcesses):
    """The gate before planning passes; the check right before the write fails."""

    calls = 0

    def running(self, names: tuple[str, ...]) -> list[str]:
        self.calls += 1
        if self.calls >= 2:
            raise OSError("the process snapshot failed")
        return []


class DeniedRereadBeforeTheWrite(KnownFolderFiles):
    reads = 0

    def read(self, path: Path) -> bytes:
        self.reads += 1
        if self.reads == 2:
            raise PermissionError(13, "Permission denied", str(path))
        return super().read(path)


@pytest.mark.parametrize("failure", ["process_check", "reread"])
def test_a_run_that_stopped_before_writing_leaves_no_change_for_verify(tmp_path: Path, failure: str) -> None:
    services, target = setup(tmp_path)
    if failure == "process_check":
        broken = replace(services, processes=FailsAtTheCheckBeforeTheWrite())
    else:
        broken = replace(services, files=DeniedRereadBeforeTheWrite({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(OSError):
        apply_tweaks(APEX, [TWEAK], broken)
    assert target.read_bytes() == VIDEO
    assert [r.state for r in services.changes.records(APEX.game_id)] == ["aborted_write_failed"]
    # later the player sets the same value in the game's menu: that is not a FrameDoctor change
    target.write_bytes(VIDEO.replace(b'"setting.csm_coverage"\t\t"1"', b'"setting.csm_coverage"\t\t"0"'))
    assert recorded_changes(APEX, services) is None


def test_new_bytes_over_the_size_limit_are_refused_before_the_file_is_touched(tmp_path: Path) -> None:
    from framedoctor.infrastructure.settings_files import MAX_SETTINGS_BYTES

    services, target = setup(tmp_path)
    writes: list[int] = []

    class Counting(KnownFolderFiles):
        def write_atomic(self, path: Path, data: bytes, expected: frozenset[str] | None) -> None:
            writes.append(len(data))
            super().write_atomic(path, data, expected)

    class Grows(SettingsEditor):  # an edit that takes the file past what can be read back
        def edit(self, original: bytes, fmt: Any, changes: Any, added: Any = ()) -> bytes:
            return super().edit(original, fmt, changes, added=added) + b" " * MAX_SETTINGS_BYTES

    big = replace(services, editor=Grows(), files=Counting({"saved_games": tmp_path / "Saved Games"}))
    with pytest.raises(StaleFileError):
        apply_tweaks(APEX, [TWEAK], big)
    assert writes == [] and target.read_bytes() == VIDEO
    assert services.changes.records(APEX.game_id) == []

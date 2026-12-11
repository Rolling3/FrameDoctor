"""Errors the use cases raise. Each carries a stable ``code`` so the
presentation layer can explain it in the user's language."""

from __future__ import annotations


class FrameDoctorError(RuntimeError):
    code = "error"

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class CaptureError(FrameDoctorError):
    """The capture produced nothing usable."""

    code = "capture_failed"


class TargetNotRunningError(CaptureError):
    code = "target_not_running"


class CapturePermissionError(CaptureError):
    """The capture tool may not start an ETW trace session for this user."""

    code = "capture_permission"


class NoFramesError(CaptureError):
    """The capture tool ran to its end and recorded no frame of the target."""

    code = "no_frames"


class CaptureCancelledError(FrameDoctorError):
    """The capture was stopped on request; nothing was kept."""

    code = "capture_cancelled"


class NotMeasurableError(FrameDoctorError):
    """The game has no known executable, so there is nothing to capture."""

    code = "not_measurable"


class ToolMissingError(FrameDoctorError):
    code = "tool_missing"


class ToolDownloadError(FrameDoctorError):
    """The network or GitHub could not be reached."""

    code = "tool_download"


class ToolIntegrityError(FrameDoctorError):
    """A downloaded or installed tool failed hash or signature verification."""

    code = "tool_integrity"


class CaptureFormatError(CaptureError):
    """A capture file has a layout this version cannot read."""

    code = "capture_format"


class GameRunningError(FrameDoctorError):
    """A game, anti-cheat or launcher process is running; nothing is written."""

    code = "game_running"


class WriteBlockedError(FrameDoctorError):
    """The file may not be written (protected folder, read-only, missing)."""

    code = "write_blocked"


class StaleFileError(FrameDoctorError):
    """The file no longer holds the values the change was planned against."""

    code = "stale_file"


class ChangedDuringWriteError(StaleFileError):
    """Another program saved the file in the moment it was being replaced. Its save was put back into the file;
    only when that was not possible is it kept beside the file, under the name the message gives.

    ``left_in_file`` is True when the bytes FrameDoctor wrote are still in the file (putting the other save back
    failed at once), so the caller must treat its write as done."""

    code = "changed_during_write"

    def __init__(self, message: str, *, detail: str = "", left_in_file: bool = False) -> None:
        super().__init__(message, detail=detail)
        self.left_in_file = left_in_file


class ApplyVerificationError(FrameDoctorError):
    """A write did not read back as expected; the original was put back."""

    code = "apply_verification"


class NothingRecordedError(FrameDoctorError):
    """The change log holds no change to check for this game."""

    code = "nothing_recorded"


class BusyError(FrameDoctorError):
    """Another FrameDoctor window or command is changing the same data; nothing was done."""

    code = "busy"

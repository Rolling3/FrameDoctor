"""What the settings window shows and decides, kept apart from tkinter so it can be tested.

The window never decides anything the command line does not: the plan is
``build_tweaks`` and the writes go through the same use cases, so every
safety rule (game closed, menu values only, change logged first) is the same.
Every text comes in Arabic and English (``i18n``); Arabic is the default.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from framedoctor.application.apply_ports import ApplyResult, VerifyResult
from framedoctor.application.errors import (
    ApplyVerificationError,
    BusyError,
    CaptureError,
    CapturePermissionError,
    FrameDoctorError,
    GameRunningError,
    NoFramesError,
    NothingRecordedError,
    StaleFileError,
    TargetNotRunningError,
    ToolDownloadError,
    ToolIntegrityError,
    ToolMissingError,
    WriteBlockedError,
)
from framedoctor.application.measure import SHORT_NOTE, MeasureResult
from framedoctor.application.scan import NOTE_NO_SETTINGS, ScanReport
from framedoctor.domain.background import BackgroundApp
from framedoctor.domain.catalog import InstalledGame, Support
from framedoctor.domain.hardware import GB, Hardware
from framedoctor.domain.measurements import change_pct, is_clear, utc_time
from framedoctor.domain.profiles import PROFILES, CompareStatus, GameProfile, Mode
from framedoctor.domain.profiles.generic import BOOL, PREFS_BASE, edit_problem, hidden, value_kind
from framedoctor.domain.profiles.model import BY_HAND, PROFILE, kept_as_chosen
from framedoctor.domain.profiles.unreal import ANTI_CHEAT as UNKNOWN_ANTI_CHEAT
from framedoctor.domain.system import ADD_TO_GROUP_COMMAND, CheckStatus
from framedoctor.domain.tweaks import HandEditError, Tweak, TweakError, build_tweaks, hand_change
from framedoctor.infrastructure.cache_files import CacheContents, ClearResult
from framedoctor.infrastructure.games.custom import GameListError, NotAGameError
from framedoctor.infrastructure.games.disk_search import FoundOnDisk
from framedoctor.infrastructure.games.steam import is_app_id
from framedoctor.presentation.i18n import AR, EN, TEXT, tr
from framedoctor.presentation.settings_pages import SETTINGS_PAGES
from framedoctor.presentation.terminal import for_line, for_terminal

TAGS: dict[CompareStatus, str] = {
    CompareStatus.MATCHES: "ok",
    CompareStatus.DIFFERS: "change",
    CompareStatus.MISSING: "warn",
    CompareStatus.FILE_NOT_FOUND: "warn",
    CompareStatus.UNEXPECTED_VALUE: "warn",
}
# Arabic status text and row colour tag for each comparison result.
STATUS: dict[CompareStatus, tuple[str, str]] = {s: (tr(f"status.{s.value}"), tag) for s, tag in TAGS.items()}
NOT_MENU = (tr("status.not_menu"), "warn")
NOTHING_TO_APPLY = tr("nothing_to_apply")
VERIFY_STATUS = {s: tr(f"verify.{s}") for s in ("kept", "reverted", "changed", "missing")}
ARROW = {AR: "←", EN: "→"}
# A signed number such as "+12.3%" inside an Arabic line keeps its sign on the left only when embedded left to right.
LRE, PDF = chr(0x202A), chr(0x202C)


@dataclass(frozen=True, slots=True)
class Row:
    key: str
    label: str
    current: str
    recommended: str
    status: str
    tag: str  # ok, change, warn, or plain for a setting no profile row is about
    reason: str
    file_id: str | None = None
    editable: bool = False  # it may be changed by hand (a game without a profile of its own)
    note: str = ""  # how to change it, or why it cannot be
    file_label: str = ""  # the file it is in, without the user name

# Rows shown at once in the list of all settings: a big file holds thousands, and the filter narrows them.
MAX_ROWS = 1000


def game_choices(installed: Mapping[str, bool] | None = None,
                 games: Mapping[str, InstalledGame] | None = None) -> list[tuple[str, str]]:
    """(game id, name) for every profile and every other game found on this PC: installed games
    first, then by name. Games that have a profile are listed once, under the profile."""
    found = installed or {}
    choices = [(gid, p.name, bool(found.get(gid))) for gid, p in PROFILES.items()]
    choices += [(gid, g.name, True) for gid, g in (games or {}).items() if g.profile_id is None and gid not in PROFILES]
    # Installed games with a profile of their own first (the window opens on the first), then every other
    # installed game, then the profiles of games that are not installed.
    choices.sort(key=lambda item: (not item[2], item[0] not in PROFILES, item[1].casefold(), item[0]))
    return [(gid, name) for gid, name, _ in choices]


def from_registry(game: InstalledGame) -> bool:
    """The settings a found game can have changed all sit in its registry key, none in a file."""
    writable = [f for f in game.settings_files if f.writable]
    return game.support == Support.FILES and bool(writable) and all(f.base == PREFS_BASE for f in writable)


def game_label(game_id: str, name: str, installed: Mapping[str, bool] | None, lang: str = AR,
               games: Mapping[str, InstalledGame] | None = None) -> str:
    game = (games or {}).get(game_id)
    name = for_line(name)  # names come from store files any program can write
    if game is not None and game_id not in PROFILES:
        key = {Support.UNREAL: "game.unreal", Support.FILES: "game.files"}.get(game.support, "game.checks")
        if from_registry(game):
            key = "game.registry"
        return tr(key, lang, name=name)
    if installed is None or game_id not in installed:
        return name
    return tr("game.installed" if installed[game_id] else "game.not_installed", lang, name=name)


def found_rows(found: Sequence[FoundOnDisk]) -> list[tuple[str, str, str]]:
    """(game, engine, folder) for the review list of a disk search; the folder without the user name."""
    from framedoctor.infrastructure.privacy import redact_path

    return [(for_line(g.name), g.engine.capitalize() if g.engine != "gamemaker" else "GameMaker",
             for_line(redact_path(g.folder))) for g in found]


def is_added_game(game_id: str | None, games: Mapping[str, InstalledGame]) -> bool:
    """A game the player added by its .exe (it can be taken off the list again)."""
    game = games.get(game_id) if game_id else None
    return game is not None and game.store == "custom"


def steam_app_id(game_id: str, games: Mapping[str, InstalledGame]) -> str | None:
    """The Steam app id of a game Steam lists (1 to 10 ASCII digits that fit 32 bits), else None: only such a game can be
    started through Steam after the changes are applied."""
    game = games.get(game_id)
    if game is None or game.store != "steam":
        return None
    app_id = game.store_id
    return app_id if is_app_id(app_id) else None


def profile_note(report: ScanReport, lang: str = AR) -> str | None:
    """What FrameDoctor does for a game it does not know by name; None for a game with a profile."""
    if report.profile.game_id in PROFILES:
        return None
    return report.profile.warning_en if lang == EN else report.profile.warning_ar


def mode_choices(lang: str = AR) -> list[tuple[Mode, str]]:
    return [(mode, tr(f"mode.{mode.value}", lang)) for mode in Mode]


def machine_line(hw: Hardware, lang: str = AR) -> str:
    """One line about the PC the profile is tuned for; unknown facts are left out."""
    parts = [for_line(hw.gpu_name) if hw.gpu_name else tr("machine.unknown_gpu", lang)]
    if hw.vram_mb:
        gigabytes = round(hw.vram_mb / GB)
        parts.append(f"{gigabytes} GB" if gigabytes else f"{hw.vram_mb} MB")  # never "0 GB" for a known memory
    if hw.width and hw.height:
        screen = f"{hw.width}×{hw.height}"
        parts.append(f"{screen} @ {hw.refresh_hz} Hz" if hw.refresh_hz else screen)
    return tr("machine.line", lang, parts=" · ".join(parts))


def display_key(key: str) -> str:
    """A setting's name as shown: a key of an ini file outside any section without its leading "/"."""
    return for_line(key[1:] if key.startswith("/") else key)


def _labels(report: ScanReport) -> dict[str, str]:
    labels = {f.file_id: f.description for f in report.profile.files}
    labels.update({f.file_id: f.label for f in report.game.files if f.label})
    return {file_id: for_line(label) for file_id, label in labels.items()}


def _edit_note(problem: str | None, lang: str) -> str:
    return tr("edit.can", lang) if problem is None else tr(f"edit.why.{problem}", lang)


def rows(report: ScanReport, lang: str = AR) -> list[Row]:
    out = []
    found = {f.file_id: f for f in report.game.files}
    labels = _labels(report)
    for c in report.comparisons:
        rec = c.recommendation
        status, tag = tr(f"status.{c.status.value}", lang), TAGS[c.status]
        if kept_as_chosen(c):
            status = tr("status.kept", lang)  # a lighter value of the player's own, left as it is
        if c.status is CompareStatus.DIFFERS and not rec.menu_producible:
            status, tag = tr("status.not_menu", lang), "warn"
        # Values come from a file any program can write: shown through the same filter as the terminal.
        current = "—" if c.current is None else for_line(c.current)
        if c.from_default and c.current is not None:
            current = tr("current.default", lang, value=current)
        reason = rec.reason_en if lang == EN and rec.reason_en else rec.reason_ar
        editable, note = False, ""
        if report.profile.catalog_mode is not None and c.current is not None and not c.from_default:
            file = found.get(rec.file)
            problem = edit_problem(report.profile, rec.file, rec.key, c.current, file.repeated if file else ())
            editable, note = problem is None, _edit_note(problem, lang)
        # A game's own profile names its files itself; a game's found files are named, as two may share a name.
        file_label = labels.get(rec.file, "") if report.profile.catalog_mode is not None else ""
        out.append(Row(rec.key, for_line(rec.menu_label), current, rec.recommended, status, tag, reason,
                       file_id=rec.file, editable=editable, note=note, file_label=file_label))
    return out


def all_rows(report: ScanReport, lang: str = AR, text: str = "") -> tuple[list[Row], int]:
    """Every setting of every file that was read (at most MAX_ROWS of them) and how many match ``text``.

    A value that is not a true/false word or a plain number is shown as "(text)", and one that looks like an
    account, a device or a secret as "(hidden)": a file may hold a player's name or an id."""
    by_key = {(c.recommendation.file, c.recommendation.key.lower()): c for c in report.comparisons}
    labels = _labels(report)
    needle = text.strip().casefold()
    out: list[Row] = []
    total = 0
    for found in report.game.files:
        if found.values is None:
            continue
        for key, value in found.values.items():
            shown = display_key(key)
            if needle and needle not in shown.casefold():
                continue
            total += 1
            if len(out) >= MAX_ROWS:
                continue
            problem = edit_problem(report.profile, found.file_id, key, value, found.repeated)
            if hidden(key, value):
                current = tr("value.hidden", lang)
            elif value_kind(value) is None:
                current = tr("value.text", lang)
            else:
                current = for_line(value)
            comparison = by_key.get((found.file_id, key.lower()))
            if comparison is not None:
                rec = comparison.recommendation
                status, tag = tr(f"status.{comparison.status.value}", lang), TAGS[comparison.status]
                if kept_as_chosen(comparison):
                    status = tr("status.kept", lang)
                recommended = rec.recommended
                reason = rec.reason_en if lang == EN and rec.reason_en else rec.reason_ar
            else:
                status = tr("status.can_change" if problem is None else "status.read_only", lang)
                tag, recommended, reason = "plain", "", ""
            out.append(Row(key, shown, current, recommended, status, tag, reason, file_id=found.file_id,
                           editable=problem is None, note=_edit_note(problem, lang),
                           file_label=labels.get(found.file_id, "")))
    return out, total


def current_value(report: ScanReport, file_id: str, key: str) -> str | None:
    found = next((f for f in report.game.files if f.file_id == file_id), None)
    return None if found is None or found.values is None else found.values.get(key)


def edit_prompt(report: ScanReport, row: Row, lang: str = AR) -> str:
    current = current_value(report, row.file_id or "", row.key) or ""
    kind = tr("edit.kind.bool" if value_kind(current) == BOOL else "edit.kind.number", lang)
    return tr("edit.prompt", lang, name=display_key(row.key), current=for_line(current), kind=kind)


def hand_plan(report: ScanReport, row: Row, typed: str) -> tuple[GameProfile, Tweak]:
    """The profile and the one change for a value typed for ``row``; raises HandEditError with the reason."""
    found = next((f for f in report.game.files if f.file_id == row.file_id), None)
    if found is None or found.values is None:
        raise HandEditError("never_written")
    return hand_change(report.profile, found.file_id, row.key, found.values.get(row.key), typed, found.repeated,
                       found.floats)


def hand_problem(error: HandEditError, lang: str = AR) -> str:
    return tr(f"edit.why.{error.reason}", lang)


def plan(report: ScanReport) -> list[Tweak]:
    return build_tweaks(report.profile, report.comparisons)


def summary(report: ScanReport, lang: str = AR) -> str:
    count = len(plan(report))
    if count:
        return tr("summary.count", lang, count=count)
    comparisons = report.comparisons
    read = [f for f in report.game.files if f.values is not None]
    if not report.profile.files:
        return tr("summary.no_files", lang)
    if not read or (comparisons and all(c.status is CompareStatus.FILE_NOT_FOUND for c in comparisons)):
        return tr("summary.files_missing", lang)
    if any(c.status is CompareStatus.FILE_NOT_FOUND for c in comparisons):
        return tr("summary.some_missing", lang)
    writable = {f.file_id for f in report.profile.files if f.writable}
    by_hand = (report.profile.catalog_mode is not None and report.profile.hand_edits_refused is None
               and any(f.file_id in writable for f in read))
    if not comparisons:
        return tr("summary.no_suggestions" if by_hand else "summary.read_only_files", lang)
    # "Already matches" only when it is true; a value outside the known range or one the menu cannot produce is
    # not a match, only nothing FrameDoctor writes.
    if all(c.status is CompareStatus.MATCHES for c in comparisons):
        return tr("summary.none_files" if by_hand else "summary.none", lang)
    return tr("summary.nothing_files" if by_hand else "summary.nothing_writable", lang)


def apply_blocker(report: ScanReport, lang: str = AR) -> str | None:
    """Why the apply button is off, or None when it may be pressed."""
    if report.game.running:
        names = ", ".join(sorted(set(report.game.running)))
        return tr("blocker.running", lang, names=for_line(names))  # executable names are file names
    if not plan(report):
        return tr("nothing_to_apply", lang)
    return None


@dataclass(frozen=True, slots=True)
class Note:
    check_id: str
    text: str
    page: str | None  # the Windows settings page its button opens, when there is one


def notes(report: ScanReport, lang: str = AR) -> list[Note]:
    # The notes name things Windows reports (display adapters, power plans), which drivers and programs set.
    return [Note(c.check_id, _note_text(c.summary if lang == EN else c.advice_ar, lang), SETTINGS_PAGES.get(c.check_id))
            for c in report.checks if c.status is CheckStatus.WARN]


def file_notes(report: ScanReport, lang: str = AR) -> list[str]:
    """What reading the game's settings ran into (a file not found, an account not known), as the scan command
    lists it under "Notes": the summary sends the player there. A note with a code is said in the window's
    language; one without is in English, so an Arabic window keeps it left to right. The note that nothing can be
    changed is left out: the summary says so."""
    texts: list[str] = []
    for note in report.game.notes:
        code = getattr(note, "code", "")
        if code == NOTE_NO_SETTINGS:
            continue
        values = getattr(note, "values", {})
        if code and f"note.{code}" in TEXT:
            texts.append(for_terminal(tr(f"note.{code}", lang, **{k: for_line(v) for k, v in values.items()})))
        else:
            text = for_terminal(note)
            texts.append(LRE + text + PDF if lang == AR else text)
    return texts


def _note_text(text: str, lang: str) -> str:
    text = for_terminal(text)
    if lang == AR:  # the command is Latin inside Arabic: its closing quote must not move to its other side
        text = text.replace(ADD_TO_GROUP_COMMAND, LRE + ADD_TO_GROUP_COMMAND + PDF)
    return text


def warnings(report: ScanReport, lang: str = AR) -> list[str]:
    return [n.text for n in notes(report, lang)]


def lost_note(changes: VerifyResult | None, game_name: str, lang: str = AR) -> str | None:
    """The alert for a game that put FrameDoctor's changes back (after an update or a reset); None when
    nothing is recorded or every recorded value is still there."""
    if changes is None:
        return None
    lost = sum(1 for c in changes.checks if c.status in {"reverted", "missing"})
    if not lost:
        return None
    return tr("changes.lost", lang, count=lost, game=for_line(game_name))


def confirmation(profile: GameProfile, tweaks: list[Tweak], lang: str = AR, mode: Mode = Mode.PERFORMANCE,
                 then_play: bool = False) -> str:
    lines = [tr("confirm.header", lang, game=for_line(profile.name), mode=tr(f"mode.{mode.value}", lang)), ""]
    origins = {(r.file, r.key.lower()): r.origin for r in profile.recommendations}
    labels = {f.file_id: for_line(f.description) for f in profile.files}
    from_files = by_hand = False
    for t in tweaks:
        was = for_line(t.expected)
        if t.added:
            was = tr("confirm.added", lang, value=was)
        origin = origins.get((t.file_id, t.key.lower()), PROFILE)
        mark = f" {tr('confirm.by_hand', lang)}" if origin == BY_HAND else ""
        lines.append(f"• {for_line(t.menu_label)}{mark}: {was} {ARROW.get(lang, '←')} {t.value}")
        if origin != PROFILE:  # a game's own file: say which one, two files often share a name
            from_files = True
            by_hand = by_hand or origin == BY_HAND
            lines.append("  " + tr("row.file", lang, file=labels.get(t.file_id, for_line(t.file_id))))
    lines += [
        "",
        tr("confirm.log", lang),
        *([tr("confirm.undo_hand", lang)] if by_hand else []),
        tr("confirm.rules_found" if from_files else "confirm.rules", lang),
        (tr("confirm.anti_cheat_unknown", lang) if profile.anti_cheat == UNKNOWN_ANTI_CHEAT
         else tr("confirm.anti_cheat", lang, value=profile.anti_cheat)),
    ]
    if then_play:
        lines.append(tr("confirm.then_play", lang))
    lines += ["", tr("confirm.question", lang)]
    return "\n".join(lines)


def applied_text(result: ApplyResult, lang: str = AR, playing: bool = False,
                 labels: Mapping[str, str] | None = None) -> str:
    lines = [tr("applied.header", lang)]
    # A change record is a file any program can write: its ids pass the same filter as the terminal. A found
    # file's id says nothing to the player, so its place is shown instead.
    labels = labels or {}
    lines += [tr("applied.line", lang, file=for_line(labels.get(r.file_id, r.file_id) if r.file_id.startswith("found-")
                                                     else r.file_id)) for r in result.records]
    lines += ["", tr("applied.next", lang)]
    if playing:
        lines.append(tr("applied.playing", lang))
    return "\n".join(lines)


def verified_text(result: VerifyResult, lang: str = AR) -> str:
    lines = []
    for c in result.checks:
        now = tr("verified.not_in_file", lang) if c.current is None else for_line(c.current)
        status = tr(f"verify.{c.status}", lang) if c.status in VERIFY_STATUS else c.status
        lines.append(f"• {for_line(c.key)}: {now} — {status}")  # the key comes from a change record
    if all(c.status == "kept" for c in result.checks):
        lines.insert(0, tr("verified.kept", lang))
    else:
        lines.insert(0, tr("verified.not_kept", lang))
    if result.file_changed_since_apply:
        lines += ["", tr("verified.rewritten", lang)]
    return "\n".join(lines)


def _signed(percent: float, lang: str) -> str:
    rounded = round(percent, 1)
    text = f"{rounded:+.1f}%" if rounded else "0.0%"  # no sign on a zero (and never "-0.0%")
    return LRE + text + PDF if lang == AR else text


def _local_date(when: datetime) -> str:
    """A stored time as local date and hour; a time the clock cannot convert (before 1970, year 9999) stays in UTC."""
    try:
        when = when.astimezone()
    except (OSError, OverflowError, ValueError):
        pass
    return when.strftime("%Y-%m-%d %H:%M")


def measure_text(result: MeasureResult, game_name: str, lang: str = AR) -> str:
    """What a finished measurement says: its numbers, the earlier ones to compare with, and the difference."""
    m, before = result.measurement, result.baseline
    lines = [tr("measure.result", lang, game=for_line(game_name), avg=round(m.avg_fps), low=round(m.low_1pct_fps),
                seconds=round(m.duration_s))]
    if before is None:
        lines.append(tr("measure.first", lang))
    else:
        when = utc_time(before.started_at)
        date = _local_date(when) if when is not None else "?"
        key = "measure.before_change" if result.basis == "before_change" else "measure.previous"
        lines.append(tr(key, lang, date=date, avg=round(before.avg_fps), low=round(before.low_1pct_fps)))
        if before.avg_fps > 0 and before.low_1pct_fps > 0:
            avg = change_pct(before.avg_fps, m.avg_fps)
            low = change_pct(before.low_1pct_fps, m.low_1pct_fps)
            if is_clear(avg, low):
                lines.append(tr("measure.change", lang, avg=_signed(avg, lang), low=_signed(low, lang)))
            else:
                lines.append(tr("measure.same", lang))
    lines.append("")
    if any(note.startswith(SHORT_NOTE) for note in result.notes):
        lines.append(tr("measure.short", lang, seconds=round(m.duration_s)))
    lines.append(tr("measure.fair", lang))
    return "\n".join(lines)


def size_text(size: int) -> str:
    """A size in bytes as KB, MB or GB, the same in both languages."""
    if size >= 1024 ** 3 or round(size / 1024 ** 2, 1) >= 1024:  # judged as rounded: never "1024.0 MB"
        return f"{size / 1024 ** 3:.2f} GB"
    if size >= 1024 ** 2 or round(size / 1024) >= 1024:  # ... nor "1024 KB"
        return f"{size / 1024 ** 2:.1f} MB"
    return f"{max(1, round(size / 1024)) if size else 0} KB"


def cache_lines(contents: CacheContents, lang: str = AR) -> list[str]:
    """One line per kind of file that clearing the cache would remove, for the kinds that have any."""
    return [tr(f"cache.{kind}", lang, count=count, size=size_text(size))
            for kind, (count, size) in (("scans", contents.scans), ("sessions", contents.sessions),
                                        ("temp", contents.temp)) if count]


def cache_question(contents: CacheContents, lang: str = AR) -> str:
    return tr("cache.question", lang, lines="\n".join(cache_lines(contents, lang)), total=size_text(contents.size))


def cache_done_text(result: ClearResult, lang: str = AR) -> str:
    text = tr("cache.done", lang, size=size_text(result.removed_bytes))
    if result.failed:
        text += "\n" + tr("cache.partial", lang, count=result.failed)
    return text


def memory_text(megabytes: float) -> str:
    return f"{megabytes / 1024:.2f} GB" if round(megabytes, 1) >= 1024 else f"{megabytes:.1f} MB"


def background_text(apps: Sequence[BackgroundApp], lang: str = AR) -> str:
    """The programs using CPU or memory in the background, as advice: nothing is closed for the player."""
    if not apps:
        return tr("background.none", lang)
    lines = [tr("background.intro", lang), ""]
    for app in apps:
        instances = tr("background.instances", lang, count=app.instances) if app.instances > 1 else ""
        lines.append(tr("background.line", lang, name=for_line(app.name), instances=instances,
                        cpu=f"{app.cpu_pct:.1f}", memory=memory_text(app.memory_mb)))  # names are file names
    return "\n".join(lines)


_TITLES: tuple[tuple[type[BaseException], str], ...] = (
    (GameRunningError, "error.game_running"),
    (NothingRecordedError, "error.nothing_recorded"),
    (StaleFileError, "error.stale"),
    (WriteBlockedError, "error.blocked"),
    (ApplyVerificationError, "error.verification"),
    (BusyError, "error.busy"),
    (CapturePermissionError, "error.permission"),
    (TargetNotRunningError, "error.not_running"),
    (NoFramesError, "error.no_frames"),
    (CaptureError, "error.capture"),
    (ToolMissingError, "error.tool"),
    (ToolIntegrityError, "error.tool"),
    (ToolDownloadError, "error.tool"),
    (TweakError, "error.tweak"),
    (FrameDoctorError, "error.framedoctor"),
    (NotAGameError, "error.not_a_game"),
    (GameListError, "error.game_list"),
    (OSError, "error.os"),
    (subprocess.SubprocessError, "error.subprocess"),
)


def error_text(exc: BaseException, lang: str = AR) -> tuple[str, str]:
    """(title, detail) for a message box; the detail is the error's own text, filtered."""
    key = next((k for kind, k in _TITLES if isinstance(exc, kind)), "error.unexpected")
    try:
        detail = str(exc) or type(exc).__name__
    except Exception:  # noqa: BLE001 - a broken __str__ must not hide the error
        detail = type(exc).__name__
    if isinstance(exc, OSError) and not isinstance(exc, FrameDoctorError):
        detail = f"{type(exc).__name__}: {detail}"
    return tr(key, lang), for_terminal(detail)

"""Settings window: choose a game and a mode, see its settings, apply the proposed changes.

A thin tkinter layer over the same use cases as the command line (scan,
apply, verify); every decision and every text comes from
``gui_model`` and ``i18n``. Slow work runs on a worker thread and only the
main thread touches the widgets. The window opens no network port.

Arabic is laid out right to left and English left to right; switching the
language rebuilds the widgets and keeps the scan on screen.
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Protocol

from framedoctor.application.apply_ports import ApplyResult, VerifyResult
from framedoctor.application.errors import CaptureCancelledError
from framedoctor.application.measure import MeasureResult
from framedoctor.application.scan import ScanReport
from framedoctor.domain.background import BackgroundApp
from framedoctor.domain.catalog import InstalledGame
from framedoctor.infrastructure.cache_files import CacheContents, ClearResult
from framedoctor.infrastructure.games.disk_search import SearchResult
from framedoctor.infrastructure.presentmon.release import PRESENTMON
from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles import DEFAULT_MODE, GameProfile, Mode, profile_for
from framedoctor.domain.system import ADD_TO_GROUP_COMMAND
from framedoctor.domain.tweaks import HandEditError, Tweak
from framedoctor.presentation import gui_model
from framedoctor.presentation.i18n import AR, EN, LANGUAGE_NAMES, LANGUAGES, tr
from framedoctor.presentation.preferences import Preferences
from framedoctor.presentation.terminal import command, for_line

FONT = "Segoe UI"
# Tk lays every line out left to right. An embedding (RLE ... PDF) makes one line read right to
# left, so punctuation and English names land where an Arabic reader expects them. A line that
# Tk wraps on its own loses the embedding, so long text is wrapped here, line by line.
RLE, PDF, LRE = chr(0x202B), gui_model.PDF, gui_model.LRE


def rtl(text: str) -> str:
    return RLE + text + PDF


MAX_LINE_CHARS = 90  # Tk draws a longer line in pieces, and each piece is ordered on its own


def wrap_lines(text: str, font: tkfont.Font, width: int, right_to_left: bool = True) -> str:
    """Wrap ``text`` to ``width`` pixels (and MAX_LINE_CHARS); Arabic lines each read right to left."""
    out = []
    mark = rtl if right_to_left else (lambda line: line)

    def open_runs(line: str) -> int:  # left-to-right runs (a command) still open at the end of the line
        return max(0, line.count(LRE) - line.count(PDF))

    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split(" "):
            candidate = f"{line} {word}" if line else word
            if line and (font.measure(candidate) > width or len(candidate) > MAX_LINE_CHARS):
                out.append(mark(line + PDF * open_runs(line)))  # the cut ends the run on this line ...
                line = LRE * open_runs(line) + word  # ... and it goes on, still left to right, on the next
            else:
                line = candidate
        out.append(mark(line + PDF * open_runs(line)))
    return "\n".join(out)


def rtl_lines(text: str, font: tkfont.Font, width: int) -> str:
    return wrap_lines(text, font, width, right_to_left=True)


COLOURS = {"ok": "#1e7b34", "change": "#1f5fbf", "warn": "#b35c00"}
HINT = tr("window.hint")
MAX_NOTES = 4  # system warnings shown under the table; the scan command lists all of them
NOTE_BUTTON_PAD = 40  # pixels a note's button takes beside its text, besides the width of its label
MEASURE_DELAY_S = 10  # time to get back into the game after pressing Measure performance
MEASURE_SECONDS = 60
TICK_MS = 1000  # the countdown's step


@dataclass(frozen=True, slots=True)
class Machine:
    """What the window knows about this PC: the hardware profiles are tuned for, and installed games."""

    hardware: Hardware = UNKNOWN
    installed: Mapping[str, bool] = field(default_factory=dict)  # games with a profile -> installed
    games: Mapping[str, InstalledGame] = field(default_factory=dict)  # every game found on this PC


class Actions(Protocol):
    def machine(self) -> Machine: ...
    def scan(self, game_id: str, mode: Mode) -> ScanReport: ...
    def apply(self, profile: GameProfile, tweaks: list[Tweak]) -> ApplyResult: ...
    def verify(self, profile: GameProfile) -> VerifyResult: ...
    def recorded_changes(self, profile: GameProfile) -> VerifyResult | None: ...
    def add_games(self, exes: list[Path]) -> AddResult: ...
    def remove_game(self, game_id: str) -> bool: ...
    def refresh(self) -> Machine: ...
    def search_disk(self, stop: threading.Event) -> SearchResult: ...
    def capture_ready(self) -> str: ...  # "ok", "no_permission" or "no_tool"
    def install_presentmon(self) -> None: ...
    def game_running(self, profile: GameProfile) -> bool: ...
    def measure(self, profile: GameProfile, seconds: float, stop: threading.Event) -> MeasureResult: ...
    def open_setting(self, check_id: str) -> None: ...  # opens the Windows page for a note; returns at once
    def background_apps(self, profile: GameProfile | None) -> list[BackgroundApp]: ...
    def play(self, app_id: str) -> None: ...  # asks Steam to start the game; returns at once
    def cache_contents(self) -> CacheContents: ...
    def clear_cache(self) -> ClearResult: ...


@dataclass(frozen=True, slots=True)
class AddResult:
    added: list[str]  # ids now in the list, in the order the executables were given
    failures: list[tuple[str, BaseException]]  # (file name, why it was not added)
    machine: Machine  # the list as it is after the adds


def gui_home(cwd: Path | None = None) -> Path:
    """Where the window keeps data/ (change log, scans): one place whichever folder it is started from.

    FRAMEDOCTOR_HOME first, as for the command line; then the start folder when
    it already is a FrameDoctor home (it has data/ or tools/presentmon/);
    otherwise %LOCALAPPDATA%\\FrameDoctor. A shortcut or Explorer may start the
    window in any folder, and a change log kept there would not be found the next time.
    """
    from framedoctor.presentation.commands import default_home

    return default_home(cwd)


class RealActions:
    """The composition the command line uses, with the window's fixed home folder."""

    def __init__(self, home: Path) -> None:
        from framedoctor.presentation.games import set_home

        self.home = home
        self._hardware: Hardware | None = None
        self._games: Mapping[str, InstalledGame] = {}
        set_home(home)  # the games the player added are kept there

    def _services(self):  # type: ignore[no-untyped-def]
        import argparse

        from framedoctor.presentation.apply_commands import _services

        return _services(argparse.Namespace(home=str(self.home)))

    def _read_hardware(self) -> Hardware:
        if self._hardware is None:
            from framedoctor.infrastructure.windows.hardware import read_hardware

            try:
                self._hardware = read_hardware()
            except OSError:
                self._hardware = UNKNOWN
        return self._hardware

    def machine(self) -> Machine:
        from framedoctor.presentation.games import found_games, installed_profiles

        self._games = found_games()
        return Machine(self._read_hardware(), installed_profiles(self._games), self._games)

    def scan(self, game_id: str, mode: Mode) -> ScanReport:
        from framedoctor.application.scan import scan_game
        from framedoctor.domain.profiles import profile_for
        from framedoctor.presentation.commands import _SystemFacts
        from framedoctor.presentation.games import settings_reader

        profile = profile_for(game_id, self._games, mode, self._read_hardware())
        return scan_game(profile, settings_reader(game_id, self._games), _SystemFacts())

    def apply(self, profile: GameProfile, tweaks: list[Tweak]) -> ApplyResult:
        from framedoctor.application.apply import apply_tweaks

        return apply_tweaks(profile, tweaks, self._services())

    def _restorable(self, profile: GameProfile, services) -> GameProfile:  # type: ignore[no-untyped-def]
        """The profile with the files this game's change records name (see games.restore_profile)."""
        from framedoctor.domain.profiles import PROFILES
        from framedoctor.presentation.games import restore_profile

        if profile.game_id in PROFILES:
            return profile
        return restore_profile(profile.game_id, services.changes.records(profile.game_id), self._games, live=profile)

    def verify(self, profile: GameProfile) -> VerifyResult:
        from framedoctor.application.apply import verify_latest

        services = self._services()
        return verify_latest(self._restorable(profile, services), services)

    def recorded_changes(self, profile: GameProfile) -> VerifyResult | None:
        """What Verify would show, or None when nothing is recorded or the log cannot be read: the alert
        for a game that put changes back never blocks a scan."""
        from framedoctor.application.apply import recorded_changes

        try:
            services = self._services()
            return recorded_changes(self._restorable(profile, services), services)
        except Exception:  # noqa: BLE001
            return None

    def add_games(self, exes: list[Path]) -> AddResult:
        """Runs off the window's thread: the folders of the games are looked at here."""
        from framedoctor.presentation.games import add_games, found_games, installed_profiles

        added, failures = add_games(exes)
        self._games = found_games()
        machine = Machine(self._read_hardware(), installed_profiles(self._games), self._games)
        return AddResult(added, [(exe.name, exc) for exe, exc in failures], machine)

    def remove_game(self, game_id: str) -> bool:
        from framedoctor.presentation.games import found_games, remove_game

        removed = remove_game(game_id)
        self._games = found_games()
        return removed

    def refresh(self) -> Machine:
        """The stores' lists read again (a game installed while the window is open)."""
        from framedoctor.presentation.games import found_games, installed_profiles

        self._games = found_games(refresh=True)
        return Machine(self._read_hardware(), installed_profiles(self._games), self._games)

    def search_disk(self, stop: threading.Event) -> SearchResult:
        from framedoctor.presentation.games import search_new_games

        return search_new_games(stop)

    def capture_ready(self) -> str:
        """Whether a measurement can start: "ok", "no_permission" (Windows would refuse the trace session) or
        "no_tool" (PresentMon is not installed). A tool that fails its check raises ToolIntegrityError."""
        from framedoctor.application.errors import ToolMissingError
        from framedoctor.infrastructure.presentmon.installer import locate_presentmon
        from framedoctor.infrastructure.windows.privileges import read_capture_privileges

        try:
            if not read_capture_privileges().can_start_trace:
                return "no_permission"
        except (OSError, subprocess.SubprocessError, ValueError):
            pass  # not knowing is no reason to refuse: PresentMon says so itself when it is refused
        try:
            locate_presentmon(self.home)
        except ToolMissingError:
            return "no_tool"
        return "ok"

    def install_presentmon(self) -> None:
        from framedoctor.infrastructure.presentmon.installer import PresentMonInstaller

        PresentMonInstaller(self.home).install()

    def game_running(self, profile: GameProfile) -> bool:
        """Whether one of the game's executables is in the process list (read in one call, no process opened)."""
        from framedoctor.infrastructure.presentmon.csv_reader import canonical_process_name
        from framedoctor.infrastructure.windows.process_snapshot import snapshot

        wanted = {canonical_process_name(name) for name in profile.capture_names}
        return any(canonical_process_name(p.name) in wanted for p in snapshot() if p.name)

    def open_setting(self, check_id: str) -> None:
        """Open the Windows settings page for a note. It only opens the page: the player changes the setting."""
        from framedoctor.infrastructure.windows.settings_pages import open_settings_page
        from framedoctor.presentation.settings_pages import SETTINGS_PAGES

        page = SETTINGS_PAGES.get(check_id)
        if page is None:
            raise ValueError(f"no settings page for {check_id!r}")
        open_settings_page(page)

    def background_apps(self, profile: GameProfile | None) -> list[BackgroundApp]:
        """The programs using CPU or memory now, without the game and its launcher (no process is opened)."""
        from framedoctor.infrastructure.windows.background_apps import sample_background

        names = (*profile.process_names, *profile.launcher_process_names, *profile.capture_names) if profile else ()
        return sample_background(excluded=names)

    def play(self, app_id: str) -> None:
        """Ask Steam to start the game (steam://rungameid/<id>); Steam starts it, FrameDoctor starts no program."""
        from framedoctor.infrastructure.games.launch import launch, steam_uri

        launch(steam_uri(app_id))

    def cache_contents(self) -> CacheContents:
        from framedoctor.infrastructure.cache_files import cache_contents

        return cache_contents(self.home)

    def clear_cache(self) -> ClearResult:
        from framedoctor.infrastructure.cache_files import clear_cache

        return clear_cache(self.home)

    def measure(self, profile: GameProfile, seconds: float, stop: threading.Event) -> MeasureResult:
        from framedoctor.application.capture import CaptureServices
        from framedoctor.application.measure import MeasureServices, measure_game
        from framedoctor.infrastructure.change_log import FileChangeLog
        from framedoctor.infrastructure.measurement_store import FileMeasurementStore
        from framedoctor.infrastructure.presentmon.csv_reader import PresentMonCsvReader
        from framedoctor.infrastructure.presentmon.installer import locate_presentmon
        from framedoctor.infrastructure.presentmon.runner import PresentMonTool
        from framedoctor.infrastructure.windows.snapshot_inspector import SnapshotProcessInspector
        from framedoctor.infrastructure.session_store import FileSessionStore, SystemClock
        from framedoctor.presentation.commands import machine_facts

        data = self.home / "data"
        capture = CaptureServices(
            tool=PresentMonTool(locate_presentmon(self.home)),
            reader=PresentMonCsvReader(),
            store=FileSessionStore(data),
            clock=SystemClock(),
            processes=SnapshotProcessInspector(),
            sampler=None,
            facts=machine_facts(),
        )
        services = MeasureServices(capture, FileMeasurementStore(data), FileChangeLog(data))
        return measure_game(profile, services, seconds, stop)


Done = Callable[[Any, BaseException | None], None]
Runner = Callable[[Callable[[], Any], Done], None]


MB_YESNO, MB_ICONWARNING, MB_ICONQUESTION, MB_ICONINFORMATION = 0x4, 0x30, 0x20, 0x40
MB_RIGHT, MB_RTLREADING, IDYES = 0x80000, 0x100000, 6


def _message_box(owner: tk.Misc, title: str, text: str, flags: int) -> int:
    """A Windows message box; ``flags`` says whether it is laid out right to left."""
    import ctypes

    try:
        hwnd = int(owner.winfo_toplevel().wm_frame(), 16)
    except (tk.TclError, ValueError):
        hwnd = 0
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    return int(user32.MessageBoxW(hwnd, text, title, flags))


def _no_file(_title: str, _kind: str) -> str | None:
    return None


def _no_review(_texts: Mapping[str, str], _rows: list[tuple[str, str, str]]) -> list[int] | None:
    return None


# Keys of the texts the review dialog shows -> their i18n keys.
REVIEW_TEXTS = {"title": "review.title", "intro": "review.intro", "accept": "review.add", "cancel": "review.cancel",
                "col_add": "column.add", "col_game": "column.game", "col_engine": "column.engine",
                "col_folder": "column.folder"}


def _no_value(_title: str, _prompt: str, _current: str) -> str | None:
    return None  # a window built for a test types nothing unless the test gives a value


def review_dialog(root: tk.Misc, texts: Mapping[str, str], rows: list[tuple[str, str, str]],
                  right_to_left: bool) -> list[int] | None:
    """A list of (game, engine, folder) rows, every one ticked; a click changes a tick. Returns the
    indices of the ticked rows when the player presses Add, None when the dialog is closed."""
    show = (lambda s: rtl(s)) if right_to_left else (lambda s: s)
    dialog = tk.Toplevel(root)
    dialog.title(texts["title"])
    dialog.transient(root.winfo_toplevel())
    dialog.geometry("820x460")
    side = "right" if right_to_left else "left"
    ttk.Label(dialog, text=show(texts["intro"]), padding=10, anchor="e" if right_to_left else "w").pack(fill="x")
    buttons = ttk.Frame(dialog, padding=10)
    buttons.pack(side="bottom", fill="x")
    columns = ("add", "game", "engine", "folder")
    tree = ttk.Treeview(dialog, columns=columns, show="headings", selectmode="none")
    for column, width in zip(columns, (60, 230, 90, 420), strict=True):
        tree.heading(column, text=show(texts[f"col_{column}"]))
        tree.column(column, width=width, stretch=column == "folder")
    if right_to_left:
        tree["displaycolumns"] = list(reversed(columns))  # the tick column at the right, where Arabic reading starts
    ticked = set(range(len(rows)))
    for index, (game, engine, folder) in enumerate(rows):
        tree.insert("", "end", iid=str(index), values=("✓", game, engine, folder))

    def toggle(event: tk.Event) -> None:  # type: ignore[type-arg]
        row = tree.identify_row(event.y)
        if row.isdigit():
            index = int(row)
            ticked.symmetric_difference_update({index})
            tree.set(row, "add", "✓" if index in ticked else "")

    tree.bind("<Button-1>", toggle)
    tree.pack(fill="both", expand=True, padx=10)
    result: list[list[int] | None] = [None]

    def accept() -> None:
        result[0] = sorted(ticked)
        dialog.destroy()

    ttk.Button(buttons, text=show(texts["accept"]), command=accept).pack(side=side)
    ttk.Button(buttons, text=show(texts["cancel"]), command=dialog.destroy).pack(side=side, padx=8)
    dialog.grab_set()
    root.wait_window(dialog)
    return result[0]


@dataclass(slots=True)
class Dialogs:
    ask: Callable[[str, str], bool]
    tell: Callable[[str, str], None]
    warn: Callable[[str, str], None]
    # The window says which language it shows, so a native message box can read right to left.
    right_to_left: list[bool] = field(default_factory=lambda: [True])
    # (title, name of the file kind) -> the chosen .exe, or None when cancelled.
    choose_exe: Callable[[str, str], str | None] = _no_file
    # (texts, rows of game, engine, folder) -> the indices the player keeps, or None when cancelled.
    review_games: Callable[[Mapping[str, str], list[tuple[str, str, str]]], list[int] | None] = _no_review
    # (title, prompt, current value) -> the value typed for a setting, or None when cancelled.
    edit_value: Callable[[str, str, str], str | None] = _no_value

    @classmethod
    def for_window(cls, root: tk.Misc) -> Dialogs:
        dialogs = cls._message_boxes(root)
        dialogs.choose_exe = lambda title, kind: filedialog.askopenfilename(
            parent=root, title=title, filetypes=[(kind, "*.exe")]) or None
        dialogs.review_games = lambda texts, rows: review_dialog(root, texts, rows, dialogs.right_to_left[0])
        dialogs.edit_value = lambda title, prompt, current: simpledialog.askstring(
            title, prompt, initialvalue=current, parent=root)
        return dialogs

    @classmethod
    def _message_boxes(cls, root: tk.Misc) -> Dialogs:
        try:
            import ctypes

            ctypes.windll.user32  # type: ignore[attr-defined]  # noqa: B018 - present only on Windows
        except (AttributeError, OSError):
            return cls(lambda t, x: bool(messagebox.askyesno(t, x, parent=root)),
                       lambda t, x: messagebox.showinfo(t, x, parent=root),
                       lambda t, x: messagebox.showwarning(t, x, parent=root))
        direction = [True]

        def flags(kind: int) -> int:
            return kind | (MB_RIGHT | MB_RTLREADING if direction[0] else 0)

        def ask(title: str, text: str) -> bool:
            return _message_box(root, title, text, flags(MB_YESNO | MB_ICONQUESTION)) == IDYES

        def tell(title: str, text: str) -> None:
            _message_box(root, title, text, flags(MB_ICONINFORMATION))

        def warn(title: str, text: str) -> None:
            _message_box(root, title, text, flags(MB_ICONWARNING))

        return cls(ask, tell, warn, direction)


class ThreadRunner:
    """Runs work off the main thread and hands the result back through ``after``.

    Every outcome reaches ``done``, a KeyboardInterrupt or SystemExit from the
    work and a thread that cannot be started included, and ``done`` always runs
    from the Tk loop; an error inside
    ``done`` goes to ``on_error``, so the window is never left waiting.
    """

    def __init__(self, root: tk.Misc, on_error: Callable[[BaseException], None]) -> None:
        self._root = root
        self._on_error = on_error
        self._results: queue.Queue[tuple[Done, Any, BaseException | None]] = queue.Queue()

    def __call__(self, work: Callable[[], Any], done: Done) -> None:
        def target() -> None:
            try:
                self._results.put((done, work(), None))
            except BaseException as exc:  # noqa: BLE001 - shown to the user in a message box
                self._results.put((done, None, exc))

        try:
            threading.Thread(target=target, daemon=True).start()
        except RuntimeError as exc:  # no thread could be started (Windows is out of resources): say so
            self._results.put((done, None, exc))
        self._root.after(50, self._poll)

    def _poll(self) -> None:
        try:
            done, value, error = self._results.get_nowait()
        except queue.Empty:
            self._root.after(100, self._poll)
            return
        try:
            done(value, error)
        except Exception as exc:  # noqa: BLE001 - a fault while showing a result must not freeze the window
            self._on_error(exc)


class SettingsWindow:
    def __init__(self, root: tk.Tk | tk.Toplevel, actions: Actions, dialogs: Dialogs | None = None,
                 runner: Runner | None = None, home: Path | None = None, language: str | None = None) -> None:
        self.root = root
        self.actions = actions
        self.dialogs = dialogs or Dialogs.for_window(root)
        self.run = runner or ThreadRunner(root, self._crashed)
        self.home = home
        self.prefs = Preferences.load(home)
        if language in LANGUAGES:
            self.prefs.language = language  # type: ignore[assignment]
        elif home is None:
            self.prefs.language = AR  # a window without a home (tests, previews) keeps the default language
        self.report: ScanReport | None = None
        self.changes: VerifyResult | None = None  # what the change log says about the game on screen
        self.busy = False
        self._writing = False  # the work running now writes (a game's files, the list of added games)
        self._search_stop: threading.Event | None = None  # set while the disk search runs
        self._measure_stop: threading.Event | None = None  # the measurement's stop request, while one is under way
        self._measure_phase = ""  # "wait" (the countdown to the start) or "capture"
        self._measure_left = 0
        self._measure_profile: GameProfile | None = None
        self._measure_tick_id: str | None = None
        self._close_after_measure = False
        self._shown: list[gui_model.Row] = []  # the rows in the table, by their position
        self._show_all = False  # the table lists every setting of the game's files, not only the suggestions
        self._show_all_game: str | None = None  # the game the choice of the table was made for
        self._filter = ""
        self._filter_after: str | None = None
        try:
            self.machine = actions.machine()
        except Exception:  # noqa: BLE001 - not knowing the PC only means untuned values and no install marks
            self.machine = Machine()
        self._choices = gui_model.game_choices(self.machine.installed, self.machine.games)
        self._build()

    # ---- language -----------------------------------------------------------

    @property
    def lang(self) -> str:
        return self.prefs.language

    @property
    def rtl(self) -> bool:
        return self.lang == AR

    def t(self, key: str, **values: object) -> str:
        return tr(key, self.lang, **values)

    def show(self, text: str) -> str:
        """Text for one widget line: embedded right to left for Arabic, as it is for English."""
        return rtl(text) if self.rtl else text

    @property
    def start_side(self) -> str:
        return "right" if self.rtl else "left"

    @property
    def end_side(self) -> str:
        return "left" if self.rtl else "right"

    @property
    def anchor(self) -> str:
        return "e" if self.rtl else "w"

    # ---- layout -------------------------------------------------------------

    def _build(self) -> None:
        root = self.root
        self.dialogs.right_to_left[:] = [self.rtl]
        root.title("FrameDoctor")
        root.geometry("1000x700")
        root.minsize(860, 580)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<FocusIn>", self._focused)
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", font=(FONT, 10), rowheight=26)
        style.configure("Treeview.Heading", font=(FONT, 10, "bold"))
        style.configure("Accent.TButton", font=(FONT, 10, "bold"))
        start, end, anchor = self.start_side, self.end_side, self.anchor
        justify = "right" if self.rtl else "left"

        # The buttons and texts at the bottom are packed first, so a small window or many
        # notes shrink the table, never the buttons.
        bottom = ttk.Frame(root, padding=12)
        bottom.pack(side="bottom", fill="x")
        self.apply_button = ttk.Button(bottom, text=self.show(self.t("window.apply")), style="Accent.TButton",
                                       command=self.apply)
        self.apply_button.pack(side=start, ipadx=12, ipady=4)
        self.apply_play_button = ttk.Button(bottom, text=self.show(self.t("window.apply_play")),
                                            command=self.apply_and_play)
        self.apply_play_button.pack(side=start, padx=(8, 0), ipady=4)
        self.verify_button = ttk.Button(bottom, text=self.show(self.t("window.verify")), command=self.verify)
        self.verify_button.pack(side=start, padx=8, ipady=4)
        self.data_label: ttk.Label | None = None
        if self.home is not None:
            from framedoctor.infrastructure.privacy import redact_path

            path = str(redact_path(self.home / "data"))
            if self.rtl:  # a path reads left to right inside the Arabic line, so "%USERPROFILE%" keeps its order
                path = LRE + path + PDF
            self.data_label = ttk.Label(bottom, text=self.show(self.t("window.data", path=path)),
                                        font=(FONT, 9), foreground="#666666")
            self.data_label.pack(side=end)
        # The tools row sits just above the bottom frame; it is packed before the texts for the same reason.
        tools = ttk.Frame(root, padding=(12, 0, 12, 4))
        tools.pack(side="bottom", fill="x")
        self.measure_button = ttk.Button(tools, text=self.show(self.t("window.measure")), command=self.measure)
        self.measure_button.pack(side=start, ipady=2)
        self.background_button = ttk.Button(tools, text=self.show(self.t("window.background")),
                                            command=self.background)
        self.background_button.pack(side=start, padx=8, ipady=2)
        self.clear_cache_button = ttk.Button(tools, text=self.show(self.t("window.clear_cache")),
                                             command=self.clear_cache)
        self.clear_cache_button.pack(side=start, ipady=2)
        self.text_font = tkfont.Font(root=root, family=FONT, size=10)
        # One row per note: its text and, when Windows has a page for it, a button that opens that page.
        self.notes = ttk.Frame(root, padding=(12, 2))
        self.notes.pack(side="bottom", fill="x")
        self._notes: list[tuple[str, gui_model.Note | None]] = []  # (shown text, the note a button belongs to)
        self._note_labels: list[ttk.Label] = []
        self.note_buttons: dict[str, ttk.Button] = {}  # by check id
        self.reason = ttk.Label(root, text="", font=self.text_font, anchor=anchor, justify=justify, padding=(12, 2))
        self.reason.pack(side="bottom", fill="x")

        top = ttk.Frame(root, padding=(12, 12, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text=self.show(self.t("window.game")), font=(FONT, 11)).pack(side=start)
        labels = [gui_model.game_label(gid, name, self.machine.installed, self.lang, self.machine.games)
                  for gid, name in self._choices]
        self.game = ttk.Combobox(top, state="readonly", width=36, height=20, font=(FONT, 11), values=labels)
        self.game.pack(side=start, padx=8)
        self.game.bind("<<ComboboxSelected>>", lambda _e: self.scan())
        ttk.Label(top, text=self.show(self.t("window.mode")), font=(FONT, 11)).pack(side=start, padx=(8, 0))
        self._modes = gui_model.mode_choices(self.lang)
        self.mode = ttk.Combobox(top, state="readonly", width=20, font=(FONT, 11),
                                 values=[name for _, name in self._modes])
        self.mode.current([m for m, _ in self._modes].index(self.prefs.mode))
        self.mode.pack(side=start, padx=8)
        self.mode.bind("<<ComboboxSelected>>", lambda _e: self._mode_chosen())
        self.scan_button = ttk.Button(top, text=self.show(self.t("window.scan")), command=self.scan)
        self.scan_button.pack(side=start)
        self.language = ttk.Combobox(top, state="readonly", width=9, font=(FONT, 10),
                                     values=[LANGUAGE_NAMES[code] for code in LANGUAGES])
        self.language.current(LANGUAGES.index(self.lang))
        self.language.pack(side=end)
        self.language.bind("<<ComboboxSelected>>", lambda _e: self._language_chosen())
        # What is happening (a countdown, a check) has a row of its own: in the top row it got what the boxes left.
        state_row = ttk.Frame(root, padding=(12, 0, 12, 0))
        state_row.pack(fill="x")
        self.state = ttk.Label(state_row, text="", font=(FONT, 10), foreground="#555555", anchor=anchor,
                               justify=justify)
        self.state.pack(fill="x")

        # A game no store lists (or that was not found) is added by choosing its .exe.
        games_row = ttk.Frame(root, padding=(12, 0, 12, 2))
        games_row.pack(fill="x")
        self.add_button = ttk.Button(games_row, text=self.show(self.t("window.add_game")), command=self.add_game)
        self.add_button.pack(side=start)
        self.remove_button = ttk.Button(games_row, text=self.show(self.t("window.remove_game")),
                                        command=self.remove_game)
        self.remove_button.pack(side=start, padx=8)
        self.refresh_button = ttk.Button(games_row, text=self.show(self.t("window.refresh_list")),
                                         command=self.refresh_list)
        self.refresh_button.pack(side=start)
        self.search_button = ttk.Button(games_row, text=self.show(self.t("window.search_pc")), command=self.search_pc)
        self.search_button.pack(side=start, padx=8)
        self.machine_label = ttk.Label(games_row,
                                       text=self.show(gui_model.machine_line(self.machine.hardware, self.lang)),
                                       font=(FONT, 9), foreground="#555555", anchor=anchor)
        self.machine_label.pack(side=end)
        self.summary = ttk.Label(root, text="", font=(FONT, 13, "bold"), anchor=anchor, padding=(12, 4))
        self.summary.pack(fill="x")
        self.blocker = ttk.Label(root, text="", font=(FONT, 10), foreground=COLOURS["warn"], anchor=anchor,
                                 padding=(12, 0))
        self.blocker.pack(fill="x")

        # Every setting of the game's own files, and changing one of them by hand.
        all_row = ttk.Frame(root, padding=(12, 2, 12, 0))
        all_row.pack(fill="x")
        self.show_all_var = tk.BooleanVar(master=root, value=self._show_all)
        self.show_all_check = ttk.Checkbutton(all_row, text=self.show(self.t("window.show_all")),
                                              variable=self.show_all_var, command=self._show_all_chosen)
        self.show_all_check.pack(side=start)
        ttk.Label(all_row, text=self.show(self.t("window.filter"))).pack(side=start, padx=(12, 4))
        self.filter_var = tk.StringVar(master=root, value=self._filter)
        self.filter_entry = ttk.Entry(all_row, textvariable=self.filter_var, width=24)
        self.filter_entry.pack(side=start)
        self.filter_entry.bind("<KeyRelease>", lambda _e: self._filter_typed())
        self.edit_button = ttk.Button(all_row, text=self.show(self.t("window.edit_value")), command=self.edit_selected)
        self.edit_button.pack(side=start, padx=8)
        self.more_label = ttk.Label(all_row, text="", font=(FONT, 9), foreground="#555555", anchor=anchor)
        self.more_label.pack(side=end)

        table = ttk.Frame(root, padding=(12, 6))
        table.pack(fill="both", expand=True)
        columns = [("status", "column.status", 170), ("recommended", "column.recommended", 110),
                   ("current", "column.current", 150), ("label", "column.label", 380)]
        if not self.rtl:
            columns.reverse()  # English reads the setting first, on the left
        self._columns = [c for c, _, _ in columns]
        self.tree = ttk.Treeview(table, columns=self._columns, show="headings", selectmode="browse", height=6)
        for column, heading, width in columns:
            self.tree.heading(column, text=self.show(self.t(heading)), anchor=anchor)
            self.tree.column(column, width=width, anchor=anchor, stretch=column == "label")
        for tag, colour in COLOURS.items():
            self.tree.tag_configure(tag, foreground=colour)
        self.tree.tag_configure("change", font=(FONT, 10, "bold"))
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=end, fill="y")
        self.tree.pack(side=start, fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_reason())
        self.tree.bind("<Double-1>", self._double_clicked)
        self.tree.bind("<Return>", lambda _e: self.edit_selected())

        root.update_idletasks()
        self._width = root.winfo_width() if root.winfo_width() > 1 else 980  # a rebuild keeps the window's size
        self._reason_text = self.t("window.hint")
        root.bind("<Configure>", self._resized)
        self._show_texts()
        self._set_busy(None)

    def _rebuild(self) -> None:
        index = self.game.current()
        for child in list(self.root.winfo_children()):
            if not isinstance(child, tk.Toplevel):
                child.destroy()
        self._build()
        if index >= 0:
            self.game.current(index)
        self._fill(self.report)
        self._set_busy(None)

    def _resized(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        if event.widget is self.root and event.width > 1 and abs(event.width - self._width) > 8:
            self._width = event.width
            self._show_texts()

    def _show_texts(self) -> None:
        width = max(300, self._width - 48)
        self.reason.configure(text=wrap_lines(self._reason_text, self.text_font, width, self.rtl))
        open_width = self.text_font.measure(self.t("notes.open")) + NOTE_BUTTON_PAD
        for label, (text, note) in zip(self._note_labels, self._notes, strict=True):
            room = width - open_width if note is not None and note.page else width
            label.configure(text=wrap_lines(text, self.text_font, max(200, room), self.rtl))

    def _show_notes(self, notes: list[tuple[str, gui_model.Note | None]]) -> None:
        """Rebuild the note rows: the text of each and, for a note with a settings page, its button."""
        for row in self.notes.winfo_children():
            row.destroy()
        self._notes, self._note_labels, self.note_buttons = notes, [], {}
        justify = "right" if self.rtl else "left"
        for text, note in notes:
            row = ttk.Frame(self.notes)
            row.pack(fill="x")
            if note is not None and note.page:
                button = ttk.Button(row, text=self.show(self.t("notes.open")),
                                    command=lambda check_id=note.check_id: self.open_setting(check_id))
                button.pack(side=self.end_side, padx=(8, 0))
                self.note_buttons[note.check_id] = button
            label = ttk.Label(row, text="", font=self.text_font, foreground=COLOURS["warn"], anchor=self.anchor,
                              justify=justify)
            label.pack(side=self.start_side, fill="x", expand=True)
            self._note_labels.append(label)
        self._show_texts()

    # ---- state --------------------------------------------------------------

    def start(self) -> None:
        if self._choices:
            self.game.current(0)  # installed games with a profile of their own come first
            self.scan()

    def _profile(self) -> GameProfile | None:
        if self.report is not None and self._chosen_id() == self.report.profile.game_id:
            return self.report.profile  # the tuned profile on screen
        game_id = self._chosen_id()
        if not game_id:
            return None
        try:
            return profile_for(game_id, self.machine.games)
        except KeyError:
            return None

    def _chosen_id(self) -> str | None:
        index = self.game.current()
        return self._choices[index][0] if 0 <= index < len(self._choices) else None

    def _chosen_mode(self) -> Mode:
        index = self.mode.current()
        return self._modes[index][0] if 0 <= index < len(self._modes) else DEFAULT_MODE

    def _set_busy(self, text: str | None, writing: bool = False) -> None:
        self.busy = text is not None
        self._writing = writing and self.busy
        self.state.configure(text=self.show(text) if text else "")
        no_game = self._chosen_id() is None
        self.scan_button.state(["disabled"] if self.busy or no_game else ["!disabled"])
        self.verify_button.state(["disabled"] if self.busy or no_game else ["!disabled"])
        for box in (self.game, self.mode, self.language):
            box.state(["disabled"] if self.busy else ["!disabled", "readonly"])
        self.add_button.state(["disabled"] if self.busy else ["!disabled"])
        self.refresh_button.state(["disabled"] if self.busy else ["!disabled"])
        added = gui_model.is_added_game(self._chosen_id(), self.machine.games)
        self.remove_button.state(["disabled"] if self.busy or not added else ["!disabled"])
        # While the search runs, its button stops it; otherwise it starts one when the window is free.
        searching = self._search_stop is not None
        self.search_button.configure(text=self.show(self.t("window.stop_search" if searching else "window.search_pc")))
        self.search_button.state(["!disabled"] if searching or not self.busy else ["disabled"])
        blocked = self.report is None or gui_model.apply_blocker(self.report, self.lang) is not None
        self.apply_button.state(["disabled"] if self.busy or blocked else ["!disabled"])
        # Apply and play follows Apply, and needs a game Steam can start.
        can_play = (self.report is not None and not blocked
                    and gui_model.steam_app_id(self.report.profile.game_id, self.machine.games) is not None)
        self.apply_play_button.state(["disabled"] if self.busy or not can_play else ["!disabled"])
        # While a measurement is under way its button stops it and is the one thing left to press.
        measuring = self._measure_stop is not None
        self.measure_button.configure(text=self.show(self.t("window.stop_measure" if measuring else "window.measure")))
        self.measure_button.state(["!disabled"] if measuring or not (self.busy or no_game) else ["disabled"])
        self.background_button.state(["disabled"] if self.busy else ["!disabled"])
        self.clear_cache_button.state(["disabled"] if self.busy else ["!disabled"])
        self.show_all_check.state(["disabled"] if self.busy or self.report is None else ["!disabled"])
        self.filter_entry.state(["disabled"] if self.busy or not self._show_all else ["!disabled"])
        self._update_edit_button()

    def _update_edit_button(self) -> None:
        row = self._selected_row()
        running = self.report is not None and bool(self.report.game.running)
        can_edit = row is not None and row.editable and not running
        self.edit_button.state(["disabled"] if self.busy or not can_edit else ["!disabled"])

    def _fail(self, error: BaseException) -> None:
        title, detail = gui_model.error_text(error, self.lang)
        self.dialogs.warn(title, detail)

    def _crashed(self, error: BaseException) -> None:
        """A fault while showing a result: free the window and say what happened."""
        self._set_busy(None)
        self._fail(error)

    def close(self) -> None:
        if self._measure_stop is not None:
            self._measure_stop.set()
            if self._measure_phase == "capture":  # the capture ends on its own; the window closes when it has
                self._close_after_measure = True
                return
            self._measure_over()  # still counting down: nothing runs yet
        if self._writing:  # a write may be between its log entry and the file; it must finish or be undone
            self.dialogs.warn(self.t("wait.title"), self.t("wait.text"))
            return
        if self._search_stop is not None:  # a search only reads: stop it
            self._search_stop.set()
        self.root.destroy()  # a scan, verify or refresh only reads, so closing leaves nothing half-done

    def _focused(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        # Back from closing the game or Steam: read the files again so the apply button follows.
        if event.widget is self.root and not self.busy and self.report is not None and self.report.game.running:
            self.scan()

    def add_game(self) -> None:
        """Choose a game's .exe: its game joins the list (or the listed game it belongs to is chosen) and is scanned."""
        if self.busy:
            return
        chosen = self.dialogs.choose_exe(self.t("add.title"), self.t("add.kind"))
        if not chosen:
            return
        self._set_busy(self.t("busy.add"), writing=True)  # the list of added games is written
        self.run(lambda: self.actions.add_games([Path(chosen)]), lambda result, error: self._added(result, error, ""))

    def _added(self, result: AddResult | None, error: BaseException | None, partial: str,
               report: bool = False) -> None:
        """After adding one game (Add a game…) or the games ticked in a search's list."""
        self._set_busy(None)
        if error is not None or result is None:
            self._fail(error or ValueError("adding returned no result"))
            return
        self.machine = result.machine
        self._show_games(result.added[0] if result.added else self._chosen_id())
        if not report:  # one game: a failure is the answer
            if result.failures:
                self._fail(result.failures[0][1])
            return
        message = self.t("search.added", count=len(result.added)) + partial
        if result.failures:
            message += "\n\n" + "\n".join(f"{for_line(name)}: {gui_model.error_text(exc, self.lang)[1]}"
                                          for name, exc in result.failures)
        self.dialogs.tell(self.t("search.title"), message)

    def remove_game(self) -> None:
        game_id = self._chosen_id()
        if self.busy or game_id is None or not gui_model.is_added_game(game_id, self.machine.games):
            return
        name = for_line(self.machine.games[game_id].name)
        if not self.dialogs.ask(self.t("title.remove"), self.t("remove.question", game=name)):
            return
        try:
            self.actions.remove_game(game_id)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            return
        self._reload_games(None)

    def refresh_list(self) -> None:
        """Read the stores' lists again; the chosen game stays chosen when it is still there."""
        if self.busy:
            return
        keep = self._chosen_id()
        self._set_busy(self.t("busy.refresh"))
        self.run(self.actions.refresh, lambda machine, error: self._refreshed(machine, error, keep))

    def _refreshed(self, machine: Machine | None, error: BaseException | None, keep: str | None) -> None:
        self._set_busy(None)
        if error is not None or machine is None:
            self._fail(error or ValueError("the list could not be read"))
            return
        self.machine = machine
        self._show_games(keep)

    def search_pc(self) -> None:
        """Look for games outside the stores; the player picks which of them join the list."""
        if self._search_stop is not None:
            self._search_stop.set()  # the button stops a running search
            return
        if self.busy:
            return
        stop = threading.Event()
        self._search_stop = stop
        self._set_busy(self.t("busy.search"))
        self.run(lambda: self.actions.search_disk(stop), self._searched)

    def _searched(self, result: SearchResult | None, error: BaseException | None) -> None:
        self._search_stop = None
        self._set_busy(None)
        if error is not None or result is None:
            self._fail(error or ValueError("the search returned no result"))
            return
        partial = "" if result.complete else "\n" + self.t("search.partial")
        if not result.games:
            self.dialogs.tell(self.t("search.title"), self.t("search.none", folders=result.folders) + partial)
            return
        texts = {key: self.t(text) for key, text in REVIEW_TEXTS.items()}
        chosen = self.dialogs.review_games(texts, gui_model.found_rows(result.games))
        exes = [result.games[i].exe for i in chosen or [] if 0 <= i < len(result.games)]
        if not exes:
            return
        self._set_busy(self.t("busy.add"), writing=True)  # looked at off the window's thread, then the list written
        self.run(lambda: self.actions.add_games(exes), lambda added, error: self._added(added, error, partial, True))

    def _show_games(self, select: str | None) -> None:
        self._choices = gui_model.game_choices(self.machine.installed, self.machine.games)
        self.report = None
        self.changes = None
        self._rebuild()
        ids = [gid for gid, _ in self._choices]
        if ids:
            self.game.current(ids.index(select) if select in ids else 0)
            self.scan()

    def _reload_games(self, select: str | None) -> None:
        try:
            self.machine = self.actions.machine()
        except Exception:  # noqa: BLE001 - keep the list the window has
            pass
        self._show_games(select)

    def _mode_chosen(self) -> None:
        self.prefs.mode = self._chosen_mode()
        self.prefs.save(self.home, "mode")
        self.scan()

    def _language_chosen(self) -> None:
        index = self.language.current()
        if self.busy or not 0 <= index < len(LANGUAGES) or LANGUAGES[index] == self.lang:
            return
        self.prefs.language = LANGUAGES[index]
        self.prefs.save(self.home, "language")
        self._rebuild()

    # ---- actions ------------------------------------------------------------

    def scan(self) -> None:
        game_id = self._chosen_id()
        if self.busy or game_id is None:
            return
        mode = self._chosen_mode()
        self._set_busy(self.t("busy.scan"))
        self.run(lambda: self._scan_job(game_id, mode),
                 lambda result, error: self._scanned(result, error, (game_id, mode)))

    def _scan_job(self, game_id: str, mode: Mode) -> tuple[ScanReport, VerifyResult | None]:
        """The scan, and (only when it worked) what the change log says about the game: this runs off the
        window's thread, and the second part never fails the first."""
        report = self.actions.scan(game_id, mode)
        try:
            changes = self.actions.recorded_changes(report.profile)
        except Exception:  # noqa: BLE001 - the alert is a bonus; a scan is shown without it
            changes = None
        return report, changes

    def _scanned(self, result: tuple[ScanReport, VerifyResult | None] | None, error: BaseException | None,
                 requested: tuple[str, Mode] | None = None) -> None:
        report, changes = result if error is None and result is not None else (None, None)
        self.report, self.changes = report, changes
        self._set_busy(None)
        if self.report is None:
            self._fill(None)
            self._fail(error or ValueError("the scan returned no result"))
            return
        game_id = self.report.profile.game_id
        if game_id != self._show_all_game:  # chosen once per game: a rescan or a new mode keeps the player's choice
            self._show_all_game = game_id
            # Nothing left to change: every setting of the game's files, to change one by hand.
            self._show_all = self.report.profile.catalog_mode is not None and not gui_model.plan(self.report)
            self.show_all_var.set(self._show_all)
        self._fill(self.report)
        self._set_busy(None)  # the apply button follows the new report
        if requested is not None and requested != (self._chosen_id(), self._chosen_mode()):
            self.scan()  # the choice changed while this scan ran: show the chosen game and mode, not this one

    def _fill_rows(self, report: ScanReport | None) -> None:
        self.tree.delete(*self.tree.get_children())
        self._shown = []
        self.more_label.configure(text="")
        if report is None:
            return
        if self._show_all:
            self._shown, total = gui_model.all_rows(report, self.lang, self._filter)
            if total > len(self._shown):
                self.more_label.configure(text=self.show(self.t("rows.more", shown=len(self._shown), count=total)))
        else:
            self._shown = gui_model.rows(report, self.lang)
        for index, row in enumerate(self._shown):
            cells = {"status": self.show(row.status), "recommended": row.recommended, "current": row.current,
                     "label": row.label}
            self.tree.insert("", "end", iid=str(index), values=[cells[c] for c in self._columns], tags=(row.tag,))

    def _fill(self, report: ScanReport | None) -> None:
        self._fill_rows(report)
        if report is None:
            self.summary.configure(text="")
            self.blocker.configure(text="")
            self._reason_text = self.t("window.hint")
            self._show_notes([])
            return
        self.summary.configure(text=self.show(gui_model.summary(report, self.lang)))
        blocker = gui_model.apply_blocker(report, self.lang)
        nothing = tr("nothing_to_apply", self.lang)
        self.blocker.configure(text="" if blocker in (None, nothing) else self.show(blocker))
        notes = gui_model.notes(report, self.lang)
        shown: list[tuple[str, gui_model.Note | None]] = [(f"• {n.text}", n) for n in notes[:MAX_NOTES]]
        if len(notes) > MAX_NOTES:
            shown.append((self.t("notes.more", count=len(notes) - MAX_NOTES,
                                 command=command(f"scan {report.profile.game_id}")), None))
        files = gui_model.file_notes(report, self.lang)  # why a file was not read: the summary points here
        shown[0:0] = [(f"• {text}", None) for text in files[:MAX_NOTES]]
        about_game = gui_model.profile_note(report, self.lang)
        if about_game:
            shown.insert(0, (f"• {about_game}", None))  # no button: there is no setting to open
        lost = gui_model.lost_note(self.changes, report.profile.name, self.lang)
        if lost:
            shown.insert(0, (f"• {lost}", None))  # first: it asks the player to act
        self._reason_text = self.t("window.hint")
        self._show_notes(shown)

    def open_setting(self, check_id: str) -> None:
        """The button of a note: open its Windows settings page. It returns at once, so it runs here."""
        try:
            self.actions.open_setting(check_id)
        except (OSError, ValueError) as error:
            self._fail(error)

    def _selected_row(self) -> gui_model.Row | None:
        if self.report is None:
            return None
        selected = self.tree.selection()
        if selected and selected[0].isdigit() and int(selected[0]) < len(self._shown):
            return self._shown[int(selected[0])]
        return None

    def _show_reason(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        lines = [row.reason, f"({row.label})"] if row.reason else [row.label]  # the menu label on a line of its own
        if row.file_label:
            lines.append(self.t("row.file", file=row.file_label))
        if row.note:
            lines.append(row.note)
        self._reason_text = "\n".join(lines)
        self._show_texts()
        self._update_edit_button()

    def _show_all_chosen(self) -> None:
        self._show_all = bool(self.show_all_var.get())
        self._fill_rows(self.report)
        self._set_busy(None)

    def _filter_typed(self) -> None:
        """The table follows the filter a moment after the last key, not at every key of a long word."""
        if self._filter_after is not None:
            self.root.after_cancel(self._filter_after)
        self._filter_after = self.root.after(250, self._filter_now)

    def _filter_now(self) -> None:
        self._filter_after = None
        self._filter = self.filter_var.get()
        if self._show_all and not self.busy:
            self._fill_rows(self.report)

    def _double_clicked(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        """Change the setting under the pointer; a double-click on a heading or an empty area changes nothing."""
        row = self.tree.identify_row(event.y)
        if not row or self.tree.identify_region(event.x, event.y) not in ("cell", "tree"):
            return
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.edit_selected()

    def edit_selected(self) -> None:
        """Change the selected setting to a typed value: the same confirmation and apply step as the suggestions,
        for that one setting."""
        row = self._selected_row()
        if self.busy or self.report is None or row is None:
            return
        if not row.editable:
            if row.note:
                self.dialogs.tell(self.t("title.cannot_edit"), row.note)
            return
        if self.report.game.running:
            self.dialogs.warn(self.t("title.cannot_edit"), gui_model.apply_blocker(self.report, self.lang) or "")
            return
        current = gui_model.current_value(self.report, row.file_id or "", row.key) or ""
        typed = self.dialogs.edit_value(self.t("title.edit"), gui_model.edit_prompt(self.report, row, self.lang),
                                        current)
        if typed is None:
            return
        try:
            profile, tweak = gui_model.hand_plan(self.report, row, typed)
        except HandEditError as refused:
            self.dialogs.warn(self.t("title.cannot_edit"), gui_model.hand_problem(refused, self.lang))
            return
        text = gui_model.confirmation(profile, [tweak], self.lang, self._chosen_mode())
        if not self.dialogs.ask(self.t("title.confirm"), text):
            return
        self._set_busy(self.t("busy.apply"), writing=True)
        self.run(lambda: self.actions.apply(profile, [tweak]), lambda result, error: self._applied(result, error))

    def apply(self) -> None:
        self._apply(play=False)

    def apply_and_play(self) -> None:
        """Apply, and when that worked start the game through Steam (only for a game Steam lists)."""
        self._apply(play=True)

    def _apply(self, play: bool) -> None:
        if self.busy or self.report is None or gui_model.apply_blocker(self.report, self.lang) is not None:
            return
        profile, tweaks = self.report.profile, gui_model.plan(self.report)
        app_id = gui_model.steam_app_id(profile.game_id, self.machine.games) if play else None
        if play and app_id is None:
            return
        text = gui_model.confirmation(profile, tweaks, self.lang, self._chosen_mode(), then_play=play)
        if not self.dialogs.ask(self.t("title.confirm"), text):
            return
        self._set_busy(self.t("busy.apply"), writing=True)
        self.run(lambda: self.actions.apply(profile, tweaks), lambda result, error: self._applied(result, error, app_id))

    def _applied(self, result: ApplyResult | None, error: BaseException | None, play_app_id: str | None = None) -> None:
        self._set_busy(None)
        try:
            if error is not None or result is None:
                self._fail(error or ValueError("apply returned no result"))  # a failed apply never starts the game
                return
            playing = False
            if play_app_id is not None:
                try:
                    self.actions.play(play_app_id)
                    playing = True
                except Exception as launch_error:  # noqa: BLE001 - whatever stops the game starting, the changes were written
                    self.dialogs.warn(self.t("error.launch"), gui_model.error_text(launch_error, self.lang)[1])
            labels = {f.file_id: f.description for f in self.report.profile.files} if self.report else {}
            self.dialogs.tell(self.t("title.applied"), gui_model.applied_text(result, self.lang, playing, labels))
        finally:
            self.scan()

    def verify(self) -> None:
        profile = self._profile()
        if self.busy or profile is None:
            return
        self._set_busy(self.t("busy.verify"))
        self.run(lambda: self.actions.verify(profile), self._verified)

    def _verified(self, result: VerifyResult | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or result is None:
            self._fail(error or ValueError("verify returned no result"))
        else:
            self.dialogs.tell(self.t("title.verified"), gui_model.verified_text(result, self.lang))

    # ---- background apps ------------------------------------------------------

    def background(self) -> None:
        """List the programs using CPU or memory in the background. It only reads; nothing is closed."""
        if self.busy:
            return
        profile = self._profile()  # the game's own programs are left out of the list
        self._set_busy(self.t("busy.background"))
        self.run(lambda: self.actions.background_apps(profile), self._background_done)

    def _background_done(self, apps: list[BackgroundApp] | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or apps is None:
            self._fail(error or ValueError("the check returned no result"))
        else:
            self.dialogs.tell(self.t("background.title"), gui_model.background_text(apps, self.lang))

    # ---- clear cache ----------------------------------------------------------

    def clear_cache(self) -> None:
        """Remove the saved scans, full recordings and leftovers FrameDoctor can rebuild, after asking."""
        if self.busy:
            return
        self._set_busy(self.t("busy.cache"))
        self.run(self.actions.cache_contents, self._cache_counted)

    def _cache_counted(self, contents: CacheContents | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or contents is None:
            self._cache_failed(error or ValueError("the check returned no result"))
            return
        title = self.t("cache.title")
        if contents.count == 0:
            self.dialogs.tell(title, self.t("cache.empty"))
            return
        if not self.dialogs.ask(title, gui_model.cache_question(contents, self.lang)):
            return
        self._set_busy(self.t("busy.clearing"), writing=True)  # files are deleted: the window waits for it
        self.run(self.actions.clear_cache, self._cache_cleared)

    def _cache_cleared(self, result: ClearResult | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or result is None:
            self._cache_failed(error or ValueError("clearing returned no result"))
            return
        self.dialogs.tell(self.t("cache.title"), gui_model.cache_done_text(result, self.lang))

    def _cache_failed(self, error: BaseException) -> None:
        """The reason under the cache's own title (a running measurement, a folder that cannot be read)."""
        self.dialogs.warn(self.t("cache.title"), gui_model.error_text(error, self.lang)[1])

    # ---- measuring ------------------------------------------------------------

    def measure(self) -> None:
        """Measure the chosen game for a minute. While one is under way this button stops it."""
        if self._measure_stop is not None:
            self._measure_stop.set()  # during the countdown the next tick cancels; during the capture it ends it
            return
        profile = self._profile()
        if self.busy or profile is None:
            return
        name = for_line(profile.name)
        if not profile.capture_names:
            self.dialogs.tell(self.t("measure.title"), self.t("measure.no_exe", game=name))
            return
        self._set_busy("")  # the checks are quick: no text to show
        self.run(self.actions.capture_ready, lambda ready, error: self._measure_ready(profile, ready, error))

    def _measure_ready(self, profile: GameProfile, ready: str | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or ready is None:
            self._fail(error or ValueError("the check returned no answer"))
            return
        title = self.t("measure.title")
        if ready == "no_permission":
            # Granting it is a security change: the window shows the command and the player decides.
            command = LRE + ADD_TO_GROUP_COMMAND + PDF if self.rtl else ADD_TO_GROUP_COMMAND  # Latin inside Arabic
            self.dialogs.warn(title, self.t("measure.permission", command=command))
            return
        if ready == "no_tool":
            if not self.dialogs.ask(title, self.t("measure.install", version=PRESENTMON.version)):
                return
            self._set_busy(self.t("busy.install"), writing=True)  # the tool is written under the data folder
            self.run(self.actions.install_presentmon, lambda _done, err: self._measure_installed(profile, err))
            return
        self._measure_check_running(profile)

    def _measure_installed(self, profile: GameProfile, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None:
            self._fail(error)
            return
        self._measure_check_running(profile)

    def _measure_check_running(self, profile: GameProfile) -> None:
        self._set_busy("")
        self.run(lambda: self.actions.game_running(profile),
                 lambda running, error: self._measure_running(profile, running, error))

    def _measure_running(self, profile: GameProfile, running: bool | None, error: BaseException | None) -> None:
        self._set_busy(None)
        if error is not None or running is None:
            self._fail(error or ValueError("the check returned no answer"))
            return
        title = self.t("measure.title")
        if not running:
            self.dialogs.tell(title, self.t("measure.not_running", game=for_line(profile.name)))
            return
        if not self.dialogs.ask(title, self.t("measure.ready", seconds=MEASURE_DELAY_S, duration=MEASURE_SECONDS)):
            return
        self._measure_stop = threading.Event()
        self._measure_profile = profile
        self._measure_phase, self._measure_left = "wait", MEASURE_DELAY_S
        self._set_busy(self.t("busy.measure_wait", seconds=self._measure_left))
        self._measure_tick_id = self.root.after(TICK_MS, self._measure_tick)

    def _measure_tick(self) -> None:
        """One step of the countdown: the wait before the start, then the seconds left of the capture."""
        self._measure_tick_id = None
        stop, profile = self._measure_stop, self._measure_profile
        if stop is None or profile is None:
            return
        if self._measure_phase == "wait":
            if stop.is_set():  # stopped before it began: nothing ran
                self._measure_over()
                self.dialogs.tell(self.t("measure.title"), self.t("measure.stopped"))
                return
            self._measure_left -= 1
            if self._measure_left > 0:
                self.state.configure(text=self.show(self.t("busy.measure_wait", seconds=self._measure_left)))
                self._measure_tick_id = self.root.after(TICK_MS, self._measure_tick)
                return
            self._measure_phase, self._measure_left = "capture", MEASURE_SECONDS
            self.state.configure(text=self.show(self.t("busy.measure", seconds=self._measure_left)))
            self._measure_tick_id = self.root.after(TICK_MS, self._measure_tick)
            self.run(lambda: self.actions.measure(profile, MEASURE_SECONDS, stop), self._measured)
            return
        self._measure_left = max(0, self._measure_left - 1)
        self.state.configure(text=self.show(self.t("busy.measure", seconds=self._measure_left)))
        self._measure_tick_id = self.root.after(TICK_MS, self._measure_tick)

    def _measure_over(self) -> None:
        """Back to the idle window after a measurement ended, was stopped or failed."""
        if self._measure_tick_id is not None:
            self.root.after_cancel(self._measure_tick_id)
        self._measure_tick_id = None
        self._measure_stop = None
        self._measure_profile = None
        self._measure_phase = ""
        self._set_busy(None)

    def _measured(self, result: MeasureResult | None, error: BaseException | None) -> None:
        profile = self._measure_profile
        self._measure_over()
        if self._close_after_measure:
            self.root.destroy()  # the player closed the window meanwhile; whatever was measured is already kept
            return
        title = self.t("measure.title")
        if isinstance(error, CaptureCancelledError):
            self.dialogs.tell(title, self.t("measure.stopped"))
        elif error is not None or result is None or profile is None:
            self._fail(error or ValueError("the measurement returned no result"))
        else:
            self.dialogs.tell(title, gui_model.measure_text(result, profile.name, self.lang))


def _sharp_text() -> None:
    """Ask Windows for real pixels instead of a blurry scaled window on high-DPI screens."""
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


def _window_icon(root: tk.Tk) -> None:
    """The app icon, when it ships next to the program (packaged builds) or in the source tree."""
    import sys

    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    for candidate in (base / "FrameDoctor.ico", base / "assets" / "FrameDoctor.ico"):
        if candidate.is_file():
            try:
                root.iconbitmap(default=str(candidate))
            except tk.TclError:
                pass
            return


def main() -> int:
    _sharp_text()
    home = gui_home()
    root = tk.Tk()
    _window_icon(root)
    window = SettingsWindow(root, RealActions(home), home=home)
    root.after(50, window.start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

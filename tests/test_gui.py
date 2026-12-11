"""The settings window with fake actions: what each button does and when it is allowed."""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from framedoctor.application.apply_ports import ApplyResult, ChangeRecord, VerifyCheck, VerifyResult
from framedoctor.application.errors import (
    CaptureCancelledError,
    GameRunningError,
    TargetNotRunningError,
    ToolDownloadError,
)
from framedoctor.application.measure import MeasureResult
from framedoctor.application.scan import FoundFile, GameFiles, ScanReport
from framedoctor.domain.background import BackgroundApp
from framedoctor.domain.measurements import Measurement
from framedoctor.infrastructure.cache_files import CacheContents, ClearResult
from framedoctor.domain.profiles import (
    APEX,
    THE_FINALS,
    GameProfile,
    Mode,
    compare_settings,
    get_profile,
    proposed_changes,
    tuned_profile,
)
from framedoctor.domain.tweaks import Tweak
from framedoctor.domain.system import ADD_TO_GROUP_COMMAND
from framedoctor.presentation import gui, gui_model
from framedoctor.presentation.i18n import tr
from framedoctor.presentation.gui import PDF, RLE, Dialogs, Machine, SettingsWindow, rtl, rtl_lines

VIDEO = {"setting.csm_coverage": "1", "setting.mat_vsync_mode": "0", "setting.particle_cpu_level": "2"}


def scan_of(profile: GameProfile, running: tuple[str, ...] = ()) -> ScanReport:
    values = ({"videoconfig": dict(VIDEO), "settings_cfg": {"gfx_nvnUseLowLatency": "1"}}
              if profile is APEX else {})
    comparisons = tuple(compare_settings(profile, values))
    files = tuple(FoundFile(f, Path(f), f, True, v) for f, v in values.items())
    return ScanReport(profile, GameFiles(files, running=running), comparisons, tuple(proposed_changes(comparisons)), ())


RECORD = ChangeRecord(change_id="20260102T030405-videoconfig", game_id="apex", file_id="videoconfig",
                      base="saved_games", relative="x", original_sha256="a" * 64, tweaks=(), created_at="t",
                      state="applied", applied_sha256="b" * 64)


class FakeActions:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.running: tuple[str, ...] = ()
        self.changes: VerifyResult | None = None  # what the change log says about the game
        self.apply_error: BaseException | None = None
        self.modes: list[Mode] = []
        self.installed: dict[str, bool] = {}
        self.ready = "ok"  # what capture_ready says: "ok", "no_permission" or "no_tool"
        self.game_up = True  # whether the game is running
        self.install_error: BaseException | None = None
        self.measure_result: MeasureResult | None = None
        self.measure_error: BaseException | None = None
        self.while_measuring: Callable[[threading.Event], None] | None = None  # runs inside the measurement
        self.opened: list[str] = []  # the check ids whose settings page was asked for
        self.open_error: BaseException | None = None
        self.apps: list[BackgroundApp] = []
        self.apps_error: BaseException | None = None
        self.play_error: BaseException | None = None
        self.cache = CacheContents()  # what Clear cache would remove
        self.cache_error: BaseException | None = None
        self.clear_error: BaseException | None = None
        self.clear_result = ClearResult(0, 0)

    def machine(self) -> Machine:
        return Machine(installed=self.installed)

    def open_setting(self, check_id: str) -> None:
        self.calls.append(("open_setting", check_id))
        if self.open_error is not None:
            raise self.open_error
        self.opened.append(check_id)

    def play(self, app_id: str) -> None:
        self.calls.append(("play", app_id))
        if self.play_error is not None:
            raise self.play_error

    def cache_contents(self) -> CacheContents:
        self.calls.append(("cache_contents",))
        if self.cache_error is not None:
            raise self.cache_error
        return self.cache

    def clear_cache(self) -> ClearResult:
        self.calls.append(("clear_cache",))
        if self.clear_error is not None:
            raise self.clear_error
        return self.clear_result

    def background_apps(self, profile: GameProfile | None) -> list[BackgroundApp]:
        self.calls.append(("background_apps", profile.game_id if profile else None))
        if self.apps_error is not None:
            raise self.apps_error
        return self.apps

    def capture_ready(self) -> str:
        self.calls.append(("capture_ready",))
        return self.ready

    def install_presentmon(self) -> None:
        self.calls.append(("install_presentmon",))
        if self.install_error is not None:
            raise self.install_error
        self.ready = "ok"

    def game_running(self, profile: GameProfile) -> bool:
        self.calls.append(("game_running", profile.game_id))
        return self.game_up

    def measure(self, profile: GameProfile, seconds: float, stop: threading.Event) -> MeasureResult:
        self.calls.append(("measure", profile.game_id, seconds))
        if self.while_measuring is not None:
            self.while_measuring(stop)
        if self.measure_error is not None:
            raise self.measure_error
        return self.measure_result or MeasureResult(
            Measurement(profile.game_id, "2026-03-10T20:00:00+00:00", 60.0, 143.6, 91.4, 8600, "20260310-200000"),
            None, "first", ())

    def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
        self.calls.append(("scan", game_id))
        self.modes.append(mode)
        return scan_of(get_profile(game_id) if mode is Mode.PERFORMANCE else tuned_profile(game_id, mode),
                       self.running)

    def apply(self, profile: GameProfile, tweaks: list[Tweak]) -> ApplyResult:
        self.calls.append(("apply", profile.game_id, tuple(t.key for t in tweaks)))
        if self.apply_error is not None:
            raise self.apply_error
        return ApplyResult(records=(RECORD,))

    def recorded_changes(self, profile: GameProfile) -> VerifyResult | None:
        self.calls.append(("recorded_changes", profile.game_id))
        return self.changes

    def verify(self, profile: GameProfile) -> VerifyResult:
        self.calls.append(("verify", profile.game_id))
        return VerifyResult(checks=(VerifyCheck("videoconfig", "setting.csm_coverage", "0", "1", "0", "kept"),),
                            file_changed_since_apply=False)


class Script:
    """Answers the window's questions and records what it showed."""

    def __init__(self, answers: list[bool] | None = None) -> None:
        self.answers = list(answers or [])
        self.shown: list[tuple[str, str, str]] = []

    def dialogs(self) -> Dialogs:
        def ask(title: str, text: str) -> bool:
            self.shown.append(("ask", title, text))
            return self.answers.pop(0)

        return Dialogs(ask, lambda t, x: self.shown.append(("tell", t, x)),
                       lambda t, x: self.shown.append(("warn", t, x)))


def plain(text: str) -> str:
    """Shown text without the direction marks and line breaks the window adds."""
    return " ".join(text.replace(RLE, "").replace(PDF, "").split("\n"))


def at_once(work: Callable[[], Any], done: Callable[[Any, BaseException | None], None]) -> None:
    try:
        value = work()
    except Exception as exc:  # noqa: BLE001
        done(None, exc)
        return
    done(value, None)


@pytest.fixture
def app(tk_app: tk.Tk) -> tk.Tk:
    return tk_app  # the run's one Tcl interpreter (conftest)


@pytest.fixture
def root(app: tk.Tk) -> Iterator[tk.Toplevel]:
    window = tk.Toplevel(app)
    window.withdraw()
    yield window
    window.destroy()


def open_window(root: tk.Toplevel, actions: FakeActions, script: Script, game: str = "Apex Legends") -> SettingsWindow:
    window = SettingsWindow(root, actions, script.dialogs(), at_once)
    window.start()
    names = [name for _, name in gui_model.game_choices()]
    window.game.current(names.index(game))
    window.scan()
    return window


def enabled(button: Any) -> bool:
    return not button.instate(["disabled"])


def test_choosing_a_game_scans_it_and_fills_the_table(root: tk.Toplevel) -> None:
    actions = FakeActions()
    window = open_window(root, actions, Script())
    assert ("scan", "apex") in actions.calls
    assert len(window.tree.get_children()) == len(APEX.recommendations)
    assert window.summary.cget("text") == rtl(gui_model.summary(scan_of(APEX)))
    assert enabled(window.apply_button)


def test_apply_writes_only_after_the_user_agrees(root: tk.Toplevel) -> None:
    actions = FakeActions()
    script = Script(answers=[False, True])
    window = open_window(root, actions, script)
    window.apply()
    assert not any(c[0] == "apply" for c in actions.calls)  # said no
    window.apply()
    planned = tuple(t.key for t in gui_model.plan(scan_of(APEX)))
    assert ("apply", "apex", planned) in actions.calls
    assert script.shown[-1][:2] == ("tell", "تم التطبيق")
    assert actions.calls[-2:] == [("scan", "apex"), ("recorded_changes", "apex")]  # the table shows the new state


def test_apply_is_off_while_the_game_or_launcher_runs(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.running = ("steam.exe",)
    window = open_window(root, actions, Script())
    assert not enabled(window.apply_button)
    assert "steam.exe" in window.blocker.cget("text")
    window.apply()
    assert not any(c[0] == "apply" for c in actions.calls)


def test_apply_is_off_when_nothing_differs(root: tk.Toplevel) -> None:
    window = open_window(root, FakeActions(), Script(), game="THE FINALS")
    assert not enabled(window.apply_button)
    assert window.summary.cget("text") == rtl(gui_model.summary(scan_of(THE_FINALS)))


def test_a_failed_apply_is_shown_and_the_table_is_scanned_again(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.apply_error = GameRunningError("close r5apex.exe first")
    script = Script(answers=[True])
    open_window(root, actions, script).apply()
    assert ("warn", "اللعبة أو مشغّلها يعمل", "close r5apex.exe first") in script.shown
    assert actions.calls[-2:] == [("scan", "apex"), ("recorded_changes", "apex")]  # scanned again, with the log


def test_verify_reports_what_survived(root: tk.Toplevel) -> None:
    script = Script()
    open_window(root, FakeActions(), script).verify()
    assert script.shown[-1][:2] == ("tell", "نتيجة التحقق") and "باقٍ" in script.shown[-1][2]


def test_selecting_a_row_shows_why_its_value_is_recommended(root: tk.Toplevel) -> None:
    window = open_window(root, FakeActions(), Script())
    first = window.tree.get_children()[0]
    window.tree.selection_set(first)
    window.root.update()
    row = gui_model.rows(scan_of(APEX))[0]
    assert plain(window.reason.cget("text")) == f"{row.reason} ({row.label})"


def test_a_game_chosen_during_a_scan_is_the_one_shown(root: tk.Toplevel) -> None:
    # The scan of the first game finishes after the choice moved on; the table must follow the choice.
    actions = FakeActions()
    pending: list[tuple[Callable[[], Any], Callable[[Any, BaseException | None], None]]] = []
    window = SettingsWindow(root, actions, Script().dialogs(), lambda work, done: pending.append((work, done)))
    window.start()  # the scan of the first game starts
    names = [name for _, name in gui_model.game_choices()]
    window.game.current(names.index("THE FINALS"))
    while pending:
        work, done = pending.pop(0)
        done(work(), None)
    assert window.report is not None and window.report.profile is THE_FINALS
    assert len(window.tree.get_children()) == len(THE_FINALS.recommendations)


def test_a_failed_scan_clears_the_table_and_says_why(root: tk.Toplevel) -> None:
    class Broken(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            raise OSError(5, "Access is denied")

    script = Script()
    window = open_window(root, Broken(), script)
    assert window.tree.get_children() == () and not enabled(window.apply_button)
    assert script.shown[-1][:2] == ("warn", "خطأ في القراءة أو الكتابة")


def test_long_text_is_wrapped_into_lines_that_each_read_right_to_left(app: tk.Tk) -> None:
    import tkinter.font as tkfont

    font = tkfont.Font(root=app, family="Segoe UI", size=10)
    text = "تغطية ظلال الشمس الأوسع تضيف طبقات ظل يرسمها المعالج وكرت الشاشة في كل إطار (Sun Shadow Coverage: Low)"
    shown = rtl_lines(text, font, 200)
    lines = shown.split("\n")
    assert len(lines) > 1 and all(line.startswith(RLE) and line.endswith(PDF) for line in lines)
    assert all(font.measure(line) <= 200 for line in lines if " " in line)
    assert plain(shown) == text


@pytest.mark.parametrize("width", [150, 200, 260])
def test_a_command_cut_across_lines_stays_left_to_right_on_every_line(app: tk.Tk, width: int) -> None:
    import tkinter.font as tkfont

    font = tkfont.Font(root=app, family="Segoe UI", size=10)
    text = "شغّل الأمر: " + gui_model.LRE + ADD_TO_GROUP_COMMAND + gui_model.PDF + " ثم أعد التشغيل"
    command_words = set(ADD_TO_GROUP_COMMAND.split(" "))
    seen = set()
    for line in rtl_lines(text, font, width).split("\n"):
        stack: list[str] = []  # the embeddings open at each word
        word, inner = "", None
        for ch in line + " ":
            if ch in (RLE, gui_model.LRE):
                stack.append(ch)
            elif ch == PDF:
                if stack:
                    stack.pop()
            elif ch == " ":
                if word in command_words:
                    seen.add(word)
                    assert inner == gui_model.LRE, (word, line)
                word = ""
            else:
                if not word:
                    inner = stack[-1] if stack else None
                word += ch
    assert seen == command_words


def pump_until(window: SettingsWindow, condition: Callable[[], bool], seconds: float = 5.0) -> None:
    import time

    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        window.root.update()
        time.sleep(0.02)


@pytest.mark.parametrize("raised", [KeyboardInterrupt(), SystemExit(3), RuntimeError("boom")])
def test_any_failure_in_the_background_frees_the_window(root: tk.Toplevel, raised: BaseException) -> None:
    from framedoctor.presentation.gui import ThreadRunner

    class Raises(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            raise raised

    script = Script()
    window = SettingsWindow(root, Raises(), script.dialogs())
    window.run = ThreadRunner(root, window._crashed)
    window.start()
    pump_until(window, lambda: not window.busy and bool(script.shown))
    assert not window.busy and enabled(window.scan_button)
    assert script.shown and script.shown[-1][0] == "warn"


def test_a_fault_while_showing_a_result_frees_the_window(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.presentation.gui import ThreadRunner

    def broken(_report: ScanReport) -> list[gui_model.Row]:
        raise KeyError("unexpected status")

    monkeypatch.setattr(gui_model, "rows", broken)
    script = Script()
    window = SettingsWindow(root, FakeActions(), script.dialogs())
    window.run = ThreadRunner(root, window._crashed)
    window.start()
    pump_until(window, lambda: not window.busy and bool(script.shown))
    assert not window.busy and script.shown[-1][0] == "warn"


def test_a_thread_that_cannot_be_started_frees_the_window(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from framedoctor.presentation.gui import ThreadRunner

    script = Script()
    window = SettingsWindow(root, FakeActions(), script.dialogs())
    window.run = ThreadRunner(root, window._crashed)

    def no_thread(_thread: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", no_thread)
    window.start()
    monkeypatch.undo()
    pump_until(window, lambda: not window.busy and bool(script.shown))
    assert not window.busy and enabled(window.scan_button)
    assert script.shown and script.shown[-1][0] == "warn"


class ReadOnlyActions(FakeActions):
    def refresh(self) -> Any:
        from framedoctor.presentation.gui import Machine

        return Machine()

    def search_disk(self, stop: Any) -> Any:
        from framedoctor.infrastructure.games.disk_search import SearchResult

        return SearchResult((), 0, True)


@pytest.mark.parametrize("action", ["scan", "verify", "refresh_list", "search_pc"])
def test_the_window_closes_at_once_during_work_that_only_reads(root: tk.Toplevel, action: str) -> None:
    pending: list[tuple[Callable[[], Any], Callable[[Any, BaseException | None], None]]] = []
    script = Script()
    window = SettingsWindow(root, ReadOnlyActions(), script.dialogs(), at_once)
    window.start()
    window.run = lambda work, done: pending.append((work, done))
    getattr(window, action)()
    assert window.busy and pending
    window.close()
    assert not root.winfo_exists() and not [s for s in script.shown if s[0] == "warn"]


@pytest.mark.parametrize("action", ["apply", "add_game"])
def test_the_window_stays_open_while_any_write_runs(root: tk.Toplevel, action: str, tmp_path: Path) -> None:
    pending: list[tuple[Callable[[], Any], Callable[[Any, BaseException | None], None]]] = []
    script = Script(answers=[True, True])
    dialogs = script.dialogs()
    dialogs.choose_exe = lambda title, kind: str(tmp_path / "game.exe")  # type: ignore[method-assign]
    window = SettingsWindow(root, FakeActions(), dialogs, at_once)
    window.start()
    window.run = lambda work, done: pending.append((work, done))
    getattr(window, action)()
    assert window.busy and pending
    window.close()
    assert root.winfo_exists() and script.shown[-1][:2] == ("warn", "انتظر")


def test_the_window_stays_open_while_a_write_runs(root: tk.Toplevel) -> None:
    pending: list[tuple[Callable[[], Any], Callable[[Any, BaseException | None], None]]] = []
    script = Script(answers=[True])
    window = SettingsWindow(root, FakeActions(), script.dialogs(), at_once)
    window.start()
    window.run = lambda work, done: pending.append((work, done))
    window.apply()
    assert window.busy
    window.close()
    assert root.winfo_exists() and script.shown[-1][:2] == ("warn", "انتظر")
    work, done = pending.pop(0)
    window.run = at_once
    done(work(), None)
    assert not window.busy


def test_verify_waits_for_a_chosen_game(root: tk.Toplevel) -> None:
    actions = FakeActions()
    script = Script(answers=[True])
    window = SettingsWindow(root, actions, script.dialogs(), at_once)  # start() not run yet: no game chosen
    assert not enabled(window.verify_button)
    window.verify()
    assert actions.calls == [] and script.shown == []


def test_a_failed_scan_also_clears_the_explanation(root: tk.Toplevel) -> None:
    class FailsLater(FakeActions):
        failing = False

        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            if self.failing:
                raise OSError(5, "Access is denied")
            return super().scan(game_id, mode)

    actions = FailsLater()
    window = open_window(root, actions, Script())
    window.tree.selection_set(window.tree.get_children()[0])
    window.root.update()
    assert plain(window.reason.cget("text")) != gui_model_hint()
    actions.failing = True
    window.scan()
    assert plain(window.reason.cget("text")) == gui_model_hint()


def gui_model_hint() -> str:
    from framedoctor.presentation.gui import HINT

    return HINT


def test_returning_to_the_window_reads_the_files_again_while_the_game_ran(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.running = ("steam.exe",)
    window = open_window(root, actions, Script())
    before = len([c for c in actions.calls if c[0] == "scan"])
    actions.running = ()
    root.event_generate("<FocusIn>")
    assert len([c for c in actions.calls if c[0] == "scan"]) == before + 1
    assert enabled(window.apply_button)


def test_the_buttons_stay_visible_in_a_small_window_with_many_notes(root: tk.Toplevel) -> None:
    from framedoctor.domain.system import CheckStatus, SystemCheck

    class ManyNotes(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            report = super().scan(game_id, mode)
            checks = tuple(SystemCheck(f"c{i}", CheckStatus.WARN, "x", "تنبيه طويل " * 12) for i in range(9))
            return ScanReport(report.profile, report.game, report.comparisons, report.proposed, checks)

    window = open_window(root, ManyNotes(), Script())
    root.deiconify()
    root.geometry("820x560")
    root.update()
    try:
        bottom = window.apply_button.winfo_rooty() + window.apply_button.winfo_height()
        assert window.apply_button.winfo_height() >= 20
        assert bottom <= root.winfo_rooty() + root.winfo_height()
        tools_bottom = window.measure_button.winfo_rooty() + window.measure_button.winfo_height()
        assert window.measure_button.winfo_height() >= 20
        assert tools_bottom <= window.apply_button.winfo_rooty()  # the tools row sits just above the bottom frame
        assert shown_notes(window).count("•") == 5  # four warnings and "and 5 more"
    finally:
        root.withdraw()


def test_the_window_keeps_its_data_in_one_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.presentation.gui import gui_home

    monkeypatch.delenv("FRAMEDOCTOR_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert gui_home(tmp_path / "Desktop") == tmp_path / "local" / "FrameDoctor"  # an unrelated start folder
    home = tmp_path / "FrameDoctor"
    (home / "data").mkdir(parents=True)
    # A folder merely named "data" (a game folder, a project) is not a FrameDoctor home.
    assert gui_home(home) == tmp_path / "local" / "FrameDoctor"
    (home / "data" / "changes").mkdir()
    assert gui_home(home) == home.resolve()  # a folder that already holds FrameDoctor data
    monkeypatch.setenv("FRAMEDOCTOR_HOME", str(tmp_path / "chosen"))
    assert gui_home(home) == (tmp_path / "chosen").resolve()


@pytest.mark.parametrize("value", ["   ", '"{chosen}"', '  "{chosen}"  ', ' {chosen} '])
def test_a_home_value_with_spaces_or_cmd_quotes_means_what_it_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                   value: str) -> None:
    """cmd's set X="..." keeps the quotes, and a variable can hold only spaces: neither names another folder."""
    from framedoctor.presentation import cli, commands
    from framedoctor.presentation.gui import gui_home

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    chosen = tmp_path / "chosen home"
    text = value.format(chosen=chosen)
    expected = (tmp_path / "local" / "FrameDoctor") if not text.strip() else chosen.resolve()
    monkeypatch.setenv("FRAMEDOCTOR_HOME", text)
    assert gui_home(tmp_path / "Desktop") == expected  # never the start folder, never a name with quotes in it
    monkeypatch.delenv("FRAMEDOCTOR_HOME")
    if text.strip():
        args = cli.build_parser().parse_args(["--home", text, "changes", "apex"])
        assert commands.home_dir(args) == expected


# ---- languages, modes and installed games ------------------------------------------------


def test_english_reads_left_to_right_with_the_setting_first(root: tk.Toplevel) -> None:
    actions = FakeActions()
    window = SettingsWindow(root, actions, Script().dialogs(), at_once, language="en")
    window.start()
    assert RLE not in window.summary.cget("text") and str(window.summary.cget("anchor")) == "w"
    assert window.tree["columns"][0] == "label" and window.apply_button.cget("text") == "Apply changes"
    first = window.tree.item(window.tree.get_children()[0], "values")
    assert first[0] == gui_model.rows(actions_report(actions), "en")[0].label


def actions_report(actions: FakeActions) -> ScanReport:
    return actions.scan("apex", actions.modes[-1])


def test_switching_the_language_rebuilds_the_window_and_keeps_the_scan(root: tk.Toplevel) -> None:
    actions = FakeActions()
    window = open_window(root, actions, Script())
    scans = len(actions.modes)
    rows = len(window.tree.get_children())
    window.language.current(1)  # English
    window._language_chosen()
    assert window.lang == "en" and len(window.tree.get_children()) == rows
    assert window.apply_button.cget("text") == "Apply changes" and len(actions.modes) == scans
    window.language.current(0)
    window._language_chosen()
    assert window.apply_button.cget("text") == rtl("تطبيق التغييرات")


def test_choosing_a_mode_scans_with_that_mode(root: tk.Toplevel) -> None:
    actions = FakeActions()
    window = open_window(root, actions, Script())
    window.mode.current(2)
    window._mode_chosen()
    assert actions.modes[-1] is Mode.QUALITY
    assert window.report is not None and window.report.profile.recommendations == tuned_profile(
        "apex", Mode.QUALITY).recommendations


def test_installed_games_come_first_and_are_marked(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.installed = {"apex": False, "thefinals": False, "robrun": True}
    window = SettingsWindow(root, actions, Script().dialogs(), at_once)
    window.start()
    assert window.game.get() == "ROB RUN — مثبتة"
    assert actions.calls[0] == ("scan", "robrun")
    assert "Apex Legends — غير مثبتة" in window.game.cget("values")


def test_the_mode_and_language_are_remembered_in_the_home_folder(root: tk.Toplevel, tmp_path: Path) -> None:
    window = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, home=tmp_path, language="ar")
    window.start()
    window.mode.current(1)
    window._mode_chosen()
    window.language.current(1)
    window._language_chosen()
    saved = (tmp_path / "preferences.json").read_text(encoding="utf-8")
    assert '"mode": "balanced"' in saved and '"language": "en"' in saved
    again = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, home=tmp_path)
    assert again.lang == "en" and again._chosen_mode() is Mode.BALANCED


def test_two_windows_each_changing_one_setting_keep_both_choices(tmp_path: Path) -> None:
    from framedoctor.presentation.gui import Preferences

    (tmp_path / "preferences.json").write_text('{"language": "ar", "mode": "performance", "later": 7}',
                                               encoding="utf-8")
    first, second = Preferences.load(tmp_path), Preferences.load(tmp_path)  # both windows open
    second.mode = Mode.QUALITY
    second.save(tmp_path, "mode")
    first.language = "en"
    first.save(tmp_path, "language")  # the first window's old mode must not come back
    again = Preferences.load(tmp_path)
    assert (again.language, again.mode) == ("en", Mode.QUALITY)
    assert '"later": 7' in (tmp_path / "preferences.json").read_text(encoding="utf-8")  # a newer version's key


def test_two_windows_saving_at_the_same_moment_keep_both_choices(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    from framedoctor.infrastructure import atomic_file
    from framedoctor.presentation.gui import Preferences

    (tmp_path / "preferences.json").write_text('{"language": "ar", "mode": "performance"}', encoding="utf-8")
    first, second = Preferences.load(tmp_path), Preferences.load(tmp_path)
    real = atomic_file.write_text_atomic

    def slow_write(path: Path, text: str) -> None:
        time.sleep(0.4)  # the other window reads the file while this write is on its way
        real(path, text)

    monkeypatch.setattr(atomic_file, "write_text_atomic", slow_write)
    first.language = "en"
    second.mode = Mode.QUALITY
    threads = [threading.Thread(target=first.save, args=(tmp_path, "language")),
               threading.Thread(target=second.save, args=(tmp_path, "mode"))]
    for thread in threads:
        thread.start()
        time.sleep(0.1)
    for thread in threads:
        thread.join(30)
    again = Preferences.load(tmp_path)
    assert (again.language, again.mode) == ("en", Mode.QUALITY)


def test_preferences_saved_with_a_byte_order_mark_are_read_and_kept(tmp_path: Path) -> None:
    import json

    from framedoctor.presentation.gui import Preferences

    (tmp_path / "preferences.json").write_bytes(b"\xef\xbb\xbf" + b'{"language": "en", "mode": "quality", "later": 7}')
    prefs = Preferences.load(tmp_path)
    assert (prefs.language, prefs.mode) == ("en", Mode.QUALITY)
    prefs.mode = Mode.BALANCED
    assert prefs.save(tmp_path, "mode")
    saved = json.loads((tmp_path / "preferences.json").read_text(encoding="utf-8"))
    assert saved == {"language": "en", "mode": "balanced", "later": 7}


def test_saving_a_choice_keeps_the_other_keys_of_a_file_past_the_read_size(tmp_path: Path) -> None:
    import json

    from framedoctor.presentation.gui import Preferences
    from framedoctor.presentation.preferences import MAX_PREFERENCES_BYTES

    (tmp_path / "preferences.json").write_text(
        json.dumps({"language": "en", "mode": "balanced", "later": 7, "pad": "x" * MAX_PREFERENCES_BYTES}),
        encoding="utf-8")
    prefs = Preferences.load(tmp_path)
    prefs.mode = Mode.QUALITY
    assert prefs.save(tmp_path, "mode")
    saved = json.loads((tmp_path / "preferences.json").read_text(encoding="utf-8"))
    assert saved["later"] == 7 and saved["mode"] == "quality"


def test_a_preferences_file_that_cannot_be_read_is_not_overwritten(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.presentation.gui import Preferences

    path = tmp_path / "preferences.json"
    path.write_text('{"language": "en", "mode": "balanced", "later": 7}', encoding="utf-8")
    before = path.read_bytes()
    prefs = Preferences.load(tmp_path)
    prefs.mode = Mode.QUALITY
    real = Path.read_text

    def busy(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "preferences.json":
            raise PermissionError(32, "in use")
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", busy)
    assert prefs.save(tmp_path, "mode") is False  # tried again at the next change
    monkeypatch.undo()
    assert path.read_bytes() == before


@pytest.mark.parametrize("content", ["not json", '{"language": "fr", "mode": "turbo"}', "[1, 2]", '{"mode": 5}',
                                     '{"mode": []}', '{"mode": {}}', '{"language": ["ar"], "mode": [1]}'])
def test_a_damaged_preferences_file_falls_back_to_the_defaults(tmp_path: Path, content: str) -> None:
    from framedoctor.presentation.gui import Preferences

    (tmp_path / "preferences.json").write_text(content, encoding="utf-8")
    prefs = Preferences.load(tmp_path)
    assert prefs.language in ("ar", "en") and prefs.mode is Mode.PERFORMANCE


def test_a_machine_that_cannot_be_read_still_opens_the_window(root: tk.Toplevel) -> None:
    class NoMachine(FakeActions):
        def machine(self) -> Machine:
            raise OSError(5, "Access is denied")

    window = SettingsWindow(root, NoMachine(), Script().dialogs(), at_once)
    window.start()
    assert window.report is not None and "Apex Legends" in window.game.cget("values")


def found_games() -> dict[str, Any]:
    from pathlib import PureWindowsPath

    from framedoctor.domain.catalog import InstalledGame, UnrealSettings

    keys = frozenset({"ScalabilityGroups/sg.ShadowQuality"})
    return {
        "steam-1867240": InstalledGame("steam-1867240", "WARDOGS", "steam", PureWindowsPath(r"D:\W"), "unreal",
                                       process_names=("W-Win64-Shipping.exe",),
                                       unreal=UnrealSettings(r"W\Saved\Config\Windows\GameUserSettings.ini", keys)),
        "steam-367520": InstalledGame("steam-367520", "Hollow Knight", "steam", PureWindowsPath(r"D:\H"), "unity"),
        "thefinals": InstalledGame("thefinals", "THE FINALS", "steam", PureWindowsPath(r"D:\F"), "unreal",
                                   profile_id="thefinals"),
    }


class CatalogActions(FakeActions):
    def __init__(self) -> None:
        super().__init__()
        self.games = found_games()

    def machine(self) -> Machine:
        from framedoctor.domain.profiles import PROFILES

        return Machine(installed={gid: gid == "thefinals" for gid in PROFILES}, games=self.games)

    def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
        from framedoctor.domain.profiles import profile_for

        self.calls.append(("scan", game_id))
        profile = profile_for(game_id, self.games, mode)
        values = {"gameusersettings": {"ScalabilityGroups/sg.ShadowQuality": "3"}} if game_id == "steam-1867240" else {}
        comparisons = tuple(compare_settings(profile, values))
        return ScanReport(profile, GameFiles(()), comparisons, tuple(proposed_changes(comparisons)), ())


def choose(window: SettingsWindow, game_id: str) -> None:
    window.game.current([gid for gid, _ in window._choices].index(game_id))
    window.scan()


def test_every_installed_game_is_offered_once_with_what_can_be_done(root: tk.Toplevel) -> None:
    window = SettingsWindow(root, CatalogActions(), Script().dialogs(), at_once, language="en")
    labels = list(window.game.cget("values"))
    assert labels == ["THE FINALS (installed)", "Hollow Knight (checks only)", "WARDOGS (Unreal settings)",
                      "Apex Legends (not installed)", "Call of Duty (not installed)",
                      "Rainbow Six Siege (not installed)", "ROB RUN (not installed)",
                      "Rocket League (not installed)", "VALORANT (not installed)"]
    window.start()
    assert window._chosen_id() == "thefinals"  # the window opens on an installed game with its own profile


def test_the_confirmation_for_a_found_game_says_in_arabic_that_its_anti_cheat_was_not_checked() -> None:
    from framedoctor.domain.profiles import profile_for

    profile = profile_for("steam-1867240", found_games())
    text = gui_model.confirmation(profile, [], "ar")
    assert "لم يتحقق FrameDoctor من قواعد هذه اللعبة" in text and "not known" not in text


def test_an_unreal_game_can_be_tuned_from_the_window(root: tk.Toplevel) -> None:
    actions = CatalogActions()
    script = Script(answers=[True])
    window = SettingsWindow(root, actions, script.dialogs(), at_once, language="en")
    choose(window, "steam-1867240")
    assert enabled(window.apply_button) and len(window.tree.get_children()) == 1
    assert "Unreal Engine" in shown_notes(window)
    window.apply()
    assert ("apply", "steam-1867240", ("ScalabilityGroups/sg.ShadowQuality",)) in actions.calls


def test_a_game_with_checks_only_says_so_and_writes_nothing(root: tk.Toplevel) -> None:
    actions = CatalogActions()
    window = SettingsWindow(root, actions, Script().dialogs(), at_once, language="en")
    choose(window, "steam-367520")
    assert not enabled(window.apply_button) and window.tree.get_children() == ()
    assert "registry" in shown_notes(window)
    window.verify()
    assert ("verify", "steam-367520") in actions.calls  # the profile is found for a game without a scan


def test_a_game_name_from_a_store_file_cannot_reorder_the_list() -> None:
    from pathlib import PureWindowsPath

    from framedoctor.domain.catalog import InstalledGame

    odd = {"epic-x": InstalledGame("epic-x", "A" + chr(0x202E) + "B" + chr(27) + "[2J", "epic", PureWindowsPath("D:/"))}
    label = gui_model.game_label("epic-x", odd["epic-x"].name, {}, "en", odd)
    assert chr(0x202E) not in label and chr(27) not in label


# ---- the change log instead of backups -------------------------------------------------------


def test_the_window_has_no_rollback_or_backup_control(root: tk.Toplevel, tmp_path: Path) -> None:
    window = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, home=tmp_path, language="en")
    window.start()
    assert not hasattr(window, "rollback_button") and not hasattr(window, "backup_box")
    assert not hasattr(window, "rollback") and not hasattr(window, "backup_choice")
    assert window.data_label is not None
    assert window.data_label.cget("text").startswith("FrameDoctor data: ") and "ackup" not in window.data_label.cget(
        "text")


def test_the_data_label_is_in_arabic_too_and_absent_without_a_home(root: tk.Toplevel, tmp_path: Path) -> None:
    arabic = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, home=tmp_path, language="ar")
    assert arabic.data_label is not None and "بيانات البرنامج في" in arabic.data_label.cget("text")
    none = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, language="en")
    assert none.data_label is None


def test_the_confirmation_says_changes_are_logged_and_no_file_is_copied(root: tk.Toplevel) -> None:
    script = Script(answers=[False])
    window = SettingsWindow(root, FakeActions(), script.dialogs(), at_once, language="en")
    window.start()
    window.apply()
    asked = [text for kind, _, text in script.shown if kind == "ask"]
    assert gui_model.confirmation(window.report.profile, gui_model.plan(window.report), "en") == asked[-1]  # type: ignore[union-attr]
    assert "change log" in asked[-1] and "no copies of the settings are kept" in asked[-1]
    assert "backed up" not in asked[-1] and "Roll back" not in asked[-1]


def test_the_result_of_a_change_names_the_file_and_the_next_step() -> None:
    text = gui_model.applied_text(ApplyResult(records=(RECORD,)), "en")
    assert text.splitlines()[1] == "• videoconfig" and "Verify" in text and "backup" not in text.lower()


def test_the_real_actions_log_each_change_in_the_home_folder(tmp_path: Path) -> None:
    from framedoctor.infrastructure.change_log import FileChangeLog
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    try:
        services = RealActions(tmp_path)._services()
        assert isinstance(services.changes, FileChangeLog) and services.changes.root == tmp_path / "data" / "changes"
    finally:
        set_home(None)


def test_an_old_backup_choice_in_the_preferences_is_ignored_and_dropped_on_the_next_save(tmp_path: Path) -> None:
    from framedoctor.presentation.preferences import Preferences

    (tmp_path / "preferences.json").write_text('{"language": "en", "keep_backups": false, "later": 7}',
                                               encoding="utf-8")
    prefs = Preferences.load(tmp_path)
    assert prefs.language == "en" and not hasattr(prefs, "keep_backups")
    prefs.mode = Mode.QUALITY
    assert prefs.save(tmp_path, "mode")
    import json

    saved = json.loads((tmp_path / "preferences.json").read_text(encoding="utf-8"))
    assert saved == {"language": "en", "mode": "quality", "later": 7}  # unknown keys stay, the old choice goes


def test_a_window_without_a_choice_for_backups_does_not_write_one(root: tk.Toplevel, tmp_path: Path) -> None:
    window = SettingsWindow(root, FakeActions(), Script().dialogs(), at_once, home=tmp_path, language="en")
    window.start()
    window.mode.current(1)
    window._mode_chosen()
    assert "keep_backups" not in (tmp_path / "preferences.json").read_text(encoding="utf-8")


# ---- the alert for a game that put changes back ---------------------------------------------


def lost(*statuses: str) -> VerifyResult:
    checks = tuple(VerifyCheck("videoconfig", f"setting.k{i}", "0", "1", "1", status)
                   for i, status in enumerate(statuses))
    return VerifyResult(checks=checks, file_changed_since_apply=True)


def shown_notes(window: SettingsWindow) -> str:
    """The note rows of the window as one text (the buttons are not part of it)."""
    return plain("\n".join(str(label.cget("text")) for label in window._note_labels))


def test_the_scan_job_returns_the_report_and_what_the_log_says(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.changes = lost("reverted")
    window = open_window(root, actions, Script())
    report, changes = window._scan_job("apex", Mode.PERFORMANCE)
    assert report.profile is APEX and changes is actions.changes
    assert ("recorded_changes", "apex") in actions.calls
    assert window.changes is actions.changes


def test_a_game_that_put_changes_back_is_announced_first_in_the_notes(root: tk.Toplevel) -> None:
    actions = CatalogActions()
    actions.changes = lost("reverted", "kept", "missing")
    window = SettingsWindow(root, actions, Script().dialogs(), at_once, language="en")
    choose(window, "steam-1867240")
    note = gui_model.lost_note(actions.changes, "WARDOGS", "en")
    assert note is not None and "WARDOGS put 2 of FrameDoctor's changes back" in note
    text = shown_notes(window)
    assert text.startswith("• " + note)  # in the notes area, before the note about the game's profile
    assert text.index("Unreal Engine") > text.index(note)
    assert {str(label.cget("foreground")) for label in window._note_labels} == {"#b35c00"}  # the warning colour
    assert window.note_buttons == {}  # the lost-changes note and the profile note have no button


def test_the_notes_of_the_files_read_are_shown_where_the_summary_sends_the_player(root: tk.Toplevel) -> None:
    from dataclasses import replace

    said = "gamesettings: the account signed in now is not known, or has no such file yet"

    class Missing(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            report = super().scan(game_id, mode)
            return replace(report, game=replace(report.game, notes=(said,)))

    window = SettingsWindow(root, Missing(), Script().dialogs(), at_once, language="en")
    choose(window, "apex")
    assert said in shown_notes(window) and window.note_buttons == {}
    window.language.current(0)
    window._language_chosen()
    assert said in shown_notes(window).replace(gui_model.LRE, "")  # kept left to right inside the Arabic window


def test_nothing_is_said_when_every_change_is_still_there_or_none_is_recorded(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.changes = lost("kept", "kept")
    assert shown_notes(open_window(root, actions, Script())) == ""
    actions.changes = None
    assert shown_notes(open_window(root, actions, Script())) == ""


def test_the_note_goes_away_after_the_next_apply(root: tk.Toplevel) -> None:
    class Applies(FakeActions):
        def apply(self, profile: GameProfile, tweaks: list[Tweak]) -> ApplyResult:
            self.changes = lost("kept")  # the newest applied record holds the values again
            return super().apply(profile, tweaks)

    actions = Applies()
    actions.changes = lost("reverted")
    window = open_window(root, actions, Script(answers=[True]))
    assert "رجعت 1" in shown_notes(window)
    window.apply()
    assert "رجعت" not in shown_notes(window) and "put 1" not in shown_notes(window)


def test_the_note_survives_a_language_switch(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.changes = lost("reverted")
    window = open_window(root, actions, Script())
    assert "رجعت 1" in shown_notes(window)
    window.language.current(1)
    window._language_chosen()
    assert "Apex Legends put 1 of FrameDoctor's changes back" in shown_notes(window)


def test_a_failure_of_the_log_never_blocks_the_scan(root: tk.Toplevel) -> None:
    class LogBroken(FakeActions):
        def recorded_changes(self, profile: GameProfile) -> VerifyResult | None:
            raise OSError(5, "Access is denied")

    script = Script()
    window = open_window(root, LogBroken(), script)
    assert len(window.tree.get_children()) == len(APEX.recommendations) and window.changes is None
    assert not [s for s in script.shown if s[0] == "warn"] and shown_notes(window) == ""


def test_the_log_is_not_read_when_the_scan_fails(root: tk.Toplevel) -> None:
    class ScanBroken(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            raise OSError(5, "Access is denied")

    actions = ScanBroken()
    window = open_window(root, actions, Script())
    assert not any(c[0] == "recorded_changes" for c in actions.calls) and window.changes is None


def test_a_failed_scan_clears_the_note(root: tk.Toplevel) -> None:
    class FailsLater(FakeActions):
        failing = False

        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            if self.failing:
                raise OSError(5, "Access is denied")
            return super().scan(game_id, mode)

    actions = FailsLater()
    actions.changes = lost("reverted")
    window = open_window(root, actions, Script())
    assert shown_notes(window) != ""
    actions.failing = True
    window.scan()
    assert shown_notes(window) == "" and window.changes is None


def test_the_real_actions_report_recorded_changes_or_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.application.apply import apply_tweaks
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions
    from tests.application.test_apply import TWEAK, VIDEO as VIDEO_BYTES
    from tests.application.test_apply import setup as apply_setup

    services, target = apply_setup(tmp_path)
    try:
        actions = RealActions(tmp_path / "home")
        monkeypatch.setattr(actions, "_services", lambda: services)
        assert actions.recorded_changes(APEX) is None  # nothing recorded yet
        apply_tweaks(APEX, [TWEAK], services)
        kept = actions.recorded_changes(APEX)
        assert kept is not None and [c.status for c in kept.checks] == ["kept"]
        target.write_bytes(VIDEO_BYTES)  # an update put the old value back
        back = actions.recorded_changes(APEX)
        assert back is not None and [c.status for c in back.checks] == ["reverted"]
        target.unlink()  # a file that cannot be read is no reason to fail a scan: the answer is None
        assert actions.recorded_changes(APEX) is None

        def broken() -> None:
            raise OSError(5, "Access is denied")

        monkeypatch.setattr(actions, "_services", broken)
        assert actions.recorded_changes(APEX) is None
    finally:
        set_home(None)


# ---- the Measure performance button ----------------------------------------------------------------


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """A countdown of two short ticks instead of ten seconds."""
    monkeypatch.setattr(gui, "TICK_MS", 1)
    monkeypatch.setattr(gui, "MEASURE_DELAY_S", 2)


def open_english(root: tk.Toplevel, actions: FakeActions, script: Script) -> SettingsWindow:
    window = SettingsWindow(root, actions, script.dialogs(), at_once, language="en")
    window.start()
    window.game.current([name for _, name in gui_model.game_choices()].index("Apex Legends"))
    window.scan()
    return window


def measured(window: SettingsWindow) -> None:
    """Press the button and let the countdown run to its end."""
    window.measure()
    pump_until(window, lambda: not window.busy and window._measure_stop is None)


def told(script: Script) -> list[tuple[str, str]]:
    return [(title, text) for kind, title, text in script.shown if kind == "tell"]


def warned(script: Script) -> list[tuple[str, str]]:
    return [(title, text) for kind, title, text in script.shown if kind == "warn"]


def test_measuring_asks_counts_down_then_measures_and_shows_the_numbers(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    window = open_english(root, actions, script)
    seen: dict[str, Any] = {}

    def look(stop: threading.Event) -> None:
        seen["button"] = window.measure_button.cget("text")
        seen["enabled"] = [enabled(b) for b in (window.measure_button, window.apply_button, window.verify_button,
                                                window.scan_button, window.add_button)]
        seen["state"] = window.state.cget("text")

    actions.while_measuring = look
    measured(window)
    assert [c[0] for c in actions.calls if c[0] != "scan" and c[0] != "recorded_changes"] == [
        "capture_ready", "game_running", "measure"]
    assert ("measure", "apex", 60) in actions.calls
    ask = next(text for kind, _, text in script.shown if kind == "ask")
    assert ask == tr("measure.ready", "en", seconds=2, duration=60) and "lasts 60 seconds" in ask
    assert seen["button"] == "Stop measuring" and seen["enabled"] == [True, False, False, False, False]
    assert seen["state"] == "Measuring… 60 s left"
    title, text = told(script)[-1]
    assert title == "Measure performance"
    assert text.splitlines()[0] == "Apex Legends: 144 FPS average and 91 FPS 1% low over 60 s."
    assert not window.busy and window.measure_button.cget("text") == "Measure performance"
    assert enabled(window.measure_button) and enabled(window.scan_button)


def test_the_countdown_counts_down_before_the_capture_starts(root: tk.Toplevel, quick: None,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gui, "MEASURE_DELAY_S", 4)
    actions, script = FakeActions(), Script(answers=[True])
    window = open_english(root, actions, script)
    texts: list[str] = []
    real = window.state.configure

    def watch(**kw: Any) -> Any:
        if "text" in kw:
            texts.append(kw["text"])
        return real(**kw)

    monkeypatch.setattr(window.state, "configure", watch)
    measured(window)
    waits = [t for t in texts if t.startswith("Measuring starts")]
    assert waits == [f"Measuring starts in {n} s…" for n in (4, 3, 2, 1)]
    assert texts.index("Measuring… 60 s left") > texts.index("Measuring starts in 1 s…")
    assert ("measure", "apex", 60) in actions.calls


def test_a_game_without_a_known_executable_cannot_be_measured(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    actions, script = FakeActions(), Script()
    window = open_english(root, actions, script)
    monkeypatch.setattr(window, "_profile", lambda: replace(APEX, capture_names=()))
    actions.calls.clear()
    window.measure()
    assert actions.calls == [] and not window.busy
    assert told(script) == [("Measure performance", "FrameDoctor does not know the executable of Apex Legends, "
                                                    "so it cannot measure it.")]


def test_nothing_happens_without_a_chosen_game_or_while_busy(root: tk.Toplevel) -> None:
    actions, script = FakeActions(), Script()
    window = SettingsWindow(root, actions, script.dialogs(), at_once, language="en")  # no game chosen
    assert not enabled(window.measure_button)
    window.measure()
    assert actions.calls == [] and script.shown == []
    busy = open_english(root, actions, script)
    busy.run = lambda work, done: None  # a scan that never ends
    busy.scan()
    assert busy.busy and not enabled(busy.measure_button)
    actions.calls.clear()
    busy.measure()
    assert actions.calls == []


def test_the_arabic_permission_text_keeps_the_command_left_to_right(root: tk.Toplevel) -> None:
    actions, script = FakeActions(), Script()
    actions.ready = "no_permission"
    window = SettingsWindow(root, actions, script.dialogs(), at_once, language="ar")
    window.start()
    window.game.current([name for _, name in gui_model.game_choices()].index("Apex Legends"))
    window.scan()
    measured(window)
    [(_, text)] = warned(script)
    assert gui_model.LRE + ADD_TO_GROUP_COMMAND + gui_model.PDF in text


def test_without_the_windows_permission_the_window_shows_the_command_and_does_not_measure(root: tk.Toplevel) -> None:
    actions, script = FakeActions(), Script()
    actions.ready = "no_permission"
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    assert actions.calls == [("capture_ready",)]
    [(title, text)] = warned(script)
    assert title == "Measure performance" and ADD_TO_GROUP_COMMAND in text and "security change" in text
    assert not any(kind == "ask" for kind, _, _ in script.shown) and not window.busy


def test_a_missing_tool_is_installed_only_after_the_player_agrees(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[False])
    actions.ready = "no_tool"
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    asked = [text for kind, _, text in script.shown if kind == "ask"]
    assert len(asked) == 1 and "PresentMon 2.6.0" in asked[0] and "official GitHub release" in asked[0]
    assert actions.calls == [("capture_ready",)] and not window.busy


def test_after_the_install_the_measurement_goes_on(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True, True])
    actions.ready = "no_tool"
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    assert [c[0] for c in actions.calls] == ["capture_ready", "install_presentmon", "game_running", "measure"]
    assert len([1 for kind, _, _ in script.shown if kind == "ask"]) == 2 and told(script)


def test_a_failed_install_is_shown_and_nothing_is_measured(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    actions.ready = "no_tool"
    actions.install_error = ToolDownloadError("download failed: offline")
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    assert [c[0] for c in actions.calls] == ["capture_ready", "install_presentmon"]
    assert warned(script) == [("Measuring tool", "download failed: offline")] and not window.busy


def test_a_tool_that_fails_its_check_is_reported(root: tk.Toplevel) -> None:
    from framedoctor.application.errors import ToolIntegrityError

    class Altered(FakeActions):
        def capture_ready(self) -> str:
            raise ToolIntegrityError("PresentMon-2.6.0-x64.exe no longer matches the pinned SHA-256")

    script = Script()
    window = open_english(root, Altered(), script)
    measured(window)
    assert warned(script)[0][0] == "Measuring tool" and "pinned SHA-256" in warned(script)[0][1]
    assert not window.busy


def test_a_game_that_is_not_running_is_told_to_start_first(root: tk.Toplevel) -> None:
    actions, script = FakeActions(), Script()
    actions.game_up = False
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    assert ("measure", "apex", 60) not in actions.calls
    assert told(script) == [("Measure performance", "Start Apex Legends and get into the game first, then come back "
                                                    "and press Measure performance.")]
    assert not any(kind == "ask" for kind, _, _ in script.shown)


def test_declining_the_start_measures_nothing(root: tk.Toplevel) -> None:
    actions, script = FakeActions(), Script(answers=[False])
    window = open_english(root, actions, script)
    actions.calls.clear()
    measured(window)
    assert [c[0] for c in actions.calls] == ["capture_ready", "game_running"]
    assert told(script) == [] and not window.busy and window._measure_stop is None


def test_stop_during_the_countdown_cancels_without_starting(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gui, "TICK_MS", 1)
    monkeypatch.setattr(gui, "MEASURE_DELAY_S", 50)
    actions, script = FakeActions(), Script(answers=[True])
    window = open_english(root, actions, script)
    window.measure()  # checks pass, the countdown is running
    assert window.measure_button.cget("text") == "Stop measuring" and enabled(window.measure_button)
    window.measure()  # the same button stops it
    pump_until(window, lambda: not window.busy)
    assert not any(c[0] == "measure" for c in actions.calls)
    assert told(script)[-1] == ("Measure performance", "Measuring was stopped; nothing was kept.")
    assert window.measure_button.cget("text") == "Measure performance" and enabled(window.measure_button)


def test_stop_during_the_capture_sets_the_event_and_says_nothing_was_kept(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    stops: list[bool] = []

    def player_presses_stop(stop: threading.Event) -> None:
        window.measure()
        stops.append(stop.is_set())
        raise CaptureCancelledError("the capture was stopped")

    actions.while_measuring = player_presses_stop
    window = open_english(root, actions, script)
    measured(window)
    assert stops == [True]
    assert told(script)[-1] == ("Measure performance", "Measuring was stopped; nothing was kept.")
    assert not window.busy and window._measure_stop is None


def test_closing_during_the_capture_stops_it_and_closes_when_it_returns(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    seen: dict[str, Any] = {}

    def player_closes(stop: threading.Event) -> None:
        window.close()
        window.close()  # a second request does nothing more
        seen["stop"], seen["open"] = stop.is_set(), root.winfo_exists()
        raise CaptureCancelledError("the capture was stopped")

    actions.while_measuring = player_closes
    window = open_english(root, actions, script)
    window.measure()
    pump_until(window, lambda: not root.winfo_exists())
    assert seen == {"stop": True, "open": 1} and not root.winfo_exists()
    assert warned(script) == [] and told(script) == []  # no result or message for a window that is closing


def test_closing_during_the_countdown_closes_at_once_and_never_measures(root: tk.Toplevel,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gui, "TICK_MS", 1)
    monkeypatch.setattr(gui, "MEASURE_DELAY_S", 50)
    actions, script = FakeActions(), Script(answers=[True])
    window = open_english(root, actions, script)
    window.measure()
    assert window._measure_stop is not None
    window.close()
    assert not root.winfo_exists() and not any(c[0] == "measure" for c in actions.calls)


@pytest.mark.parametrize(
    ("error", "title"),
    [(TargetNotRunningError("Apex is not running"), "The game is not running"),
     (RuntimeError("boom"), "Unexpected error")],
)
def test_a_failed_measurement_is_shown_with_its_title(root: tk.Toplevel, quick: None, error: BaseException,
                                                       title: str) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    actions.measure_error = error
    window = open_english(root, actions, script)
    measured(window)
    assert warned(script)[-1][0] == title and not window.busy and enabled(window.measure_button)


def test_a_measurement_that_ended_early_says_so(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    actions.measure_result = MeasureResult(
        Measurement("apex", "2026-03-10T20:00:00+00:00", 22.0, 100.0, 80.0, 2200, "20260310-200000"), None, "first",
        ("warning: frames cover 22.0 s of the 60 s requested",))
    window = open_english(root, actions, script)
    measured(window)
    assert "so the numbers cover only 22 s." in told(script)[-1][1]


def test_the_measure_texts_are_in_arabic_by_default(root: tk.Toplevel, quick: None) -> None:
    actions, script = FakeActions(), Script(answers=[True])
    window = open_window(root, actions, script)
    assert plain(window.measure_button.cget("text")) == "قياس الأداء"
    measured(window)
    assert told(script)[-1][0] == "قياس الأداء" and "متوسط 144 FPS" in told(script)[-1][1]


def test_the_stop_button_survives_a_failed_ask_flow(root: tk.Toplevel) -> None:
    class Raises(FakeActions):
        def game_running(self, profile: GameProfile) -> bool:
            raise OSError(5, "Access is denied")

    script = Script()
    window = open_english(root, Raises(), script)
    measured(window)
    assert warned(script)[0][0] == "Read or write error" and not window.busy and window._measure_stop is None


# ---- the real actions behind the button ------------------------------------------------------------


def test_the_real_actions_say_whether_a_measurement_can_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.application.errors import ToolIntegrityError, ToolMissingError
    from framedoctor.infrastructure.presentmon import installer
    from framedoctor.infrastructure.windows import privileges
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    state: dict[str, Any] = {"privileges": privileges.CapturePrivileges(False, True), "tool": ToolMissingError("x")}

    def read() -> Any:
        if isinstance(state["privileges"], BaseException):
            raise state["privileges"]
        return state["privileges"]

    def locate(home: Path) -> Any:
        assert home == tmp_path
        if isinstance(state["tool"], BaseException):
            raise state["tool"]
        return state["tool"]

    monkeypatch.setattr(privileges, "read_capture_privileges", read)
    monkeypatch.setattr(installer, "locate_presentmon", locate)
    try:
        actions = RealActions(tmp_path)
        assert actions.capture_ready() == "no_tool"  # allowed to trace, tool not installed
        state["tool"] = object()
        assert actions.capture_ready() == "ok"
        state["privileges"] = privileges.CapturePrivileges(False, False)
        assert actions.capture_ready() == "no_permission"  # without the permission nothing else matters
        state["privileges"] = privileges.CapturePrivileges(True, False)
        assert actions.capture_ready() == "ok"  # an elevated process may trace
        state["privileges"] = OSError("whoami failed")  # not knowing is no reason to refuse
        assert actions.capture_ready() == "ok"
        import subprocess

        state["privileges"] = subprocess.TimeoutExpired("whoami", 30)  # a hung whoami is not knowing either
        assert actions.capture_ready() == "ok"
        state["tool"] = ToolIntegrityError("changed")
        with pytest.raises(ToolIntegrityError):
            actions.capture_ready()
    finally:
        set_home(None)


def test_the_real_actions_install_the_pinned_tool_into_the_home_folder(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.presentmon import installer
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    calls: list[Path] = []

    class Installer:
        def __init__(self, home: Path) -> None:
            calls.append(home)

        def install(self) -> None:
            calls.append(Path("installed"))

    monkeypatch.setattr(installer, "PresentMonInstaller", Installer)
    try:
        RealActions(tmp_path).install_presentmon()
    finally:
        set_home(None)
    assert calls == [tmp_path, Path("installed")]


def test_the_real_actions_find_the_game_in_the_process_list_without_opening_a_process(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.windows import process_snapshot
    from framedoctor.infrastructure.windows.process_snapshot import ProcessCounters
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    def entry(pid: int, name: str) -> ProcessCounters:
        return ProcessCounters(pid, name, 0, 0, 0, 0)

    processes = [entry(0, "System Idle Process"), entry(4, "System"), entry(100, "explorer.exe"), entry(200, "")]
    monkeypatch.setattr(process_snapshot, "snapshot", lambda: processes)
    try:
        actions = RealActions(tmp_path)
        assert not actions.game_running(APEX)
        processes.append(entry(300, "R5Apex.EXE"))  # the name is matched as PresentMon matches it
        assert actions.game_running(APEX)
        assert not actions.game_running(THE_FINALS)
    finally:
        set_home(None)


def test_the_real_actions_measure_with_the_home_folders_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.application import measure as measure_module
    from framedoctor.infrastructure.change_log import FileChangeLog
    from framedoctor.infrastructure.measurement_store import FileMeasurementStore
    from framedoctor.infrastructure.presentmon import installer
    from framedoctor.infrastructure.presentmon.runner import PresentMonTool
    from framedoctor.infrastructure.session_store import FileSessionStore
    from framedoctor.presentation import commands
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    class Tool:
        exe_path = tmp_path / "PresentMon.exe"
        sha256 = "x"
        version = "2.6.0"

    seen: dict[str, Any] = {}

    def fake_measure(profile: GameProfile, services: Any, seconds: float, stop: Any) -> str:
        seen.update(profile=profile, services=services, seconds=seconds, stop=stop)
        return "result"

    monkeypatch.setattr(installer, "locate_presentmon", lambda home: Tool())
    monkeypatch.setattr(measure_module, "measure_game", fake_measure)
    monkeypatch.setattr(commands, "machine_facts", lambda: commands.MachineFacts())
    stop = threading.Event()
    try:
        assert RealActions(tmp_path).measure(APEX, 60.0, stop) == "result"
    finally:
        set_home(None)
    services = seen["services"]
    assert seen["profile"] is APEX and seen["seconds"] == 60.0 and seen["stop"] is stop
    assert isinstance(services.capture.tool, PresentMonTool) and services.capture.sampler is None
    assert isinstance(services.capture.store, FileSessionStore)
    assert isinstance(services.history, FileMeasurementStore) and services.history.root == tmp_path / "data" / "measurements"
    assert isinstance(services.changes, FileChangeLog) and services.changes.root == tmp_path / "data" / "changes"


# ---- notes with a button that opens the Windows settings page -----------------------------------------


def checks_scan(*ids: str) -> type[FakeActions]:
    """Actions whose scan reports a warning for each of the given check ids."""
    from framedoctor.domain.system import CheckStatus, SystemCheck

    class WithChecks(FakeActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            report = super().scan(game_id, mode)
            checks = tuple(SystemCheck(i, CheckStatus.WARN, f"{i} needs a look", f"تنبيه {i}") for i in ids)
            return ScanReport(report.profile, report.game, report.comparisons, report.proposed, checks)

    return WithChecks


def test_a_note_with_a_settings_page_has_a_button_that_opens_it(root: tk.Toplevel) -> None:
    actions = checks_scan("game_mode", "capture_permission", "hags")()
    window = open_window(root, actions, Script())
    assert set(window.note_buttons) == {"game_mode", "hags"}  # the permission note carries a command instead
    assert len(window._note_labels) == 3
    window.note_buttons["game_mode"].invoke()
    window.note_buttons["hags"].invoke()
    assert actions.opened == ["game_mode", "hags"]
    assert window.note_buttons["game_mode"].cget("text") == rtl(tr("notes.open", "ar"))


def test_the_button_label_follows_the_language(root: tk.Toplevel) -> None:
    window = SettingsWindow(root, checks_scan("page_file")(), Script().dialogs(), at_once, language="en")
    choose(window, "apex")
    assert window.note_buttons["page_file"].cget("text") == "Open setting"
    assert str(window.note_buttons["page_file"].pack_info()["side"]) == "right"
    window.language.current(0)
    window._language_chosen()
    assert window.note_buttons["page_file"].cget("text") == rtl("افتح الإعداد")
    assert str(window.note_buttons["page_file"].pack_info()["side"]) == "left"  # the end side of Arabic


def test_the_lost_changes_and_profile_notes_have_no_button(root: tk.Toplevel) -> None:
    from framedoctor.domain.system import CheckStatus, SystemCheck

    class Both(CatalogActions):
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            report = super().scan(game_id, mode)
            checks = (SystemCheck("cfa", CheckStatus.WARN, "cfa needs a look", "تنبيه cfa"),)
            return ScanReport(report.profile, report.game, report.comparisons, report.proposed, checks)

    actions = Both()
    actions.changes = lost("reverted")
    window = SettingsWindow(root, actions, Script().dialogs(), at_once, language="en")
    choose(window, "steam-1867240")  # a game found on disk: it gets a profile note
    assert gui_model.profile_note(actions.scan("steam-1867240"), "en")
    assert len(window._note_labels) == 3 and set(window.note_buttons) == {"cfa"}
    profile_text = gui_model.profile_note(actions.scan("steam-1867240"), "en")
    rows = {str(label.cget("text")): label for label in window._note_labels}
    for text, label in rows.items():
        buttons = [w for w in label.master.winfo_children() if w is not label]
        if "cfa" in text:
            assert len(buttons) == 1
        else:
            assert not buttons, text  # the lost-changes and profile notes carry only their text
    flat = [" ".join(text.split()) for text in rows]
    assert any(" ".join(profile_text.split()) in text for text in flat)  # the profile note is among the rows
    assert "1" in str(window._note_labels[0].cget("text"))  # the lost-changes note stays first


def test_a_settings_page_that_does_not_open_is_reported(root: tk.Toplevel) -> None:
    actions = checks_scan("game_mode")()
    actions.open_error = OSError(2, "No application is associated with the file")
    script = Script()
    window = open_window(root, actions, script)
    window.note_buttons["game_mode"].invoke()
    assert script.shown[-1][0] == "warn" and "No application" in script.shown[-1][2]
    assert enabled(window.apply_button) and not window.busy  # the window carries on


def test_the_notes_buttons_and_texts_stay_visible_in_a_small_window(root: tk.Toplevel) -> None:
    ids = ("game_mode", "hags", "gpu_preference", "virtual_adapters", "page_file", "cfa")
    window = open_window(root, checks_scan(*ids)(), Script())
    root.deiconify()
    root.geometry("860x580")
    root.update()
    try:
        assert len(window._note_labels) == 5 and len(window.note_buttons) == 4  # four notes and "and 2 more"
        right = root.winfo_rootx() + root.winfo_width()
        for button in window.note_buttons.values():
            assert button.winfo_ismapped() and button.winfo_height() >= 20
            assert button.winfo_rootx() + button.winfo_width() <= right  # not pushed out of the window
            assert button.winfo_rooty() + button.winfo_height() <= window.apply_button.winfo_rooty()
        for label in window._note_labels:
            assert label.winfo_rootx() + label.winfo_width() <= right
        top, bottom = root.winfo_rooty(), root.winfo_rooty() + root.winfo_height()
        assert top <= window.apply_button.winfo_rooty() and window.apply_button.winfo_rooty() + 20 <= bottom
    finally:
        root.withdraw()


def test_a_resized_window_wraps_the_note_text_again(root: tk.Toplevel) -> None:
    window = open_window(root, checks_scan("game_mode")(), Script())
    window._notes[0] = ("word " * 40, window._notes[0][1])  # a note too long for one line
    lines = {}
    for width in (500, 1400):
        window._width = width
        window._show_texts()
        lines[width] = str(window._note_labels[0].cget("text")).count("\n")
    assert lines[500] > lines[1400] >= 1


# ---- background apps ---------------------------------------------------------------------------------------


def test_background_apps_lists_what_uses_the_machine_and_closes_nothing(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.apps = [BackgroundApp("chrome.exe", 12, 6.31, 1800.0), BackgroundApp("Discord.exe", 1, 0.5, 900.0)]
    script = Script()
    window = open_window(root, actions, script)
    window.background()
    assert ("background_apps", "apex") in actions.calls
    kind, title, text = script.shown[-1]
    assert kind == "tell" and title == tr("background.title", "ar")
    assert "chrome.exe" in text and "6.3%" in text
    assert "1.76 GB" in text and "900.0 MB" in text and not window.busy
    assert enabled(window.background_button)


def test_background_apps_says_so_when_nothing_is_heavy(root: tk.Toplevel) -> None:
    script = Script()
    window = open_window(root, FakeActions(), script)
    window.background()
    assert script.shown[-1][:3] == ("tell", tr("background.title", "ar"), tr("background.none", "ar"))


def test_background_apps_works_without_a_chosen_game(root: tk.Toplevel) -> None:
    actions = FakeActions()
    script = Script()
    window = SettingsWindow(root, actions, script.dialogs(), at_once)
    window.background()  # nothing chosen yet: the whole machine is listed
    assert ("background_apps", None) in actions.calls and script.shown[-1][0] == "tell"


def test_background_apps_failure_is_shown_and_the_window_is_free_again(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.apps_error = OSError(5, "Access is denied")
    script = Script()
    window = open_window(root, actions, script)
    window.background()
    assert script.shown[-1][0] == "warn" and not window.busy and enabled(window.background_button)


def test_the_background_button_is_off_while_the_window_is_busy(root: tk.Toplevel) -> None:
    window = open_window(root, FakeActions(), Script())
    window._set_busy("busy")
    assert not enabled(window.background_button)
    before = len([c for c in window.actions.calls if c[0] == "background_apps"])  # type: ignore[attr-defined]
    window.background()
    assert len([c for c in window.actions.calls if c[0] == "background_apps"]) == before  # type: ignore[attr-defined]
    window._set_busy(None)
    assert enabled(window.background_button)


def test_the_real_actions_open_only_known_pages_and_leave_the_game_out_of_the_background_list(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.windows import background_apps as sampler
    from framedoctor.infrastructure.windows import settings_pages as pages
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    opened: list[str] = []
    monkeypatch.setattr(pages, "open_settings_page", opened.append)
    seen: dict[str, Any] = {}
    monkeypatch.setattr(sampler, "sample_background", lambda **kw: seen.update(kw) or [])
    try:
        actions = RealActions(tmp_path)
        actions.open_setting("game_mode")
        with pytest.raises(ValueError):
            actions.open_setting("capture_permission")  # no page: the note carries a command
        assert actions.background_apps(APEX) == []
        assert set(seen["excluded"]) >= set(APEX.process_names) | set(APEX.launcher_process_names) | set(
            APEX.capture_names)
        assert actions.background_apps(None) == [] and seen["excluded"] == ()
    finally:
        set_home(None)
    assert opened == ["ms-settings:gaming-gamemode"]


# ---- apply and play ------------------------------------------------------------------------------------------


class SteamActions(FakeActions):
    """A PC where Steam lists Apex Legends (app id 1172470)."""

    def machine(self) -> Machine:
        from pathlib import PureWindowsPath

        from framedoctor.domain.catalog import InstalledGame

        apex = InstalledGame("apex", "Apex Legends", "steam", PureWindowsPath(r"D:\Apex"), profile_id="apex",
                             store_id="1172470")
        return Machine(installed=self.installed, games={"apex": apex})


def test_apply_and_play_is_on_only_where_apply_is_on_and_steam_can_start_the_game(root: tk.Toplevel) -> None:
    steam = open_window(root, SteamActions(), Script())
    assert enabled(steam.apply_button) and enabled(steam.apply_play_button)
    other = open_window(root, FakeActions(), Script())  # no store lists the game: nothing to start it with
    assert enabled(other.apply_button) and not enabled(other.apply_play_button)
    running = SteamActions()
    running.running = ("steam.exe",)
    blocked = open_window(root, running, Script())
    assert not enabled(blocked.apply_button) and not enabled(blocked.apply_play_button)
    nothing = SteamActions()
    done = open_window(root, nothing, Script(), game="THE FINALS")  # nothing differs, and Steam lists no such game
    assert not enabled(done.apply_button) and not enabled(done.apply_play_button)


def test_apply_and_play_follows_the_busy_state(root: tk.Toplevel) -> None:
    window = open_window(root, SteamActions(), Script())
    window._set_busy("busy")
    assert not enabled(window.apply_play_button)
    window._set_busy(None)
    assert enabled(window.apply_play_button)


def test_apply_and_play_applies_then_starts_the_game_through_steam(root: tk.Toplevel) -> None:
    actions = SteamActions()
    script = Script(answers=[True])
    window = open_window(root, actions, script)
    window.apply_and_play()
    ask = script.shown[0]
    assert ask[0] == "ask" and tr("confirm.then_play", "ar") in ask[2]  # the question says the game will start
    order = [c[0] for c in actions.calls if c[0] in {"apply", "play"}]
    assert order == ["apply", "play"] and ("play", "1172470") in actions.calls
    kind, title, text = script.shown[-1]
    assert (kind, title) == ("tell", tr("title.applied", "ar")) and tr("applied.playing", "ar") in text
    assert actions.calls[-2:] == [("scan", "apex"), ("recorded_changes", "apex")]  # the table is read again after


def test_apply_and_play_asks_before_it_writes_or_starts_anything(root: tk.Toplevel) -> None:
    actions = SteamActions()
    window = open_window(root, actions, Script(answers=[False]))
    window.apply_and_play()
    assert not any(c[0] in {"apply", "play"} for c in actions.calls)


def test_a_failed_apply_never_starts_the_game(root: tk.Toplevel) -> None:
    actions = SteamActions()
    actions.apply_error = GameRunningError("close r5apex.exe first")
    script = Script(answers=[True])
    open_window(root, actions, script).apply_and_play()
    assert any(c[0] == "apply" for c in actions.calls) and not any(c[0] == "play" for c in actions.calls)
    assert script.shown[-1][0] == "warn" and not any(s[1] == tr("title.applied", "ar") for s in script.shown)


def test_a_game_that_cannot_be_started_is_said_after_the_changes_were_applied(root: tk.Toplevel) -> None:
    actions = SteamActions()
    actions.play_error = OSError(2, "No application is associated with the address")
    script = Script(answers=[True])
    window = open_window(root, actions, script)
    window.apply_and_play()
    warned = [s for s in script.shown if s[0] == "warn"]
    assert len(warned) == 1 and warned[0][1] == tr("error.launch", "ar") and "No application" in warned[0][2]
    kind, title, text = script.shown[-1]
    assert (kind, title) == ("tell", tr("title.applied", "ar")) and tr("applied.playing", "ar") not in text
    assert not window.busy and enabled(window.scan_button)


@pytest.mark.parametrize("error", [RuntimeError("boom"), TypeError("bad"), AttributeError("no startfile")])
def test_any_failure_to_start_the_game_still_says_the_changes_were_applied(root: tk.Toplevel, error: Exception) -> None:
    actions = SteamActions()
    actions.play_error = error
    script = Script(answers=[True])
    window = open_window(root, actions, script)
    window.apply_and_play()
    assert any(c[0] == "apply" for c in actions.calls)
    assert [s[1] for s in script.shown if s[0] == "warn"] == [tr("error.launch", "ar")]
    kind, title, text = script.shown[-1]
    assert (kind, title) == ("tell", tr("title.applied", "ar")) and tr("applied.playing", "ar") not in text
    assert not window.busy and enabled(window.scan_button)


def test_plain_apply_never_starts_the_game(root: tk.Toplevel) -> None:
    actions = SteamActions()
    script = Script(answers=[True])
    open_window(root, actions, script).apply()
    assert any(c[0] == "apply" for c in actions.calls) and not any(c[0] == "play" for c in actions.calls)
    assert tr("confirm.then_play", "ar") not in script.shown[0][2]
    assert tr("applied.playing", "ar") not in script.shown[-1][2]


def test_apply_and_play_does_nothing_for_a_game_steam_does_not_list(root: tk.Toplevel) -> None:
    actions = FakeActions()
    script = Script(answers=[True])
    open_window(root, actions, script).apply_and_play()
    assert script.shown == [] and not any(c[0] in {"apply", "play"} for c in actions.calls)


def test_the_real_actions_start_a_game_only_through_a_steam_address(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.games import launch
    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    opened: list[str] = []
    monkeypatch.setattr(launch.os, "startfile", opened.append, raising=False)  # never starts anything for real
    try:
        actions = RealActions(tmp_path)
        actions.play("1172470")
        with pytest.raises(ValueError):
            actions.play("1172470 -applaunch")
    finally:
        set_home(None)
    assert opened == ["steam://rungameid/1172470"]


# ---- clear cache ---------------------------------------------------------------------------------------------


def test_clear_cache_says_so_when_there_is_nothing(root: tk.Toplevel) -> None:
    actions = FakeActions()
    script = Script()
    window = open_window(root, actions, script)
    window.clear_cache()
    assert script.shown[-1] == ("tell", tr("cache.title", "ar"), tr("cache.empty", "ar"))
    assert ("cache_contents",) in actions.calls and ("clear_cache",) not in actions.calls and not window.busy


def test_clear_cache_asks_with_the_lines_and_the_total_and_clears_only_on_yes(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.cache = CacheContents(scans=(2, 2048), sessions=(1, 3 * 1024 ** 2), temp=(0, 0))
    actions.clear_result = ClearResult(2048 + 3 * 1024 ** 2, 0)
    script = Script(answers=[False, True])
    window = open_window(root, actions, script)
    window.clear_cache()
    kind, title, text = script.shown[-1]
    assert (kind, title) == ("ask", tr("cache.title", "ar"))
    assert tr("cache.scans", "ar", count=2, size="2 KB") in text and "3.0 MB" in text
    assert tr("cache.temp", "ar", count=0, size="0 KB") not in text
    assert ("clear_cache",) not in actions.calls  # said no
    window.clear_cache()
    assert ("clear_cache",) in actions.calls
    assert script.shown[-1] == ("tell", tr("cache.title", "ar"), tr("cache.done", "ar", size="3.0 MB"))
    assert not window.busy and enabled(window.clear_cache_button)


def test_clear_cache_reports_what_could_not_be_removed(root: tk.Toplevel) -> None:
    actions = FakeActions()
    actions.cache = CacheContents(scans=(2, 2048))
    actions.clear_result = ClearResult(1024, 1)
    script = Script(answers=[True])
    open_window(root, actions, script).clear_cache()
    assert tr("cache.partial", "ar", count=1) in script.shown[-1][2]


def test_clear_cache_failures_are_shown_under_its_own_title(root: tk.Toplevel) -> None:
    from framedoctor.application.errors import CaptureError

    actions = FakeActions()
    actions.cache = CacheContents(scans=(1, 10))
    actions.clear_error = CaptureError("a measurement is running; clear the cache after it ends")
    script = Script(answers=[True])
    window = open_window(root, actions, script)
    window.clear_cache()
    assert script.shown[-1] == ("warn", tr("cache.title", "ar"), "a measurement is running; clear the cache after it ends")
    assert not window.busy
    actions.cache_error = OSError(5, "Access is denied")
    window.clear_cache()
    assert script.shown[-1][:2] == ("warn", tr("cache.title", "ar")) and not window.busy


def test_the_window_is_busy_and_stays_open_while_the_cache_is_cleared(root: tk.Toplevel) -> None:
    pending: list[tuple[Callable[[], Any], Callable[[Any, BaseException | None], None]]] = []
    actions = FakeActions()
    actions.cache = CacheContents(scans=(1, 10))
    script = Script(answers=[True])
    window = open_window(root, actions, script)
    window.run = lambda work, done: pending.append((work, done))
    window.clear_cache()
    work, done = pending.pop(0)
    done(work(), None)  # counted: the question is answered yes, and the deleting starts
    assert window.busy and not enabled(window.clear_cache_button) and not enabled(window.apply_button)
    window.clear_cache()
    assert len(pending) == 1  # a second press while it runs starts nothing
    window.close()
    assert root.winfo_exists() and script.shown[-1][:2] == ("warn", "انتظر")  # files are being deleted
    work, done = pending.pop(0)
    window.run = at_once
    done(work(), None)
    assert not window.busy and enabled(window.clear_cache_button)


def test_the_new_buttons_wait_for_a_free_window(root: tk.Toplevel) -> None:
    actions = SteamActions()
    window = open_window(root, actions, Script(answers=[True, True]))
    window._set_busy("busy")
    before = list(actions.calls)
    window.apply_and_play()
    window.clear_cache()
    assert actions.calls == before and not enabled(window.clear_cache_button)


def test_the_real_actions_clear_only_the_cache_files_of_their_home(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    from framedoctor.presentation.games import set_home
    from framedoctor.presentation.gui import RealActions

    scan = tmp_path / "data" / "scans" / "20260102-030405-apex.json"
    scan.parent.mkdir(parents=True)
    scan.write_bytes(b"{}")
    keep = tmp_path / "data" / "scans" / "notes.json"
    keep.write_bytes(b"{}")
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))  # never the real temp folder
    try:
        actions = RealActions(tmp_path)
        assert actions.cache_contents().scans == (1, 2)
        assert actions.clear_cache().removed_bytes == 2
    finally:
        set_home(None)
    assert not scan.exists() and keep.exists()


# ---- the whole window at its smallest size -----------------------------------------------------------------


def inside(widget: Any, window: tk.Misc) -> bool:
    """The widget is on screen and wholly inside the window."""
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return (widget.winfo_ismapped() and widget.winfo_width() > 1 and widget.winfo_height() > 1
            and window.winfo_rootx() <= left and left + widget.winfo_width() <= window.winfo_rootx() + window.winfo_width()
            and window.winfo_rooty() <= top and top + widget.winfo_height() <= window.winfo_rooty() + window.winfo_height())


@pytest.mark.parametrize("language", ["ar", "en"])
@pytest.mark.parametrize("busy", [False, True])
@pytest.mark.parametrize("long_home", [False, True])
def test_every_button_of_the_bottom_frame_and_the_tools_row_fits_at_the_smallest_size(
        root: tk.Toplevel, tmp_path: Path, language: str, busy: bool, long_home: bool) -> None:
    from framedoctor.domain.system import CheckStatus, SystemCheck

    class Crowded(SteamActions):  # many long notes, as the existing small-window test has
        def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
            report = super().scan(game_id, mode)
            checks = tuple(SystemCheck(f"c{i}", CheckStatus.WARN, "x " * 60, "تنبيه طويل " * 12) for i in range(9))
            return ScanReport(report.profile, report.game, report.comparisons, report.proposed, checks)

    home = tmp_path / ("a-long-folder-name" * 3) / ("and-another-one" * 2) if long_home else tmp_path
    window = SettingsWindow(root, Crowded(), Script().dialogs(), at_once, home=home, language=language)
    window.start()
    root.deiconify()
    root.geometry("700x400")  # smaller than the window allows: it stops at its minimum
    root.update()
    try:
        assert root.minsize() == (860, 580) and (root.winfo_width(), root.winfo_height()) == (860, 580)
        bottom = [window.apply_button, window.apply_play_button, window.verify_button, window.data_label]
        tools = [window.measure_button, window.background_button, window.clear_cache_button]
        if busy:
            window._set_busy("busy")
            root.update()
        for widget in bottom[:3] + tools + ([] if long_home else [window.data_label]):  # a long path may be cut off
            assert inside(widget, root), widget
        assert all(w.winfo_height() >= 20 for w in bottom[:3] + tools)
        # the buttons keep their order, one after the other, and never overlap
        for row in (bottom, tools):
            spans = sorted((w.winfo_rootx(), w.winfo_rootx() + w.winfo_width()) for w in row)
            assert all(spans[i][1] <= spans[i + 1][0] for i in range(len(spans) - 1)), spans
        edges = [w.winfo_rootx() for w in bottom[:3]]
        assert edges == sorted(edges, reverse=window.rtl)  # Apply, Apply and play, Verify: first at the start side
        # the tools row sits above the bottom frame, and the notes above both
        assert max(w.winfo_rooty() + w.winfo_height() for w in tools) <= min(w.winfo_rooty() for w in bottom)
        assert all(label.winfo_rooty() + label.winfo_height() <= min(w.winfo_rooty() for w in tools)
                   for label in window._note_labels)
    finally:
        root.withdraw()


@pytest.mark.parametrize("language", ["ar", "en"])
def test_the_busy_and_countdown_texts_are_readable_at_the_smallest_size(
        root: tk.Toplevel, tmp_path: Path, language: str) -> None:
    window = SettingsWindow(root, SteamActions(), Script().dialogs(), at_once, home=tmp_path, language=language)
    window.start()
    root.deiconify()
    root.geometry("700x400")
    root.update()
    try:
        for key, kwargs in (("busy.measure_wait", {"seconds": 10}), ("busy.measure", {"seconds": 59}),
                            ("busy.background", {}), ("busy.scan", {})):
            window._set_busy(window.t(key, **kwargs))
            root.update()
            assert inside(window.state, root), key
            assert window.state.winfo_width() >= window.state.winfo_reqwidth(), key  # the whole text fits
    finally:
        root.withdraw()

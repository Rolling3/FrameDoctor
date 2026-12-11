"""A game without a profile of its own in the window and on the command line: every setting of its files,
suggestions by name, and changing one value by hand."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from framedoctor.application.apply_ports import ApplyResult, ChangeRecord
from framedoctor.application.scan import FoundFile, GameFiles, ScanReport, scan_game
from framedoctor.domain.catalog import ACCOUNT_FOLDER, FoundSettingsFile, InstalledGame
from framedoctor.domain.profiles import APEX, GameProfile, Mode
from framedoctor.domain.profiles.generic import found_file_id
from framedoctor.domain.profiles.model import BY_HAND
from framedoctor.domain.profiles.unreal import catalog_profile
from framedoctor.domain.tweaks import HandEditError, Tweak
from framedoctor.presentation import gui_model
from framedoctor.presentation.gui import Machine, SettingsWindow
from framedoctor.presentation.i18n import AR, EN, tr
from tests.infrastructure.test_generic_apply import NoFacts
from tests.test_gui import FakeActions, Script, at_once, enabled, plain

REL = "id Software\\DOOMEternal\\base\\DOOMEternalConfig.cfg"
LABEL = "%USERPROFILE%\\Saved Games\\" + REL
FILE = FoundSettingsFile(found_file_id("cfg", "saved_games", REL), "saved_games", REL, "cfg", None, LABEL)
GAME = InstalledGame("steam-782330", "DOOM Eternal", "steam", PureWindowsPath("D:\\DOOM"),
                     executables=(PureWindowsPath("D:\\DOOM\\DOOMEternalx64vk.exe"),),
                     process_names=("DOOMEternalx64vk.exe",), launcher_process_names=("steam.exe",),
                     settings_files=(FILE,))
# Every effect already off: no suggestion is left, only the settings themselves.
VALUES = {"r_swapInterval": "0", "r_motionBlurQuality": "0", "r_fov": "90", "m_sensitivity": "4.5",
          "lastSteamId": "1", "playerName": "Slayer"}


def report(values: dict[str, str] | None = None, game: InstalledGame = GAME, running: tuple[str, ...] = (),
           missing: frozenset[str] = frozenset(), mode: Mode = Mode.PERFORMANCE) -> ScanReport:
    profile = catalog_profile(game, mode)
    files = tuple(FoundFile(f.file_id, None, f.label, False) if f.file_id in missing else
                  FoundFile(f.file_id, Path("x.cfg"), f.label, True, dict(VALUES if values is None else values),
                            repeated=frozenset({"bindset", "m_sensitivity"}))
                  for f in game.settings_files)
    reader = SimpleNamespace(read=lambda p: GameFiles(files, running=running))
    return scan_game(profile, reader, NoFacts())  # type: ignore[arg-type]


def row(rows: list[gui_model.Row], key: str) -> gui_model.Row:
    return next(r for r in rows if r.key == key)


# ---- the window model ----------------------------------------------------------


def test_the_game_is_labelled_by_its_files() -> None:
    assert gui_model.game_label(GAME.game_id, GAME.name, {}, EN, {GAME.game_id: GAME}) == (
        "DOOM Eternal (settings from its files)")


def test_every_setting_is_listed_with_whether_it_can_be_changed() -> None:
    rows, total = gui_model.all_rows(report(), EN)
    assert total == len(VALUES) and [r.key for r in rows] == list(VALUES)
    fov = row(rows, "r_fov")
    assert fov.editable and fov.current == "90" and fov.tag == "plain" and fov.file_label == LABEL
    assert fov.status == tr("status.can_change", EN) and fov.note == tr("edit.can", EN)
    assert row(rows, "lastSteamId").current == "(hidden)" and not row(rows, "lastSteamId").editable
    name = row(rows, "playerName")
    assert name.current == "(text)" and name.note == tr("edit.why.not_plain", EN)
    sens = row(rows, "m_sensitivity")  # twice in the file
    assert not sens.editable and sens.note == tr("edit.why.repeated", EN)


def test_the_filter_and_the_row_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    rows, total = gui_model.all_rows(report(), EN, " R_ ")
    assert [r.key for r in rows] == ["r_swapInterval", "r_motionBlurQuality", "r_fov"] and total == 3
    monkeypatch.setattr(gui_model, "MAX_ROWS", 2)
    rows, total = gui_model.all_rows(report(), EN)
    assert len(rows) == 2 and total == len(VALUES)


def test_a_suggestion_by_name_is_a_row_that_names_its_file() -> None:
    scanned = report({**VALUES, "r_motionBlurQuality": "2"})
    rows = gui_model.rows(scanned, EN)
    assert [(r.key, r.recommended, r.tag) for r in rows] == [("r_swapInterval", "0", "ok"),
                                                             ("r_motionBlurQuality", "0", "change")]
    assert rows[1].file_label == LABEL and rows[1].editable
    assert gui_model.summary(scanned, EN) == tr("summary.count", EN, count=1)
    every = gui_model.all_rows(scanned, EN)[0]
    assert row(every, "r_motionBlurQuality").recommended == "0"


def test_the_summary_says_why_nothing_is_proposed() -> None:
    assert gui_model.summary(report(), AR) == tr("summary.none_files", AR)
    assert gui_model.summary(report({"r_fov": "90"}), AR) == tr("summary.no_suggestions", AR)
    assert gui_model.summary(report(missing=frozenset({FILE.file_id})), EN) == tr("summary.files_missing", EN)
    locked = replace(GAME, settings_files=(replace(FILE, read_only=ACCOUNT_FOLDER),))
    assert gui_model.summary(report(game=locked), EN) == tr("summary.read_only_files", EN)
    bare = replace(GAME, settings_files=())
    assert gui_model.summary(report(game=bare), EN) == tr("summary.no_files", EN)


def test_a_game_whose_settings_are_a_registry_key_is_labelled_so() -> None:
    from framedoctor.domain.profiles.generic import PREFS_BASE, prefs_label

    relative = "Black Salt Games\\DREDGE"
    key = FoundSettingsFile(found_file_id("reg", PREFS_BASE, relative), PREFS_BASE, relative, "reg", None,
                            prefs_label(relative))
    game = replace(GAME, engine="unity", settings_files=(key,))
    assert gui_model.game_label(game.game_id, game.name, {}, EN, {game.game_id: game}) == (
        "DOOM Eternal (settings from the registry)")
    assert gui_model.game_label(game.game_id, game.name, {}, AR, {game.game_id: game}).endswith("سجل النظام")
    both = replace(game, settings_files=(key, FILE))
    assert gui_model.game_label(both.game_id, both.name, {}, EN, {both.game_id: both}).endswith("its files)")
    from framedoctor.presentation.commands import _support

    assert _support(game) == "settings from its registry key"  # the games command says the same
    assert _support(both) == "settings from its own files"


def test_reading_notes_are_said_in_the_windows_language() -> None:
    from framedoctor.application.scan import NOTE_NO_EXECUTABLE, NOTE_NO_SETTINGS, ReadNote

    notes = (ReadNote("no settings FrameDoctor can change for this game (unity engine); system checks only",
                      NOTE_NO_SETTINGS, engine="unity"),
             ReadNote("no game executable found in its folder", NOTE_NO_EXECUTABLE),
             "autoexec.cfg present")
    base = report()
    scanned = replace(base, game=replace(base.game, notes=notes))
    arabic = gui_model.file_notes(scanned, AR)
    # The note that nothing can be changed is the summary's own; a coded note is in Arabic; an uncoded one stays
    # English, kept left to right.
    assert arabic == [tr("note.no_executable", AR), gui_model.LRE + "autoexec.cfg present" + gui_model.PDF]
    assert gui_model.file_notes(scanned, EN) == [tr("note.no_executable", EN), "autoexec.cfg present"]
    assert all(str(note) in notes for note in scanned.game.notes)  # the scan command keeps the English text


def test_some_files_missing_is_said_apart_from_all_settings_matching() -> None:
    other_rel = "id Software\\DOOMEternal\\base\\video_settings.cfg"
    other = FoundSettingsFile(found_file_id("cfg", "saved_games", other_rel), "saved_games", other_rel, "cfg")
    game = replace(GAME, settings_files=(FILE, other))
    scanned = report({**VALUES, "r_dof": "0"}, game=game, missing=frozenset({other.file_id}))
    # A setting recognised by name is known only from files that were read.
    assert gui_model.summary(scanned, EN) == tr("summary.none_files", EN)
    with_rule = report({**VALUES, "r_dof": "1"}, game=game, missing=frozenset({other.file_id}))
    assert gui_model.summary(with_rule, EN) == tr("summary.count", EN, count=1)


def test_a_hand_edit_is_planned_confirmed_and_refused_with_its_reason() -> None:
    scanned = report()
    fov = row(gui_model.all_rows(scanned, EN)[0], "r_fov")
    assert "90" in gui_model.edit_prompt(scanned, fov, EN) and "a number" in gui_model.edit_prompt(scanned, fov, EN)
    profile, tweak = gui_model.hand_plan(scanned, fov, "100")
    assert (tweak.key, tweak.expected, tweak.value) == ("r_fov", "90", "100")
    assert any(r.origin == BY_HAND for r in profile.recommendations)
    text = gui_model.confirmation(profile, [tweak], EN)
    assert "r_fov (by hand): 90" in text and "100" in text
    assert tr("row.file", EN, file=LABEL) in text
    assert tr("confirm.rules_found", EN) in text and tr("confirm.undo_hand", EN) in text
    assert tr("confirm.rules", EN) not in text
    with pytest.raises(HandEditError) as refused:
        gui_model.hand_plan(scanned, fov, "ninety")
    assert gui_model.hand_problem(refused.value, AR) == tr("edit.why.need_number", AR)


def test_a_suggestion_confirmation_names_the_file_without_the_by_hand_mark() -> None:
    scanned = report({**VALUES, "r_motionBlurQuality": "2"})
    text = gui_model.confirmation(scanned.profile, gui_model.plan(scanned), EN)
    assert tr("confirm.rules_found", EN) in text and tr("confirm.by_hand", EN) not in text
    assert tr("confirm.undo_hand", EN) not in text and tr("row.file", EN, file=LABEL) in text


def test_rows_of_a_game_with_a_profile_are_never_editable_and_keep_their_text() -> None:
    from tests.test_gui_model import report as apex_report

    rows = gui_model.rows(apex_report())
    assert not any(r.editable for r in rows) and all(r.file_label == "" for r in rows)
    text = gui_model.confirmation(APEX, gui_model.plan(apex_report()))
    assert tr("confirm.rules") in text and tr("confirm.rules_found") not in text


def test_the_applied_text_names_a_found_file_by_its_place() -> None:
    record = ChangeRecord(change_id="c", game_id=GAME.game_id, file_id=FILE.file_id, base="saved_games",
                          relative=REL, original_sha256="a" * 64, tweaks=(), created_at="t", state="applied",
                          applied_sha256="b" * 64)
    text = gui_model.applied_text(ApplyResult(records=(record,)), EN, labels={FILE.file_id: LABEL})
    assert LABEL in text and FILE.file_id not in text


# ---- the window ----------------------------------------------------------------


class FilesActions(FakeActions):
    def __init__(self, scanned: ScanReport) -> None:
        super().__init__()
        self.report = scanned
        self.applied: list[tuple[GameProfile, list[Tweak]]] = []

    def machine(self) -> Machine:
        return Machine(games={GAME.game_id: GAME})

    def scan(self, game_id: str, mode: Mode = Mode.PERFORMANCE) -> ScanReport:
        self.calls.append(("scan", game_id))
        return replace(self.report, game=replace(self.report.game, running=self.running))

    def apply(self, profile: GameProfile, tweaks: list[Tweak]) -> ApplyResult:
        self.applied.append((profile, list(tweaks)))
        return ApplyResult(records=())


@pytest.fixture
def root(tk_app: tk.Tk) -> Iterator[tk.Toplevel]:
    window = tk.Toplevel(tk_app)
    window.withdraw()
    yield window
    window.destroy()


def files_window(root: tk.Toplevel, actions: FilesActions, script: Script,
                 typed: str | None = "100") -> SettingsWindow:
    dialogs = script.dialogs()
    dialogs.edit_value = lambda title, prompt, current: (script.shown.append(("edit", title, prompt)), typed)[1]
    window = SettingsWindow(root, actions, dialogs, at_once)
    window.start()
    window.game.current([gid for gid, _ in window._choices].index(GAME.game_id))
    window.scan()
    return window


def select(window: SettingsWindow, key: str) -> None:
    index = next(i for i, r in enumerate(window._shown) if r.key == key)
    window.tree.selection_set(str(index))
    window.root.update()


def test_a_game_with_nothing_suggested_opens_on_every_setting(root: tk.Toplevel) -> None:
    window = files_window(root, FilesActions(report()), Script())
    assert window.show_all_var.get() and len(window.tree.get_children()) == len(VALUES)
    assert plain(window.summary.cget("text")) == tr("summary.none_files")
    assert not enabled(window.edit_button)  # nothing selected yet
    select(window, "r_fov")
    assert enabled(window.edit_button)
    assert tr("edit.can") in plain(window.reason.cget("text"))


def test_changing_a_value_asks_then_applies_that_one_change(root: tk.Toplevel) -> None:
    actions = FilesActions(report())
    script = Script(answers=[False, True])
    window = files_window(root, actions, script)
    select(window, "r_fov")
    window.edit_selected()  # declined at the confirmation
    assert actions.applied == []
    window.edit_selected()
    assert [(t.key, t.expected, t.value) for t in actions.applied[0][1]] == [("r_fov", "90", "100")]
    assert any(r.origin == BY_HAND for r in actions.applied[0][0].recommendations)
    asked = [text for kind, _, text in script.shown if kind == "ask"]
    assert len(asked) == 2 and tr("confirm.rules_found") in plain(asked[1])
    assert ("scan", GAME.game_id) in actions.calls[-3:]  # scanned again after the change


def test_a_refused_value_or_a_cancel_writes_nothing(root: tk.Toplevel) -> None:
    actions = FilesActions(report())
    script = Script()
    window = files_window(root, actions, script, typed="ninety")
    select(window, "r_fov")
    window.edit_selected()
    assert actions.applied == [] and script.shown[-1][0] == "warn"
    assert plain(script.shown[-1][2]) == tr("edit.why.need_number")
    quiet = Script()
    cancel = FilesActions(report())
    cancelled = files_window(root, cancel, quiet, typed=None)
    select(cancelled, "r_fov")
    cancelled.edit_selected()
    assert cancel.applied == [] and [kind for kind, _, _ in quiet.shown] == ["edit"]


def test_a_setting_that_cannot_change_says_why(root: tk.Toplevel) -> None:
    actions = FilesActions(report())
    script = Script()
    window = files_window(root, actions, script)
    select(window, "lastSteamId")
    assert not enabled(window.edit_button)
    window.edit_selected()
    assert script.shown[-1][0] == "tell" and plain(script.shown[-1][2]) == tr("edit.why.hidden")
    assert actions.applied == [] and not any(kind == "edit" for kind, _, _ in script.shown)


def test_nothing_is_changed_while_the_game_runs(root: tk.Toplevel) -> None:
    actions = FilesActions(report())
    actions.running = ("DOOMEternalx64vk.exe",)
    script = Script()
    window = files_window(root, actions, script)
    select(window, "r_fov")
    assert not enabled(window.edit_button)
    window.edit_selected()
    assert actions.applied == [] and script.shown[-1][0] == "warn"


def test_the_filter_and_the_switch_follow_the_players_choice(root: tk.Toplevel) -> None:
    actions = FilesActions(report({**VALUES, "r_motionBlurQuality": "2"}))
    window = files_window(root, actions, Script())
    assert not window.show_all_var.get() and len(window.tree.get_children()) == 2  # the suggestions
    window.show_all_var.set(True)
    window._show_all_chosen()
    assert len(window.tree.get_children()) == len(VALUES)
    window.filter_var.set("fov")
    window._filter_now()
    assert [window.tree.item(i)["values"] for i in window.tree.get_children()] and len(window.tree.get_children()) == 1
    window.scan()  # a rescan keeps the choice made for this game
    assert window.show_all_var.get()


# ---- the command line ----------------------------------------------------------


@pytest.fixture
def doom_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    from framedoctor.application.apply import ApplyServices
    from framedoctor.domain.hardware import UNKNOWN
    from framedoctor.infrastructure.change_log import FileChangeLog
    from framedoctor.infrastructure.formats.editing import SettingsEditor
    from framedoctor.infrastructure.games.generic import CatalogSettingsReader
    from framedoctor.infrastructure.settings_files import KnownFolderFiles
    from framedoctor.presentation import apply_commands, commands
    from tests.application.test_apply import Clock, FakeProcesses, NoGuard

    bases = {"saved_games": tmp_path / "SG"}
    target = bases["saved_games"].joinpath(*PureWindowsPath(REL).parts)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"bindset \"default\"\r\nr_swapInterval 1\r\nr_fov 90\r\nlastSteamId 76561198000000000\r\n")
    services = ApplyServices(files=KnownFolderFiles(bases), editor=SettingsEditor(),
                             changes=FileChangeLog(tmp_path / "data"), processes=FakeProcesses(), guard=NoGuard(),
                             clock=Clock())
    monkeypatch.setattr(apply_commands, "_services", lambda args: services)
    monkeypatch.setattr(commands, "tuned_for_this_pc", lambda args: (catalog_profile(GAME), UNKNOWN))
    monkeypatch.setattr("framedoctor.presentation.games.settings_reader",
                        lambda *a, **kw: CatalogSettingsReader(GAME, folders=KnownFolderFiles(bases)))
    return target


def test_settings_lists_the_files_settings(doom_cli, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    from framedoctor.presentation.cli import main

    assert main(["settings", GAME.game_id]) == 0
    out = capsys.readouterr().out
    assert FILE.file_id in out and "r_fov" in out and "can change" in out
    assert "76561198000000000" not in out  # an id is never printed
    assert main(["settings", GAME.game_id, "--filter", "fov", "--json"]) == 0
    import json

    listed = json.loads(capsys.readouterr().out)
    assert listed == [{"file": FILE.file_id, "key": "r_fov", "value": "90", "editable": True,
                       "status": "Can change", "note": ""}]


def test_set_shows_the_plan_and_writes_only_with_yes(doom_cli, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    from framedoctor.presentation.cli import main

    before = doom_cli.read_bytes()
    assert main(["set", GAME.game_id, FILE.file_id, "R_FOV", "100"]) == 0
    out = capsys.readouterr().out
    assert "r_fov: 90 -> 100" in out and "(set by hand)" in out and "Nothing was written" in out
    assert doom_cli.read_bytes() == before
    assert main(["set", GAME.game_id, FILE.file_id, "r_fov", "100", "--yes"]) == 0
    assert doom_cli.read_bytes() == before.replace(b"r_fov 90", b"r_fov 100")


@pytest.mark.parametrize(("argv", "said"), [
    (["lastSteamId", "1"], "not shown or changed"),
    (["r_fov", "x"], "Type a number"),
    (["r_nothing", "1"], "is not in that file"),
])
def test_set_refuses_with_the_reason(doom_cli, capsys: pytest.CaptureFixture[str], argv: list[str],  # type: ignore[no-untyped-def]
                                     said: str) -> None:
    from framedoctor.presentation.cli import main

    before = doom_cli.read_bytes()
    assert main(["set", GAME.game_id, FILE.file_id, *argv, "--yes"]) == 2
    assert said in capsys.readouterr().out and doom_cli.read_bytes() == before


def test_apply_never_says_settings_match_when_none_was_recognised(doom_cli,  # type: ignore[no-untyped-def]
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    from framedoctor.presentation.cli import main
    from framedoctor.presentation.scan_view import render_scan

    doom_cli.write_bytes(b"r_fov 90\r\nr_gamma 1\r\n")  # no effect named, so nothing to compare
    assert main(["apply", GAME.game_id]) == 0
    out = capsys.readouterr().out
    assert "already match" not in out and "no change FrameDoctor can write" in out
    read_only = catalog_profile(replace(GAME, settings_files=tuple(replace(f, read_only=ACCOUNT_FOLDER)
                                                                   for f in GAME.settings_files)))
    text = render_scan(ScanReport(replace(read_only, catalog_mode=None), GameFiles(()), (), (), ()))
    assert "already match" not in text and "knows no setting of this game" in text


def test_set_refuses_a_file_that_is_not_the_games(doom_cli, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    from framedoctor.presentation.cli import main

    assert main(["set", GAME.game_id, "videoconfig", "r_fov", "1", "--yes"]) == 2
    assert "not a settings file read for this game" in capsys.readouterr().out


def test_apply_writes_the_suggestions_by_name(doom_cli, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    from framedoctor.presentation.cli import main

    assert main(["apply", GAME.game_id, "--yes"]) == 0
    out = capsys.readouterr().out
    assert "r_swapInterval: 1 -> 0" in out and "What the game makes of the values was not checked" in out
    assert b"r_swapInterval 0" in doom_cli.read_bytes()


def test_the_scan_command_never_offers_set_for_a_game_that_takes_no_hand_edits() -> None:
    from framedoctor.domain.catalog import UnrealSettings
    from framedoctor.presentation.scan_view import render_scan

    relative = r"Arena\Saved\Config\WindowsClient\GameUserSettings.ini"
    game = replace(GAME, settings_files=(), anti_cheat="EasyAntiCheat",
                   unreal=UnrealSettings(relative, frozenset({"/Script/Engine.GameUserSettings/bUseVSync"})))
    profile = catalog_profile(game)
    text = render_scan(ScanReport(profile, GameFiles(()), (), (), ()))
    assert "'set' changes one by hand" not in text and "not changed by hand" in text
    open_game = catalog_profile(replace(game, anti_cheat=""))
    assert "'set' changes one by hand" in render_scan(ScanReport(open_game, GameFiles(()), (), (), ()))


def test_an_anti_cheat_game_never_offers_a_change_by_hand() -> None:
    from framedoctor.domain.catalog import UnrealSettings

    relative = "Arena\\Saved\\Config\\WindowsClient\\GameUserSettings.ini"
    keys = frozenset({"/Script/Engine.GameUserSettings/bUseVSync"})
    game = replace(GAME, settings_files=(), unreal=UnrealSettings(relative, keys), anti_cheat="EasyAntiCheat")
    profile = catalog_profile(game)
    values = {"/Script/Engine.GameUserSettings/bUseVSync": "False", "/Script/Engine.GameUserSettings/ResolutionSizeX": "2560"}
    files = (FoundFile(profile.files[0].file_id, Path("g.ini"), "g.ini", True, values),)
    scanned = scan_game(profile, SimpleNamespace(read=lambda p: GameFiles(files)), NoFacts())  # type: ignore[arg-type]
    rows, _ = gui_model.all_rows(scanned, EN)
    assert rows and not any(r.editable for r in rows)
    assert all(r.note == tr("edit.why.anti_cheat_hand", EN) for r in rows)
    assert gui_model.summary(scanned, EN) == tr("summary.none", EN)  # no "change it by hand" hint


def test_a_double_click_changes_the_row_under_the_pointer_and_never_a_selected_one(root: tk.Toplevel) -> None:
    actions = FilesActions(report())
    script = Script(answers=[True])
    window = files_window(root, actions, script)
    select(window, "r_fov")
    target = str(next(i for i, r in enumerate(window._shown) if r.key == "r_motionBlurQuality"))
    # The window is not drawn in the tests, so the tree says what is under the pointer.
    under = {(5, 2): ("heading", ""), (5, 400): ("nothing", ""), (5, 60): ("cell", target)}
    window.tree.identify_region = lambda x, y: under[(x, y)][0]  # type: ignore[method-assign]
    window.tree.identify_row = lambda y: next(r for (_, yy), (_, r) in under.items() if yy == y)  # type: ignore[method-assign]
    for x, y in ((5, 2), (5, 400)):
        window._double_clicked(SimpleNamespace(x=x, y=y))  # type: ignore[arg-type]
    assert not [kind for kind, _, _ in script.shown if kind == "edit"]  # nothing asked for the selected row
    window._double_clicked(SimpleNamespace(x=5, y=60))  # type: ignore[arg-type]
    assert [t.key for t in actions.applied[0][1]] == ["r_motionBlurQuality"]

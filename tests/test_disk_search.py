"""Looking for games outside the stores, and the window's refresh, search and review steps."""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from typing import Any

import pytest

from framedoctor.infrastructure.games import disk_search
from framedoctor.infrastructure.games.disk_search import FoundOnDisk, SearchResult, recognise, search
from framedoctor.presentation import gui_model
from framedoctor.presentation.gui import Dialogs, Machine, SettingsWindow, review_dialog
from tests.infrastructure.test_catalog import touch


def unity(folder: Path, name: str = "Game") -> Path:
    touch(folder / "UnityPlayer.dll", b"x")
    (folder / f"{name}_Data").mkdir(parents=True)
    return touch(folder / f"{name}.exe")


def test_each_engine_s_mark_is_recognised(tmp_path: Path) -> None:
    exe = unity(tmp_path / "U")
    assert recognise(tmp_path / "U") == FoundOnDisk("U", "unity", exe, tmp_path / "U")
    (tmp_path / "R" / "Engine").mkdir(parents=True)
    (tmp_path / "R" / "Proj" / "Content" / "Paks").mkdir(parents=True)
    shipping = touch(tmp_path / "R" / "Proj" / "Binaries" / "Win64" / "Proj-Win64-Shipping.exe")
    assert recognise(tmp_path / "R").exe == shipping  # type: ignore[union-attr]
    touch(tmp_path / "G" / "Gd.pck", b"x")
    assert recognise(tmp_path / "G") is None  # a package without its executable
    touch(tmp_path / "G" / "Gd.exe")
    assert recognise(tmp_path / "G").engine == "godot"  # type: ignore[union-attr]
    touch(tmp_path / "M" / "data.win", b"x")
    touch(tmp_path / "M" / "Maker.exe")
    assert recognise(tmp_path / "M").engine == "gamemaker"  # type: ignore[union-attr]
    touch(tmp_path / "S" / "hl2" / "hl2_misc_dir.vpk", b"x")  # Source: packages in the content folder
    touch(tmp_path / "S" / "launcher.exe")
    hl2 = touch(tmp_path / "S" / "hl2.exe")
    found = recognise(tmp_path / "S")
    assert found is not None and found.engine == "source" and found.exe == hl2
    touch(tmp_path / "V" / "stray.vpk", b"x")  # a lone package is not a Source game
    touch(tmp_path / "V" / "tool.exe")
    assert recognise(tmp_path / "V") is None


def test_a_place_that_is_a_link_is_not_followed(tmp_path: Path) -> None:
    import subprocess

    real = tmp_path / "Elsewhere"
    unity(real / "Game")
    link = tmp_path / "Downloads"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True, check=False,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if made.returncode != 0:
        pytest.skip("could not make a junction here")
    assert search([(link, 2)]).games == ()
    assert [g.folder for g in search([(real, 2), (link, 2)]).games] == [real / "Game"]


@pytest.mark.parametrize("files", [["app.exe"], ["Setup.exe", "UnityPlayer.dll"], ["tool.exe", "data.txt"]])
def test_ordinary_programs_are_not_taken_for_games(tmp_path: Path, files: list[str]) -> None:
    for name in files:
        touch(tmp_path / "P" / name)
    assert recognise(tmp_path / "P") is None


def test_listed_games_system_folders_and_depth_are_respected(tmp_path: Path) -> None:
    listed = tmp_path / "Games" / "Listed"
    unity(listed)
    new = unity(tmp_path / "Games" / "New", "New")
    unity(tmp_path / "Windows" / "Hidden")  # a system folder is never searched
    unity(tmp_path / "a" / "b" / "c" / "d" / "Deep")  # too deep
    result = search([(tmp_path, 3)], [listed])
    assert [g.exe for g in result.games] == [new] and result.complete


def test_the_search_stops_when_asked_or_at_its_limits(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"F{index}").mkdir()
    stop = threading.Event()
    stop.set()
    assert not search([(tmp_path, 2)], stop=stop).complete
    assert not search([(tmp_path, 2)], max_folders=2).complete
    ticks = iter([0.0, 0.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0])
    assert not search([(tmp_path, 2)], time_limit_s=10, clock=lambda: next(ticks)).complete


def test_a_game_folder_is_not_searched_further(tmp_path: Path) -> None:
    outer = unity(tmp_path / "Outer", "Outer")
    unity(tmp_path / "Outer" / "Mods" / "Inner", "Inner")
    assert [g.exe for g in search([(tmp_path, 3)]).games] == [outer]


def test_games_with_their_own_profile_are_not_offered_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.presentation import games

    monkeypatch.setattr(games, "_FOUND", {})
    monkeypatch.setattr(disk_search, "default_places", lambda: [(tmp_path, 2)])
    unity(tmp_path / "Rob", "ROB RUN")  # the profile game's executable name
    new = unity(tmp_path / "Indie", "Indie")
    assert [g.exe for g in games.search_new_games().games] == [new]


def test_adding_many_found_games_looks_at_the_list_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.games import custom
    from framedoctor.presentation import games

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(games, "_FOUND", {})
    games.set_home(home)
    calls: list[int] = []
    real = custom.custom_games
    monkeypatch.setattr(custom, "custom_games", lambda *a, **k: calls.append(1) or real(*a, **k))
    try:
        exes = [unity(tmp_path / f"G{i}", f"G{i}") for i in range(12)]
        added, failures = games.add_games(exes)
        assert len(added) == 12 and not failures and len(calls) == 1
        assert len(custom.stored_paths(home)) == 12
    finally:
        games.set_home(None)


def test_closing_the_window_stops_a_search(tk_app: tk.Tk, tmp_path: Path) -> None:
    from framedoctor.presentation.gui import Dialogs as D

    root = tk.Toplevel(tk_app)
    root.withdraw()
    actions = SearchingActions(tmp_path)
    pending: list[Any] = []
    window = SettingsWindow(root, actions, D(lambda t, x: True, lambda t, x: None, lambda t, x: pytest.fail(x)),
                            lambda work, done: pending.append((work, done)), language="en")
    window.search_pc()
    stop = window._search_stop
    window.close()
    assert stop is not None and stop.is_set() and not root.winfo_exists()


def test_only_fixed_drives_are_searched() -> None:
    assert all(p.anchor == str(p) for p in disk_search.fixed_drives())


# ---- the window -------------------------------------------------------------------


class SearchingActions:
    def __init__(self, tmp_path: Path) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.found = (FoundOnDisk("Indie", "unity", tmp_path / "Indie" / "Indie.exe", tmp_path / "Indie"),
                      FoundOnDisk("Other", "godot", tmp_path / "Other" / "Other.exe", tmp_path / "Other"))
        self.result = SearchResult(self.found, 120, True)
        self.games: dict[str, Any] = {}

    def machine(self) -> Machine:
        return Machine(installed={}, games=dict(self.games))

    def refresh(self) -> Machine:
        self.calls.append(("refresh", None))
        return self.machine()

    def search_disk(self, stop: threading.Event) -> SearchResult:
        self.calls.append(("search", stop.is_set()))
        return self.result

    def add_games(self, exes: list[Path]) -> Any:
        from framedoctor.domain.catalog import InstalledGame
        from framedoctor.presentation.gui import AddResult

        added = []
        for exe in exes:
            self.calls.append(("add", exe.name))
            game_id = f"custom-{exe.stem.lower()}-00000000"
            self.games[game_id] = InstalledGame(game_id, exe.stem, "custom", exe.parent)
            added.append(game_id)
        return AddResult(added, [], self.machine())

    def recorded_changes(self, profile: Any) -> None:
        return None

    def remove_game(self, game_id: str) -> bool:
        return True

    def scan(self, game_id: str, mode: Any = None) -> Any:
        from tests.test_gui import CatalogActions

        self.calls.append(("scan", game_id))
        actions = CatalogActions()
        actions.games = {**actions.games, **self.games}
        return actions.scan(game_id)


def window_for(root: tk.Misc, actions: SearchingActions, review: Any) -> tuple[SettingsWindow, list[Any]]:
    from tests.test_gui import at_once

    told: list[Any] = []
    dialogs = Dialogs(lambda t, x: True, lambda t, x: told.append((t, x)), lambda t, x: told.append(("warn", x)),
                      review_games=review)
    return SettingsWindow(root, actions, dialogs, at_once, language="en"), told


def test_refresh_reads_the_list_again_and_keeps_the_chosen_game(tk_app: tk.Tk, tmp_path: Path) -> None:
    root = tk.Toplevel(tk_app)
    root.withdraw()
    actions = SearchingActions(tmp_path)
    window, _ = window_for(root, actions, None)
    window.start()
    chosen = window._chosen_id()
    window.refresh_list()
    assert ("refresh", None) in actions.calls and window._chosen_id() == chosen
    root.destroy()


def test_search_shows_the_review_list_and_adds_only_the_ticked_games(tk_app: tk.Tk, tmp_path: Path) -> None:
    root = tk.Toplevel(tk_app)
    root.withdraw()
    actions = SearchingActions(tmp_path)
    seen: list[Any] = []

    def review(texts: Any, rows: list[tuple[str, str, str]]) -> list[int]:
        seen.append(rows)
        return [1]  # the player keeps only the second game

    window, told = window_for(root, actions, review)
    window.search_pc()
    assert [r[0] for r in seen[0]] == ["Indie", "Other"] and seen[0][1][1] == "Godot"
    assert [c for c in actions.calls if c[0] == "add"] == [("add", "Other.exe")]
    assert window._chosen_id() == "custom-other-00000000" and "1 game(s) added" in told[-1][1]
    root.destroy()


def test_a_search_that_finds_nothing_says_so(tk_app: tk.Tk, tmp_path: Path) -> None:
    root = tk.Toplevel(tk_app)
    root.withdraw()
    actions = SearchingActions(tmp_path)
    actions.result = SearchResult((), 900, False)
    window, told = window_for(root, actions, lambda texts, rows: pytest.fail("no review without games"))
    window.search_pc()
    assert "900 folders" in told[-1][1] and "stopped before it finished" in told[-1][1]
    root.destroy()


def test_while_the_search_runs_its_button_stops_it(tk_app: tk.Tk, tmp_path: Path) -> None:
    root = tk.Toplevel(tk_app)
    root.withdraw()
    actions = SearchingActions(tmp_path)
    pending: list[Any] = []
    from framedoctor.presentation.gui import Dialogs as D

    window = SettingsWindow(root, actions, D(lambda t, x: True, lambda t, x: None, lambda t, x: None),
                            lambda work, done: pending.append((work, done)), language="en")
    window.search_pc()
    assert window.search_button.cget("text") == "Stop search" and not window.search_button.instate(["disabled"])
    window.search_pc()  # stop
    work, done = pending[-1]
    done(work(), None)
    assert ("search", True) in actions.calls and window.search_button.cget("text") == "Search this PC"
    root.destroy()


def test_the_review_list_ticks_everything_and_a_click_changes_a_tick(tk_app: tk.Tk) -> None:
    from framedoctor.presentation.gui import REVIEW_TEXTS

    texts = {key: key for key in REVIEW_TEXTS}
    rows = [("A", "Unity", "D:\\A"), ("B", "Godot", "D:\\B")]
    result: list[Any] = []

    shown: list[str] = []
    errors: list[BaseException] = []
    owner = tk.Toplevel(tk_app)  # a shown owner: a dialog of a hidden window is not drawn
    owner.geometry("200x100+0+0")

    def drive() -> None:
        dialog = next(w for w in owner.winfo_children() if isinstance(w, tk.Toplevel))
        try:
            tree = next(w for w in dialog.winfo_children() if w.winfo_class() == "Treeview")
            dialog.update()
            x, y, _, height = tree.bbox("0")
            tree.event_generate("<Button-1>", x=x + 5, y=y + height // 2)  # a click on the first row: untick
            shown.append(tree.set("0", "add"))
            tree.event_generate("<Button-1>", x=5, y=tree.winfo_height() - 2)  # below the rows: no change
            buttons = next(w for w in dialog.winfo_children() if w.winfo_class() == "TFrame")
            next(b for b in buttons.winfo_children() if b.cget("text") == "accept").invoke()
        except BaseException as exc:  # noqa: BLE001 - reported below; the dialog must close either way
            errors.append(exc)
            dialog.destroy()

    owner.after(300, drive)
    result.append(review_dialog(owner, texts, rows, False))
    owner.destroy()
    assert not errors, errors
    assert shown == [""] and result == [[1]]


def test_found_games_are_shown_without_the_user_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\someone")
    monkeypatch.setenv("USERNAME", "someone")
    found = [FoundOnDisk("Odd" + chr(0x202E), "gamemaker", Path(r"C:\Users\someone\Downloads\Odd\Odd.exe"),
                         Path(r"C:\Users\someone\Downloads\Odd"))]
    (name, engine, folder), = gui_model.found_rows(found)
    assert chr(0x202E) not in name and engine == "GameMaker" and "someone" not in folder

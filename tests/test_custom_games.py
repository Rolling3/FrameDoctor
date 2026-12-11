"""Games the player adds by choosing the game's .exe: what is listed, what is kept, and the window's buttons."""

from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from framedoctor.domain.catalog import Support
from framedoctor.infrastructure.games import custom
from framedoctor.presentation import games, gui_model
from framedoctor.presentation.gui import Dialogs, Machine, SettingsWindow
from tests.infrastructure.test_catalog import GUS, touch, unreal_game


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setattr(games, "_FOUND", {})  # no store listing in these tests
    games.set_home(folder)
    yield folder
    games.set_home(None)


def test_an_unreal_build_is_found_from_its_shipping_exe(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Portable" / "Wardogs")
    exe = folder / "Wardogs" / "Binaries" / "Win64" / "WardogsClient-Win64-Shipping.exe"
    local = tmp_path / "Local"
    touch(local / "Wardogs" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    game = custom.game_from_executable(exe, local)
    assert game.folder == folder and game.engine == "unreal" and game.support is Support.UNREAL
    assert game.executables[0] == exe and game.process_names[0] == exe.name
    assert game.store == "custom" and game.game_id.startswith("custom-")
    assert game.game_id == custom.game_from_executable(exe, local).game_id  # stable


@pytest.mark.parametrize(("log", "used"), [("SelfGame.log", True), ("OtherGame.log", False), (None, False)])
def test_an_added_game_uses_a_folder_named_after_its_install_only_when_its_log_is_the_games(
        tmp_path: Path, log: str | None, used: bool) -> None:
    folder = unreal_game(tmp_path / "Portable" / "OtherGame", project="SelfGame")
    local = tmp_path / "Local"
    touch(local / "OtherGame" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    if log is not None:
        touch(local / "OtherGame" / "Saved" / "Logs" / log, b"Log file open\r\n")
    for exe in (folder / "SelfGame" / "Binaries" / "Win64" / "SelfGameClient-Win64-Shipping.exe",
                folder / "SelfGame.exe", touch(folder / "OtherGame.exe")):
        game = custom.game_from_executable(exe, local)
        assert (game.unreal is not None and game.unreal.relative.startswith("OtherGame\\")) is used, exe.name
        assert game.support is (Support.UNREAL if used else Support.CHECKS)


def test_the_project_a_shipping_exe_is_named_after_counts_as_the_games_own(tmp_path: Path) -> None:
    folder = unreal_game(tmp_path / "Portable" / "Wardogs")
    exe = folder / "Wardogs" / "Binaries" / "Win64" / "WardogsClient-Win64-Shipping.exe"
    local = tmp_path / "Local"
    touch(local / "WardogsClient" / "Saved" / "Config" / "Windows" / "GameUserSettings.ini", GUS.encode())
    game = custom.game_from_executable(exe, local)  # no log is needed: Unreal names that exe after the project
    assert game.unreal is not None and game.unreal.relative.startswith("WardogsClient\\")


def test_a_game_is_named_after_its_folder_not_after_bin(tmp_path: Path) -> None:
    exe = touch(tmp_path / "Games" / "Krita" / "krita" / "bin" / "krita.exe")
    game = custom.game_from_executable(exe, None)
    assert game.name == "krita" and game.folder == exe.parent.parent
    assert len(game.game_id) <= 80 and game.game_id.startswith("custom-krita-")
    other = touch(tmp_path / "Other" / "krita" / "bin" / "krita.exe")
    assert custom.game_from_executable(other, None).game_id != game.game_id  # same name, another copy


@pytest.mark.parametrize(("bad", "why"), [
    ("notes.txt", "notes.txt is not an .exe file"), ("missing.exe", "missing.exe was not found"),
    ("\\\\server\\share\\game.exe", "game.exe is not on a local drive"),
    ("relative.exe", "relative.exe is not on a local drive"), ("Folder.exe", "Folder.exe is a folder"),
])
def test_only_an_existing_local_exe_is_accepted(tmp_path: Path, bad: str, why: str) -> None:
    touch(tmp_path / "notes.txt", b"x")
    (tmp_path / "Folder.exe").mkdir()
    path = Path(bad) if bad.startswith("\\\\") or bad == "relative.exe" else tmp_path / bad
    with pytest.raises(custom.NotAGameError, match=why):
        custom.game_from_executable(path, None)


def test_a_folder_in_place_of_the_list_is_named_as_such(tmp_path: Path, home: Path) -> None:
    exe = touch(tmp_path / "Games" / "Plain" / "plain.exe")
    (home / custom.CUSTOM_FILE).mkdir()
    with pytest.raises(custom.GameListError, match="is a folder, not the list of added games"):
        games.add_game(exe)


def test_adding_a_missing_exe_says_it_was_not_found(tmp_path: Path, home: Path) -> None:
    with pytest.raises(custom.NotAGameError, match="missing.exe was not found"):
        games.add_game(tmp_path / "Nope" / "missing.exe")


def test_an_added_game_is_kept_and_listed_and_can_be_removed(tmp_path: Path, home: Path) -> None:
    exe = touch(tmp_path / "Games" / "Indie" / "Indie.exe")
    game_id = games.add_game(exe)
    assert game_id in games.found_games() and games.found_games()[game_id].name == "Indie"
    assert json.loads((home / custom.CUSTOM_FILE).read_text(encoding="utf-8")) == {"executables": [str(exe)]}
    assert games.add_game(exe) == game_id and len(custom.load_paths(home)) == 1  # added once
    assert games.remove_game(game_id) and game_id not in games.found_games()
    assert not games.remove_game("steam-1")


def test_an_exe_of_a_profile_game_selects_the_profile(tmp_path: Path, home: Path) -> None:
    exe = touch(tmp_path / "Call of Duty HQ" / "cod.exe")
    assert games.add_game(exe) == "callofduty"
    assert custom.load_paths(home) == []  # nothing to keep


def test_an_exe_inside_a_listed_game_selects_that_game(tmp_path: Path, home: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.domain.catalog import InstalledGame

    folder = tmp_path / "Library" / "WARDOGS"
    exe = touch(folder / "Bin" / "Other.exe")
    monkeypatch.setattr(games, "_FOUND", {"steam-1": InstalledGame("steam-1", "WARDOGS", "steam", folder)})
    assert games.add_game(exe) == "steam-1" and custom.load_paths(home) == []


def test_the_game_folder_never_climbs_into_a_shared_folder(tmp_path: Path) -> None:
    in_library = touch(tmp_path / "Games" / "Game" / "game.exe")  # "Game" is generic, "Games" is a library
    assert custom.install_root(in_library) == in_library.parent
    unity = touch(tmp_path / "Lib" / "Game" / "Foo.exe")
    (unity.parent / "Foo_Data").mkdir()
    assert custom.install_root(unity) == unity.parent  # its own data is next to it: this is the game's folder
    with pytest.raises(custom.NotAGameError, match="folder of its own"):
        custom.install_root(touch(tmp_path / "Downloads" / "setup.exe"))
    with pytest.raises(custom.NotAGameError):
        custom.install_root(Path("C:/Game.exe"))  # a drive root



@pytest.mark.parametrize("spelling", ["Downloads.", "Downloads\\x\\.."])
def test_a_shared_folder_spelled_another_way_is_still_shared(tmp_path: Path, spelling: str) -> None:
    """Windows opens Downloads.\\Game and Downloads\\x\\..\\Game as Downloads\\Game."""
    touch(tmp_path / "Downloads" / "x" / "keep.txt")
    real = touch(tmp_path / "Downloads" / "setup.exe")
    odd = Path(f"{tmp_path}\\{spelling}\\setup.exe")
    assert custom.checked_executable(str(odd)) == real
    with pytest.raises(custom.NotAGameError, match="folder of its own"):
        custom.install_root(odd)
    with pytest.raises(custom.NotAGameError):
        custom.game_from_executable(odd, None)
    game = touch(tmp_path / "Downloads" / "Game" / "game.exe")
    assert custom.install_root(Path(f"{tmp_path}\\{spelling}\\Game\\game.exe")) == game.parent
    assert custom.id_of_path(Path(f"{tmp_path}\\{spelling}\\Game\\game.exe")) == custom.id_of_path(game)



def test_another_persons_profile_folder_is_never_a_games_folder(tmp_path: Path) -> None:
    other = tmp_path / "Users" / "Other"
    with pytest.raises(custom.NotAGameError):
        custom.install_root(touch(other / "setup.exe"))
    assert custom.install_root(touch(other / "Game" / "game.exe")) == other / "Game"  # "Game" is generic
    assert custom.install_root(touch(other / "bin" / "x64" / "tool.exe")) == other / "bin"


def test_entries_whose_drive_is_away_are_kept(tmp_path: Path, home: Path) -> None:
    exes = [touch(tmp_path / f"G{i}" / f"g{i}.exe") for i in range(3)]
    ids = [games.add_game(exe) for exe in exes]
    exes[0].rename(exes[0].with_suffix(".off"))  # the drive with game 0 is unplugged
    assert ids[0] not in games.found_games()
    assert games.remove_game(ids[2]) and games.add_game(touch(tmp_path / "G3" / "g3.exe"))
    exes[0].with_suffix(".off").rename(exes[0])  # plugged in again
    assert ids[0] in games.found_games()


def test_a_full_list_says_so_instead_of_dropping_the_new_game(tmp_path: Path, home: Path) -> None:
    custom.save_paths(home, [touch(tmp_path / f"G{i}" / f"g{i}.exe") for i in range(custom.MAX_CUSTOM)])
    with pytest.raises(custom.GameListError, match="full"):
        games.add_game(touch(tmp_path / "New" / "new.exe"))


def test_a_shared_anti_cheat_executable_never_picks_a_profile(tmp_path: Path) -> None:
    for name in ("EasyAntiCheat.exe", "start_protected_game.exe", "steam.exe"):
        assert custom.profile_of_executable(touch(tmp_path / "X" / name)) is None


def test_removing_a_game_with_recorded_changes_deletes_nothing_and_keeps_its_log(tmp_path: Path, home: Path) -> None:
    from framedoctor.application.apply_ports import ChangeRecord
    from framedoctor.domain.tweaks import Tweak
    from framedoctor.infrastructure.change_log import FileChangeLog

    game_id = games.add_game(touch(tmp_path / "Indie" / "Indie.exe"))
    log = FileChangeLog(home / "data")
    record = log.create(ChangeRecord(
        change_id="", game_id=game_id, file_id="gameusersettings", base="local_app_data",
        relative="Indie\\Saved\\Config\\Windows\\GameUserSettings.ini", original_sha256="a" * 64,
        tweaks=(Tweak("gameusersettings", "ScalabilityGroups/sg.ShadowQuality", "3", "0", "Shadows: Low"),),
        created_at="2026-01-02T03:04:05", state="applied", applied_sha256="b" * 64))
    assert games.remove_game(game_id.upper())  # ids are matched without letter case; nothing is refused
    assert game_id not in games.found_games()
    assert log.records(game_id) == [record]  # the log stays, so Verify can still reach the file


def test_the_command_line_takes_a_path_relative_to_the_current_folder(tmp_path: Path, home: Path,
                                                                       monkeypatch: pytest.MonkeyPatch,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from framedoctor.presentation import commands

    touch(tmp_path / "Indie" / "Indie.exe")
    monkeypatch.chdir(tmp_path)
    assert commands.add_game(argparse.Namespace(exe=Path("Indie") / "Indie.exe")) == 0
    assert "Indie" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["not json", "[1]", '{"executables": "x"}', '{"executables": [5, null]}',
                                     '{"executables": ["\\\\\\\\server\\\\x.exe", "C:\\\\nope\\\\x.exe"]}'])
def test_a_damaged_list_file_means_no_added_games(home: Path, content: str) -> None:
    (home / custom.CUSTOM_FILE).write_text(content, encoding="utf-8")
    assert custom.load_paths(home) == []



def _kept_list(tmp_path: Path) -> tuple[list[Path], str]:
    old = [touch(tmp_path / "Lib" / name / f"{name}.exe") for name in ("Alpha", "Beta")]
    return old, json.dumps({"executables": [str(p) for p in old]}, indent=2)


@pytest.mark.parametrize("damage", ["bom", "nul_tail", "crlf_and_bom"])
def test_a_list_saved_with_a_bom_or_cut_off_with_nuls_is_still_read(tmp_path: Path, home: Path, damage: str) -> None:
    old, body = _kept_list(tmp_path)
    raw = {"bom": b"\xef\xbb\xbf" + body.encode(), "nul_tail": body.encode() + b"\x00" * 8,
           "crlf_and_bom": b"\xef\xbb\xbf" + body.replace("\n", "\r\n").encode()}[damage]
    (home / custom.CUSTOM_FILE).write_bytes(raw)
    assert custom.stored_paths(home) == old
    new = touch(tmp_path / "Lib" / "New" / "New.exe")
    games.add_game(new)
    assert custom.stored_paths(home) == [*old, new]


@pytest.mark.parametrize("damage", ["trailing_comma", "oversize"])
def test_adding_to_a_list_that_cannot_be_read_keeps_the_old_file_aside(tmp_path: Path, home: Path,
                                                                        damage: str) -> None:
    old, body = _kept_list(tmp_path)
    damaged = body.replace("\n  ]", ",\n  ]") if damage == "trailing_comma" else \
        body[:-1] + " " * (custom.MAX_FILE_BYTES + 10) + "}"
    (home / custom.CUSTOM_FILE).write_text(damaged, encoding="utf-8")
    new = touch(tmp_path / "Lib" / "New" / "New.exe")
    games.add_game(new)
    assert custom.stored_paths(home) == [new]
    assert (home / "custom_games.damaged.json").read_text(encoding="utf-8") == damaged  # nothing the player had is lost
    (home / custom.CUSTOM_FILE).write_text("{", encoding="utf-8")  # damaged again later
    games.add_game(touch(tmp_path / "Lib" / "Next" / "Next.exe"))
    assert (home / "custom_games.damaged.json").read_text(encoding="utf-8") == damaged
    assert (home / "custom_games.damaged-2.json").read_text(encoding="utf-8") == "{"


def test_two_windows_adding_at_once_both_keep_their_game(tmp_path: Path, home: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Both windows look at the list and at their game before either writes."""
    import threading

    together = threading.Barrier(2, timeout=5)
    real = custom.game_from_executable

    def looked_at_together(exe: Path, *args: Any, **kwargs: Any) -> Any:
        game = real(exe, *args, **kwargs)
        together.wait()
        return game

    monkeypatch.setattr(custom, "game_from_executable", looked_at_together)
    first, second = (touch(tmp_path / "Lib" / name / f"{name}.exe") for name in ("One", "Two"))
    errors: list[BaseException] = []

    def window(exe: Path) -> None:
        try:
            games.add_game(exe)
        except BaseException as exc:  # noqa: BLE001 - reported by the assert below
            errors.append(exc)

    threads = [threading.Thread(target=window, args=(exe,)) for exe in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert sorted(custom.stored_paths(home)) == sorted([first, second])


def test_a_game_added_while_another_window_removes_one_is_kept(tmp_path: Path, home: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    keep, gone, new = (touch(tmp_path / "Lib" / name / f"{name}.exe") for name in ("Keep", "Gone", "New"))
    games.add_games([keep, gone])
    gone_id = custom.id_of_path(gone)
    looked, removed = threading.Event(), threading.Event()
    real = custom.game_from_executable

    def slow(exe: Path, *args: Any, **kwargs: Any) -> Any:
        game = real(exe, *args, **kwargs)
        looked.set()
        removed.wait(5)  # the other window removes a game meanwhile
        return game

    monkeypatch.setattr(custom, "game_from_executable", slow)
    adding = threading.Thread(target=games.add_game, args=(new,))
    adding.start()
    assert looked.wait(5)
    assert games.remove_game(gone_id)
    removed.set()
    adding.join(30)
    assert custom.stored_paths(home) == [keep, new]


# ---- the window -----------------------------------------------------------------


class AddingActions:
    def __init__(self, tmp_path: Path) -> None:
        from framedoctor.domain.catalog import InstalledGame

        self.games: dict[str, Any] = {}
        self.calls: list[tuple[str, ...]] = []
        self.new = InstalledGame("custom-indie-1234abcd", "Indie", "custom", tmp_path, "other")

    def machine(self) -> Machine:
        return Machine(installed={}, games=dict(self.games))

    def scan(self, game_id: str, mode: Any = None) -> Any:
        from tests.test_gui import CatalogActions

        self.calls.append(("scan", game_id))
        actions = CatalogActions()
        actions.games = {**actions.games, **self.games}
        return actions.scan(game_id)

    def add_games(self, exes: list[Path]) -> Any:
        from framedoctor.presentation.gui import AddResult

        for exe in exes:
            self.calls.append(("add", exe.name))
        self.games[self.new.game_id] = self.new
        return AddResult([self.new.game_id], [], self.machine())

    def recorded_changes(self, profile: Any) -> None:
        return None

    def remove_game(self, game_id: str) -> bool:
        self.calls.append(("remove", game_id))
        self.games.pop(game_id, None)
        return True


@pytest.fixture
def app(tk_app: tk.Tk) -> tk.Tk:
    return tk_app  # the run's one Tcl interpreter (conftest)


def test_the_add_button_adds_selects_and_scans_the_chosen_game(app: tk.Tk, tmp_path: Path) -> None:
    from tests.test_gui import at_once

    root = tk.Toplevel(app)
    root.withdraw()
    actions = AddingActions(tmp_path)
    answers = [True]
    shown: list[tuple[str, str]] = []
    dialogs = Dialogs(lambda t, x: answers.pop(0), lambda t, x: shown.append((t, x)),
                      lambda t, x: shown.append((t, x)), choose_exe=lambda title, kind: str(tmp_path / "Indie.exe"))
    window = SettingsWindow(root, actions, dialogs, at_once, language="en")
    window.start()
    assert window.remove_button.instate(["disabled"])
    window.add_game()
    assert ("add", "Indie.exe") in actions.calls and window._chosen_id() == actions.new.game_id
    assert actions.calls[-1] == ("scan", actions.new.game_id)
    assert "Indie (checks only)" in window.game.cget("values")
    assert not window.remove_button.instate(["disabled"])
    window.remove_game()
    assert ("remove", actions.new.game_id) in actions.calls
    assert "Indie (checks only)" not in window.game.cget("values")
    root.destroy()


def test_cancelling_the_file_choice_changes_nothing(app: tk.Tk, tmp_path: Path) -> None:
    from tests.test_gui import at_once

    root = tk.Toplevel(app)
    root.withdraw()
    actions = AddingActions(tmp_path)
    window = SettingsWindow(root, actions, Dialogs(lambda t, x: True, lambda t, x: None, lambda t, x: None),
                            at_once, language="en")
    window.add_game()
    assert not any(c[0] == "add" for c in actions.calls)
    root.destroy()


def test_a_file_that_is_not_a_game_is_explained() -> None:
    title, detail = gui_model.error_text(custom.NotAGameError("notes.txt is not an .exe file on a local drive"),
                                         "ar")
    assert title == "ملف غير مناسب" and "notes.txt" in detail


def test_a_list_that_is_in_use_for_a_moment_is_not_moved_aside(tmp_path: Path, home: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    old, _ = _kept_list(tmp_path)
    games.add_games(old)
    new = touch(tmp_path / "Lib" / "New" / "New.exe")
    real = Path.read_bytes
    state = {"skip": 1, "busy": 1}  # the first read is the look at the list before the lock

    def busy_once(self: Path) -> bytes:
        if self.name == custom.CUSTOM_FILE and state["skip"]:
            state["skip"] -= 1
        elif self.name == custom.CUSTOM_FILE and state["busy"]:
            state["busy"] -= 1
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", busy_once)
    games.add_game(new)
    assert custom.stored_paths(home) == [*old, new]
    assert not (home / "custom_games.damaged.json").exists()


def test_a_list_that_stays_unreadable_is_left_where_it_is(tmp_path: Path, home: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    old, _ = _kept_list(tmp_path)
    games.add_games(old)
    before = (home / custom.CUSTOM_FILE).read_bytes()

    def busy(self: Path) -> bytes:
        raise PermissionError(32, "in use")

    monkeypatch.setattr(custom, "READ_RETRY_SECONDS", 0)
    monkeypatch.setattr(Path, "read_bytes", busy)
    with pytest.raises(custom.GameListError):
        games.add_game(touch(tmp_path / "Lib" / "New" / "New.exe"))
    monkeypatch.undo()
    assert (home / custom.CUSTOM_FILE).read_bytes() == before
    assert not (home / "custom_games.damaged.json").exists()


def test_games_uninstalled_long_ago_do_not_fill_the_list(tmp_path: Path, home: Path) -> None:
    gone = [touch(tmp_path / "Lib" / f"Old{i:02d}" / f"Old{i:02d}.exe") for i in range(custom.MAX_CUSTOM)]
    custom.save_paths(home, gone)
    for exe in gone:
        exe.unlink()
    assert games.found_games() == {}  # the player sees no game, so none may count against the limit
    new = touch(tmp_path / "Lib" / "New" / "New.exe")
    assert games.add_game(new) in games.found_games()
    assert custom.stored_paths(home) == [new]


def test_a_full_list_keeps_the_games_whose_drive_is_away(tmp_path: Path, home: Path) -> None:
    import string

    free = next(c for c in reversed(string.ascii_uppercase) if not Path(f"{c}:\\").exists())
    away = [Path(f"{free}:/Games/G{i:02d}/g{i:02d}.exe") for i in range(custom.MAX_CUSTOM)]
    custom.save_paths(home, away)
    with pytest.raises(custom.GameListError, match="full"):
        games.add_game(touch(tmp_path / "Lib" / "New" / "New.exe"))
    assert custom.stored_paths(home) == away


def test_a_name_with_an_unpaired_surrogate_is_refused_with_a_message(tmp_path: Path, home: Path) -> None:
    try:
        exe = touch(tmp_path / "Lib" / "Fo\ud800o" / "game.exe")
    except (OSError, UnicodeError):
        pytest.skip("the file system refused the name")
    with pytest.raises(custom.NotAGameError, match="cannot be saved"):
        games.add_game(exe)
    assert custom.stored_paths(home) == [] and not (home / custom.CUSTOM_FILE).exists()


def test_one_executable_added_by_its_short_and_its_long_path_is_one_entry(tmp_path: Path, home: Path) -> None:
    import ctypes

    exe = touch(tmp_path / "Library Of Games" / "Some Long Game Name" / "SomeLongGame.exe")
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(exe), buffer, 1024)
    short = Path(buffer.value or str(exe))
    if short == exe:
        pytest.skip("this volume makes no 8.3 names")
    first = games.add_game(exe)
    assert games.add_game(short) == first
    assert custom.stored_paths(home) == [exe]

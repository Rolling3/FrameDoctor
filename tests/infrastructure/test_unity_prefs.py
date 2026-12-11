"""A Unity game's PlayerPrefs in the registry: found, read, changed, checked and put back (a registry in memory)."""

from __future__ import annotations

import struct
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest

from framedoctor.application.apply import (
    ApplyServices,
    GameRunningError,
    StaleFileError,
    apply_tweaks,
    verify_latest,
)
from framedoctor.application.apply_ports import KeyLocation, sha256
from framedoctor.application.errors import ChangedDuringWriteError
from framedoctor.application.scan import scan_game
from framedoctor.domain.catalog import AMBIGUOUS_KEY, ANTI_CHEAT_FOUND, FOREIGN_KEY, InstalledGame, Support
from framedoctor.domain.profiles.generic import PREFS_BASE, found_file_id
from framedoctor.domain.profiles.unreal import PREFS_EN, UNITY_EDITOR, catalog_profile
from framedoctor.domain.tweaks import HandEditError, build_tweaks, hand_change
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.formats.prefs import REG_BINARY, REG_DWORD, carried, djb2, serialize
from framedoctor.infrastructure.games.generic import CatalogSettingsReader
from framedoctor.infrastructure.games.unity_prefs import found_prefs, named_for
from framedoctor.infrastructure.games.user_files import with_settings_files
from framedoctor.infrastructure.prefs_store import SettingsStores, UnityPrefsStore
from framedoctor.infrastructure.settings_files import KnownFolderFiles
from tests.application.test_apply import Clock, FakeProcesses, NoGuard
from tests.infrastructure.test_generic_apply import NoFacts

RELATIVE = "Black Salt Games\\DREDGE"
PATH = f"Software\\{RELATIVE}"
FILE_ID = found_file_id("reg", PREFS_BASE, RELATIVE)


def name(setting: str) -> str:
    return f"{setting}_h{djb2(setting)}"


def whole(number: int) -> tuple[int, bytes]:
    return REG_DWORD, struct.pack("<i", number)


def decimal(number: float) -> tuple[int, bytes]:
    return REG_DWORD, struct.pack("<d", struct.unpack("<f", struct.pack("<f", number))[0])


def text(value: str) -> tuple[int, bytes]:
    return REG_BINARY, value.encode() + b"\x00"


def dredge() -> dict[str, tuple[int, bytes]]:
    return {name("Quality"): whole(3), name("MasterVolume"): decimal(0.565), name("VSync"): text("True"),
            name("MotionBlur"): whole(1), name("Language"): text("English"), name("unity.player_session_count"):
            text("12"), "Other": (1, "x\x00".encode("utf-16-le")), name("Ratio"): text("1234.5"),
            "": (1, "y\x00".encode("utf-16-le"))}  # the key's (Default) value, set by another program


class FakeKey:
    def __init__(self, registry: FakeRegistry, path: str) -> None:
        self.registry = registry
        self.path = path

    def subkeys(self) -> int:
        return self.registry.subkeys.get(self.path, 0)

    def modified(self) -> datetime:
        return datetime(2026, 12, 1, 20, 30, tzinfo=timezone.utc)

    def values(self) -> list:
        return [carried(n, kind, data) for n, (kind, data) in self.registry.keys[self.path].items()]

    def value(self, value_name: str) -> tuple[int, bytes] | None:
        hook = self.registry.before_value.pop(value_name, None)
        if hook is not None:
            hook()
        return self.registry.keys[self.path].get(value_name)

    def set_value(self, value_name: str, kind: int, data: bytes) -> None:
        if self.registry.failures.get(value_name):
            self.registry.failures[value_name] -= 1
            raise OSError(5, "Access is denied")
        self.registry.sets.append(value_name)
        self.registry.keys[self.path][value_name] = (kind, bytes(data))


class FakeRegistry:
    def __init__(self, keys: dict[str, dict[str, tuple[int, bytes]]] | None = None) -> None:
        self.keys = keys if keys is not None else {PATH: dredge()}
        self.subkeys: dict[str, int] = {}
        self.locked: set[str] = set()
        self.failures: dict[str, int] = {}  # value name -> sets that fail
        self.before_value: dict[str, object] = {}  # value name -> run before it is read once
        self.sets: list[str] = []

    @contextmanager
    def open(self, path: str, write: bool) -> Iterator[FakeKey]:
        if path not in self.keys:
            raise FileNotFoundError(2, "not found")
        if write and path in self.locked:
            raise PermissionError(5, "Access is denied")
        yield FakeKey(self, path)


def store_of(registry: FakeRegistry) -> UnityPrefsStore:
    return UnityPrefsStore(registry.open)


# ---- the store ----------------------------------------------------------------------


def test_only_a_games_own_key_with_nothing_below_it_is_reached() -> None:
    registry = FakeRegistry({PATH: dredge(), "Software\\Microsoft\\Game": dredge(), "Software\\A\\B": {}})
    store = store_of(registry)
    assert store.resolve(PREFS_BASE, RELATIVE) == KeyLocation(PREFS_BASE, RELATIVE)
    assert store.resolve("local_app_data", RELATIVE) is None
    assert store.resolve(PREFS_BASE, "Microsoft\\Game") is None  # Windows' own keys are never a game's
    assert store.resolve(PREFS_BASE, "Nobody\\Here") is None
    assert store.resolve(PREFS_BASE, "A\\B\\C") is None
    registry.subkeys["Software\\A\\B"] = 1
    assert store.resolve(PREFS_BASE, "A\\B") is None  # a game's PlayerPrefs key has no keys below it


def test_a_write_sets_only_the_values_that_differ() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = store.resolve(PREFS_BASE, RELATIVE)
    assert location is not None
    before = store.read(location)
    after = SettingsEditor().edit(before, "reg", {"Quality": "1", "VSync": "False"})
    store.write_atomic(location, after, frozenset({sha256(before)}))
    assert sorted(registry.sets) == sorted([name("Quality"), name("VSync")])
    assert registry.keys[PATH][name("Quality")] == whole(1) and registry.keys[PATH][name("VSync")] == text("False")
    assert store.read(location) == after


def test_nothing_is_written_over_a_key_another_program_changed() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = KeyLocation(PREFS_BASE, RELATIVE)
    before = store.read(location)
    after = SettingsEditor().edit(before, "reg", {"Quality": "1"})
    registry.keys[PATH][name("Language")] = text("French")  # the game saved meanwhile
    with pytest.raises(ChangedDuringWriteError) as caught:
        store.write_atomic(location, after, frozenset({sha256(before)}))
    assert not caught.value.left_in_file and registry.sets == []


def test_a_value_changed_while_it_is_written_is_kept_and_the_others_are_put_back() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = KeyLocation(PREFS_BASE, RELATIVE)
    before = store.read(location)
    after = SettingsEditor().edit(before, "reg", {"Quality": "1", "VSync": "False"})
    later = sorted([name("Quality"), name("VSync")], key=str.casefold)[1]  # values are set in name order

    def another_program() -> None:
        registry.keys[PATH][later] = (REG_BINARY, b"9\x00") if later == name("VSync") else whole(9)

    registry.before_value[later] = another_program
    with pytest.raises(ChangedDuringWriteError) as caught:
        store.write_atomic(location, after, frozenset({sha256(before)}))
    assert not caught.value.left_in_file
    held = registry.keys[PATH]
    first = sorted([name("Quality"), name("VSync")], key=str.casefold)[0]
    assert held[first] == dredge()[first]  # put back
    assert held[later] not in (dredge()[later], whole(1), text("False"))  # the other program's value is kept


def test_a_failed_set_puts_back_what_was_set_and_says_nothing_was_written() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = KeyLocation(PREFS_BASE, RELATIVE)
    before = store.read(location)
    after = SettingsEditor().edit(before, "reg", {"Quality": "1", "VSync": "False"})
    later = sorted([name("Quality"), name("VSync")], key=str.casefold)[1]
    registry.failures[later] = 1
    with pytest.raises(OSError) as caught:
        store.write_atomic(location, after, frozenset({sha256(before)}))
    assert not isinstance(caught.value, ChangedDuringWriteError)
    assert store.read(location) == before


def test_a_value_that_cannot_be_put_back_is_named_and_the_change_is_not_called_unwritten() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = KeyLocation(PREFS_BASE, RELATIVE)
    before = store.read(location)
    after = SettingsEditor().edit(before, "reg", {"Quality": "1", "VSync": "False"})
    first, later = sorted([name("Quality"), name("VSync")], key=str.casefold)
    registry.failures[later] = 1
    registry.sets.clear()

    def first_cannot_go_back() -> None:
        registry.failures[first] = 1

    # The first value is read once before it is set and once before it is put back: fail the putting back.
    registry.before_value[later] = first_cannot_go_back
    with pytest.raises(ChangedDuringWriteError) as caught:
        store.write_atomic(location, after, frozenset({sha256(before)}))
    assert caught.value.left_in_file
    shown = first.rsplit("_h", 1)[0]
    assert shown in str(caught.value) and "check these settings in the game's menu" in str(caught.value)


def test_the_new_bytes_must_hold_the_same_values() -> None:
    registry = FakeRegistry()
    store = store_of(registry)
    location = KeyLocation(PREFS_BASE, RELATIVE)
    before = store.read(location)
    values = [carried(n, kind, data) for n, (kind, data) in dredge().items()]
    added = serialize([*values, carried(name("New"), REG_DWORD, struct.pack("<i", 1))])
    retyped = serialize([carried(n, REG_BINARY if n == name("Quality") else kind,
                                 b"1\x00" if n == name("Quality") else data) for n, (kind, data) in dredge().items()])
    for data in (added, retyped, b"not values"):
        with pytest.raises(OSError):
            store.write_atomic(location, data, frozenset({sha256(before)}))
    assert registry.sets == []


def test_a_key_this_user_may_not_change_is_read_only() -> None:
    registry = FakeRegistry()
    registry.locked.add(PATH)
    store = store_of(registry)
    assert store.is_read_only(KeyLocation(PREFS_BASE, RELATIVE))
    assert not store_of(FakeRegistry()).is_read_only(KeyLocation(PREFS_BASE, RELATIVE))


def test_files_and_keys_each_go_to_their_own_store(tmp_path: Path) -> None:
    target = tmp_path / "Saved" / "A" / "settings.ini"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"[S]\r\nx=1\r\n")
    stores = SettingsStores(KnownFolderFiles({"saved_games": tmp_path / "Saved"}), store_of(FakeRegistry()))
    path = stores.resolve("saved_games", "A\\settings.ini")
    assert path == target and stores.read(path) == target.read_bytes()
    key = stores.resolve(PREFS_BASE, RELATIVE)
    assert isinstance(key, KeyLocation) and stores.read(key).startswith(b'{"format"')


# ---- finding the key ----------------------------------------------------------------


def unity_game(tmp_path: Path, game_id: str = "steam-1562430", app_info: str = "Black Salt Games\nDREDGE",
               engine: str = "unity", folder_name: str = "DREDGE") -> InstalledGame:
    folder = tmp_path / folder_name
    data = folder / "DREDGE_Data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "app.info").write_text(app_info, encoding="utf-8")
    exe = folder / "DREDGE.exe"
    exe.write_bytes(b"MZ")
    return InstalledGame(game_id, "DREDGE", "steam", folder, engine, (exe,), ("DREDGE.exe",), ("steam.exe",))


def test_a_unity_game_names_its_key_in_its_app_info(tmp_path: Path) -> None:
    game = unity_game(tmp_path)
    found = found_prefs({game.game_id: game}, [game.game_id], store_of(FakeRegistry()))
    (key,) = found[game.game_id]
    assert (key.file_id, key.base, key.relative, key.format) == (FILE_ID, PREFS_BASE, RELATIVE, "reg")
    assert key.writable and key.label == "HKCU\\Software\\Black Salt Games\\DREDGE"


@pytest.mark.parametrize("app_info", ["Unity Technologies\nSomething", "OnlyOneLine", "A/B\nC", "Black Salt Games\n"])
def test_no_key_is_taken_from_an_app_info_that_does_not_name_a_games_own_key(tmp_path: Path, app_info: str) -> None:
    game = unity_game(tmp_path, app_info=app_info)
    keys = {f"Software\\{app_info.replace(chr(10), chr(92))}": dredge(), PATH: dredge()}
    assert found_prefs({game.game_id: game}, [game.game_id], store_of(FakeRegistry(keys))) == {}


@pytest.mark.parametrize(("app_info", "game_name", "folder_name"), [
    ("Ludeon Studios\nRimWorld by Ludeon Studios", "DREDGE", "DREDGE"),  # another program's key
    ("Black Salt Games\nDREDGE", "Other Game", "Other"),
])
def test_a_key_not_named_after_the_game_is_shown_but_never_written(tmp_path: Path, app_info: str, game_name: str,
                                                                    folder_name: str) -> None:
    from dataclasses import replace

    game = unity_game(tmp_path, app_info=app_info, folder_name=folder_name)
    exe = Path(game.folder) / "Foo.exe"
    exe.write_bytes(b"MZ")
    (Path(game.folder) / "Foo_Data").mkdir()
    (Path(game.folder) / "Foo_Data" / "app.info").write_text(app_info, encoding="utf-8")
    game = replace(game, name=game_name, executables=(exe,), process_names=("Foo.exe",))
    relative = app_info.replace("\n", "\\")
    store = store_of(FakeRegistry({f"Software\\{relative}": dredge()}))
    (key,) = found_prefs({game.game_id: game}, [game.game_id], store)[game.game_id]
    assert key.read_only == FOREIGN_KEY and not key.writable


def test_a_key_is_the_games_own_by_its_name_folder_or_program(tmp_path: Path) -> None:
    from dataclasses import replace

    game = unity_game(tmp_path)
    assert named_for(game, RELATIVE)
    assert named_for(replace(game, name="Something", folder=tmp_path / "x"), RELATIVE)  # DREDGE.exe
    assert named_for(replace(game, name="dredge!", executables=()), RELATIVE)
    assert not named_for(replace(game, name="Something", folder=tmp_path / "x", executables=()), RELATIVE)
    assert not named_for(game, "Black Salt Games\\!!!")


def test_a_key_without_playerprefs_values_or_of_another_engine_is_not_taken(tmp_path: Path) -> None:
    game = unity_game(tmp_path)
    plain = store_of(FakeRegistry({PATH: {"Other": (1, b"x\x00\x00\x00")}}))
    assert found_prefs({game.game_id: game}, [game.game_id], plain) == {}
    other = unity_game(tmp_path, engine="other")
    assert found_prefs({other.game_id: other}, [other.game_id], store_of(FakeRegistry())) == {}


def test_a_key_two_listed_games_name_is_shown_but_never_written(tmp_path: Path) -> None:
    first = unity_game(tmp_path)
    second = unity_game(tmp_path, game_id="epic-dredge", folder_name="DREDGE Epic")
    games = {first.game_id: first, second.game_id: second}
    found = found_prefs(games, [first.game_id], store_of(FakeRegistry()))
    assert [f.read_only for f in found[first.game_id]] == [AMBIGUOUS_KEY]


def test_the_key_joins_the_found_files_before_the_anti_cheat_is_marked(tmp_path: Path) -> None:
    game = unity_game(tmp_path)
    (Path(game.folder) / "EasyAntiCheat").mkdir()
    store = store_of(FakeRegistry())
    listed = with_settings_files({game.game_id: game}, {},
                                 prefs=lambda games, wanted: found_prefs(games, wanted, store))
    (key,) = listed[game.game_id].settings_files
    assert key.read_only == ANTI_CHEAT_FOUND and listed[game.game_id].anti_cheat


# ---- read, change, verify -------------------------------------------------------------


def setup(tmp_path: Path, registry: FakeRegistry | None = None) -> tuple[InstalledGame, ApplyServices, FakeRegistry]:
    registry = registry or FakeRegistry()
    store = store_of(registry)
    game = unity_game(tmp_path)
    (key,) = found_prefs({game.game_id: game}, [game.game_id], store)[game.game_id]
    from dataclasses import replace

    game = replace(game, settings_files=(key,))
    services = ApplyServices(files=SettingsStores(KnownFolderFiles({}), store), editor=SettingsEditor(),
                             changes=FileChangeLog(tmp_path / "data"), processes=FakeProcesses(), guard=NoGuard(),
                             clock=Clock())
    return game, services, registry


def reader(game: InstalledGame, registry: FakeRegistry) -> CatalogSettingsReader:
    return CatalogSettingsReader(game, prefs=store_of(registry))


def test_the_profile_says_the_settings_are_in_the_registry_and_waits_for_the_unity_editor(tmp_path: Path) -> None:
    game, _, _ = setup(tmp_path)
    assert game.support is Support.FILES
    profile = catalog_profile(game)
    assert profile.warning_en == PREFS_EN and "Windows" in profile.warning_ar
    assert UNITY_EDITOR in profile.launcher_process_names and "steam.exe" in profile.launcher_process_names


def test_the_scan_shows_the_settings_as_the_menu_does(tmp_path: Path) -> None:
    game, _, registry = setup(tmp_path)
    report = scan_game(catalog_profile(game), reader(game, registry), NoFacts())
    (found,) = report.game.files
    assert found.path is None and found.exists and found.read_only is False and found.modified is not None
    assert found.values == {"Quality": "3", "MasterVolume": "0.565", "VSync": "True", "MotionBlur": "1",
                            "Language": "English", "Ratio": "1234.5"}
    assert found.floats == frozenset({"mastervolume"})


def test_a_setting_changed_by_hand_lands_in_the_registry_and_verify_reads_it(tmp_path: Path) -> None:
    game, services, registry = setup(tmp_path)
    profile = catalog_profile(game)
    for key, current, typed, raw in (("Quality", "3", "1", whole(1)), ("MasterVolume", "0.565", "0.8", decimal(0.8)),
                                     ("VSync", "True", "false", text("False"))):
        hand_profile, tweak = hand_change(profile, FILE_ID, key, current, typed)
        apply_tweaks(hand_profile, [tweak], services)
        assert registry.keys[PATH][name(key)] == raw
        assert {c.status for c in verify_latest(hand_profile, services).checks} == {"kept"}
    assert registry.keys[PATH][name("Language")] == text("English")  # nothing else changed
    assert registry.keys[PATH]["Other"] == dredge()["Other"] and registry.keys[PATH][""] == dredge()[""]


def test_a_decimal_keeps_the_digits_its_kind_holds(tmp_path: Path) -> None:
    game, services, registry = setup(tmp_path)
    report = scan_game(catalog_profile(game), reader(game, registry), NoFacts())
    (found,) = report.game.files
    with pytest.raises(HandEditError) as refused:  # a 32-bit float keeps about 7 digits
        hand_change(report.profile, FILE_ID, "MasterVolume", "0.565", "0.123456789", found.repeated, found.floats)
    assert refused.value.reason == "need_fewer_digits"
    hand_profile, tweak = hand_change(report.profile, FILE_ID, "Ratio", "1234.5", "1234.56789", found.repeated,
                                      found.floats)  # a number kept as text keeps every digit
    apply_tweaks(hand_profile, [tweak], services)
    assert registry.keys[PATH][name("Ratio")] == text("1234.56789")


def test_an_effect_suggested_by_its_name_is_written_as_the_game_keeps_it(tmp_path: Path) -> None:
    game, services, registry = setup(tmp_path)
    profile = catalog_profile(game)
    report = scan_game(profile, reader(game, registry), NoFacts())
    tweaks = build_tweaks(report.profile, report.comparisons)
    assert sorted((t.key, t.value) for t in tweaks) == [("MotionBlur", "0"), ("VSync", "False")]
    apply_tweaks(report.profile, tweaks, services)
    assert registry.keys[PATH][name("MotionBlur")] == whole(0) and registry.keys[PATH][name("VSync")] == text("False")


def test_nothing_is_written_while_the_game_or_the_unity_editor_runs(tmp_path: Path) -> None:
    for running in ("DREDGE.exe", "Unity.exe"):
        game, services, registry = setup(tmp_path / running)
        services = ApplyServices(services.files, services.editor, services.changes, FakeProcesses([running]),
                                 services.guard, services.clock)
        hand_profile, tweak = hand_change(catalog_profile(game), FILE_ID, "Quality", "3", "1")
        with pytest.raises(GameRunningError):
            apply_tweaks(hand_profile, [tweak], services)
        assert registry.sets == []


def test_a_change_the_game_saved_over_since_the_scan_is_not_written(tmp_path: Path) -> None:
    game, services, registry = setup(tmp_path)
    hand_profile, tweak = hand_change(catalog_profile(game), FILE_ID, "Quality", "3", "1")
    registry.keys[PATH][name("Quality")] = whole(2)
    with pytest.raises(StaleFileError):
        apply_tweaks(hand_profile, [tweak], services)
    assert registry.sets == []


def test_a_failed_write_is_logged_as_not_made_and_leaves_the_key_as_it_was(tmp_path: Path) -> None:
    game, services, registry = setup(tmp_path)
    before = dict(registry.keys[PATH])
    registry.failures[name("Quality")] = 1
    hand_profile, tweak = hand_change(catalog_profile(game), FILE_ID, "Quality", "3", "1")
    with pytest.raises(Exception, match="could not write"):
        apply_tweaks(hand_profile, [tweak], services)
    assert registry.keys[PATH] == before
    assert [r.state for r in services.changes.records(game.game_id)] == ["aborted_write_failed"]

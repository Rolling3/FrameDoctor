from __future__ import annotations

from pathlib import Path

import pytest

from framedoctor.domain.profiles import ValueRange
from framedoctor.domain.system import _under
from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.keyvalues import parse_keyvalues
from framedoctor.infrastructure.games import steam
from framedoctor.infrastructure.games.apex import _read_file
from framedoctor.infrastructure.privacy import redact_path, redact_text


def test_old_libraryfolders_format_maps_numbers_straight_to_paths(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    library = tmp_path / "Lib"
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        '"LibraryFolders" { "TimeNextStatsReport" "123" "ContentStatsID" "-5" "1" "%s" }'
        % str(library).replace("\\", "\\\\"),
        encoding="utf-8",
    )
    assert steam.library_folders(root) == [root, library]


def test_vdf_spans_keep_crlf_offsets(tmp_path: Path) -> None:
    path = tmp_path / "x.vdf"
    path.write_bytes(b'"a"\r\n{\r\n\t"b"\t"1"\r\n}\r\n')
    node = steam._read_vdf(path)
    assert node is not None
    leaf = node.path("a", "b")
    assert leaf is not None and leaf.span is not None
    raw = path.read_bytes().decode("utf-8")
    assert raw[leaf.span[0] : leaf.span[1]] == '"1"'


@pytest.mark.parametrize(
    ("profile", "path", "expected"),
    [
        (r"C:\Users\Ann", r"C:\Users\Ann\Saved Games\x.txt", r"%USERPROFILE%\Saved Games\x.txt"),
        (r"C:\Users\Ann", r"c:\users\ann\Saved Games\x.txt", r"%USERPROFILE%\Saved Games\x.txt"),
        (r"C:\Users\Ann", r"C:\Users\Anna\Saved Games\x.txt", r"C:\Users\Anna\Saved Games\x.txt"),
        (r"C:\Users\Ann", r"D:\Ann\Saved Games\x.txt", r"D:\<user>\Saved Games\x.txt"),
        (r"C:\Users\Ann\\", r"C:\Users\Ann\Saved Games\x.txt", r"%USERPROFILE%\Saved Games\x.txt"),
    ],
)
def test_paths_never_show_the_user_name(
    monkeypatch: pytest.MonkeyPatch, profile: str, path: str, expected: str
) -> None:
    monkeypatch.setenv("USERPROFILE", profile)
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_path(Path(path)) == expected


def test_free_text_with_the_profile_or_user_name_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    text = r'+exec "C:\Users\Ann\cfg\a.cfg" -cfg D:/Games/Ann/x +fps_max 300'
    assert redact_text(text) == r'+exec "%USERPROFILE%\cfg\a.cfg" -cfg D:/Games/<user>/x +fps_max 300'


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"Ann\Saved Games\x.txt", r"<user>\Saved Games\x.txt"),
        ("Ann/Saved Games/x.txt", r"<user>\Saved Games\x.txt"),
        ("ANN", "<user>"),
        (r"C:\Users\Ann.\x.txt", r"%USERPROFILE%\x.txt"),
        (r"C:\Users\Ann \x.txt", r"%USERPROFILE%\x.txt"),
        (r"D:\Ann.\x.txt", r"D:\<user>\x.txt"),
        (r"D:\Games\Annual\x.txt", r"D:\Games\Annual\x.txt"),
    ],
)
def test_relative_and_trailing_dot_paths_hide_the_user_name(
    monkeypatch: pytest.MonkeyPatch, path: str, expected: str
) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_path(path) == expected


@pytest.mark.parametrize("after", [")", ",", ";", ":", "]", "}", ">", "!", "?", "|"])
def test_a_path_ending_at_the_profile_before_punctuation_is_hidden(
    monkeypatch: pytest.MonkeyPatch, after: str
) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_text(rf"home (C:\Users\Ann{after} x") == rf"home (%USERPROFILE%{after} x"
    assert redact_text(rf"D:\Ann{after} x") == rf"D:\<user>{after} x"


@pytest.mark.parametrize("after", ["\u2019", "\u201d", "\u00bb", "\u2026", "\u3002", "\u3001", "\uff09", "\u300d", "*", "~"])
def test_the_user_name_is_hidden_before_any_character_that_cannot_continue_it(
    monkeypatch: pytest.MonkeyPatch, after: str
) -> None:
    # Localized error texts quote paths with typographic quotes and other closers.
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_text(rf"opened D:\Games\Ann{after} x") == rf"opened D:\Games\<user>{after} x"
    assert redact_text(rf"opened C:\Users\Ann{after} x") == rf"opened %USERPROFILE%{after} x"
    assert redact_text(rf"opened \\server\Ann{after}") == rf"opened \\server\<user>{after}"


@pytest.mark.parametrize("before", ["(", "[", "{", ",", ";", ":", "<", "|", "\u201c", "\u00ab", "\u2018"])
def test_a_relative_path_starting_at_the_user_folder_is_hidden_after_any_opener(
    monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_text(rf"cannot read {before}Ann\Documents\x.ini") == rf"cannot read {before}<user>\Documents\x.ini"
    assert redact_text(f"cannot read {before}Ann/Documents/x.ini") == f"cannot read {before}<user>/Documents/x.ini"


@pytest.mark.parametrize(
    "text",
    [r"D:\Games\Annual\x", r"D:\Games\Ann-PC\x", r"D:\Games\Ann.Smith\x", r"D:\Games\Anna", r"D:\Games\Ann_x",
     r"D:\Games\Annلعبة", r"x\JoAnn\y", "Annual report by Ann", "Ann's notes (Ann)"],
)
def test_other_names_that_contain_the_user_name_are_left_alone(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    assert redact_text(text) == text


def test_saved_notes_and_timeline_limitations_hold_no_user_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from framedoctor.domain.timeline import Timeline
    from framedoctor.infrastructure.session_store import FileSessionStore
    from framedoctor.infrastructure.timeline_codec import read_timeline

    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    store = FileSessionStore(tmp_path)
    folder = tmp_path / "s"
    folder.mkdir()
    note = r"warning: sensor timeline lost: [Errno 13] Permission denied: 'C:\Users\Ann\x.dll'"
    store.write_summary(folder, {"notes": [note], "nested": {"text": r"D:\Ann\y"}})
    saved = (folder / "summary.json").read_text(encoding="utf-8")
    assert "Ann" not in saved and "%USERPROFILE%" in saved and "<user>" in saved
    store.write_timeline(folder, Timeline(samples=(), period_s=0.25, limitations=(note,)))
    assert all("Ann" not in text for text in read_timeline(folder / "timeline.jsonl").limitations)


def test_a_bare_user_folder_in_free_text_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    text = r"+exec Ann\x.cfg -cfg=Ann/x Ann\Saved Games"
    assert redact_text(text) == r"+exec <user>\x.cfg -cfg=<user>/x <user>\Saved Games"
    assert redact_text(r"Ann. \x") == r"<user>\x"
    assert redact_text("Annual report by Ann") == "Annual report by Ann"


def test_the_long_profile_form_is_hidden_when_the_variable_holds_the_short_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from framedoctor.infrastructure import privacy

    short, long = r"C:\Users\JONATH~1", r"C:\Users\Jonathan Longname"

    def convert(path: str, function: str) -> str | None:
        return {(short, "GetLongPathNameW"): long, (short, "GetShortPathNameW"): short}.get((path, function))

    monkeypatch.setattr(privacy, "_convert", convert)
    monkeypatch.setenv("USERPROFILE", short)
    monkeypatch.setenv("USERNAME", "jl")
    assert redact_text(rf"open {long}\cfg\x.cfg") == r"open %USERPROFILE%\cfg\x.cfg"
    assert redact_path(rf"D:\Backup\Jonathan Longname\x.txt") == r"D:\Backup\<user>\x.txt"


def test_cfg_ignores_trailing_nul_and_exotic_line_separators() -> None:
    cfg = parse_cfg("a 1\x0bb 2\nc \"3\"\n\x00")
    assert cfg.values()["c"] == "3"
    assert "\x00" not in "".join(cfg.values().values())
    text = "a 1\n\x00"
    entry = parse_cfg(text).entry("a")
    assert entry is not None and text[entry.span[0] : entry.span[1]] == "1"


def test_utf16_settings_file_is_reported_not_misread(tmp_path: Path) -> None:
    path = tmp_path / "settings.cfg"
    path.write_bytes('gfx_nvnUseLowLatency "1"\r\n'.encode("utf-16"))
    found = _read_file("settings_cfg", path, lambda t: parse_cfg(t).values())
    assert found.values is None and found.error is not None and "encoding" in found.error


def test_invalid_utf8_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "settings.cfg"
    path.write_bytes(b'name "\xff\xfe\xfa"\n')
    found = _read_file("settings_cfg", path, lambda t: parse_cfg(t).values())
    assert found.values is None and found.error is not None


def test_bare_value_starting_with_a_bracket_is_a_value_not_a_conditional() -> None:
    root = parse_keyvalues('"k" [abc]\n"z" "1"\n"w" "2" [$WIN32]')
    assert root.values() == {"k": "[abc]", "z": "1", "w": "2"}


@pytest.mark.parametrize(
    ("path", "folder", "inside"),
    [
        (r"D:\Saved Games\x.cfg", "D:\\", True),
        (r"C:\U\Documents\..\Saved\a.txt", r"C:\U\Documents", False),
        (r"\\?\C:\U\Documents\a.txt", r"C:\U\Documents", True),
        (r"c:\u\documents\A.txt", r"C:\U\Documents\\", True),
        (r"C:\U\DocumentsOld\a.txt", r"C:\U\Documents", False),
    ],
)
def test_protected_folder_matching_normalises_paths(path: str, folder: str, inside: bool) -> None:
    assert _under(path, folder) is inside


@pytest.mark.parametrize(
    ("allowed", "value", "accepted"),
    [
        (("0", "1"), "0.9999999", False),
        (("0", "1"), "\u0661", False),  # Arabic-Indic digit one
        (("0", "1"), "1_0", False),
        (("0.6", "0.8", "1.0"), "0.600000", True),
        (("0", "1"), " 1 ", True),
    ],
)
def test_value_range_accepts_only_plain_ascii_numbers(allowed: tuple[str, ...], value: str, accepted: bool) -> None:
    assert ValueRange(allowed=allowed).accepts(value) is accepted


def test_negative_and_quoted_launch_option_values() -> None:
    options = steam.LaunchOptions('+fps_max -1 +exec "my cfg.cfg" -novid', "x")
    assert options.values() == {"+fps_max": "-1", "+exec": "my cfg.cfg", "-novid": ""}


def test_launch_options_keep_windows_backslashes() -> None:
    options = steam.LaunchOptions(r'-cfg "C:\Users\Ann\a.cfg" +exec C:\x\y.cfg', "x")
    assert options.values() == {"-cfg": "", r"C:\Users\Ann\a.cfg": "", "+exec": r"C:\x\y.cfg"}


def test_launch_option_keys_and_values_are_both_redacted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from framedoctor.domain.profiles import APEX
    from framedoctor.infrastructure.games.apex import ApexSettingsReader

    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    root = tmp_path / "Steam"
    config = root / "userdata" / "1" / "config"
    config.mkdir(parents=True)
    (root / "steamapps").mkdir()
    (config / "localconfig.vdf").write_text(
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { "1172470" { '
        '"LaunchOptions" "-cfg \\"C:\\Users\\Ann\\a.cfg\\" +exec C:\\Users\\Ann\\b.cfg" } } } } } }',
        encoding="utf-8",
    )
    files = ApexSettingsReader(tmp_path / "none", root).read(APEX).files
    launch = [f for f in files if f.file_id == "launch_options"][0]
    flat = " ".join(f"{k} {v}" for k, v in (launch.values or {}).items())
    assert "Ann" not in flat
    assert "%USERPROFILE%" in flat


def test_quotes_inside_a_path_cannot_hide_the_user_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from framedoctor.domain.profiles import APEX
    from framedoctor.infrastructure.games.apex import ApexSettingsReader

    monkeypatch.setenv("USERPROFILE", r"C:\Users\Ann")
    monkeypatch.setenv("USERNAME", "Ann")
    root = tmp_path / "Steam"
    config = root / "userdata" / "1" / "config"
    config.mkdir(parents=True)
    (root / "steamapps").mkdir()
    # Raw text: -cfg C:\Users\"Ann"\a.cfg  +exec D:\x\"Ann"\b.cfg	-x  (the quotes vanish when split)
    (config / "localconfig.vdf").write_text(
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { "1172470" { '
        '"LaunchOptions" "-cfg C:\\Users\\\\\\"Ann\\"\\a.cfg +exec D:\\x\\\\\\"Ann\\"\\b.cfg\t-x" } } } } } }',
        encoding="utf-8",
    )
    files = ApexSettingsReader(tmp_path / "none", root).read(APEX).files
    launch = [f for f in files if f.file_id == "launch_options"][0]
    flat = " ".join(f"{k} {v}" for k, v in (launch.values or {}).items())
    assert "Ann" not in flat, flat


def _steam_with_manifest(tmp_path: Path, installdir: str, library: str | None = None) -> Path:
    root = tmp_path / "Steam"
    (root / "steamapps" / "common").mkdir(parents=True)
    if library is not None:
        (root / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders" { "0" { "path" "%s" } }' % library.replace("\\", "\\\\"), encoding="utf-8"
        )
    (root / "steamapps" / "appmanifest_1.acf").write_text(
        '"AppState" { "appid" "1" "installdir" "%s" }' % installdir.replace("\\", "\\\\"), encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("installdir", [r"..\..\Elsewhere", r"C:\Windows", r"\\server\share\x", r"a\..\..\b"])
def test_an_install_folder_outside_the_library_is_ignored(tmp_path: Path, installdir: str) -> None:
    root = _steam_with_manifest(tmp_path, installdir)
    (root / "Elsewhere").mkdir()  # where ..\..\Elsewhere leads from steamapps\common
    (root / "steamapps" / "b").mkdir()  # where a\..\..\b leads
    assert steam.app_install_dir(root, "1") is None


def test_a_plain_install_folder_name_is_found(tmp_path: Path) -> None:
    root = _steam_with_manifest(tmp_path, "Apex Legends")
    (root / "steamapps" / "common" / "Apex Legends").mkdir()
    assert steam.app_install_dir(root, "1") == root / "steamapps" / "common" / "Apex Legends"


def test_network_and_relative_library_paths_are_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        r'"libraryfolders" { "0" { "path" "\\\\server\\share" } "1" { "path" "relative\\lib" } '
        + r'"2" { "path" "D:\\Games' + chr(0) + r'x" } }',
        encoding="utf-8",
    )
    assert steam.library_folders(root) == [root]


def test_a_non_ascii_digit_account_key_does_not_stop_the_scan(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    (root / "config").mkdir(parents=True)
    odd = "7656119" + chr(0xB9) + "000000001"  # str.isdigit() accepts the superscript one, int() does not
    (root / "config" / "loginusers.vdf").write_text(
        '"users" { "%s" { "MostRecent" "1" } "76561197960265729" { "MostRecent" "0" } }' % odd,
        encoding="utf-8",
    )
    assert steam._most_recent_account(root) is None
    assert steam.app_launch_options(root, "1172470") == []


def test_a_read_error_shows_no_user_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = tmp_path / "Users" / "dummyuser"
    target = profile / "Saved Games" / "videoconfig.txt"
    target.parent.mkdir(parents=True)
    target.write_text('"VideoConfig" { }', encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("USERNAME", "dummyuser")

    def locked(self: Path) -> bytes:
        raise PermissionError(13, "The process cannot access the file", str(self))

    monkeypatch.setattr(Path, "read_bytes", locked)
    found = _read_file("videoconfig", target, lambda text: {})
    assert found.error is not None and "cannot access" in found.error
    assert "dummyuser" not in found.error.lower()


def test_a_parse_error_quoting_a_profile_path_shows_no_user_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # The error is saved as it is in data/scans/*.json, which is meant to be shared.
    profile = tmp_path / "Users" / "dummyuser"
    target = profile / "Saved Games" / "videoconfig.txt"
    target.parent.mkdir(parents=True)
    target.write_text('"VideoConfig" { "setting.x" "1" }\n"%s"\n' % (profile / "Documents" / "cfg").as_posix(),
                      encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("USERNAME", "dummyuser")
    found = _read_file("videoconfig", target, parse_keyvalues)
    assert found.error is not None and found.error.startswith("could not parse")
    assert "dummyuser" not in found.error.lower()


def test_two_videoconfig_blocks_are_refused_when_reading_and_editing() -> None:
    from framedoctor.infrastructure.formats.editing import EditError, SettingsEditor
    from framedoctor.infrastructure.games.apex import _videoconfig
    from framedoctor.infrastructure.formats.keyvalues import KeyValuesError

    text = '"VideoConfig" { "setting.a" "1" }\n"VideoConfig" { "setting.a" "2" }\n'
    with pytest.raises(KeyValuesError, match="more than one"):
        _videoconfig(text)
    with pytest.raises(EditError, match="more than one"):
        SettingsEditor().edit(text.encode(), "keyvalues", {"setting.a": "0"})

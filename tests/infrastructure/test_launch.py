"""Starting a Steam game: only a steam://rungameid/<digits> address is ever handed to Windows."""

from __future__ import annotations

import pytest

from framedoctor.infrastructure.games import launch


def test_the_address_is_built_from_the_app_id() -> None:
    assert launch.steam_uri("1172470") == "steam://rungameid/1172470"
    assert launch.steam_uri("1") == "steam://rungameid/1" and launch.steam_uri("4294967295")


@pytest.mark.parametrize("app_id", ["", "abc", "12 34", "1172470/", "1172470?x=1", "-5", "٣٤٥", "12345678901",
                                    "1172470\n", "../1", "1172470&run=calc"])
def test_anything_but_up_to_ten_ascii_digits_is_refused(app_id: str) -> None:
    with pytest.raises(ValueError):
        launch.steam_uri(app_id)


def test_launch_hands_the_address_to_windows_and_nothing_else() -> None:
    opened: list[str] = []
    launch.launch("steam://rungameid/1172470", startfile=opened.append)
    assert opened == ["steam://rungameid/1172470"]


@pytest.mark.parametrize("uri", ["https://example.com", "steam://rungameid/", "steam://rungameid/12/extra",
                                 "steam://run/1172470", r"C:\Windows\notepad.exe", "steam://rungameid/1\n",
                                 "steam://rungameid/1 -applaunch", "ms-settings:display", ""])
def test_launch_refuses_any_other_address(uri: str) -> None:
    opened: list[str] = []
    with pytest.raises(ValueError):
        launch.launch(uri, startfile=opened.append)
    assert opened == []


def test_a_failure_to_start_reaches_the_caller() -> None:
    def refuses(_uri: str) -> None:
        raise OSError(2, "No application is associated")

    with pytest.raises(OSError):
        launch.launch("steam://rungameid/5", startfile=refuses)


@pytest.mark.parametrize("app_id", ["4294967296", "9999999999"])
def test_an_app_id_past_32_bits_is_refused(app_id: str) -> None:
    with pytest.raises(ValueError):
        launch.steam_uri(app_id)
    opened: list[str] = []
    with pytest.raises(ValueError):
        launch.launch(f"steam://rungameid/{app_id}", startfile=opened.append)
    assert opened == []

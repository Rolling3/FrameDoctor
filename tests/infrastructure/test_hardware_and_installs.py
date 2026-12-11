"""Reading the gaming GPU from registry values, and finding installed games (synthetic data)."""

from __future__ import annotations

from pathlib import Path

import pytest

from framedoctor.domain.hardware import AMD, INTEL, NVIDIA
from framedoctor.infrastructure.games.installed import installed_games
from framedoctor.infrastructure.windows.hardware import GpuInfo, gaming_gpu, gpu_from_values

QWORD_8_GB = 8188 * 1024 * 1024


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"DriverDesc": "NVIDIA GeForce RTX 4060 Ti", "MatchingDeviceId": "pci\\ven_10de&dev_2803",
          "HardwareInformation.qwMemorySize": QWORD_8_GB}, GpuInfo("NVIDIA GeForce RTX 4060 Ti", NVIDIA, 8188)),
        ({"DriverDesc": "AMD Radeon RX 6500 XT", "MatchingDeviceId": "PCI\\VEN_1002&DEV_743F",
          "HardwareInformation.MemorySize": (4 * 1024**3).to_bytes(8, "little")}, GpuInfo("AMD Radeon RX 6500 XT", AMD, 4096)),
        ({"DriverDesc": "Intel(R) UHD Graphics", "MatchingDeviceId": "pci\\ven_8086&dev_9bc4",
          "HardwareInformation.MemorySize": 128 * 1024 * 1024}, GpuInfo("Intel(R) UHD Graphics", INTEL, 128)),
        ({"DriverDesc": "Some GPU", "MatchingDeviceId": "pci\\ven_1234&dev_0001"}, GpuInfo("Some GPU", None, None)),
    ],
)
def test_adapters_are_read_from_their_registry_values(values: dict[str, object], expected: GpuInfo) -> None:
    assert gpu_from_values(values) == expected


@pytest.mark.parametrize(
    "values",
    [
        {"DriverDesc": "Microsoft Basic Display Adapter", "MatchingDeviceId": "ms_basicdisplay"},
        {"DriverDesc": "Parsec Virtual Display Adapter", "MatchingDeviceId": "root\\parsecvda"},
        {"MatchingDeviceId": "pci\\ven_10de&dev_2803"},
        {"DriverDesc": 5, "MatchingDeviceId": "pci\\ven_10de&dev_2803"},
    ],
)
def test_virtual_and_unreadable_adapters_are_skipped(values: dict[str, object]) -> None:
    assert gpu_from_values(values) is None


@pytest.mark.parametrize("memory", [0, -5, True, "8 GB", b"", b"\x00" * 9, 2**62])
def test_damaged_memory_sizes_are_unknown_not_guessed(memory: object) -> None:
    gpu = gpu_from_values({"DriverDesc": "X", "MatchingDeviceId": "pci\\ven_10de",
                           "HardwareInformation.qwMemorySize": memory})
    assert gpu is not None and gpu.vram_mb is None


def test_control_characters_in_a_driver_name_are_dropped() -> None:
    gpu = gpu_from_values({"DriverDesc": "GPU" + chr(27) + "[31m" + chr(0x202E) + "x",
                           "MatchingDeviceId": "pci\\ven_10de"})
    assert gpu is not None and chr(27) not in gpu.name and chr(0x202E) not in gpu.name


def test_the_gpu_with_the_most_memory_is_the_one_games_run_on() -> None:
    integrated = GpuInfo("Intel(R) Iris Xe", INTEL, 128)
    discrete = GpuInfo("NVIDIA GeForce RTX 4060 Laptop GPU", NVIDIA, 8188)
    unknown = GpuInfo("Unknown", None, None)
    assert gaming_gpu([integrated, discrete, unknown]) == discrete
    assert gaming_gpu([unknown]) == unknown and gaming_gpu([]) is None


def make_steam(tmp_path: Path, games: dict[str, tuple[str, str]]) -> Path:
    """games: app id -> (install folder name, executable path inside it)."""
    root = tmp_path / "Steam"
    for app_id, (folder, exe) in games.items():
        target = root / "steamapps" / "common" / folder / exe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")
        (root / "steamapps" / f"appmanifest_{app_id}.acf").write_text(
            f'"AppState" {{ "appid" "{app_id}" "installdir" "{folder}" }}', encoding="utf-8")
    (root / "steamapps").mkdir(parents=True, exist_ok=True)
    return root


def test_games_count_as_installed_when_their_executable_is_in_the_steam_library(tmp_path: Path) -> None:
    root = make_steam(tmp_path, {"4262460": ("Rob Run", "ROB RUN.exe"),
                                 "2073850": ("THE FINALS", "Discovery/Binaries/Win64/Discovery-e.exe")})
    found = installed_games(steam_root=lambda: root, ea_apex_folder=lambda: None)
    assert found == {"apex": False, "thefinals": True, "robrun": True}


def test_a_manifest_without_the_executable_is_not_an_install(tmp_path: Path) -> None:
    root = make_steam(tmp_path, {"4262460": ("Rob Run", "readme.txt")})
    assert installed_games(steam_root=lambda: root, ea_apex_folder=lambda: None)["robrun"] is False


@pytest.mark.parametrize(
    "value",
    [r"\\server\share\Steam", "//server/share", r"\\?\C:\Steam", r"\\.\C:\Steam", r"Steam", r"C:Steam",
     "C:\\Ste\x01am", "", 5, None, r"\/server\share"],
)
def test_paths_from_the_registry_must_be_local_and_absolute(value: object) -> None:
    from framedoctor.infrastructure.local_paths import local_absolute

    assert local_absolute(value) is None


def test_local_absolute_paths_are_kept() -> None:
    from framedoctor.infrastructure.local_paths import local_absolute

    assert local_absolute(r"D:\SteamLibrary") == Path(r"D:\SteamLibrary")


def test_graphics_preferences_never_name_a_network_file(monkeypatch: pytest.MonkeyPatch) -> None:
    from framedoctor.infrastructure.windows import system_facts

    monkeypatch.setattr(system_facts, "_stored_gpu_preferences", lambda: {
        r"\\attacker\share\r5apex.exe": "GpuPreference=2;", r"C:\Games\Apex\r5apex.exe": "GpuPreference=2;"})
    assert system_facts.registered_gpu_preference_paths() == [Path(r"C:\Games\Apex\r5apex.exe")]


def test_apex_from_the_ea_app_counts_and_no_steam_is_fine(tmp_path: Path) -> None:
    folder = tmp_path / "EA Games" / "Apex"
    folder.mkdir(parents=True)
    (folder / "r5apex_dx12.exe").write_bytes(b"")
    found = installed_games(steam_root=lambda: None, ea_apex_folder=lambda: folder)
    assert found == {"apex": True, "thefinals": False, "robrun": False}

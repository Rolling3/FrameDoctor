"""THE FINALS: reading GameUserSettings.ini and changing it safely (synthetic files only)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from framedoctor.application.apply import ApplyServices, GameRunningError, apply_tweaks, verify_latest
from framedoctor.application.scan import scan_game
from framedoctor.domain.profiles import THE_FINALS, CompareStatus
from framedoctor.domain.system import SystemFacts
from framedoctor.domain.tweaks import build_tweaks
from framedoctor.infrastructure.change_log import FileChangeLog
from framedoctor.infrastructure.formats.editing import SettingsEditor
from framedoctor.infrastructure.games.thefinals import TheFinalsSettingsReader
from framedoctor.infrastructure.settings_files import KnownFolderFiles

EMBARK = "/Script/EmbarkUserSettings.EmbarkGameUserSettings"


def settings_text(shadows: str = "0", vsync: str = "False", scale: str = "100") -> str:
    lines = [
        ";METADATA=(Diff=true, UseCommands=true)",
        "[Internationalization]",
        "Culture=en",
        "",
        "[ScalabilityGroups]",
        f"sg.ResolutionQuality={scale}",
        "sg.ViewDistanceQuality=0",
        "sg.AntiAliasingQuality=0",
        f"sg.ShadowQuality={shadows}",
        "sg.GlobalIlluminationQuality=0",
        "sg.ReflectionQuality=0",
        "sg.PostProcessQuality=0",
        "sg.TextureQuality=0",
        "sg.EffectsQuality=0",
        "sg.FoliageQuality=0",
        "sg.ShadingQuality=0",
        "sg.LandscapeQuality=3",
        "",
        f"[{EMBARK}]",
        "NvReflexMode=Enabled",
        "RTXGIQuality=Static",
        f"bUseVSync={vsync}",
        "bUseDynamicResolution=False",
        "FrameRateLimit=0.000000",
        "",
        "[/Script/Engine.GameUserSettings]",
        "bUseDesiredScreenHeight=False",
        "",
    ]
    return "\r\n".join(lines)


def make_local_app_data(tmp_path: Path, text: str) -> Path:
    local = tmp_path / "AppData" / "Local"
    target = local / "Discovery" / "Saved" / "Config" / "WindowsClient" / "GameUserSettings.ini"
    target.parent.mkdir(parents=True)
    target.write_bytes(text.encode("utf-8"))
    return local


def make_steam(tmp_path: Path) -> Path:
    root = tmp_path / "Steam"
    install = root / "steamapps" / "common" / "The Finals"
    (install / "Discovery" / "Binaries" / "Win64").mkdir(parents=True)
    (install / "Discovery.exe").write_bytes(b"")
    (install / "Discovery" / "Binaries" / "Win64" / "Discovery-e.exe").write_bytes(b"")
    (root / "steamapps" / "appmanifest_2073850.acf").write_text(
        '"AppState" { "appid" "2073850" "installdir" "The Finals" }', encoding="utf-8"
    )
    return root


class FakeSystem:
    def read(self, game_executables: tuple[Path, ...]) -> SystemFacts:
        self.executables = game_executables
        return SystemFacts()


class FakeProcesses:
    def __init__(self, running: list[str] | None = None) -> None:
        self.names = running or []

    def running(self, names: tuple[str, ...]) -> list[str]:
        wanted = {n.lower() for n in names}
        return [n for n in self.names if n.lower() in wanted]


class NoGuard:
    def blocked_reason(self, path: Path) -> str | None:
        return None


class Clock:
    def now(self) -> datetime:
        return datetime(2026, 11, 23, 12, 0, 0).astimezone()


def services(tmp_path: Path, local: Path, processes: FakeProcesses | None = None) -> ApplyServices:
    return ApplyServices(
        files=KnownFolderFiles({"local_app_data": local}),
        editor=SettingsEditor(),
        changes=FileChangeLog(tmp_path / "data"),
        processes=processes or FakeProcesses(),
        guard=NoGuard(),
        clock=Clock(),
    )


def test_profile_recommendations_are_inside_their_own_ranges() -> None:
    for rec in THE_FINALS.recommendations:
        assert rec.allowed.accepts(rec.recommended), rec.key
        if rec.file == "gameusersettings":
            section, _, key = rec.key.rpartition("/")
            assert section and key, rec.key
    assert any(f.writable for f in THE_FINALS.files)


def test_scan_reads_the_ini_and_finds_the_install(tmp_path: Path) -> None:
    local = make_local_app_data(tmp_path, settings_text())
    system = FakeSystem()
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, make_steam(tmp_path)), system)
    statuses = {c.recommendation.key: c.status for c in report.comparisons}
    assert all(s is CompareStatus.MATCHES for s in statuses.values()), statuses
    assert report.proposed == ()
    assert {p.name for p in system.executables} == {"Discovery.exe", "Discovery-e.exe"}


def test_a_higher_setting_is_proposed_and_native_resolution_is_restored(tmp_path: Path) -> None:
    local = make_local_app_data(tmp_path, settings_text(shadows="2", scale="70"))
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, None), FakeSystem())
    proposed = {c.recommendation.key: (c.current, c.recommendation.recommended) for c in report.proposed}
    assert proposed == {
        "ScalabilityGroups/sg.ShadowQuality": ("2", "0"),
        "ScalabilityGroups/sg.ResolutionQuality": ("70", "100"),
    }


def test_apply_changes_only_the_values_and_verify_reads_them(tmp_path: Path) -> None:
    original = settings_text(shadows="2", vsync="True").encode("utf-8")
    local = make_local_app_data(tmp_path, original.decode("utf-8"))
    target = local / "Discovery" / "Saved" / "Config" / "WindowsClient" / "GameUserSettings.ini"
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, None), FakeSystem())
    svc = services(tmp_path, local)
    apply_tweaks(THE_FINALS, build_tweaks(THE_FINALS, report.comparisons), svc)
    assert target.read_bytes() == original.replace(b"sg.ShadowQuality=2", b"sg.ShadowQuality=0").replace(
        b"bUseVSync=True", b"bUseVSync=False")
    assert all(c.status == "kept" for c in verify_latest(THE_FINALS, svc).checks)
    target.write_bytes(original)  # the game wrote its old values back
    assert {c.status for c in verify_latest(THE_FINALS, svc).checks} == {"reverted"}


@pytest.mark.parametrize("running", ["Discovery-e.exe", "discovery.exe", "steam.exe", "EasyAntiCheat_EOS.exe"])
def test_nothing_is_written_while_the_game_or_steam_runs(tmp_path: Path, running: str) -> None:
    original = settings_text(shadows="2")
    local = make_local_app_data(tmp_path, original)
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, None), FakeSystem())
    with pytest.raises(GameRunningError):
        apply_tweaks(THE_FINALS, build_tweaks(THE_FINALS, report.comparisons),
                     services(tmp_path, local, FakeProcesses([running])))
    target = local / "Discovery" / "Saved" / "Config" / "WindowsClient" / "GameUserSettings.ini"
    assert target.read_bytes() == original.encode("utf-8")


def test_an_older_file_without_the_embark_section_reports_missing_keys_only(tmp_path: Path) -> None:
    old = "\r\n".join(["[ScalabilityGroups]", "sg.ResolutionQuality=100", "sg.ShadowQuality=3", ""])
    local = make_local_app_data(tmp_path, old)
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, None), FakeSystem())
    statuses = {c.recommendation.key: c.status for c in report.comparisons}
    assert statuses[f"{EMBARK}/bUseVSync"] is CompareStatus.MISSING
    assert statuses["ScalabilityGroups/sg.ShadowQuality"] is CompareStatus.DIFFERS
    assert {c.recommendation.key for c in report.proposed} == {"ScalabilityGroups/sg.ShadowQuality"}
    tweaks = build_tweaks(THE_FINALS, report.comparisons)
    assert [t.key for t in tweaks] == ["ScalabilityGroups/sg.ShadowQuality"]  # a missing key is never added


@pytest.mark.parametrize(
    "content",
    [b"", b"\xff\xfe[A]\r\n", b"[Unclosed\r\nKey=1\r\n", b"\x00" * 100, "café".encode("cp1252")],
)
def test_damaged_settings_files_are_reported_not_raised(tmp_path: Path, content: bytes) -> None:
    local = tmp_path / "AppData" / "Local"
    target = local / "Discovery" / "Saved" / "Config" / "WindowsClient" / "GameUserSettings.ini"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    report = scan_game(THE_FINALS, TheFinalsSettingsReader(local, None), FakeSystem())
    found = report.game.files[0]
    assert found.exists
    if content.strip(b"\x00"):
        assert found.error is not None or found.values == {}

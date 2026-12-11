"""Command handlers: each one wires infrastructure into a use case and prints
the result. This module is the composition root."""

from __future__ import annotations

import argparse
import math
import os
import time
from pathlib import Path

from framedoctor.application.analysis import AnalysisConfig, MachineFacts
from framedoctor.application.capture import (
    CaptureServices,
    analyse_capture_file,
    capture_session,
    check_capture_length,
    check_sample_length,
    record_timeline,
)
from framedoctor.application.errors import FrameDoctorError
from framedoctor.domain.catalog import InstalledGame
from framedoctor.application.ports import CaptureTarget
from framedoctor.domain.dips import DipConfig
from framedoctor.domain.spikes import SpikeConfig
from framedoctor.presentation import console_view

HOME_ENV = "FRAMEDOCTOR_HOME"
HOME_MARKERS = ("data/changes", "data/sessions", "data/scans", "tools/presentmon")
MAX_SUMMARY_BYTES = 64 * 1024 * 1024
MAX_REFRESH_HZ = 2000.0  # no display refreshes faster; a larger stored value is damage
REPORT_NAME = "report.html"


def _home_value(value: str | None) -> str | None:
    """A home given by hand, without the spaces and the pair of quotes around it that cmd's ``set X="..."`` keeps;
    None when nothing is left, so a blank value never makes the current folder the home."""
    text = (value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1].strip()
    return text or None


def default_home(cwd: Path | None = None) -> Path:
    """Where data/ and tools/ live when no --home is given, the same for the window and the commands.

    FRAMEDOCTOR_HOME first; then the current folder when it already is a
    FrameDoctor home (it holds data/changes, data/sessions, data/scans or
    tools/presentmon; a folder merely named "data" is not enough), so a source
    checkout keeps its sessions and change log; otherwise
    %LOCALAPPDATA%\\FrameDoctor, so an installed copy never writes into the
    folder it happens to be started from.
    """
    env = _home_value(os.environ.get(HOME_ENV))
    if env:
        return Path(env).resolve()
    start = (cwd or Path.cwd()).resolve()
    if any((start / marker).is_dir() for marker in HOME_MARKERS):
        return start
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "FrameDoctor"


def home_dir(args: argparse.Namespace) -> Path:
    given = _home_value(args.home)
    if given:
        return Path(given).resolve()
    return default_home()


def target_of(args: argparse.Namespace) -> CaptureTarget | None:
    # "is not None": --pid 0 and --process "" must reach CaptureTarget's
    # validation instead of silently meaning "no target".
    if getattr(args, "game", None) is not None:
        names = _capture_names(args.game)
        return CaptureTarget(process_name=names[0], other_names=names[1:])
    if args.process is not None:
        return CaptureTarget(process_name=args.process)
    if args.pid is not None:
        return CaptureTarget(process_id=args.pid)
    return None


def _capture_names(game_id: str) -> tuple[str, ...]:
    """The executables that draw a game's frames: its profile's, or those found in its folder."""
    from framedoctor.presentation.games import profile_of

    profile = profile_of(game_id)
    if not profile.capture_names:
        raise ValueError(f"no executable of {profile.name} is known; name it with --process instead")
    return profile.capture_names


def analysis_of(args: argparse.Namespace) -> AnalysisConfig:
    return AnalysisConfig(
        spikes=SpikeConfig(threshold_ratio=args.spike_ratio, window_s=args.spike_window),
        dips=DipConfig(drop_fraction=args.dip_drop, reference_fps=args.target_fps),
    )


def machine_facts() -> MachineFacts:
    """HAGS and refresh rate as the system reports them now; our own PID so the
    sampler is never blamed as a background process."""
    from framedoctor.infrastructure.windows.graphics import primary_refresh_hz, read_hags_state

    try:
        hags = read_hags_state().enabled
    except OSError:
        hags = None
    try:
        refresh = primary_refresh_hz()
    except OSError:
        refresh = None
    return MachineFacts(
        hags_enabled=hags,
        refresh_hz=float(refresh) if refresh else None,
        tool_pids=frozenset({os.getpid()}),
    )


def capture(args: argparse.Namespace) -> int:
    from framedoctor.infrastructure.presentmon.csv_reader import PresentMonCsvReader
    from framedoctor.infrastructure.presentmon.installer import locate_presentmon
    from framedoctor.infrastructure.presentmon.runner import PresentMonTool
    from framedoctor.infrastructure.sensors.sampler import ThreadedSensorSampler
    from framedoctor.infrastructure.session_store import FileSessionStore, SystemClock
    from framedoctor.infrastructure.windows.snapshot_inspector import SnapshotProcessInspector

    target = target_of(args)
    if target is None:
        raise ValueError("choose a target with --process or --pid")
    check_capture_length(args.seconds)  # before looking for PresentMon, whose absence would hide it
    config = analysis_of(args)
    home = home_dir(args)
    services = CaptureServices(
        tool=PresentMonTool(locate_presentmon(home)),
        reader=PresentMonCsvReader(),
        store=FileSessionStore(home / "data"),
        clock=SystemClock(),
        processes=SnapshotProcessInspector(),
        sampler=None if args.no_sensors else ThreadedSensorSampler(),
        facts=machine_facts(),
    )
    print(f"Capturing {target.describe()} for {args.seconds:g} s ...", flush=True)
    report = capture_session(target, args.seconds, services, config)
    print(console_view.render_report(report))
    if report.summary_path is not None:
        from framedoctor.application.report import build_report

        session_dir = report.summary_path.parent
        html = write_report(build_report([(session_dir.name, report)]), session_dir / REPORT_NAME)
        print(f"Report: {html}")
    if report.timeline is not None:
        print()
        print(console_view.render_timeline(report.timeline, origin_s=report.session.frames[0].start_t_s))
    return 0


def sample(args: argparse.Namespace) -> int:
    from framedoctor.infrastructure.sensors.sampler import ThreadedSensorSampler
    from framedoctor.infrastructure.session_store import FileSessionStore, SystemClock

    check_sample_length(args.seconds, args.period)  # before the banner and the session folder
    sampler = ThreadedSensorSampler(period_s=args.period)
    store = FileSessionStore(home_dir(args) / "data")
    print(f"Recording sensors for {args.seconds:g} s ...", flush=True)
    session_dir = store.create_session_dir(SystemClock().now())
    try:
        timeline = record_timeline(sampler, args.seconds, time.sleep)
    except BaseException:
        store.discard_if_empty(session_dir)
        raise
    if not timeline.samples:
        store.discard_if_empty(session_dir)
        print("Nothing was recorded: no sensor could be read; nothing was saved.")
        return 1
    path = store.write_timeline(session_dir, timeline)
    origin = timeline.samples[0].start_t_s
    print(console_view.render_timeline(timeline, origin_s=origin))
    print()
    print(f"Saved: {path}")
    return 0


def load_capture(path: Path, args: argparse.Namespace):  # type: ignore[no-untyped-def]
    """Re-analyse a session folder or a CSV file with its timeline and the facts stored at capture time."""
    from framedoctor.infrastructure.presentmon.csv_reader import PresentMonCsvReader
    from framedoctor.infrastructure.session_store import FRAMES_NAME, SUMMARY_NAME, TIMELINE_NAME, SystemClock
    from framedoctor.infrastructure.timeline_codec import read_timeline

    folder = path if path.is_dir() else path.parent
    csv_path = path / FRAMES_NAME if path.is_dir() else path
    timeline = read_timeline(folder / TIMELINE_NAME) if (folder / TIMELINE_NAME).is_file() else None
    stored = _stored_facts(path)
    notes: tuple[str, ...] = ()
    if path.is_dir() and not (path / SUMMARY_NAME).is_file():
        # capture writes summary.json last, so a capture that was interrupted or failed has none.
        notes = ("warning: this session folder has no summary.json, so the capture may have been cut short; "
                 "today's machine facts are used",)
    elif stored is None:
        notes = ("note: no usable capture-time machine facts were found; today's are used",)
    return analyse_capture_file(
        csv_path, PresentMonCsvReader(), SystemClock(), target_of(args), analysis_of(args), timeline,
        stored or machine_facts(), notes,
    )


def run_label(path: Path) -> str:
    """Session folder name, or the file name for a CSV outside a session folder."""
    resolved = path.resolve()
    return resolved.name if resolved.is_dir() else resolved.stem


def write_report(model, out: Path) -> Path:  # type: ignore[no-untyped-def]
    from framedoctor.infrastructure.atomic_file import write_text_atomic
    from framedoctor.infrastructure.session_store import SystemClock
    from framedoctor.presentation.report_html import render_report_html

    write_text_atomic(out, render_report_html(model, SystemClock().now()))
    return out


def analyse(args: argparse.Namespace) -> int:
    report = load_capture(args.path, args)
    print(console_view.render_report(report))
    if report.timeline is not None:
        print()
        print(console_view.render_timeline(report.timeline, origin_s=report.session.frames[0].start_t_s))
    return 0



def report(args: argparse.Namespace) -> int:
    from framedoctor.application.report import build_report

    after = [(run_label(p), load_capture(p, args)) for p in args.paths]
    before = [(run_label(p), load_capture(p, args)) for p in args.before or []]
    first: Path = args.paths[0]
    out = args.out or ((first if first.is_dir() else first.parent) / REPORT_NAME)
    if out.is_dir():
        raise ValueError(f"--out is a folder; give a file name such as {out / REPORT_NAME}")
    same_game: tuple[str, ...] = ()
    if getattr(args, "game", None):
        same_game = _capture_names(args.game)
    path = write_report(build_report(after, before, same_game), out)
    print(f"Saved: {path}")
    return 0


def _stored_facts(path: Path) -> MachineFacts | None:
    """Machine facts recorded with a session, so re-analysis uses the state at
    capture time rather than today's."""
    import json

    from framedoctor.infrastructure.session_store import SUMMARY_NAME

    summary = path / SUMMARY_NAME if path.is_dir() else path.with_name(SUMMARY_NAME)
    try:
        if summary.stat().st_size > MAX_SUMMARY_BYTES:
            return None
        data = json.loads(summary.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None  # no usable stored facts: the caller reads the current ones
    machine = data.get("machine") if isinstance(data, dict) else None
    if not isinstance(machine, dict):
        return None
    hags = machine.get("hags_enabled")
    refresh = machine.get("refresh_hz")
    try:
        refresh_hz = float(refresh) if isinstance(refresh, int | float) and not isinstance(refresh, bool) else None
    except OverflowError:  # an integer too large for a float
        refresh_hz = None
    if refresh_hz is not None and not (math.isfinite(refresh_hz) and 0 < refresh_hz <= MAX_REFRESH_HZ):
        refresh_hz = None
    pids = machine.get("tool_pids")
    valid_pids = isinstance(pids, list) and all(
        isinstance(p, int) and not isinstance(p, bool) and 0 <= p < 2**32 for p in pids
    )
    return MachineFacts(
        hags_enabled=hags if isinstance(hags, bool) else None,
        refresh_hz=refresh_hz,
        # The processes that were FrameDoctor at capture time, not today's.
        tool_pids=frozenset(pids) if valid_pids else frozenset(),  # type: ignore[arg-type]
    )


def tuned_for_this_pc(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    """The game's profile in the chosen mode (--mode, default performance), tuned for this PC."""
    from framedoctor.domain.profiles import Mode
    from framedoctor.infrastructure.windows.hardware import read_hardware
    from framedoctor.presentation.games import profile_of

    try:
        hardware = read_hardware()
    except OSError:
        from framedoctor.domain.hardware import UNKNOWN

        hardware = UNKNOWN
    mode = Mode(getattr(args, "mode", None) or Mode.PERFORMANCE.value)
    return profile_of(args.game, None, mode, hardware), hardware


def machine_text(hardware) -> str:  # type: ignore[no-untyped-def]
    from framedoctor.presentation.gui_model import machine_line

    return machine_line(hardware, "en")


class _SystemFacts:
    def read(self, game_executables: tuple[Path, ...]):  # type: ignore[no-untyped-def]
        from framedoctor.infrastructure.windows.system_facts import collect_system_facts

        return collect_system_facts(game_executables)


def scan(args: argparse.Namespace) -> int:
    import json

    from framedoctor.application.scan import scan_game
    from framedoctor.infrastructure.atomic_file import write_text_atomic
    from framedoctor.presentation.games import settings_reader
    from framedoctor.infrastructure.session_store import SystemClock
    from framedoctor.presentation.scan_view import render_scan, scan_dict

    from framedoctor.infrastructure.privacy import redact_path

    profile, hardware = tuned_for_this_pc(args)
    report = scan_game(profile, settings_reader(profile.game_id), _SystemFacts())
    print(f"Mode: {getattr(args, 'mode', None) or 'performance'}; {machine_text(hardware)}")
    print(render_scan(report))
    from framedoctor.presentation.apply_commands import lost_changes_note

    note = lost_changes_note(args, profile)
    if note:
        print()
        print(note)
    home = home_dir(args)
    game_folders = [f.path.parent for f in report.game.files if f.path is not None]
    game_folders += [exe.parent for exe in report.game.executables]
    game_folders = [folder.resolve() for folder in game_folders]  # home is resolved; a junction to the folder is the same
    if any(home == folder or folder in home.parents for folder in game_folders):
        print("\nNot saved: the FrameDoctor home folder is inside a game folder; run from the FrameDoctor "
              "folder or pass --home.")
        return 1
    stamp = SystemClock().now().strftime("%Y%m%d-%H%M%S")
    out = home / "data" / "scans" / f"{stamp}-{profile.game_id}.json"
    try:
        write_text_atomic(out, json.dumps(scan_dict(report), ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        print(f"\nNot saved: {exc.strerror or exc}")
        return 1
    print(f"\nSaved: {redact_path(out)}")
    return 0


SUPPORT_TEXT = {
    "profile": "settings profile",
    "unreal": "Unreal Engine settings",
    "files": "settings from its own files",
    "registry": "settings from its registry key",
    "checks": "system checks only",
}


def _support(game: InstalledGame) -> str:
    """How the games list describes a found game's settings."""
    from framedoctor.presentation.gui_model import from_registry

    return SUPPORT_TEXT["registry" if from_registry(game) else game.support.value]


def _cut(name: str, width: int = 40) -> str:
    """A name for a column of ``width``: a longer one ends in "..." so it does not read as the whole name."""
    return name if len(name) <= width else name[:width - 3] + "..."


def games(_args: argparse.Namespace) -> int:
    from framedoctor.domain.profiles import PROFILES
    from framedoctor.infrastructure.games.catalog import without_profiles
    from framedoctor.infrastructure.windows.hardware import read_hardware
    from framedoctor.presentation.games import found_games, installed_profiles
    from framedoctor.presentation.terminal import for_terminal

    listed = found_games()
    found = installed_profiles(listed)
    rows = [(not found.get(gid), p.name.lower(), gid, p.name, SUPPORT_TEXT["profile"], found.get(gid, False))
            for gid, p in PROFILES.items()]
    rows += [(False, g.name.lower(), gid, g.name, _support(g), True)
             for gid, g in without_profiles(listed).items()]
    width = max(len(r[2]) for r in rows)
    for _, _, gid, name, support, installed in sorted(rows):
        state = support if installed else "not installed"
        print(f"  {gid:<{width}}  {_cut(for_terminal(name)):<40}  {state}")
    print(machine_text(read_hardware()))
    return 0


def add_game(args: argparse.Namespace) -> int:
    from framedoctor.presentation.games import add_game as add, found_games

    exe = Path(args.exe)
    if not exe.anchor:  # relative to the current folder; network paths still fail the local-path check
        exe = Path(os.path.abspath(exe))
    game_id = add(exe)
    game = found_games().get(game_id)
    from framedoctor.domain.profiles import PROFILES

    name = PROFILES[game_id].name if game_id in PROFILES else (game.name if game else game_id)
    support = "settings profile" if game_id in PROFILES else _support(game) if game else "?"
    from framedoctor.presentation.terminal import command

    print(f"{name}: id {game_id} ({support}). Scan it with: {command('scan ' + game_id)}")
    return 0


def search_games(args: argparse.Namespace) -> int:
    from framedoctor.infrastructure.privacy import redact_path
    from framedoctor.presentation.games import add_game as add, search_new_games
    from framedoctor.presentation.terminal import for_terminal

    print("Searching the usual folders of this PC's own drives (nothing is started)...")
    result = search_new_games()
    if not result.complete:
        print("The search stopped at its limit before it finished.")
    if not result.games:
        print(f"No games that are not in the list were found ({result.folders} folders).")
        return 0
    for game in result.games:
        print(f"  {_cut(for_terminal(game.name)):<40}  {game.engine:<9}  {redact_path(game.exe)}")
    if not args.add:
        from framedoctor.presentation.terminal import command

        print(f"\nAdd one with: {command('add-game')} <exe>, or all of them with: {command('search-games --add')}")
        return 0
    for game in result.games:
        try:
            print(f"  added {for_terminal(game.name)}: {add(game.exe)}")
        except ValueError as exc:
            print(f"  not added {for_terminal(game.name)}: {exc}")
    return 0


def remove_game(args: argparse.Namespace) -> int:
    from framedoctor.presentation.games import remove_game as remove

    if not remove(args.game):
        print(f"{args.game} was not added with add-game; nothing changed.")
        return 1
    print(f"{args.game} is off the list. No file was deleted.")
    return 0


def clear_cache(args: argparse.Namespace) -> int:
    """List what the window's Clear cache would remove, and remove it only with --yes."""
    from framedoctor.infrastructure.cache_files import cache_contents, clear_cache as clear
    from framedoctor.presentation.gui_model import cache_done_text, cache_lines, size_text

    home = home_dir(args)
    contents = cache_contents(home)
    if contents.count == 0:
        print("Nothing to clear.")
        return 0
    print("This removes from FrameDoctor's files:")
    for line in cache_lines(contents, "en"):
        print(" ", line)
    print(f"Total: {size_text(contents.size)}")
    print("The change log, the list of added games and your settings are not touched, and measurement numbers stay.")
    if not args.yes:
        print("\nNothing was removed. Run again with --yes to clear.")
        return 0
    print(cache_done_text(clear(home), "en"))
    return 0


def tools(args: argparse.Namespace) -> int:
    from framedoctor.infrastructure.presentmon.installer import PresentMonInstaller, locate_presentmon
    from framedoctor.infrastructure.windows.privileges import read_capture_privileges
    from framedoctor.infrastructure.windows.signature import read_signature

    home = home_dir(args)
    if args.tools_command == "install-presentmon":
        installer = PresentMonInstaller(home)
        print(f"Downloading {installer.release.asset_name} from {installer.release.download_url}")
        tool = installer.install()
        print(f"Installed and verified: {tool.exe_path}")
        print(f"  sha256      {tool.sha256}")
        print(f"  signature   {tool.signature_status} {tool.signer}".rstrip())
        return 0
    try:
        tool = locate_presentmon(home)
        signature = read_signature(tool.exe_path)  # checked now, not read from the manifest
        print(f"PresentMon {tool.version}: {tool.exe_path}")
        print(f"  sha256      matches the pinned release")
        print(f"  signature   {signature.status} {signature.subject}".rstrip())
    except FrameDoctorError as exc:
        print(f"PresentMon: {exc}")
    print("Capture permissions:")
    print(console_view.render_privileges(read_capture_privileges()))
    return 0

"""Command line entry point: argument parsing and error reporting."""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from framedoctor import __version__
from framedoctor.application.errors import FrameDoctorError
from framedoctor.presentation import apply_commands, commands, console_view
from framedoctor.presentation.terminal import safe_output

GAME_HELP = "game id: apex, thefinals, robrun, or any id the 'games' command lists (e.g. steam-1867240)"

EXIT_ERROR = 2
EXIT_INTERRUPTED = 130


def _add_target(parser: argparse.ArgumentParser, required: bool) -> None:
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument("--process", metavar="EXE", help="process name, e.g. r5apex.exe")
    group.add_argument("--pid", type=int, help="process ID")
    group.add_argument("--game", metavar="GAME", help="every executable of a game, e.g. thefinals; " + GAME_HELP)


def _add_analysis(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--spike-ratio", type=float, default=2.0, help="spike threshold (default 2.0)")
    parser.add_argument("--spike-window", type=float, default=1.0, help="median window in s (default 1.0)")
    parser.add_argument("--dip-drop", type=float, default=0.05, help="dip threshold fraction (default 0.05)")
    parser.add_argument("--target-fps", type=float, default=None, help="judge dips against this FPS")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="framedoctor-cli" if getattr(sys, "frozen", False) else "framedoctor",  # the packaged exe's name
        description="Frame-time capture, spike diagnosis and measured settings profiles.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--home", help=f"folder for data/ and tools/ (default: ${commands.HOME_ENV}, the current folder when it "
        f"already holds {', '.join(commands.HOME_MARKERS)}, else %%LOCALAPPDATA%%\\FrameDoctor)"
    )
    sub = parser.add_subparsers(dest="command")

    capture = sub.add_parser("capture", help="capture a running game with PresentMon")
    _add_target(capture, required=True)
    capture.add_argument("--seconds", type=float, default=60.0, help="capture length (default 60)")
    capture.add_argument("--no-sensors", action="store_true", help="do not record the sensor timeline")
    _add_analysis(capture)
    capture.set_defaults(handler=commands.capture)

    sample = sub.add_parser("sample", help="record only the sensor timeline (no frame capture)")
    sample.add_argument("--seconds", type=float, default=10.0, help="recording length (default 10)")
    sample.add_argument("--period", type=float, default=0.25, help="sampling period in s (default 0.25)")
    sample.set_defaults(handler=commands.sample)

    analyse = sub.add_parser("analyze", help="analyse a session folder or a PresentMon CSV")
    analyse.add_argument("path", type=Path, help="session folder (frames.csv + timeline.jsonl) or CSV file")
    _add_target(analyse, required=False)
    _add_analysis(analyse)
    analyse.set_defaults(handler=commands.analyse)

    report = sub.add_parser("report", help="HTML report of one or more captures, with a before/after comparison")
    report.add_argument("paths", nargs="+", type=Path, help="session folders or CSV files (after the change)")
    report.add_argument("--before", nargs="+", type=Path, metavar="PATH", help="captures from before the change")
    report.add_argument("--out", type=Path, help="report file (default: report.html in the first session folder)")
    _add_target(report, required=False)
    _add_analysis(report)
    report.set_defaults(handler=commands.report)

    scan = sub.add_parser("scan", help="read-only scan of a game's settings files and the system")
    scan.add_argument("game", help=GAME_HELP)
    apply_commands.add_mode(scan)
    scan.set_defaults(handler=commands.scan)

    games = sub.add_parser("games", help="list the installed games, their ids and what FrameDoctor can do for each")
    games.set_defaults(handler=commands.games)

    add = sub.add_parser("add-game", help="add a game no store lists, by its .exe (nothing is started)")
    add.add_argument("exe", type=Path, help="the game's executable")
    add.set_defaults(handler=commands.add_game)
    search = sub.add_parser("search-games", help="look for games no store lists in the usual folders (read-only)")
    search.add_argument("--add", action="store_true", help="add every game found to the list")
    search.set_defaults(handler=commands.search_games)
    remove = sub.add_parser("remove-game", help="take a game added with add-game off the list")
    remove.add_argument("game", help="its id, as 'games' lists it")
    remove.set_defaults(handler=commands.remove_game)

    clear = sub.add_parser("clear-cache", help="remove saved scans, full recordings and leftovers (needs --yes)")
    clear.add_argument("--yes", action="store_true", help="remove them")
    clear.set_defaults(handler=commands.clear_cache)

    apply_commands.register(sub)

    gui = sub.add_parser("gui", help="open the settings window: choose a game and apply its changes")
    gui.set_defaults(handler=_open_window)

    tools = sub.add_parser("tools", help="manage external tools")
    tools_sub = tools.add_subparsers(dest="tools_command", required=True)
    tools_sub.add_parser("install-presentmon", help="download and verify the pinned PresentMon release")
    tools_sub.add_parser("status", help="show tool and permission status")
    tools.set_defaults(handler=commands.tools)
    return parser


def _open_window(_args: argparse.Namespace) -> int:
    from framedoctor.presentation.gui import main as window

    return window()


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    with safe_output():  # every printed line is redacted and stripped of control characters
        return _run(argv)


def _run(argv: Sequence[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Callable[[argparse.Namespace], int] | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    try:
        from framedoctor.presentation.games import set_home

        set_home(commands.home_dir(args))  # games added with add-game are kept in the home folder
        return handler(args)
    except FrameDoctorError as exc:
        message = console_view.render_error(exc)
    except (ValueError, ArithmeticError, csv.Error) as exc:  # data that cannot be used, e.g. out-of-range numbers
        message = f"error: {_one_line(exc)}"
    except (OSError, subprocess.SubprocessError) as exc:
        message = f"error: {type(exc).__name__}: {_one_line(exc)}"
    except KeyboardInterrupt:
        sys.stdout.flush()
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - a traceback would print paths and text outside the terminal filter
        message = f"error: unexpected {type(exc).__name__}: {_one_line(exc)}"
    sys.stdout.flush()  # the error comes after what the command already printed
    print(message, file=sys.stderr)
    return EXIT_ERROR


def _one_line(exc: BaseException) -> str:
    """The exception's text on one line, even when its message spans lines or cannot be built."""
    try:
        text = str(exc)
    except Exception:  # noqa: BLE001 - a broken __str__ must not bring the traceback back
        return "(its message could not be shown)"
    return " / ".join(line.strip() for line in text.splitlines() if line.strip())

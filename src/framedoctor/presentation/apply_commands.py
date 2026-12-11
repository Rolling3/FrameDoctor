"""Commands that change game settings files, and read the change log: apply, set, settings, verify,
changes.

`apply` and `set` print the plan and write nothing unless `--yes` is given.
"""

from __future__ import annotations

import argparse

from framedoctor.application.apply import ApplyServices, apply_tweaks, recorded_changes, verify_latest
from framedoctor.application.scan import ScanReport, scan_game
from framedoctor.domain.profiles import PROFILES, GameProfile
from framedoctor.domain.profiles.model import BY_HAND, PROFILE, CompareStatus
from framedoctor.domain.system import SystemFacts
from framedoctor.domain.tweaks import HandEditError, Tweak, build_tweaks, hand_change
from framedoctor.presentation.commands import home_dir

GAME_HELP = "game id: apex, thefinals, robrun, or any id the 'games' command lists"


def _services(args: argparse.Namespace) -> ApplyServices:
    """Every change is logged under the home folder's data/ before the file is written."""
    from framedoctor.infrastructure.change_log import FileChangeLog
    from framedoctor.infrastructure.formats.editing import SettingsEditor
    from framedoctor.infrastructure.prefs_store import SettingsStores
    from framedoctor.infrastructure.processes import RunningProcessNames
    from framedoctor.infrastructure.session_store import SystemClock
    from framedoctor.infrastructure.write_guard import CfaWriteGuard

    home = home_dir(args)
    return ApplyServices(
        files=SettingsStores(),
        editor=SettingsEditor(),
        changes=FileChangeLog(home / "data"),
        processes=RunningProcessNames(),
        guard=CfaWriteGuard(),
        clock=SystemClock(),
    )


def _profile(args: argparse.Namespace, services: ApplyServices) -> GameProfile:
    """The game's profile with the files its change records name: a change stays reachable after the game
    stopped listing that file or was uninstalled."""
    from framedoctor.presentation.games import restore_profile

    game_id = args.game.lower()
    records = [] if game_id in PROFILES else services.changes.records(game_id)
    return restore_profile(game_id, records)


def apply(args: argparse.Namespace) -> int:
    from framedoctor.presentation.commands import _SystemFacts, machine_text, tuned_for_this_pc
    from framedoctor.presentation.games import settings_reader

    profile, hardware = tuned_for_this_pc(args)
    print(f"Mode: {args.mode}; {machine_text(hardware)}")
    report = scan_game(profile, settings_reader(profile.game_id), _SystemFacts())
    profile = report.profile  # with the effects a game's own files suggest by their names
    tweaks = build_tweaks(profile, report.comparisons, only=set(args.only) if args.only else None)
    if not tweaks:
        if report.comparisons and all(c.status is CompareStatus.MATCHES for c in report.comparisons):
            print("Nothing to apply: the settings FrameDoctor may change already match the profile.")
        else:
            print("Nothing to apply: no change FrameDoctor can write (the scan command shows why).")
        return 0
    print(f"{profile.name}: planned changes")
    if not report.game.executables:  # 'games' lists it as not installed; its old settings files are still read
        print("  The game was not found installed on this PC: these files may be left from an earlier install "
              "(the scan notes say where it was looked for).")
    _print_plan(profile, tweaks)
    services = _services(args)
    print("  The old and new value of each change are logged; no copy of any file is kept.")
    if not args.yes:
        print("\nNothing was written. Run again with --yes to apply.")
        return 0
    result = apply_tweaks(profile, tweaks, services)
    for record in result.records:
        print(f"\nApplied to {record.file_id}")
        print(f"  original sha256 {record.original_sha256}")
        print(f"  applied  sha256 {record.applied_sha256}")
    from framedoctor.presentation.terminal import command

    print("\nNext: start the game, check the setting in its menu, close it, then run:"
          f"  {command('verify ' + profile.game_id)}")
    return 0


def _print_plan(profile: GameProfile, tweaks: list[Tweak]) -> None:
    from framedoctor.presentation.terminal import for_line

    origins = {(r.file, r.key.lower()): r.origin for r in profile.recommendations}
    labels = {f.file_id: f.description for f in profile.files}
    from_files = False
    for t in tweaks:
        was = f"{t.expected} (not in the file; added)" if t.added else for_line(t.expected)
        origin = origins.get((t.file_id, t.key.lower()), PROFILE)
        print(f"  {t.file_id}  {for_line(t.key)}: {was} -> {t.value}   ({for_line(t.menu_label)})")
        if origin != PROFILE:
            from_files = True
            by_hand = " (set by hand)" if origin == BY_HAND else ""
            print(f"      in {for_line(labels.get(t.file_id, t.file_id))}{by_hand}")
    print()
    print("  Anti-cheat: " + profile.anti_cheat + ".")
    if from_files:
        print("  Only settings already in the file change, to true/false or a number, with the game and its")
        print("  launcher closed. What the game makes of the values was not checked.")
    else:
        print("  Only values the in-game menu can produce are written, in files the game writes itself, with the")
        print("  game and its launcher closed.")


class _NoSystemFacts:
    """For commands that only read the game's files: no system check is made."""

    def read(self, game_executables):  # type: ignore[no-untyped-def]
        return SystemFacts()


def _files_report(args: argparse.Namespace) -> ScanReport:
    from framedoctor.presentation.commands import tuned_for_this_pc
    from framedoctor.presentation.games import settings_reader

    profile, _ = tuned_for_this_pc(args)
    return scan_game(profile, settings_reader(profile.game_id), _NoSystemFacts())


def settings(args: argparse.Namespace) -> int:
    """Every setting of the game's files that were read, what it holds, and whether it may be changed by hand."""
    import json

    from framedoctor.presentation import gui_model
    from framedoctor.presentation.i18n import EN
    from framedoctor.presentation.terminal import command, for_line

    report = _files_report(args)
    rows, total = gui_model.all_rows(report, EN, args.filter or "")
    if args.json:
        # ASCII only: every character outside it is a JSON escape, so the terminal filter cannot break the JSON.
        print(json.dumps([{"file": r.file_id, "key": gui_model.display_key(r.key), "value": r.current,
                           "editable": r.editable, "status": r.status,
                           # The window's "double-click" hint means nothing here; a read-only row keeps its reason.
                           "note": "" if r.editable else r.note} for r in rows],
                         ensure_ascii=True, indent=1))
        return 0
    if not rows:
        print("No settings were read for this game" + (" that match the filter." if args.filter else "."))
        return 0
    labels = {f.file_id: f.description for f in report.profile.files}
    shown_file = None
    for r in rows:
        if r.file_id != shown_file:
            shown_file = r.file_id
            print(f"\n{r.file_id}  {for_line(labels.get(r.file_id or '', ''))}")
        mark = "can change" if r.editable else r.note
        print(f"  {r.label:<48} {r.current:>12}  {mark}")
    if total > len(rows):
        print(f"\nShowing the first {len(rows)} of {total}; narrow the list with --filter.")
    if any(r.editable for r in rows):
        print(f"\nChange one with: {command('set ' + report.profile.game_id)} <file id> <setting> <value>")
    else:  # every row says why it is not changed by hand
        print("\nNone of these settings is changed by hand; the last column says why.")
    return 0


def set_value(args: argparse.Namespace) -> int:
    """Change one setting of a game without a profile of its own to a value typed by hand."""
    from framedoctor.presentation.i18n import EN, tr
    from framedoctor.presentation.terminal import for_line

    report = _files_report(args)
    found = next((f for f in report.game.files if f.file_id == args.file_id.lower()), None)
    if found is None or found.values is None:
        print(f"{for_line(args.file_id)} is not a settings file read for this game; the 'settings' command lists them.")
        return 2
    key = next((k for k in found.values if k.lower() == args.key.lower()), None)
    if key is None and not args.key.startswith("/"):
        key = next((k for k in found.values if k.lower() == "/" + args.key.lower()), None)
    if key is None:
        print(f"{for_line(args.key)} is not in that file; the 'settings' command lists its settings.")
        return 2
    try:
        profile, tweak = hand_change(report.profile, found.file_id, key, found.values[key], args.value,
                                     found.repeated, found.floats)
    except HandEditError as refused:
        print(f"Not changed: {tr(f'edit.why.{refused.reason}', EN)}")
        return 2
    print(f"{profile.name}: planned change")
    _print_plan(profile, [tweak])
    print("  The old and new value are logged; no copy of the file is kept. To undo it, set the old value back.")
    if not args.yes:
        print("\nNothing was written. Run again with --yes to apply.")
        return 0
    result = apply_tweaks(profile, [tweak], _services(args))
    for record in result.records:
        print(f"\nApplied to {record.file_id}")
    from framedoctor.presentation.terminal import command

    print(f"\nNext: start the game, check it, close it, then run:  {command('verify ' + profile.game_id)}")
    return 0


def verify(args: argparse.Namespace) -> int:
    from framedoctor.presentation.terminal import for_line

    services = _services(args)
    result = verify_latest(_profile(args, services), services)
    for c in result.checks:
        now = "not in the file" if c.current is None else for_line(c.current)
        print(f"  {for_line(c.file_id):<12} {for_line(c.key)}: applied {for_line(c.applied)}, now {now}  "
              f"-> {c.status}")
    if result.file_changed_since_apply:
        print("  The file was rewritten after the change (normal when the game saves its settings).")
    return 0 if all(c.status == "kept" for c in result.checks) else 1


def changes(args: argparse.Namespace) -> int:
    from framedoctor.presentation.terminal import for_line

    services = _services(args)
    records = services.changes.records(_profile(args, services).game_id)
    if not records:
        print("No changes recorded.")
    for r in records:
        for t in r.tweaks:
            print(f"  {for_line(r.created_at)}  {for_line(r.state)}  {for_line(r.file_id)}  {for_line(t.key)}: "
                  f"{for_line(t.expected)} -> {for_line(t.value)}")
    return 0


def lost_changes_note(args: argparse.Namespace, profile: GameProfile) -> str | None:
    """The line `scan` prints when the game put back values FrameDoctor applied; None when it did not (or
    nothing is recorded, or the log cannot be read: a scan never fails on this)."""
    from framedoctor.presentation.terminal import for_line

    try:
        services = _services(args)
        result = recorded_changes(_profile(args, services), services)
    except Exception:  # noqa: BLE001 - an alert on top of a scan must never stop it
        return None
    if result is None:
        return None
    lost = sum(1 for c in result.checks if c.status in {"reverted", "missing"})
    if not lost:
        return None
    return (f"Note: {lost} of the changes FrameDoctor applied to {for_line(profile.name)} are back to their old "
            "values (often after a game update); apply again to set them.")


def add_mode(parser: argparse.ArgumentParser) -> None:
    from framedoctor.domain.profiles import MODE_IDS

    parser.add_argument("--mode", choices=MODE_IDS, default="performance",
                        help="performance (default), balanced or quality; tuned for this PC's GPU and display")


def register(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("apply", help="apply the proposed settings changes (needs --yes to write)")
    p.add_argument("game", help=GAME_HELP)
    add_mode(p)
    p.add_argument("--only", nargs="+", metavar="KEY", help="apply only these setting keys")
    p.add_argument("--yes", action="store_true", help="write the changes")
    p.set_defaults(handler=apply)
    p = sub.add_parser("settings", help="list every setting in a game's own files and whether it can be changed")
    p.add_argument("game", help=GAME_HELP)
    p.add_argument("--filter", help="only settings whose name contains this text")
    p.add_argument("--json", action="store_true", help="print the list as JSON")
    p.set_defaults(handler=settings, mode="performance")
    p = sub.add_parser("set", help="change one setting of a game without a profile (needs --yes to write)")
    p.add_argument("game", help=GAME_HELP)
    p.add_argument("file_id", help="the file's id, as the 'settings' command lists it (found-...)")
    p.add_argument("key", help="the setting's name, as the 'settings' command lists it")
    p.add_argument("value", help="the new value: true/false for a true/false setting, a number for a number")
    p.add_argument("--yes", action="store_true", help="write the change")
    p.set_defaults(handler=set_value, mode="performance")
    p = sub.add_parser("verify", help="check that applied changes survived a game launch")
    p.add_argument("game", help=GAME_HELP)
    p.set_defaults(handler=verify)
    p = sub.add_parser("changes", help="list the changes FrameDoctor recorded for a game, newest first")
    p.add_argument("game", help=GAME_HELP)
    p.set_defaults(handler=changes)

"""Terminal and JSON views of a read-only scan."""

from __future__ import annotations

from typing import Any

from framedoctor.application.scan import ScanReport
from framedoctor.domain.profiles import PROFILES, CompareStatus
from framedoctor.domain.profiles.model import kept_as_chosen

STATUS_MARK = {
    CompareStatus.MATCHES: "ok",
    CompareStatus.DIFFERS: "CHANGE",
    CompareStatus.MISSING: "missing",
    CompareStatus.FILE_NOT_FOUND: "no file",
    CompareStatus.UNEXPECTED_VALUE: "odd value",
}


def render_scan(report: ScanReport) -> str:
    lines = [f"{report.profile.name} - read-only scan (nothing was changed)", ""]
    if report.profile.game_id not in PROFILES and report.profile.warning_en:
        lines += [report.profile.warning_en, ""]  # what is done for a game FrameDoctor does not know by name
    if report.game.files or report.game.running:
        lines.append("Settings files:" if report.game.files else "Settings files: none")
    for f in report.game.files:
        if not f.exists:
            state = "not found"
        elif f.error:
            state = f"error: {f.error}"
        else:
            ro = ", read-only" if f.read_only else ""
            when = f.modified.strftime("%Y-%m-%d %H:%M") if f.modified else "?"
            state = f"{len(f.values or {})} values, modified {when}{ro}"
        lines.append(f"  {f.file_id:<15} {f.label}")
        lines.append(f"  {'':<15} {state}")
    for f in report.game.files:
        if f.file_id == "launch_options" and f.values is not None:
            text = " ".join(k if not v else f"{k} {v}" for k, v in f.values.items()) or "(empty)"
            lines.append(f"  launch options: {text}")
    if report.game.running:
        lines.append(f"  running now: {', '.join(report.game.running)} (fine for reading; writes need them closed)")
    if report.comparisons:
        lines += ["", *_table(report)]
    lines.append("")
    if report.proposed:
        lines.append(f"Proposed changes (not applied): {len(report.proposed)}")
        for c in report.proposed:
            lines.append(f"  {c.recommendation.key}: {c.current} -> {c.recommendation.recommended}"
                         f"  ({c.recommendation.menu_label})")
    elif not report.profile.files:
        lines.append("Proposed changes: none; FrameDoctor has no settings it can change for this game.")
    elif report.comparisons and all(c.status is CompareStatus.FILE_NOT_FOUND for c in report.comparisons):
        lines.append("Proposed changes: none; the settings file was not found (see the notes).")
    elif any(c.status is CompareStatus.FILE_NOT_FOUND for c in report.comparisons):
        lines.append("Proposed changes: none in the files that were read; some settings files were not found "
                     "(see the notes).")
    elif not report.comparisons and report.profile.catalog_mode is not None:
        if report.profile.hand_edits_refused is None and any(f.writable for f in report.profile.files):
            lines.append("Proposed changes: none; no setting of the game was recognised by name. The "
                         "'settings' command lists them all, and 'set' changes one by hand.")
        else:  # read only, or an anti-cheat game whose values are never typed by hand
            lines.append("Proposed changes: none; no setting of the game was recognised by name, and they "
                         "are not changed by hand. The 'settings' command lists them and says why.")
    elif report.comparisons and all(c.status is CompareStatus.MATCHES for c in report.comparisons):
        lines.append("Proposed changes: none; the menu-producible settings already match the profile."
                     + (" Lighter values you chose, such as a resolution scale under 100%, are left as they are."
                        if any(kept_as_chosen(c) for c in report.comparisons) else ""))
    elif report.comparisons:
        lines.append("Proposed changes: none that FrameDoctor can write; the settings above say why.")
    else:
        lines.append("Proposed changes: none; FrameDoctor knows no setting of this game it can change.")
    lines += ["", "System checks:"]
    for check in report.checks:
        lines.append(f"  [{check.status.value:<7}] {check.check_id:<22} {check.summary}")
    if report.game.notes:
        lines += ["", "Notes:"] + [f"  - {n}" for n in report.game.notes]
    return "\n".join(lines)


def _table(report: ScanReport) -> list[str]:
    """The settings table, each column as wide as its longest cell: a value such as "Enabled + boost" holds spaces,
    so one space between columns would run the label and the values together."""
    rows = []
    for c in report.comparisons:
        rec = c.recommendation
        mark = "ok (your value)" if kept_as_chosen(c) else STATUS_MARK[c.status]
        mark += "" if rec.menu_producible else " (advice)"
        rows.append((rec.menu_label, "-" if c.current is None else c.current, rec.recommended, mark))
    head = ("setting (menu)", "current", "recommended", "status")
    label, current, recommended = (max(len(row[i]) for row in (head, *rows)) for i in range(3))
    return [f"  {a:<{label}}  {b:>{current}}  {c:>{recommended}}  {d}".rstrip() for a, b, c, d in (head, *rows)]


def scan_dict(report: ScanReport) -> dict[str, Any]:
    profile = report.profile
    return {
        "schema_version": 1,
        "game": {"id": profile.game_id, "name": profile.name, "anti_cheat": profile.anti_cheat,
                 "warning_ar": profile.warning_ar},
        "files": [
            {
                "id": f.file_id,
                "path": f.label,
                "exists": f.exists,
                "size": f.size,
                "modified": f.modified.isoformat(timespec="seconds") if f.modified else None,
                "read_only": f.read_only,
                "error": f.error,
                "notes": list(f.notes),
            }
            for f in report.game.files
        ],
        "settings": [
            {
                "file": c.recommendation.file,
                "key": c.recommendation.key,
                "menu_label": c.recommendation.menu_label,
                "current": c.current,
                "recommended": c.recommendation.recommended,
                "status": c.status.value,
                "impact": [i.value for i in c.recommendation.impact],
                "reason_ar": c.recommendation.reason_ar,
                "menu_producible": c.recommendation.menu_producible,
                "mapping_verified": c.recommendation.mapping_verified,
            }
            for c in report.comparisons
        ],
        "proposed_changes": [
            {"file": c.recommendation.file, "key": c.recommendation.key, "from": c.current,
             "to": c.recommendation.recommended, "menu_label": c.recommendation.menu_label}
            for c in report.proposed
        ],
        "system_checks": [
            {"id": c.check_id, "status": c.status.value, "summary": c.summary, "advice_ar": c.advice_ar}
            for c in report.checks
        ],
        "running": list(report.game.running),
        "notes": list(report.game.notes),
    }

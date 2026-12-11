"""The choices kept in the home folder: language and mode.

The window and the command line read the same file, so a choice made in one holds for the other.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from framedoctor.domain.profiles import DEFAULT_MODE, Mode
from framedoctor.presentation.i18n import LANGUAGES, default_language

PREFERENCES = "preferences.json"
LOCK = "preferences.lock"
MAX_PREFERENCES_BYTES = 64 * 1024  # read for the choices
MAX_SAVED_BYTES = 1024 * 1024  # a file up to this size is read again for its other keys when a choice is saved


@dataclass(slots=True)
class Preferences:
    language: str
    mode: Mode
    # The choices as they were read, so a save writes only what this window changed since.
    loaded: dict[str, object] | None = field(default=None, compare=False, repr=False)

    @classmethod
    def load(cls, home: Path | None) -> Preferences:
        """Saved choices, or the defaults; a missing or damaged file is never an error."""
        language, mode = default_language(), DEFAULT_MODE
        if home is None:
            return cls(language, mode)
        try:
            path = home / PREFERENCES
            if path.stat().st_size <= MAX_PREFERENCES_BYTES:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                saved_language = data.get("language") if isinstance(data, dict) else None
                saved_mode = data.get("mode") if isinstance(data, dict) else None
                # Strings only: a list or object would raise TypeError in a set lookup.
                if isinstance(saved_language, str) and saved_language in LANGUAGES:
                    language = saved_language
                if isinstance(saved_mode, str) and saved_mode in {m.value for m in Mode}:
                    mode = Mode(saved_mode)
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        return cls(language, mode, loaded={"language": language, "mode": mode.value})

    def _values(self) -> dict[str, object]:
        return {"language": self.language, "mode": self.mode.value}

    def save(self, home: Path | None, *changed: str) -> bool:
        """Write the ``changed`` choices ("language", "mode"; when none is named, those that differ from what
        was read) into the file as it is now: another window's choice of another setting, and keys this version
        does not know, are kept. The "keep_backups" key of earlier versions is dropped. False when the file could
        not be written."""
        if home is None:
            return True  # a window without a home keeps its choices for itself
        values = self._values()
        changed = changed or tuple(name for name, value in values.items()
                                   if self.loaded is None or self.loaded.get(name) != value)
        if not changed:
            return True
        from framedoctor.application.errors import FrameDoctorError
        from framedoctor.infrastructure.atomic_file import write_text_atomic
        from framedoctor.infrastructure.file_lock import exclusive

        path = home / PREFERENCES
        try:
            with exclusive(home / LOCK, "the preferences"):  # another window may be saving at this moment
                try:
                    if path.stat().st_size > MAX_SAVED_BYTES:
                        return False  # not a file of ours: its keys are not ours to drop
                    current = json.loads(path.read_text(encoding="utf-8-sig"))
                except FileNotFoundError:
                    current = {}
                except (ValueError, RecursionError):
                    current = {}  # damaged: replaced by the choices
                data = current if isinstance(current, dict) else {}
                data.pop("keep_backups", None)  # backups no longer exist; the old choice means nothing
                data.update({name: values[name] for name in changed})
                write_text_atomic(path, json.dumps(data, ensure_ascii=False))
        except (OSError, FrameDoctorError):
            return False  # a choice that cannot be remembered still applies to this window
        self.loaded = dict(values)
        return True


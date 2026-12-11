# Contributing

Bug reports, measurements and new game profiles are welcome.

## Ground rules

- FrameDoctor edits user settings files only. Never game executables,
  packages, shader caches or anything an anti-cheat checks.
- Never inject into, hook or attach to a game process. Frame capture goes
  through PresentMon (ETW) only.
- Never write while the game or its launcher runs.
- A profile writes only values the game's own menu writes. A value that only
  a config edit can produce is advice, never a write.
- Never lower the render resolution below native; upscaling (DLSS, FSR,
  in-game render scale above native) is the player's choice.
- No claim of a gain without a before/after capture.

## Adding a game

1. **Find the file.** Locate the settings file on a real install and read it
   read-only. Note its format (JSON, INI, cfg, KeyValues) and its quirks
   (trailing bytes, BOM, line endings, keys the game leaves out).
2. **Map values to the menu.** Change one option in the game's menu, save,
   and compare the file before and after. Record which value each menu choice
   writes. Values the game leaves out of the file while they are off or zero
   are declared with `Recommendation.absent`.
3. **Write the profile** in `src/framedoctor/domain/profiles/<game>.py`: a
   `recommendations(mode, hardware)` function and a `GameProfile` constant,
   with Arabic and English reasons for every row. Register both in
   `domain/profiles/__init__.py`.
4. **Write the reader** in `src/framedoctor/infrastructure/games/<game>.py`
   (where the file lives, the install folder, running processes), register it
   in `presentation/games.py`, and add the Steam app id to
   `infrastructure/games/installed.py`.
5. **Test** with synthetic files under `tests/`: scan, apply (only the new
   values change and the change log holds the record), verify, damaged files,
   links, and every mode. Then run the
   write path once against a copy of a real file.

The code follows a layered layout: `domain` (pure rules, no I/O) <-
`application` (use cases) <- `infrastructure` (files, Windows, tools) <-
`presentation` (command line and window). `tests/test_architecture.py`
enforces it.

## Development

```powershell
uv sync
uv run pytest
```

Text files use LF line endings and UTF-8 without a BOM.

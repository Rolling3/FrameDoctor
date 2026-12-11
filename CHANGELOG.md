# Changelog

## Beta

- **Unity games' registry settings.** A Unity game that keeps its settings
  in the Windows registry is listed as *(settings from the registry)*: its own
  key (`HKEY_CURRENT_USER\Software\<company>\<product>`, named by the game's
  `app.info`) is read, and its on/off and number values can be changed by
  hand or by name with the same checks and change log as a file. Only values
  already in that key change, each keeping its type; the game, its launcher
  and the Unity editor must be closed. A key two games name, a key not named
  after the game, or a game with an anti-cheat, is read only; settings named
  after an account id are left out.
- Notes about reading a game's settings are shown in Arabic in the Arabic
  window, and the note that nothing can be changed is left to the summary.
- **Settings of any game.** For a game without a profile of its own,
  FrameDoctor now looks for the game's settings files in Saved Games,
  Documents, AppData Local, LocalLow and Roaming (a folder named after the
  game, up to two folders down) and reads the ones whose name says settings
  and whose text is an ini, console cfg or flat JSON file. The game is listed
  as *(settings from its files)*.
- **All settings** in the window lists every setting of those files, with a
  filter. Double-click one, or press **Change value**, to set an on/off or
  number value by hand: the same confirmation, closed-game check and change
  log as every other change. The new `settings <game>` and
  `set <game> <file> <setting> <value> [--yes]` commands do the same on the
  command line.
- Motion blur, depth of field, film grain, chromatic aberration, vignette,
  lens flares and V-Sync are suggested off when a setting's name says exactly
  that (only V-Sync in *Quality*). Unreal games get these on top of their
  engine settings, from their other settings files.
- Never written: files in the install folder, files of a game with an
  anti-cheat (EasyAntiCheat, BattlEye, Vanguard, XIGNCODE3, GameGuard and
  others: a folder or program up to four folders down in the install folder)
  or whose install folder cannot be read in full, files kept per account or
  player (an account id in a
  folder or file name, masked when shown), a file found in two places, values
  that look like an id or a secret, a name the file holds twice, and any file
  of a game whose own program is not known. An Unreal game with an anti-cheat
  keeps its engine menu changes but takes nothing by hand or by name.
- A number typed by hand keeps the old value's form: a whole number stays
  whole, a minus sign is taken only where there was one, and a decimal keeps
  its places. It may have at most eight digits before the point.
- Hints name the command as you type it: `framedoctor-cli` in the zip,
  `uv run framedoctor` from source. `settings` offers `set` only when a
  listed setting can be changed by hand, and its JSON leaves out the
  window's double-click hint.
- A resolution scale under 100% that you chose shows as *OK (your lighter
  value)* rather than a plain OK next to a different recommended value.
- Scan tables keep their columns apart when a value holds spaces, and leave
  out empty blocks; long game names end in "...".
- `apply` says when the game is not installed and the files are left from an
  earlier install. `--only` takes a key in any letter case.
- Adding a game says why a file was refused (not found, not an .exe, a
  folder, a link, not on a local drive).
- `capture` checks its length before looking for PresentMon; `sample`
  checks its length and period before it starts and keeps nothing when no
  sample was taken. The comparison report shows an unchanged metric as 0.0%.
- `framedoctor-cli.exe` has its own name and description in its file
  properties, and the build no longer ships the source install's metadata.
- The summary no longer says that every setting matches when no setting was
  read: it says whether there was no settings file, the file was not found,
  nothing was recognised by name, or the files are read only. "Already
  matches" now appears only when every setting does; otherwise the window,
  `scan` and `apply` say there is no change FrameDoctor can write.
- A change log replaces backups. Each apply records the old and new value of
  every setting, the file's SHA-256 before and after, and the time, in
  `data\changes`; no copy of your files is made. *Verify after playing* reads
  that log, and the new `changes <game>` command lists it, newest first.
- Removed: *Roll back last change*, the *Keep a backup before each change*
  switch, `apply --no-backup`, and the `rollback` and `backups` commands. To
  undo a change, set the option again in the game's own menu. When a write
  fails part-way, the files already written are still put back from the bytes
  the run holds, and the message names any file that may still hold the
  change.
- The `data\backups` folder of earlier versions is no longer read or written.
  You can delete it by hand; it holds copies of your settings files and the
  Steam account id of each.
- When a game has put FrameDoctor's changes back to their old values (after an
  update, for example), the window says so above the table, and the `scan`
  command prints a note.
- **Measure performance**: with the game running, the window records 60
  seconds of play with PresentMon after a 10 second countdown and shows the
  average and 1% low frame rate next to the measurement taken before the last
  applied change (or the previous one). Results are kept per game in
  `data\measurements`. A measurement can be stopped; nothing of it is kept.
  A run that ended early is shown but never used as the "before" number. The
  window offers to download the pinned PresentMon release and shows the
  *Performance Log Users* command; it never changes the permission itself.
- **Open setting** beside a system note opens the matching Windows page (Game
  Mode, graphics settings, display, performance options for the page file,
  ransomware protection). FrameDoctor only opens the page.
- **Background apps** lists the programs using CPU or memory right now, as
  advice; it closes nothing.
- **Apply and play** for Steam games applies the changes and, only when that
  worked, starts the game through `steam://rungameid`.
- **Clear cache** (and `clear-cache [--yes]`) shows the size of FrameDoctor's
  saved scans, full measurement recordings and leftover temporary files,
  asks, and removes only those. The change log, the measurement results, the
  games you added and your preferences stay; links and junctions are never
  followed, and nothing is removed while a measurement runs.
- Process names and counters are read only from the system's process table:
  FrameDoctor no longer opens any game or other process to read its name.

Fixes:

- The change log keeps a record listed while another FrameDoctor window is
  replacing it, keeps records in the order they were made even after the
  clock was set back or the time zone changed, and refuses to write a record
  it could not read back (a note that is too long is shortened).
- A run that stops before writing leaves no change waiting; putting files
  back no longer touches a change that was already aborted or put back, and
  keeps a save another program made after a refused write. A newer write
  whose undo failed no longer hides the change still in effect from Verify.
  New bytes over the size limit are refused before the file is touched.
- Measurements: the history is kept when its file is busy for a moment, and
  a full history keeps the newest measurements by time. A stopped capture
  ends PresentMon even when waiting for it fails, and removes only the files
  it wrote.
- Clear cache leaves alone a session file that is rewritten while it runs,
  tells a second clearing that the cache is already being cleared, and
  clears files dated in the future after the clock was set back.
- Added games: an executable's short (8.3) path and its long path are one
  game; a path with an invalid character is refused with a clear message;
  games uninstalled long ago no longer fill the list of 50; a list that is
  busy for a moment stays in place. Two windows saving preferences at the
  same moment keep both choices; a preferences file with a byte order mark is
  read, and its other keys are kept when a choice is saved.
- Stores: a Steam app id is listed and started only when it fits 32 bits,
  and leading zeros give the plain id's profile; an install folder name such
  as `...` no longer points at the library folder; a store name made only of
  invisible characters falls back to the folder name; a link or junction on
  the way to a per-account settings file counts as not found; the Ubisoft
  sign-in is read quickly from a very long log line.
- Unreal games: a settings folder named after a game's install folder, store
  name or starter (rather than its project) is used only when the game's own
  log is in it. Such a folder could be another game's, and FrameDoctor would
  then have checked the wrong game before writing. A game whose folder has
  no such log now gets the system checks only.
- Two games built from one Unreal project share one settings file. A change
  to it now waits until every game using it, and that game's store, is
  closed; before, only the game being changed was checked.
- A settings folder whose name reached FrameDoctor in two letter cases
  ("LORT" and "Lort") was counted twice, and the scan reported one more
  settings file for another platform that did not exist.
- Capture: PresentMon's warning about running without administrator rights
  is kept whole in the notes, not cut after its first line. A capture that
  recorded no frames (the program drew nothing, or runs as administrator or
  under another account) now says so instead of "exited with code 0 and no
  capture file".
- Started from a PowerShell 7 window, the system checks lost the graphics
  adapters, memory, page file and ransomware-protection details: Windows
  PowerShell found PowerShell 7's modules first and could not load them. It
  now gets only the system's own module folder.
- Background apps: Windows shell programs such as Explorer are never offered
  for closing; protected names match whole program names, so an unrelated
  program that starts with a short protected word is listed; CPU use is
  measured over the time that really passed; a program at exactly the minimum
  share is listed.
- Window and commands: a new measurement is shown even when the earlier one
  has a date the clock cannot convert; a command inside Arabic text stays
  left to right on every wrapped line; the window says the changes were
  applied even when starting the game fails; `verify` prints one line per
  value; a scan is not saved inside a game folder reached through a
  junction; a change of exactly 2% counts as a clear difference; a small
  video memory is shown in MB, and a size just below a unit is not shown as
  the next unit; every invisible format character is shown as an escape; a
  settings parse error saved with a scan no longer shows the user name.

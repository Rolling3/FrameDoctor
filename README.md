# FrameDoctor

**Higher, smoother FPS in your PC games, without digging through settings menus.**

FrameDoctor looks at your games, your graphics card and your monitor, then sets
each game's graphics options for high, steady frame rates. It also measures your
FPS before and after, so you can see whether it actually helped. It always asks
before it changes anything, and every change it makes is logged.

**Speaks English and Arabic.** Switch any time from the language box at the top
of the window.

![FrameDoctor's main window](assets/screenshot-en.png)

> **Beta.** It works, but it's still new. Windows 10 and 11 (64-bit) only.

## What it does

- **Finds your games.** Steam, Epic Games, GOG, EA app, Ubisoft Connect, Riot,
  Battle.net and the Xbox app. Got a game from somewhere else? Add it yourself,
  or let FrameDoctor look for it in the usual places on your drives.
- **Shows every setting.** You see what each one is set to now, what FrameDoctor
  recommends, and why.
- **Works with any game.** No profile for your game? FrameDoctor looks for the
  game's own settings file in your Saved Games, Documents and AppData folders,
  lists every setting in it, and lets you change any on/off or number value
  yourself.
- **Three modes.** *Performance* (max FPS), *Balanced* and *Quality*. All three
  keep your native resolution and turn V-Sync off. What else changes depends on
  the game: where it can, *Balanced* and *Quality* size texture detail to your
  card's video memory, and some games get a frame cap at your monitor's refresh
  rate (Apex Legends in every mode, ROB RUN in *Quality*).
- **Applies changes safely.** More on that in [Is it safe?](#is-it-safe)
- **Measures your FPS.** It records one minute of play and gives you the
  average and 1% low FPS (how low it dips in the worst moments, so higher means
  fewer stutters), compared with your last run before the change.
- **Checks Windows too.** It looks at things like Game Mode, graphics settings,
  the page file and ransomware protection. Most notes come with an **Open
  setting** button that takes you to the right Windows page; the ones with
  nothing to open (like the *Performance Log Users* one) show the command to run
  instead. FrameDoctor never changes a Windows setting or closes a program
  itself; that's your call.
- **Checks again later.** Games like to put settings back after an update. One
  click tells you if that happened.

## Download

1. Go to the **[Releases](../../releases)** page (there's also a link on the
   right side of this page).
2. Download **`FrameDoctor-beta-windows-x64.zip`**.
3. Right-click the zip and pick **Extract All…**. Put it anywhere you like.
   There's nothing to install.
4. Open the **`FrameDoctor`** folder you just extracted and double-click
   **`FrameDoctor.exe`**.

**Seeing "Windows protected your PC"?** That's SmartScreen. It shows up because
the app isn't code-signed. Click **More info**, then **Run anyway**.

**Want to check the download first?** Every release has a `.sha256` file next to
the zip. Run this in PowerShell in the folder where you saved the zip, and make
sure the hash matches the one in that file (upper or lower case doesn't matter):

```powershell
Get-FileHash .\FrameDoctor-beta-windows-x64.zip
```

You can also confirm the zip was built by this repo's GitHub Actions, using the
[GitHub CLI](https://cli.github.com/):

```powershell
gh attestation verify FrameDoctor-beta-windows-x64.zip --repo Rolling3/FrameDoctor
```

**Getting rid of it:** delete the folder. Its logs and settings are in
`%LOCALAPPDATA%\FrameDoctor` if you want those gone too.

## How to use it

![The main window, step by step](assets/readme/steps.png)

1. **Pick your game.** The name tells you what FrameDoctor can do for it:
   - *(installed)*: the game has its own FrameDoctor profile, so you get every
     option FrameDoctor knows for it.
   - *(Unreal settings)*: an Unreal Engine game, so you get the engine's
     standard quality options.
   - *(settings from its files)*: FrameDoctor found the game's own settings
     file. You can change its values yourself (see step 4), and effects it
     recognises by name, like motion blur, get a suggestion.
   - *(settings from the registry)*: a Unity game that keeps its settings in
     the Windows registry. Same as above, in the game's own registry key.
   - *(checks only)*: FrameDoctor checks your PC for it but won't touch its
     files. Turn on **All settings** to see what it found anyway.
   - *(not installed)*: FrameDoctor has a profile for this game, but it isn't on
     your PC.

   Game missing? **Add a game…** lets you pick its `.exe` (FrameDoctor doesn't
   start it, it only looks in its folder). **Search this PC** checks the usual
   places on your drives (drive roots, Program Files, Desktop, Downloads), a few
   folders deep, for Unity, Unreal, Godot, GameMaker and Source games no store
   lists; untick the ones you don't want and add the rest. If it doesn't find
   your game, use **Add a game…**. **Refresh list** picks up a game you
   installed while the window was open, and **Remove from list** takes an added
   game off again.

2. **Pick a mode.**

   | Mode | What you get |
   |---|---|
   | Performance | The lightest settings the game's menu offers. FPS comes first. |
   | Balanced | Medium visuals wherever they cost little. |
   | Quality | High visuals, still at native resolution and with V-Sync off. |

3. **Look over the table.** Green rows are already fine and blue rows will
   change. Orange rows are left alone, for example a setting that isn't in the
   game's file yet; the Status column says why. Click a row to see why
   FrameDoctor picked that value. The orange notes under the table are about
   Windows itself: click **Open setting** next to one to jump to the right
   Windows page and decide for yourself.

4. **Change anything else yourself.** Tick **All settings** to list every
   setting in the game's files (type in **Filter** to find one), then
   double-click a setting or click **Change value**. You type the new value,
   FrameDoctor shows you exactly what will change and in which file, and
   nothing happens until you click Yes. On/off values take `true` or `false`,
   numbers take a number. If a setting can't be changed, clicking it tells you
   why (for example, it's in the game's install folder, or the game has an
   anti-cheat). When nothing is left to change, the list opens like this by
   itself.

5. **Close the game and its launcher, then click Apply changes.** You'll see
   the full list of changes, and nothing happens until you click Yes:

   ![The confirmation before anything is written](assets/readme/confirm.png)

   The button stays grey while the game or its launcher (Steam, EA app…) is
   running. That's on purpose: a running game could overwrite the file. For a
   Steam game, **Apply and play** does the same thing and then starts the game
   through Steam.

6. **Measure.** Start the game, click **Measure performance**, then switch back
   to the game and play like you normally would. After a 10-second countdown it
   records 60 seconds, then shows your average and 1% low FPS next to the run
   before your last change:

   ![A measurement result (example numbers)](assets/readme/measure.png)

   The first time you measure, the window offers to download Intel PresentMon,
   the tool that does the measuring. Your Windows account also has to be in the
   *Performance Log Users* group. The window shows you the command for that, but
   it never changes it for you. Results are kept for each game.

7. **Verify after playing.** Once you've played a bit, click **Verify after
   playing** to check that the game kept the new values. Some games put their
   settings back after an update, and this is how you find out.

8. **Language.** English or Arabic. Switch whenever you want:

   ![The same window in Arabic](assets/screenshot-ar.png)

**Changed your mind?** Change the setting back in the game's own menu.
FrameDoctor logs the old value of every change, so you can always look it up
(`framedoctor-cli changes <game>`).

**The other buttons:**

- **Background apps** lists the programs using a lot of CPU or memory right
  now. It's just a list, nothing gets closed.
- **Clear cache** deletes FrameDoctor's own saved scans, full recordings and
  leftover temp files, after showing you how much space they take and asking
  first. Your change log, results, added games and settings stay.

## Is it safe?

- **It only edits the game's own settings files.** For games with a profile,
  only with values the game's own menu could write anyway. For any other game,
  only settings already in the file, only `true`/`false` or a number (a whole
  number stays whole, and a minus sign only goes where there was one), and
  only after you confirm each change.
- **Some files are never written:** anything in the game's install folder,
  files of a game with an anti-cheat (or whose install folder can't be read
  in full to check), a file kept per account or player (an account id in its folder
  or file name), and a file that exists in two places (FrameDoctor can't tell
  which one the game reads). For an Unreal game with an anti-cheat, only the
  values its menu writes are changed, never one typed by hand. Values that
  look like an account, a device id or a password are hidden and never
  changed, and account ids are masked in the file names it shows.
- **It never writes while the game or its launcher is running,** or while any
  other installed game that uses the same settings file is running.
- **No half-written files.** Each write happens in one step and is read back
  afterwards. If another program saves the same file at that moment,
  FrameDoctor notices and keeps that save instead of overwriting it.
- **It never touches game files** like `.exe`, `.dll` or `.pak`. It never
  injects into or hooks a running game, and it opens no network port.
- **Nothing about you leaves your PC.** The only thing it downloads is
  PresentMon, from Intel's official GitHub, and only when you ask. It checks the
  file's size, SHA-256 and signature before using it.
- **Windows stays yours.** It never changes Windows settings and never closes
  programs. It shows you the right page and you decide.

If a game's settings are under Documents and *Controlled Folder Access*
(ransomware protection) is on, FrameDoctor only writes there after you've added
it to the allowed apps yourself.

**About anti-cheat:** none of the publishers of the games below have said
whether editing settings files is allowed or not. FrameDoctor only writes what
the game's own menu can write, but you use it at your own risk.

## Supported games

You can pick any installed game. How much FrameDoctor can do depends on how well
it knows the game.

**Games with their own profile** get every option FrameDoctor has tested:

| Game | Settings file | Good to know |
|---|---|---|
| ROB RUN | `%USERPROFILE%\AppData\LocalLow\Kefir\ROB RUN\settings\settings_steam_4262460_<id>.dat` | One file per Steam account; it uses the account Steam last signed in with. Steam Cloud syncs this file, so if Steam asks after an apply, keep the local files. |
| THE FINALS | `%LOCALAPPDATA%\Discovery\Saved\Config\WindowsClient\GameUserSettings.ini` | Upscaling (DLSS, FSR) is left to you. |
| Apex Legends | `Saved Games\Respawn\Apex\local\videoconfig.txt` and `settings.cfg` | Steam launch options are shown as tips, never written. |
| Call of Duty (HQ, Black Ops 7 build) | `%LOCALAPPDATA%\Activision\Call of Duty\players\s.1.0.cod26.txt` | Only values the file itself lists for each setting. Render resolution, upscaling, ray tracing and the video memory scale are left to you. |
| VALORANT | `%LOCALAPPDATA%\VALORANT\Saved\Config\<account>\...` | Shadows, distortion, vignette and V-Sync, in the files of the account that signed in last. Riot may put a value back from its servers. |
| Rainbow Six Siege | `Documents\My Games\Rainbow Six - Siege\<profile>\GameSettings.ini` | V-Sync and Reflex, in the file of the profile signed in to Ubisoft Connect. |
| Rocket League | `Documents\My Games\Rocket League\TAGame\Config\TASystemSettings.ini` | The Advanced Video effects and V-Sync. |

**Other Unreal Engine games** that keep a `GameUserSettings.ini` under
`%LOCALAPPDATA%\<project>\Saved\Config\` get the engine's standard quality levels
(view distance, shadows, effects and the other `sg.*` groups) set by mode, plus
V-Sync off. Only keys already in the file get changed. A resolution scale below
100% counts as your upscaling choice and is left alone (except in *Quality*); one
above 100% goes back to native. If a game keeps its settings under its install
folder's or store's name instead of its project name, FrameDoctor only touches
it when the game's own log (`Saved\Logs\<project>.log`) is in that folder. That
way it never changes another game's settings by mistake.

**Every other game:** FrameDoctor looks for a folder with the game's name in
`Saved Games`, `Documents` (and `Documents\My Games`), `%LOCALAPPDATA%`,
`AppData\LocalLow` and `%APPDATA%`, up to two folders deep, and reads the files
in it whose name says settings (`settings`, `config`, `options`, `video`…) and
whose text looks like an `.ini`, a console `.cfg` or a flat `.json` file. You
see every setting it holds and can change any `true`/`false` or number value
yourself. Motion blur, depth of field, film grain, chromatic aberration,
vignette, lens flares (and V-Sync) get a suggestion when the setting's name says
exactly that; FrameDoctor can't check what the game does with the value, so look
at the game's menu after the first start. A game also needs its own `.exe`
known, so FrameDoctor can tell that it's closed.

**Unity games** that keep their settings in the Windows registry: the game's
`<Game>_Data\app.info` names its key, `HKEY_CURRENT_USER\Software\<company>\<product>`.
FrameDoctor reads that key and changes only `true`/`false` and number values
already in it, with the same closed-game check (the Unity editor counts too),
confirmation and change log as a file. It writes nothing else in the registry:
no other key, no new value, no value of another type. A key shown for two
games, a key not named after the game (its name, folder or program), or a
game with an anti-cheat, is read only. Settings named after an account id are
left out. The key appears after the game has run once on this PC: start it,
close it and press **Refresh list**.

Not covered yet: settings in binary files, in nested JSON, or in
`seta name value` lines; text values (a resolution like `1920x1080`, a name)
are shown but not changed. If FrameDoctor finds nothing, the game still gets
the Windows checks and FPS measuring.

## Command line

The zip also comes with `framedoctor-cli.exe` (from source: `uv run framedoctor`).

```powershell
framedoctor-cli games                              # every installed game, its id and support
framedoctor-cli scan robrun --mode balanced        # read-only
framedoctor-cli scan steam-1867240                 # any id from 'games'
framedoctor-cli add-game "D:\Games\Indie\Indie.exe" # a game no store lists
framedoctor-cli search-games                       # games outside the stores (read-only)
framedoctor-cli apply robrun --mode balanced       # shows the plan, writes nothing
framedoctor-cli apply robrun --mode balanced --yes # writes and records the change
framedoctor-cli settings steam-782330 --filter blur # every setting in a game's own files
framedoctor-cli set steam-782330 found-cfg-0123456789 r_fov 100        # shows the change
framedoctor-cli set steam-782330 found-cfg-0123456789 r_fov 100 --yes  # writes it
framedoctor-cli verify robrun
framedoctor-cli changes robrun                     # the change log, newest first
framedoctor-cli tools install-presentmon           # for frame-time capture
framedoctor-cli capture --game robrun --seconds 60
framedoctor-cli report <session folders> --before <session folders>
framedoctor-cli clear-cache                        # lists what it would remove
framedoctor-cli clear-cache --yes                  # removes it
```

The `capture` and `report` commands go deeper than the window: frame-time stats,
spikes and dips, the most likely cause of each, and an HTML before/after report.

Frame-time capture needs your account in the *Performance Log Users* group (or
an admin shell). `framedoctor-cli tools status` prints the command that adds
you. `tools install-presentmon` downloads the pinned PresentMon release from
Intel's GitHub and checks its size, SHA-256 and signature.

## Where your data lives

The change log, measurements, scans, recordings, the games you added and your
window settings all live in `%LOCALAPPDATA%\FrameDoctor`. To use another
folder, set `FRAMEDOCTOR_HOME`. If the folder you start FrameDoctor from already
has one of its folders in it (`data\changes`, `data\sessions`, `data\scans` or
`tools\presentmon`), that folder is used instead.
On the command line, `--home` picks the folder too (the window ignores it).
Nothing gets sent anywhere. Printed output,
scans and reports never show your Windows user name or Steam account ID. The
change records do keep the Steam account ID of the file they belong to, so
*Verify* checks the right account's file. Keep the `data\changes` folder to
yourself.

## Building from source

You'll need Windows 10 or 11 and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync
uv run pytest
uv run framedoctor gui
uv run pyinstaller packaging/framedoctor.spec --noconfirm --clean
```

The build ends up in `dist\FrameDoctor\`. Want to add a game? See
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). FrameDoctor is an independent project and isn't
affiliated with or endorsed by the makers of any game it supports. Game names
are trademarks of their owners.

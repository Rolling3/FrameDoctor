# Security

FrameDoctor writes to game settings files (and, for a Unity game, the values
of the game's own registry key below `HKEY_CURRENT_USER\Software`) and runs a
downloaded program (PresentMon), so its safety rules matter: writes only with
the game closed and only of values the game's menu writes, a change log record
for every write,
PresentMon verified by size, SHA-256 and signature and run from a private
copy, and no user name or Steam account id in printed output, scans or
reports. Change records keep the Steam account id of the file they belong to
and stay in the local data folder. FrameDoctor opens Windows settings pages
and asks Steam to start a game only when you press the button, and never
changes a Windows setting or a permission itself.

## Reporting a problem

Please report a vulnerability privately, not in a public issue: use GitHub's
**Security > Report a vulnerability** form on this repository when it is
available, or open an issue that only asks for a private contact, without any
details. Include the version, what you did, and what happened. You will get an
answer within a few days.

## Supported versions

Only the latest release receives fixes.

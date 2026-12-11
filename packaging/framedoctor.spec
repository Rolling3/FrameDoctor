# PyInstaller build: one folder, dist\FrameDoctor\, with the settings window
# (FrameDoctor.exe, no console) and the command line (framedoctor-cli.exe) sharing
# one copy of Python and the libraries. A folder build starts faster than a
# single-file build and is not unpacked to a temporary folder on every start.
#
#     uv run pyinstaller packaging/framedoctor.spec --noconfirm --clean

from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH is defined by PyInstaller
ICON = str(ROOT / "assets" / "FrameDoctor.ico")
VERSION_INFO = str(ROOT / "packaging" / "version_info.txt")  # each program its own name in its file properties
VERSION_INFO_CLI = str(ROOT / "packaging" / "version_info_cli.txt")
# No package metadata: --version reads framedoctor.__version__, and the metadata of a source install would
# carry the path of the checkout it was built from.
datas = [(ICON, ".")]
excludes = ["hypothesis", "pytest", "pip_audit", "PyInstaller"]


def analysis(script: str) -> Analysis:  # noqa: F821
    return Analysis(  # noqa: F821
        [str(ROOT / "packaging" / script)],
        pathex=[str(ROOT / "src")],
        datas=datas,
        excludes=excludes,
        noarchive=False,
    )


gui = analysis("gui_entry.py")
cli = analysis("cli_entry.py")

gui_exe = EXE(  # noqa: F821
    PYZ(gui.pure),  # noqa: F821
    gui.scripts,
    exclude_binaries=True,
    name="FrameDoctor",
    console=False,
    icon=ICON,
    version=VERSION_INFO,
    upx=False,
)
cli_exe = EXE(  # noqa: F821
    PYZ(cli.pure),  # noqa: F821
    cli.scripts,
    exclude_binaries=True,
    name="framedoctor-cli",
    console=True,
    icon=ICON,
    version=VERSION_INFO_CLI,
    upx=False,
)
COLLECT(  # noqa: F821
    gui_exe, gui.binaries, gui.datas,
    cli_exe, cli.binaries, cli.datas,
    name="FrameDoctor",
    upx=False,
)

# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for ExeInstall: builds two single-file EXEs
#   dist\ExeInstall.exe     console CLI (no Qt; small)
#   dist\ExeInstallGui.exe  windowed Qt6 front end; runs ExeInstall.exe beside it
# Build: .\build_exe.ps1   (or: pyinstaller ExeInstall.spec)

import os

block_cipher = None
SPEC_DIR = os.path.abspath(SPECPATH)

for _f in ('version_info_cli.txt', 'version_info_gui.txt'):
    if not os.path.isfile(os.path.join(SPEC_DIR, _f)):
        raise SystemExit(f'{_f} missing - run: python generate_version_info.py')

_icon = os.path.join(SPEC_DIR, 'assets', 'ExeInstall.ico')
_icon = _icon if os.path.isfile(_icon) else None

_QT_HEAVY = ['PyQt6.QtWebEngineCore', 'PyQt6.QtWebEngineWidgets', 'PyQt6.Qt3DCore',
             'PyQt6.QtQuick', 'PyQt6.QtQml', 'PyQt6.QtMultimedia', 'PyQt6.QtPdf']

# ── CLI ───────────────────────────────────────────────────────────────────────────
cli_a = Analysis(
    ['entry/ExeInstall.py'],
    pathex=['src'],
    datas=[('README.md', '.'), ('CHANGELOG.md', '.')],
    hiddenimports=[],
    # The CLI never needs Qt: keep it out so ExeInstall.exe stays a few MB.
    excludes=['tkinter', 'PyQt6', 'PySide6', 'exeinstall.gui'],
    cipher=block_cipher,
    noarchive=False,
)
cli_pyz = PYZ(cli_a.pure, cli_a.zipped_data, cipher=block_cipher)
cli_exe = EXE(
    cli_pyz, cli_a.scripts, cli_a.binaries, cli_a.zipfiles, cli_a.datas, [],
    name='ExeInstall',
    console=True,
    upx=True,
    upx_exclude=['vcruntime140.dll'],
    # Extract under %LOCALAPPDATA%, not a CWD-relative dir (ATW issue #6).
    runtime_tmpdir=r'%LOCALAPPDATA%\ExeInstall\runtime',
    icon=_icon,
    version='version_info_cli.txt',
)

# ── GUI ───────────────────────────────────────────────────────────────────────────
gui_a = Analysis(
    ['entry/ExeInstallGui.py'],
    pathex=['src'],
    datas=[('README.md', '.'), ('CHANGELOG.md', '.')],
    hiddenimports=['exeinstall.cli'],   # used by the --cli fallback
    excludes=['tkinter', 'PySide6'] + _QT_HEAVY,
    cipher=block_cipher,
    noarchive=False,
)
gui_pyz = PYZ(gui_a.pure, gui_a.zipped_data, cipher=block_cipher)
gui_exe = EXE(
    gui_pyz, gui_a.scripts, gui_a.binaries, gui_a.zipfiles, gui_a.datas, [],
    name='ExeInstallGui',
    console=False,
    upx=True,
    upx_exclude=['vcruntime140.dll', 'Qt6Core.dll', 'Qt6Gui.dll', 'Qt6Widgets.dll'],
    runtime_tmpdir=r'%LOCALAPPDATA%\ExeInstall\runtime',
    icon=_icon,
    version='version_info_gui.txt',
)

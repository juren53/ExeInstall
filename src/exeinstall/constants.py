"""
ExeInstall - Constants and version info.

Version bump checklist (ATW/VTW pattern): APP_VERSION + APP_TIMESTAMP here,
README.md ("Current version"), CHANGELOG.md (new "## ExeInstall [X.Y.Z] -
YYYY-MM-DD HHMM CST" header). pyproject.toml and the EXE version resources
read APP_VERSION from this file, so they need no edit.
"""

APP_NAME = "ExeInstall"
APP_VERSION = "0.1.2a"
APP_TIMESTAMP = "2026-11-27 18:18"
APP_ORGANIZATION = "SynchroSoft"
APP_DESCRIPTION = "Install standalone executables into a directory on PATH"

#: File names of the compiled executables (build_exe.ps1 / ExeInstall.spec).
CLI_EXE_NAME = "ExeInstall.exe"
GUI_EXE_NAME = "ExeInstallGui.exe"

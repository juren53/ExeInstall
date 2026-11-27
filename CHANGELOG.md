# ExeInstall Changelog

All notable changes to the ExeInstall project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## ExeInstall [0.1.0] - 2026-11-27 1230 CST

### Added
- **Core library** (`exeinstall.core`): pick, validate and install a standalone `.exe`
  into a directory on PATH, with no prompts and typed exceptions
  (`SourceError`, `DestinationError`, `TargetExistsError`, `TargetInUseError`).
  - `find_candidate_dirs()` scans the process PATH plus the user/system registry
    PATH, and also suggests `~\.local\bin` and `~\bin` even when they don't exist yet.
    It ranks directories by: on PATH, under the home folder, already holds other
    EXEs. By default it hides system directories, package-manager or app directories
    (winget, Scoop, npm, pip `Scripts`, WindowsApps, `%LOCALAPPDATA%\Programs\*`),
    stale PATH entries and directories it can't write to.
  - `install_exe()` checks the source has an `MZ` header. It copies to a temp name
    and then swaps the file in, so a failed copy never leaves a half-written EXE. It
    says when the target is in use (running).
  - Shadowing detection: warns when a same-named EXE earlier on PATH would run instead.
  - `add_to_user_path()` appends to the HKCU PATH (keeping the registry value
    type) and broadcasts `WM_SETTINGCHANGE` so new terminals see the change.
- **CLI** (`python -m exeinstall`, `ExeInstall.exe`): interactive prompts, or fully
  scripted with `--dest/--name/--force/--yes/--add-to-path/--no-add-to-path`.
  `--list` shows candidate directories. `--json` gives machine-readable output, and
  exit code 4 means "target exists".
- **Qt6 GUI** (`ExeInstallGui.exe`, `exeinstall --gui`): a front end that runs the
  CLI in `--json` mode for every listing and install. It has a CUA-style menu bar
  and shortcuts (Ctrl+O, Ctrl+D, Ctrl+I, F5, F1, Ctrl+Q/Esc). It is a `QDialog`, so
  other Qt apps can embed it. PyQt6 is preferred, with PySide6 as a fallback.
- **Build**: `build_exe.ps1` and `ExeInstall.spec` produce `dist\ExeInstall.exe`
  (console, no Qt) and `dist\ExeInstallGui.exe` (windowed). The build passes only
  if the tests pass, both EXEs report the right `ProductVersion`, the CLI answers
  `--version` and `--list --json`, and the GUI's `--self-test` confirms it can drive
  the CLI next to it.
- Versioning follows ATW/VTW: `APP_VERSION` / `APP_TIMESTAMP` live in
  `src/exeinstall/constants.py`. `__commit_date__` is computed from the clock, and
  `generate_version_info.py` writes the EXE version resources.

### Notes
- Directory write checks skip protected system directories, because probing them
  can block under Controlled Folder Access. Whether those count as writable depends
  on whether the process is elevated.

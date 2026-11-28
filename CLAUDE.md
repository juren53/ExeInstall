# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ExeInstall installs a standalone Windows `.exe` into a directory on PATH so it can be run as a command. It ships in three forms that share one engine:

- **Library**: `import exeinstall`, implemented in `core.py`. It is stdlib-only, never prompts or prints, and reports failures by raising exceptions.
- **CLI**: `python -m exeinstall`, built as `ExeInstall.exe` (`cli.py`).
- **Qt6 GUI**: `ExeInstallGui.exe` (`gui.py`). It is a front end that **drives the CLI** in a subprocess.

GitHub: `juren53/ExeInstall` (public). Current version: v0.1.2c. The project follows the ATW/VTW conventions (`~/Projects/audio-tag-writer`, `~/Projects/video-tag-writer`).

## Development Commands

```powershell
python -m pytest                          # tests (pythonpath=src via pyproject)
$env:PYTHONPATH="src"; python -m exeinstall [--list|--gui|--cli|SOURCE ...]
pip install -e .[gui]                     # exeinstall / exeinstall-gui commands
.\build_exe.ps1 [-SkipTests]              # -> dist\ExeInstall.exe + dist\ExeInstallGui.exe
```

To check the GUI without showing a window, run `python -c "from exeinstall.gui import main; main(['--self-test','out.json'])"` with `PYTHONPATH=src`. It uses the offscreen Qt platform. Offscreen screenshots draw text as boxes because that platform has no fonts. The layout is still accurate.

## Architecture

Dependency flow: `constants` → `exeinfo` → `core` → `cli` → `gui`. `__init__` re-exports the public API and imports `gui` lazily, so the library works without Qt.

| Module | Purpose |
|---|---|
| `constants.py` | APP_VERSION, APP_TIMESTAMP, APP_ORGANIZATION, EXE names |
| `exeinfo.py` | `get_exe_info` (version resource via ctypes `version.dll`, PE link timestamp, size/mtime), `compare` (upgrade/downgrade/same version/identical/unknown) |
| `core.py` | PATH scan (process + HKCU/HKLM registry), candidate ranking/filtering, `validate_exe` (MZ), atomic `install_exe`, shadowing, `add_to_user_path` |
| `cli.py` | argparse, interactive prompts (`run_cli`, injectable `input_fn`), `--json` mode, exit codes |
| `gui.py` | `ExeInstallDialog` (QDialog, CUA menus), `CliRunner`, `--self-test` |
| `entry/*.py` | PyInstaller entry scripts |

## Critical Project Rules

### The GUI goes through the CLI
The user asked for this design. `gui.py` must **not** import or call `core`. Every listing and install goes through `CliRunner` → `<cli> --cli --json ...`. A GUI feature that needs data the CLI doesn't expose must first be added to the CLI's JSON output.

- JSON contract: `--list --json` returns `{source, source_error, source_info, target_name, existing[], existing_info[], candidates[]}`, and each candidate has `existing_info` and `comparison`. An install with `--json` returns `{ok, target, replaced, on_path, shadowed_by, messages, source_info, replaced_info, comparison}`, or `{ok: false, error, error_type, target?}`. Exit 4 adds `source_info`, `target_info` and `comparison`. Each `*_info` is `ExeInfo.to_dict()`, which includes the `version`, `summary` and `size_text` fields the GUI displays. The GUI doesn't import `exeinfo`.
- The comparison against a file being replaced must be computed **before** the overwrite. `core.install_exe` does this. Comparing afterwards always gives "identical", because the target then holds the new bytes. A test covers this.
- About the PE "Built" timestamp: reproducible builds (Go, Windows system files) store 0 or a hash there, which shows as "—". PyInstaller EXEs show the bootloader's link time, not when the app was packaged.
- Exit codes: 0 ok, 1 error, 2 usage, 3 cancelled, **4 target exists**. The GUI uses exit code 4 to show its "Replace?" prompt. Keep `gui.EXIT_EXISTS` in sync with `cli.EXIT_EXISTS`.
- `--json` implies no prompts and must print nothing to stdout except the JSON.

### Frozen-build pitfalls (learned during the 0.1.0 build)
- `ExeInstallGui.exe` finds `ExeInstall.exe` **in its own folder**. If that file is missing, it runs itself with `--cli` (`gui.main` dispatches that to the CLI). Both EXEs must ship together.
- The onefile GUI adds its `_MEI…` extraction folder to PATH. `CliRunner._child_env()` removes it and sets `PYINSTALLER_RESET_ENVIRONMENT=1`. Without that, the CLI offers the temp folder as an install target.
- `ExeInstall.exe` excludes PyQt6, PySide6 and `exeinstall.gui` (`ExeInstall.spec`). When the frozen CLI gets no arguments, it falls back to terminal prompts. Don't make the CLI depend on Qt.
- `runtime_tmpdir` is `%LOCALAPPDATA%\ExeInstall\runtime`, never CWD-relative (ATW issue #6).
- Pass **absolute paths** to any Win32 API that resolves names through the DLL search order, such as `GetFileVersionInfo` or `LoadLibrary`. PyInstaller's `SetDllDirectory()` removes the CWD from that order, so a relative path works from source but silently fails in the EXE. 0.1.2 shipped with this bug.

### Directory scanning
- **Never probe writability in system directories** (Windows, Program Files, ProgramData). Creating a temp file there blocks indefinitely on this machine. For those directories, `find_candidate_dirs` uses `_is_elevated()` instead.
- Directories hidden by default, all in `_managed_reason`: package-manager and app directories (winget, Scoop, npm, cargo, go, WindowsApps, `%LOCALAPPDATA%\Programs\*`, `%LOCALAPPDATA%\Microsoft\*`), pip `Scripts`, virtualenvs (`pyvenv.cfg` in the parent) and `site-packages`. To hide a new category, add it there and add a test.
- `~\.local\bin` and `~\bin` are always suggested, even when they don't exist yet.

### Timezone convention
All timestamps use US Central Time (CST/CDT), never UTC. This covers changelog headers, `APP_TIMESTAMP` and docs.

### Version numbering
- Releases are `v0.X.Y`; point releases are `v0.X.Ya/b`.
- To bump the version, update `src/exeinstall/constants.py` (`APP_VERSION`, `APP_TIMESTAMP`), the **Current version** line in `README.md`, the version line in this file, and add `## ExeInstall [X.Y.Z] - YYYY-MM-DD HHMM CST` to `CHANGELOG.md` (Keep a Changelog sections).
- A point-release letter maps to the 4th numeric field of the version resource (`0.1.2b` → `0.1.2.2`, in `generate_version_info.version_tuple`). `exeinfo._version_tuple` prefers a lettered version string over the numeric version, because builds before 0.1.2b wrote `0.1.2.0` for 0.1.2, 0.1.2a and 0.1.2b alike.
- `pyproject.toml` and the EXE version resources (`generate_version_info.py` → `version_info_cli.txt` / `version_info_gui.txt`, which are gitignored) read `APP_VERSION`. Don't edit them by hand.
- `__commit_date__` in `__init__.py` is computed from the clock. Never hardcode it.

## Releasing

```powershell
.\release.ps1 -DryRun     # all checks + build + notes; publishes nothing
.\release.ps1             # asks before publishing   (-Yes, -Draft, -SkipBuild, -NotesFile, -SkipCI)
```

`release.ps1` is adapted from VTW. It publishes `APP_VERSION` as `vX.Y.Z`. It stops unless:

- `gh` is logged in
- the working tree is clean and in sync with origin
- the tag and release are unused
- `CHANGELOG.md` has the version header
- the build passes (`build_exe.ps1`: tests, ProductVersion, self-tests)
- both EXEs are newer than the last commit

It only warns when the README or CLAUDE.md "Current version" lines are stale. It also requires a green CI run for the exact commit, and waits if that run is still in progress.

## CI

`.github/workflows/ci.yml` runs on every push and PR to master, and on demand. Everything runs on Windows:

- **tests**: pytest on Python 3.9 (the minimum in `pyproject.toml`), 3.12 and 3.13, a CLI smoke test (`--version`, `--list`, `--list --json`), and the GUI `--self-test` from source with `QT_QPA_PLATFORM=offscreen`.
- **build**: runs after tests pass. It runs `build_exe.ps1 -SkipTests` and uploads both EXEs plus `selftest.json` as an artifact (kept 14 days).

Keep the code Python 3.9 compatible: every module has `from __future__ import annotations`, and the code uses no `match` statements and no `X | Y` outside annotations. GitHub runners run as Administrator, so on CI `_is_elevated()` is true and system directories count as writable. They are still hidden by default.

The release notes come from `notes/release/vX.Y.Z.md` if that file exists, otherwise from the CHANGELOG section. A Download section is always added: download both EXEs into one folder, plus sizes and SHA-256. The script creates an annotated tag, pushes it, then runs `gh release create --verify-tag` with both EXEs and their `.sha256` files. To test it without publishing, use a scratch clone whose origin is a local bare repo, since `-DryRun` in the real repo stops on an existing tag.

## Git
Commit trailer: `Coding assistance by: <Model Name> <noreply@anthropic.com>` (from the user's global CLAUDE.md). In PowerShell, pass multi-line commit messages with `git commit -F <file>`, because a piped here-string to `-F -` fails.

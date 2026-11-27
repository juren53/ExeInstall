# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ExeInstall installs a standalone Windows `.exe` into a directory on PATH so it can be run as a command. It ships in three forms that share one engine:

- **Library**: `import exeinstall`, implemented in `core.py`. It is stdlib-only, never prompts or prints, and reports failures by raising exceptions.
- **CLI**: `python -m exeinstall`, built as `ExeInstall.exe` (`cli.py`).
- **Qt6 GUI**: `ExeInstallGui.exe` (`gui.py`). It is a front end that **drives the CLI** in a subprocess.

GitHub: `juren53/ExeInstall` (public). Current version: v0.1.0. The project follows the ATW/VTW conventions (`~/Projects/audio-tag-writer`, `~/Projects/video-tag-writer`).

## Development Commands

```powershell
python -m pytest                          # tests (pythonpath=src via pyproject)
$env:PYTHONPATH="src"; python -m exeinstall [--list|--gui|--cli|SOURCE ...]
pip install -e .[gui]                     # exeinstall / exeinstall-gui commands
.\build_exe.ps1 [-SkipTests]              # -> dist\ExeInstall.exe + dist\ExeInstallGui.exe
```

To check the GUI without showing a window, run `python -c "from exeinstall.gui import main; main(['--self-test','out.json'])"` with `PYTHONPATH=src`. It uses the offscreen Qt platform. Offscreen screenshots draw text as boxes because that platform has no fonts. The layout is still accurate.

## Architecture

Dependency flow: `constants` → `core` → `cli` → `gui`. `__init__` re-exports the public API and imports `gui` lazily, so the library works without Qt.

| Module | Purpose |
|---|---|
| `constants.py` | APP_VERSION, APP_TIMESTAMP, APP_ORGANIZATION, EXE names |
| `core.py` | PATH scan (process + HKCU/HKLM registry), candidate ranking/filtering, `validate_exe` (MZ), atomic `install_exe`, shadowing, `add_to_user_path` |
| `cli.py` | argparse, interactive prompts (`run_cli`, injectable `input_fn`), `--json` mode, exit codes |
| `gui.py` | `ExeInstallDialog` (QDialog, CUA menus), `CliRunner`, `--self-test` |
| `entry/*.py` | PyInstaller entry scripts |

## Critical Project Rules

### The GUI goes through the CLI
The user asked for this design. `gui.py` must **not** import or call `core`. Every listing and install goes through `CliRunner` → `<cli> --cli --json ...`. A GUI feature that needs data the CLI doesn't expose must first be added to the CLI's JSON output.

- JSON contract: `--list --json` returns `{source, source_error, target_name, existing[], candidates[]}`. An install with `--json` returns `{ok, target, replaced, on_path, shadowed_by, messages}`, or `{ok: false, error, error_type, target?}`.
- Exit codes: 0 ok, 1 error, 2 usage, 3 cancelled, **4 target exists**. The GUI uses exit code 4 to show its "Replace?" prompt. Keep `gui.EXIT_EXISTS` in sync with `cli.EXIT_EXISTS`.
- `--json` implies no prompts and must print nothing to stdout except the JSON.

### Frozen-build pitfalls (learned during the 0.1.0 build)
- `ExeInstallGui.exe` finds `ExeInstall.exe` **in its own folder**. If that file is missing, it runs itself with `--cli` (`gui.main` dispatches that to the CLI). Both EXEs must ship together.
- The onefile GUI adds its `_MEI…` extraction folder to PATH. `CliRunner._child_env()` removes it and sets `PYINSTALLER_RESET_ENVIRONMENT=1`. Without that, the CLI offers the temp folder as an install target.
- `ExeInstall.exe` excludes PyQt6, PySide6 and `exeinstall.gui` (`ExeInstall.spec`). When the frozen CLI gets no arguments, it falls back to terminal prompts. Don't make the CLI depend on Qt.
- `runtime_tmpdir` is `%LOCALAPPDATA%\ExeInstall\runtime`, never CWD-relative (ATW issue #6).

### Directory scanning
- **Never probe writability in system directories** (Windows, Program Files, ProgramData). Creating a temp file there blocks indefinitely on this machine. For those directories, `find_candidate_dirs` uses `_is_elevated()` instead.
- Directories hidden by default, all in `_managed_reason`: package-manager and app directories (winget, Scoop, npm, cargo, go, WindowsApps, `%LOCALAPPDATA%\Programs\*`, `%LOCALAPPDATA%\Microsoft\*`), pip `Scripts`, virtualenvs (`pyvenv.cfg` in the parent) and `site-packages`. To hide a new category, add it there and add a test.
- `~\.local\bin` and `~\bin` are always suggested, even when they don't exist yet.

### Timezone convention
All timestamps use US Central Time (CST/CDT), never UTC. This covers changelog headers, `APP_TIMESTAMP` and docs.

### Version numbering
- Releases are `v0.X.Y`; point releases are `v0.X.Ya/b`.
- To bump the version, update `src/exeinstall/constants.py` (`APP_VERSION`, `APP_TIMESTAMP`), the **Current version** line in `README.md`, the version line in this file, and add `## ExeInstall [X.Y.Z] - YYYY-MM-DD HHMM CST` to `CHANGELOG.md` (Keep a Changelog sections).
- `pyproject.toml` and the EXE version resources (`generate_version_info.py` → `version_info_cli.txt` / `version_info_gui.txt`, which are gitignored) read `APP_VERSION`. Don't edit them by hand.
- `__commit_date__` in `__init__.py` is computed from the clock. Never hardcode it.

## Releasing

There is no `release.ps1` yet. The steps for v0.1.0 were:

1. Commit and push with a clean tree.
2. Run `.\build_exe.ps1`. It fails unless the tests pass, both EXEs report the right ProductVersion, and both self-tests pass.
3. Write `build\<exe>.sha256` and `build\release_notes_vX.Y.Z.md`: the CHANGELOG section plus a Download section that says to download **both** EXEs into one folder, with sizes and SHA-256 sums.
4. `git tag -a vX.Y.Z -m "ExeInstall X.Y.Z"; git push origin vX.Y.Z`
5. `gh release create vX.Y.Z dist\ExeInstall.exe dist\ExeInstallGui.exe build\*.sha256 --verify-tag --title "ExeInstall vX.Y.Z" --notes-file build\release_notes_vX.Y.Z.md`

## Git
Commit trailer: `Coding assistance by: <Model Name> <noreply@anthropic.com>` (from the user's global CLAUDE.md). In PowerShell, pass multi-line commit messages with `git commit -F <file>`, because a piped here-string to `-F -` fails.

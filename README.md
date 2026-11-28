# ExeInstall

Install a standalone Windows `.exe` into a directory on your `PATH` so you can run
it as a command. ExeInstall comes in three forms:

| Form | How to run | What it is |
|---|---|---|
| **CLI** | `ExeInstall.exe` or `python -m exeinstall` | Interactive prompts, or fully scripted |
| **GUI** | `ExeInstallGui.exe` or `python -m exeinstall --gui` | Qt6 front end; it runs the CLI for every action |
| **Library** | `import exeinstall` | Functions you can call from other Python programs, with no prompts |

**Current version:** 0.1.2b (2026-11-27). See [CHANGELOG.md](CHANGELOG.md).

## What it does

1. **Select** an `.exe` (file dialog, typed path, or argument). ExeInstall checks
   that it is a real Windows executable (`MZ` header).
2. **Search** your PATH (the process PATH plus the user and system PATH in the
   registry) for directories that hold standalone command-line tools. It also
   suggests `~\.local\bin` and `~\bin` even if they don't exist yet. Directories are
   ranked by:
   - on PATH
   - under your home folder
   - already hold other EXEs
   - already have a file with this name (upgrade in place)

   It hides directories you shouldn't copy into: Windows/Program Files, winget,
   Scoop, npm, pip `Scripts`, WindowsApps, app folders under
   `%LOCALAPPDATA%\Programs`, unwritable directories and stale PATH entries. Use
   `--all` / *View > Show All Directories* to see them anyway.
3. **Prompt** you to choose a directory (or enter or browse to another one).
4. **Compare** before overwriting. ExeInstall shows each file's embedded version
   details (version, product, company, description), its build date (from the PE
   header), and its size and modified date. If the destination already has a file
   with that name, it shows both side by side and says whether the new one is an
   upgrade, a **downgrade**, the same version, or an identical file.
5. **Copy** the EXE there, atomically. It asks before replacing an existing file,
   offers to add the directory to your user PATH if it isn't on it, and warns if
   another same-named EXE earlier on PATH would run instead.

## CLI

```text
ExeInstall.exe [SOURCE] [options]        (or: python -m exeinstall ...)

  SOURCE                 the .exe to install (prompted for if omitted with --cli)
  -d, --dest DIR         install directory (skips the prompt)
  -n, --name NAME        install under a different command name
  -f, --force            replace an existing file
  -y, --yes              no prompts: use the recommended directory
  --add-to-path          add the destination to the user PATH if needed
  --no-add-to-path       never change PATH
  -a, --all              include system and package-managed directories
  -l, --list             list candidate directories and exit
  -e, --extra-dir DIR    also consider DIR (repeatable)
  --json                 machine-readable output (implies --yes)
  --gui / --cli          force the GUI / terminal prompts
  -V, --version
```

From source, running with no arguments opens the GUI. `ExeInstall.exe` doesn't
bundle Qt, so with no arguments it uses terminal prompts.

Examples:

```powershell
python -m exeinstall --list                                   # where would it go?
python -m exeinstall C:\Downloads\rg.exe                      # pick a dir interactively
python -m exeinstall C:\Downloads\rg.exe -y                   # recommended dir, no prompts
python -m exeinstall C:\Downloads\rg.exe -d ~\.local\bin -f --add-to-path
python -m exeinstall C:\Downloads\rg.exe -y --json            # for scripts / the GUI
```

Exit codes: `0` installed, `1` error, `2` bad arguments, `3` cancelled,
`4` target already exists (rerun with `--force`).

## GUI

`ExeInstallGui.exe` is a front end only. Every directory listing and install runs
`ExeInstall.exe --cli --json ...` (from source: `python -m exeinstall`) and shows
the JSON result. **Keep both EXEs in the same folder.**

The menus follow CUA conventions:

| Shortcut | Action |
|---|---|
| Ctrl+O | Open (choose) executable |
| Ctrl+D | Choose another directory |
| Ctrl+I / Enter | Install |
| F5 | Refresh |
| F1 | Help |
| Ctrl+Q / Esc | Exit |

## Library use

```python
import exeinstall

# One call, no prompts: best-ranked directory, add it to PATH if needed
result = exeinstall.install(r"C:\Downloads\rg.exe", add_to_path=True)
print(result.target, result.on_path, result.shadowed_by)

# Full control
for d in exeinstall.find_candidate_dirs("rg.exe"):
    print(d.path, d.score, d.notes)
try:
    exeinstall.install_exe("rg.exe", r"~\.local\bin", name="ripgrep")
except exeinstall.TargetExistsError as e:
    print("already there:", e.target)

# Version / date info and comparison
info = exeinstall.get_exe_info(r"C:\Downloads\rg.exe")
print(info.version, info.product_name, info.build_time, info.modified)
print(exeinstall.compare_exe(info, exeinstall.get_exe_info(r"~\bin\rg.exe")))  # "upgrade", ...

# Interactive front ends from your own program
exeinstall.run_cli("rg.exe")          # terminal prompts; returns InstallResult or None
exeinstall.run_gui("rg.exe")          # Qt dialog; returns the CLI's JSON result or None
```

To embed the dialog in a Qt application, use `exeinstall.gui.ExeInstallDialog(parent, source=..., dest=...)`
and call `.exec()`. Afterwards `.result_info` holds the install result.

Exceptions all derive from `exeinstall.ExeInstallError`: `SourceError`,
`DestinationError`, `TargetExistsError`, `TargetInUseError`.

## Install from source

```powershell
pip install -e .[gui]        # adds the `exeinstall` and `exeinstall-gui` commands
python -m pytest             # tests
```

The core library and CLI use only the standard library. The GUI needs PyQt6
(or PySide6).

## Building the EXEs

```powershell
.\build_exe.ps1              # -> dist\ExeInstall.exe + dist\ExeInstallGui.exe
.\build_exe.ps1 -SkipTests
```

The script creates `venv\`, installs PyQt6, PyInstaller and pytest, then:

1. runs the tests
2. writes the version resources (`generate_version_info.py`)
3. builds both EXEs from `ExeInstall.spec`
4. checks each EXE's `ProductVersion`
5. self-tests both: the CLI's `--version` and `--list --json`, and the GUI's
   offscreen `--self-test`, which confirms it can find and drive `ExeInstall.exe`

## Releasing

```powershell
.\release.ps1 -DryRun        # every check + build + notes, publishes nothing
.\release.ps1                # same, then asks before publishing to GitHub
```

The script stops unless the working tree is clean and pushed, the tag is unused,
`CHANGELOG.md` has an entry for the version, the commit's
[CI run](https://github.com/juren53/ExeInstall/actions) is green, and the local
build and self-tests pass.
It then tags `vX.Y.Z` and publishes both EXEs with SHA-256 checksums. Options:
`-Yes`, `-Draft`, `-SkipBuild`, `-NotesFile x.md`, and `-SkipCI` (emergencies only).

## Versioning

This project follows the ATW/VTW conventions:

- The version and timestamp live in `src/exeinstall/constants.py` (`APP_VERSION`,
  `APP_TIMESTAMP`). `pyproject.toml` and the EXE version resources read
  `APP_VERSION` from there.
- `__commit_date__` in `src/exeinstall/__init__.py` is computed from the clock and
  never hardcoded.
- Releases are `v0.X.Y`; point releases are `v0.X.Ya/b`.
- To bump the version, update `constants.py`, the **Current version** line above,
  and add a `## ExeInstall [X.Y.Z] - YYYY-MM-DD HHMM CST` header to `CHANGELOG.md`
  (Central Time, never UTC).

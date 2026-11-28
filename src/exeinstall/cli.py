"""Command-line front end for ExeInstall.

``exeinstall`` with no arguments opens the Qt6 GUI (or falls back to terminal
prompts if no Qt binding is installed). Give a SOURCE, or ``--cli``, to stay in
the terminal.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import core
from .core import CandidateDir, ExeInstallError, InstallResult, TargetExistsError
from .exeinfo import COMPARISON_TEXT, ExeInfo, compare as compare_exe, get_exe_info

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_CANCELLED, EXIT_EXISTS = 0, 1, 2, 3, 4


class Cancelled(Exception):
    """The user backed out of an interactive prompt."""


def _ask(prompt: str, input_fn: Callable[[str], str] = input) -> str:
    try:
        return input_fn(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise Cancelled


def _confirm(prompt: str, default: bool, input_fn: Callable[[str], str] = input) -> bool:
    suffix = " [Y/n] " if default else " [y/N] "
    ans = _ask(prompt + suffix, input_fn).lower()
    return default if not ans else ans in ("y", "yes")


def _clean_path(text: str) -> str:
    # Explorer's "Copy as path" wraps paths in quotes.
    return text.strip().strip('"').strip("'")


def _safe_info(path) -> Optional[ExeInfo]:
    try:
        return get_exe_info(path)
    except OSError:
        return None


def print_replace_comparison(src_info: Optional[ExeInfo], target: Path) -> None:
    """Show the new file next to the one it would overwrite."""
    old = _safe_info(target)
    print(f"\n{target} already exists:")
    print(f"  new:      {src_info.summary() if src_info else '(unreadable)'}")
    print(f"  existing: {old.summary() if old else '(unreadable)'}")
    if src_info and old:
        print(f"  -> {COMPARISON_TEXT[compare_exe(src_info, old)]}")


def format_candidates(cands: Sequence[CandidateDir], exe_name: Optional[str] = None) -> str:
    width = max((len(str(c.path)) for c in cands), default=0)
    lines = []
    for i, c in enumerate(cands, 1):
        tag = "  (recommended)" if i == 1 else ""
        notes = list(c.notes)
        if c.has_same_name and exe_name:
            info = _safe_info(c.path / exe_name)
            if info and info.version:
                notes = [f"already has version {info.version}" if n == "already has this file"
                         else n for n in notes]
        lines.append(f"  [{i}] {str(c.path):<{width}}  {', '.join(notes)}{tag}")
    return "\n".join(lines)


def prompt_source(input_fn: Callable[[str], str] = input) -> Path:
    while True:
        text = _clean_path(_ask("Path to the EXE file to install (blank to quit): ", input_fn))
        if not text:
            raise Cancelled
        try:
            return core.validate_exe(text)
        except ExeInstallError as e:
            print(f"  {e}")


def prompt_destination(
    cands: Sequence[CandidateDir],
    exe_name: str,
    input_fn: Callable[[str], str] = input,
) -> Path:
    print(f"\nWhere should {exe_name} be installed?")
    if cands:
        print(format_candidates(cands, exe_name))
    else:
        print("  (no suitable directories found on PATH)")
    print("  [c] enter a different directory")
    print("  [q] quit")
    default = "1" if cands else "c"
    while True:
        ans = _ask(f"Choice [{default}]: ", input_fn).lower() or default
        if ans in ("q", "quit"):
            raise Cancelled
        if ans == "c":
            text = _clean_path(_ask("Directory: ", input_fn))
            if text:
                return Path(text).expanduser()
            continue
        if ans.isdigit() and 1 <= int(ans) <= len(cands):
            return cands[int(ans) - 1].path
        print(f"  Enter 1-{len(cands)}, c, or q.")


def run_cli(
    source: Optional[str] = None,
    dest: Optional[str] = None,
    *,
    name: Optional[str] = None,
    overwrite: bool = False,
    add_to_path: Optional[bool] = None,
    assume_yes: bool = False,
    include_all: bool = False,
    extra_dirs: Sequence[str] = (),
    input_fn: Callable[[str], str] = input,
) -> Optional[InstallResult]:
    """Interactive terminal install. Returns the result, or None if cancelled.

    With *assume_yes*, no questions are asked: the recommended directory is
    used, an existing file is only replaced if *overwrite* is true, and PATH
    is only changed if *add_to_path* is true.
    """
    try:
        if source:
            src = core.validate_exe(_clean_path(source))
        elif assume_yes:
            raise ExeInstallError("A SOURCE file is required with --yes")
        else:
            src = prompt_source(input_fn)

        src_info = _safe_info(src)
        print(f"Source: {src}")
        if src_info:
            print(f"  {src_info.summary()}")

        target_name = name or src.name
        if not target_name.lower().endswith(".exe"):
            target_name += ".exe"

        existing = core.find_existing(target_name)
        if existing:
            print(f"{target_name} is already on PATH:")
            for i, p in enumerate(existing):
                info = _safe_info(p)
                ver = f"  (version {info.version})" if info and info.version else ""
                print(f"  {p}{ver}{'   <- runs now' if i == 0 else ''}")

        if dest:
            dest_dir = Path(_clean_path(dest)).expanduser()
        else:
            cands = core.find_candidate_dirs(
                target_name, include_all=include_all, extra_dirs=extra_dirs)
            if assume_yes:
                if not cands:
                    raise ExeInstallError("No suitable install directory found; use --dest")
                dest_dir = cands[0].path
            else:
                dest_dir = prompt_destination(cands, target_name, input_fn)

        target = dest_dir / target_name
        if target.exists():
            print_replace_comparison(src_info, target)
            if not overwrite:
                if assume_yes:
                    raise TargetExistsError(target)
                if not _confirm("Replace it?", False, input_fn):
                    raise Cancelled
                overwrite = True

        result = core.install_exe(src, dest_dir, name=target_name, overwrite=overwrite)
        if result.replaced:
            old = result.replaced_info.version if result.replaced_info else None
            new = src_info.version if src_info else None
            change = (f"  ({old or 'no version'} -> {new or 'no version'})"
                      if (old or new) else "")
            print(f"Replaced {result.target}{change}")
        else:
            print(f"Installed {result.target}")

        if not result.on_path:
            if add_to_path is None and not assume_yes:
                add_to_path = _confirm(
                    f"{dest_dir} is not on your PATH. Add it to your user PATH?", True, input_fn
                )
            if add_to_path:
                core.add_to_user_path(dest_dir)
                result.on_path = True
                print(f"Added {dest_dir} to your user PATH. Open a new terminal to use it.")
            else:
                print(f"Note: {dest_dir} is not on PATH, so '{result.target.stem}' "
                      "won't work as a command yet.")

        if result.shadowed_by:
            print(f"Warning: {result.shadowed_by} comes earlier on PATH and will run "
                  f"instead when you type '{result.target.stem}'.")
        elif result.on_path:
            print(f"Run it by typing: {result.target.stem}")
        return result
    except Cancelled:
        print("Cancelled.")
        return None


def build_parser() -> argparse.ArgumentParser:
    from . import __version__

    p = argparse.ArgumentParser(
        prog="exeinstall",
        description="Install a standalone .exe into a directory on your PATH so it "
                    "can be run as a command. With no arguments, opens the GUI.",
    )
    p.add_argument("source", nargs="?", help="the .exe file to install")
    p.add_argument("-d", "--dest", help="install directory (skips the prompt)")
    p.add_argument("-n", "--name", help="install under a different file name")
    p.add_argument("-f", "--force", action="store_true", help="replace an existing file")
    p.add_argument("-y", "--yes", action="store_true",
                   help="no prompts: use the recommended directory")
    path_grp = p.add_mutually_exclusive_group()
    path_grp.add_argument("--add-to-path", dest="add_to_path", action="store_true",
                          default=None, help="add the destination to the user PATH if needed")
    path_grp.add_argument("--no-add-to-path", dest="add_to_path", action="store_false",
                          help="never change PATH")
    p.add_argument("-a", "--all", action="store_true",
                   help="also list system and package-managed directories")
    p.add_argument("-l", "--list", action="store_true",
                   help="list candidate install directories and exit")
    p.add_argument("-e", "--extra-dir", action="append", default=[], metavar="DIR",
                   help="also consider DIR as a candidate (repeatable)")
    p.add_argument("--json", action="store_true",
                   help="machine-readable JSON output on stdout; implies --yes "
                        "(this is how the GUI drives the CLI)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="use the Qt6 GUI")
    mode.add_argument("--cli", action="store_true", help="use terminal prompts")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _info_dict(info: Optional[ExeInfo]) -> Optional[dict]:
    return info.to_dict() if info else None


def _comparison(new: Optional[ExeInfo], old: Optional[ExeInfo]) -> Optional[str]:
    return compare_exe(new, old) if new and old else None


def _candidate_dict(c: CandidateDir, target_name: Optional[str] = None,
                    src_info: Optional[ExeInfo] = None) -> dict:
    d = {
        "path": str(c.path), "notes": c.notes, "on_path": c.on_path,
        "exists": c.exists, "writable": c.writable, "system": c.system,
        "managed": c.managed, "has_same_name": c.has_same_name, "score": c.score,
        "existing_info": None, "comparison": None,
    }
    if c.has_same_name and target_name:
        old = _safe_info(c.path / target_name)
        d["existing_info"] = _info_dict(old)
        d["comparison"] = _comparison(src_info, old)
    return d


def _target_name(source: Optional[str], name: Optional[str]) -> Optional[str]:
    n = name or (Path(_clean_path(source)).name if source else None)
    if n and not n.lower().endswith(".exe"):
        n += ".exe"
    return n


def _emit(obj: dict) -> None:
    print(json.dumps(obj, indent=2))


def _json_list(args: argparse.Namespace) -> int:
    """``--list --json``: everything a front end needs to show choices."""
    out: dict = {"ok": True, "source": None, "source_error": None, "source_info": None}
    src_info = None
    if args.source:
        try:
            src = core.validate_exe(_clean_path(args.source))
            out["source"] = str(src)
            src_info = _safe_info(src)
            out["source_info"] = _info_dict(src_info)
        except ExeInstallError as e:
            out["source_error"] = str(e)
    name = _target_name(args.source, args.name)
    out["target_name"] = name
    existing = core.find_existing(name) if name else []
    out["existing"] = [str(p) for p in existing]
    out["existing_info"] = [_info_dict(_safe_info(p)) for p in existing]
    cands = core.find_candidate_dirs(name, include_all=args.all, extra_dirs=args.extra_dir)
    out["candidates"] = [_candidate_dict(c, name, src_info) for c in cands]
    _emit(out)
    return EXIT_OK


def _json_install(args: argparse.Namespace) -> int:
    """Non-interactive install that reports its outcome as JSON."""
    try:
        if not args.source:
            raise ExeInstallError("A SOURCE file is required")
        result = core.install(
            _clean_path(args.source),
            _clean_path(args.dest) if args.dest else None,
            name=_target_name(args.source, args.name),
            overwrite=args.force,
            add_to_path=bool(args.add_to_path),
        )
    except TargetExistsError as e:
        src_info = _safe_info(_clean_path(args.source))
        old = _safe_info(e.target)
        _emit({"ok": False, "error": str(e), "error_type": "TargetExistsError",
               "target": str(e.target), "source_info": _info_dict(src_info),
               "target_info": _info_dict(old), "comparison": _comparison(src_info, old)})
        return EXIT_EXISTS
    except ExeInstallError as e:
        _emit({"ok": False, "error": str(e), "error_type": type(e).__name__})
        return EXIT_ERROR
    src_info = _safe_info(result.source)
    _emit({
        "ok": True, "source": str(result.source), "target": str(result.target),
        "replaced": result.replaced, "on_path": result.on_path,
        "shadowed_by": str(result.shadowed_by) if result.shadowed_by else None,
        "messages": result.messages,
        "source_info": _info_dict(src_info),
        "replaced_info": _info_dict(result.replaced_info),
        "comparison": result.comparison,
    })
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list:
        if args.json:
            return _json_list(args)
        cands = core.find_candidate_dirs(
            _target_name(args.source, args.name), include_all=args.all,
            extra_dirs=args.extra_dir)
        name = _target_name(args.source, args.name)
        print(format_candidates(cands, name) if cands else "No suitable directories found.")
        return EXIT_OK

    if args.json:
        return _json_install(args)

    use_gui = args.gui or (not args.cli and not args.source and not args.yes)
    if use_gui:
        try:
            from .gui import run_gui
        except ImportError as e:
            if args.gui:
                print(f"GUI unavailable ({e}). Install PyQt6: pip install PyQt6",
                      file=sys.stderr)
                return EXIT_ERROR
        else:
            result = run_gui(source=args.source, dest=args.dest)
            return EXIT_OK if result else EXIT_CANCELLED

    try:
        result = run_cli(
            args.source, args.dest, name=args.name, overwrite=args.force,
            add_to_path=args.add_to_path, assume_yes=args.yes, include_all=args.all,
            extra_dirs=args.extra_dir,
        )
    except ExeInstallError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK if result else EXIT_CANCELLED

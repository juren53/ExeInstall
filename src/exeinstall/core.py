"""Core, non-interactive API for ExeInstall.

Everything here is safe to call from other Python programs: no prompts, no
printing. Failures are reported by raising :class:`ExeInstallError` subclasses.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union

from .exeinfo import ExeInfo, compare as compare_exe_info, get_exe_info

PathLike = Union[str, "os.PathLike[str]"]

#: Directories (relative to the user's home) that are conventional homes for
#: standalone CLI executables. Listed in order of preference.
PREFERRED_SUBDIRS: tuple[Path, ...] = (Path(".local") / "bin", Path("bin"))

#: Path fragments identifying directories owned by a package manager or an
#: installed application. Copying loose EXEs into these is a bad idea: the
#: owner may delete or overwrite them on update/uninstall.
_MANAGED_MARKERS: tuple[tuple[str, str], ...] = (
    ("\\windowsapps", "Windows Store app aliases"),
    ("\\winget\\packages\\", "managed by winget"),
    ("\\winget\\links", "managed by winget"),
    ("\\scoop\\", "managed by Scoop"),
    ("\\chocolatey\\", "managed by Chocolatey"),
    ("\\appdata\\roaming\\npm", "managed by npm"),
    ("\\.cargo\\bin", "managed by cargo"),
    ("\\go\\bin", "managed by go install"),
)


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class ExeInstallError(Exception):
    """Base class for all ExeInstall errors."""


class SourceError(ExeInstallError):
    """The source file is missing, unreadable, or not an executable."""


class DestinationError(ExeInstallError):
    """The destination directory cannot be used."""


class TargetExistsError(DestinationError):
    """A file with the same name already exists in the destination."""

    def __init__(self, target: Path):
        super().__init__(f"{target} already exists (use overwrite=True to replace it)")
        self.target = target


class TargetInUseError(DestinationError):
    """The existing target could not be replaced, usually because it is running."""

    def __init__(self, target: Path):
        super().__init__(
            f"Could not replace {target}: it is probably running. "
            "Close it and try again."
        )
        self.target = target


# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #
@dataclass
class CandidateDir:
    """A directory that could receive the EXE, with the facts used to rank it."""

    path: Path
    exists: bool
    on_path: bool
    writable: bool
    under_home: bool
    preferred: bool
    exe_count: int = 0
    has_same_name: bool = False
    system: bool = False
    managed: Optional[str] = None
    path_index: Optional[int] = None
    score: int = 0

    @property
    def notes(self) -> list[str]:
        """Short human-readable facts about the directory."""
        n: list[str] = []
        n.append("on PATH" if self.on_path else "NOT on PATH")
        if not self.exists:
            n.append("will be created")
        elif self.exe_count:
            n.append(f"{self.exe_count} exe{'s' if self.exe_count != 1 else ''}")
        if self.has_same_name:
            n.append("already has this file")
        if not self.writable:
            n.append("not writable")
        if self.system:
            n.append("system directory")
        if self.managed:
            n.append(self.managed)
        return n


@dataclass
class InstallResult:
    """Outcome of a successful :func:`install_exe` call."""

    source: Path
    target: Path
    replaced: bool
    on_path: bool
    #: If another file with the same name appears earlier on PATH, it wins
    #: when the command is typed; that file is reported here.
    shadowed_by: Optional[Path] = None
    messages: list[str] = field(default_factory=list)
    #: Version/date info of the file that was overwritten (if any), read
    #: just before it was replaced.
    replaced_info: Optional[ExeInfo] = None
    #: :func:`exeinfo.compare` of the new file against the replaced one,
    #: computed before the overwrite (e.g. "upgrade", "downgrade").
    comparison: Optional[str] = None


# --------------------------------------------------------------------------- #
# Path helpers
# --------------------------------------------------------------------------- #
def _norm(p: PathLike) -> str:
    """Normalise a path for case-insensitive comparison."""
    s = os.path.expandvars(os.fspath(p)).strip().strip('"')
    return os.path.normcase(os.path.normpath(os.path.expanduser(s))).rstrip("\\/")


def _is_under(child: PathLike, parent: PathLike) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p + os.sep)


def _registry_path_entries(scope: str) -> list[str]:
    """Raw PATH entries stored in the registry ('user' or 'system')."""
    if sys.platform != "win32":
        return []
    import winreg

    if scope == "user":
        root, sub = winreg.HKEY_CURRENT_USER, "Environment"
    else:
        root = winreg.HKEY_LOCAL_MACHINE
        sub = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    try:
        with winreg.OpenKey(root, sub) as key:
            value, _ = winreg.QueryValueEx(key, "Path")
    except OSError:
        return []
    return str(value).split(";")


def path_dirs(include_registry: bool = True) -> list[Path]:
    """Directories on PATH, de-duplicated, in search order.

    The current process PATH comes first. With *include_registry*, entries
    saved in the user/system registry PATH (which new terminals will see, but
    this process may not yet) are appended.
    """
    raw = os.environ.get("PATH", "").split(os.pathsep)
    if include_registry:
        raw += _registry_path_entries("system") + _registry_path_entries("user")
    seen: set[str] = set()
    out: list[Path] = []
    for entry in raw:
        entry = entry.strip().strip('"')
        if not entry:
            continue
        key = _norm(entry)
        if key in seen:
            continue
        seen.add(key)
        out.append(Path(os.path.expandvars(entry)))
    return out


def is_on_path(directory: PathLike, include_registry: bool = True) -> bool:
    """True if *directory* is (or will be, in new terminals) on PATH."""
    key = _norm(directory)
    return any(_norm(p) == key for p in path_dirs(include_registry))


def find_existing(exe_name: str, include_registry: bool = True) -> list[Path]:
    """Every PATH location that already contains a file named *exe_name*.

    Returned in PATH order, so the first item is what the shell would run.
    """
    found: list[Path] = []
    for d in path_dirs(include_registry):
        candidate = d / exe_name
        try:
            if candidate.is_file():
                found.append(candidate)
        except OSError:
            continue
    return found


def _system_roots() -> list[str]:
    names = ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)",
             "ProgramW6432", "ProgramData")
    return [os.environ[n] for n in names if os.environ.get(n)]


def _is_system(d: Path) -> bool:
    return any(_is_under(d, root) for root in _system_roots())


def _managed_reason(d: Path) -> Optional[str]:
    s = _norm(d) + os.sep
    for marker, reason in _MANAGED_MARKERS:
        if marker in s:
            return reason
    if "\\site-packages\\" in s:
        return "Python package directory"
    try:
        if (d.parent / "pyvenv.cfg").is_file():
            return "Python virtual environment"
    except OSError:
        pass
    if s.endswith("\\scripts\\") and "python" in s:
        return "Python Scripts (managed by pip)"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for sub, reason in (("Programs", "application install directory"),
                            ("Microsoft", "managed by Windows")):
            if _is_under(d, Path(local) / sub) and _norm(d) != _norm(Path(local) / sub):
                return reason
    return None


def _is_writable(d: Path) -> bool:
    """Can we create files in *d* (or create *d* itself)?

    ``os.access`` is unreliable for directories on Windows, so actually try.
    """
    probe = d
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    if not probe.is_dir():
        return False
    try:
        with tempfile.TemporaryFile(dir=probe):
            pass
        return True
    except OSError:
        return False


def _is_elevated() -> bool:
    """True when running as Administrator."""
    if sys.platform != "win32":
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _count_exes(d: Path) -> int:
    try:
        with os.scandir(d) as it:
            return sum(
                1 for e in it
                if e.name.lower().endswith(".exe") and e.is_file()
            )
    except OSError:
        return 0


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def find_candidate_dirs(
    exe_name: Optional[str] = None,
    *,
    include_all: bool = False,
    extra_dirs: Iterable[PathLike] = (),
    include_registry: bool = True,
) -> list[CandidateDir]:
    """Find and rank directories suitable for installing a CLI executable.

    Considers every PATH directory plus the conventional ``~\\.local\\bin`` and
    ``~\\bin`` (even if they don't exist yet) and any *extra_dirs*.

    By default, system directories, package-manager/application directories,
    unwritable directories and stale PATH entries are left out; pass
    ``include_all=True`` to see everything. Results are sorted best first.
    """
    home = Path.home()
    preferred = [home / s for s in PREFERRED_SUBDIRS]
    extras = [Path(os.path.expandvars(os.fspath(p))).expanduser() for p in extra_dirs]
    pdirs = path_dirs(include_registry)

    path_index = {_norm(p): i for i, p in enumerate(pdirs)}
    pref_keys = {_norm(p) for p in preferred}
    extra_keys = {_norm(p) for p in extras}

    ordered: list[Path] = []
    seen: set[str] = set()
    for p in [*pdirs, *preferred, *extras]:
        k = _norm(p)
        if k not in seen:
            seen.add(k)
            ordered.append(p)

    results: list[CandidateDir] = []
    for d in ordered:
        key = _norm(d)
        is_pref, is_extra = key in pref_keys, key in extra_keys
        try:
            exists = d.is_dir()
        except OSError:
            exists = False
        system = _is_system(d)
        managed = _managed_reason(d)

        if not include_all and not is_extra:
            if system or managed:
                continue
            if not exists and not is_pref:  # stale PATH entry
                continue

        # Probing protected system dirs can block (Controlled Folder Access,
        # sandboxes); a non-elevated process can't write there anyway.
        writable = _is_elevated() if system else _is_writable(d)
        if not include_all and not is_extra and not writable:
            continue

        cand = CandidateDir(
            path=d,
            exists=exists,
            on_path=key in path_index,
            writable=writable,
            under_home=_is_under(d, home),
            preferred=is_pref,
            exe_count=_count_exes(d) if exists else 0,
            has_same_name=bool(exe_name) and (d / exe_name).is_file(),
            system=system,
            managed=managed,
            path_index=path_index.get(key),
        )
        cand.score = _score(cand)
        results.append(cand)

    results.sort(key=lambda c: (-c.score, c.path_index if c.path_index is not None else 10**6))
    return results


def _score(c: CandidateDir) -> int:
    s = 0
    if c.on_path:
        s += 40
    if c.preferred:
        home = Path.home()
        ranks = [i for i, sub in enumerate(PREFERRED_SUBDIRS) if _norm(home / sub) == _norm(c.path)]
        s += 25 - (ranks[0] if ranks else 0)
    if c.under_home:
        s += 15
    if c.exists:
        s += 5
    s += min(c.exe_count, 10)
    if c.has_same_name:
        s += 10  # upgrading in place is usually what the user wants
    if not c.writable:
        s -= 100
    if c.system or c.managed:
        s -= 50
    return s


def validate_exe(source: PathLike, require_exe: bool = True) -> Path:
    """Check that *source* is a readable Windows executable; return its Path."""
    src = Path(os.path.expandvars(os.fspath(source)).strip().strip('"')).expanduser()
    if not src.exists():
        raise SourceError(f"File not found: {src}")
    if not src.is_file():
        raise SourceError(f"Not a file: {src}")
    if require_exe:
        if src.suffix.lower() != ".exe":
            raise SourceError(f"Not an .exe file: {src}")
        try:
            with open(src, "rb") as fh:
                magic = fh.read(2)
        except OSError as e:
            raise SourceError(f"Cannot read {src}: {e}") from e
        if magic != b"MZ":
            raise SourceError(f"{src} is not a valid Windows executable (missing MZ header)")
    return src


def resolve_command(exe_name: str, include_registry: bool = True) -> Optional[Path]:
    """The file the shell would run for *exe_name* (first match on PATH)."""
    found = find_existing(exe_name, include_registry)
    return found[0] if found else None


def install_exe(
    source: PathLike,
    dest_dir: PathLike,
    *,
    name: Optional[str] = None,
    overwrite: bool = False,
    create_dir: bool = True,
    require_exe: bool = True,
) -> InstallResult:
    """Copy *source* into *dest_dir*.

    :param name: install under a different file name (``.exe`` is appended
        if missing and *require_exe* is true).
    :param overwrite: replace an existing file of the same name.
    :param create_dir: create *dest_dir* (and parents) if it doesn't exist.
    :param require_exe: insist the source is a real ``.exe`` (MZ header).
    :raises SourceError, DestinationError, TargetExistsError, TargetInUseError:
    """
    src = validate_exe(source, require_exe)

    dest = Path(os.path.expandvars(os.fspath(dest_dir)).strip().strip('"')).expanduser()
    if dest.exists() and not dest.is_dir():
        raise DestinationError(f"Destination is not a directory: {dest}")
    if not dest.exists():
        if not create_dir:
            raise DestinationError(f"Destination does not exist: {dest}")
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise DestinationError(f"Cannot create {dest}: {e}") from e

    target_name = name or src.name
    if require_exe and not target_name.lower().endswith(".exe"):
        target_name += ".exe"
    target = dest / target_name

    if _norm(src.resolve()) == _norm(target.resolve()):
        raise SourceError(f"{src} is already in {dest}")

    replaced = target.exists()
    if replaced and not overwrite:
        raise TargetExistsError(target)
    replaced_info = comparison = None
    if replaced:
        try:
            replaced_info = get_exe_info(target)
            comparison = compare_exe_info(get_exe_info(src), replaced_info)
        except OSError:
            pass

    # Copy to a temp name first, then swap in atomically so a failed copy
    # never leaves a half-written executable behind.
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, target)
    except PermissionError as e:
        tmp.unlink(missing_ok=True)
        if replaced:
            raise TargetInUseError(target) from e
        raise DestinationError(f"Permission denied writing to {dest}") from e
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise DestinationError(f"Copy failed: {e}") from e

    result = InstallResult(
        source=src,
        target=target,
        replaced=replaced,
        on_path=is_on_path(dest),
        replaced_info=replaced_info,
        comparison=comparison,
    )
    winner = resolve_command(target_name)
    if winner is not None and _norm(winner) != _norm(target):
        result.shadowed_by = winner
    return result


def add_to_user_path(directory: PathLike) -> bool:
    """Append *directory* to the current user's persistent PATH (HKCU).

    Returns ``True`` if it was added, ``False`` if it was already present.
    New terminals pick up the change; already-open ones do not. The current
    process's ``os.environ['PATH']`` is updated too.
    """
    if sys.platform != "win32":
        raise ExeInstallError("add_to_user_path is only supported on Windows")
    import winreg

    d = str(Path(os.path.expandvars(os.fspath(directory))).expanduser())
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0,
        winreg.KEY_READ | winreg.KEY_WRITE,
    ) as key:
        try:
            current, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, reg_type = "", winreg.REG_EXPAND_SZ
        entries = [e for e in str(current).split(";") if e.strip()]
        if any(_norm(e) == _norm(d) for e in entries):
            return False
        entries.append(d)
        if reg_type not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            reg_type = winreg.REG_EXPAND_SZ
        winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(entries))

    _broadcast_environment_change()
    if not any(_norm(p) == _norm(d) for p in os.environ.get("PATH", "").split(os.pathsep) if p):
        os.environ["PATH"] = os.environ.get("PATH", "").rstrip(os.pathsep) + os.pathsep + d
    return True


def _broadcast_environment_change() -> None:
    """Tell Explorer (and thus newly launched terminals) that PATH changed."""
    try:
        import ctypes

        HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
        result = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
            SMTO_ABORTIFHUNG, 5000, ctypes.byref(result),
        )
    except Exception:
        pass  # Non-fatal: a sign-out/sign-in also refreshes the environment.


def install(
    source: PathLike,
    dest_dir: Optional[PathLike] = None,
    *,
    name: Optional[str] = None,
    overwrite: bool = False,
    add_to_path: bool = False,
) -> InstallResult:
    """One-call, non-interactive install.

    If *dest_dir* is omitted, the best-ranked candidate directory is used.
    With *add_to_path*, the destination is added to the user PATH if needed.
    """
    src = validate_exe(source)
    if dest_dir is None:
        cands = find_candidate_dirs(name or src.name)
        if not cands:
            raise DestinationError("No suitable install directory found; pass dest_dir")
        dest_dir = cands[0].path
    result = install_exe(src, dest_dir, name=name, overwrite=overwrite)
    if add_to_path and not result.on_path:
        add_to_user_path(result.target.parent)
        result.on_path = True
        result.messages.append(
            f"Added {result.target.parent} to user PATH; open a new terminal to use it."
        )
    return result

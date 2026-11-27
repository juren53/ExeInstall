"""ExeInstall - install standalone Windows EXE files into a PATH directory.

Library use::

    import exeinstall
    exeinstall.install(r"C:\\Downloads\\rg.exe")                   # best dir, no prompts
    exeinstall.install_exe("rg.exe", r"~\\.local\\bin", overwrite=True)
    dirs = exeinstall.find_candidate_dirs("rg.exe")
    exeinstall.run_gui()        # Qt6 dialog
    exeinstall.run_cli()        # interactive terminal prompts

Command line::

    python -m exeinstall [SOURCE] [options]
"""

import datetime as _dt, time as _time

from .constants import APP_VERSION as __version__  # noqa: F401

_now = _dt.datetime.now()
_tz_full = _time.tzname[_time.localtime().tm_isdst]
_tz = "".join(w[0] for w in _tz_full.split())  # "Central Daylight Time" -> "CDT"
__commit_date__ = _now.strftime("%Y-%m-%d %H%M ") + _tz

from .core import (  # noqa: E402
    CandidateDir,
    DestinationError,
    ExeInstallError,
    InstallResult,
    SourceError,
    TargetExistsError,
    TargetInUseError,
    add_to_user_path,
    find_candidate_dirs,
    find_existing,
    install,
    install_exe,
    is_on_path,
    path_dirs,
    resolve_command,
    validate_exe,
)
from .exeinfo import ExeInfo, compare as compare_exe, get_exe_info  # noqa: E402
from .cli import main, run_cli  # noqa: E402


def run_gui(source=None, dest=None, parent=None, cli_command=None):
    """Show the Qt6 install dialog (a front end that drives the CLI).

    Returns the CLI's JSON result as a dict, or None if nothing was installed.
    Imported lazily so the library works without a Qt binding installed.
    """
    from .gui import run_gui as _run_gui

    return _run_gui(source=source, dest=dest, parent=parent, cli_command=cli_command)


__all__ = [
    "CandidateDir", "DestinationError", "ExeInstallError", "InstallResult",
    "SourceError", "TargetExistsError", "TargetInUseError",
    "add_to_user_path", "find_candidate_dirs", "find_existing", "install",
    "install_exe", "is_on_path", "path_dirs", "resolve_command", "validate_exe",
    "ExeInfo", "get_exe_info", "compare_exe",
    "main", "run_cli", "run_gui", "__version__", "__commit_date__",
]

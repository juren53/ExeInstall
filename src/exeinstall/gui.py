"""Qt6 front end for ExeInstall (PyQt6, falling back to PySide6).

The GUI does no installing itself: every action runs the ExeInstall CLI
(``python -m exeinstall --cli ... --json``) in a subprocess and shows the JSON
it returns. Anything the GUI can do, the CLI can do.

The window follows CUA conventions: a File/View/Help menu bar with standard
accelerators (Ctrl+O, F5, Ctrl+Q, F1), Alt+letter mnemonics, a default
button bound to Enter and Esc to close.

It is a QDialog, so another Qt application can embed it::

    from exeinstall.gui import ExeInstallDialog
    dlg = ExeInstallDialog(parent=my_window, source="tool.exe")
    if dlg.exec():
        print(dlg.result_info["target"])
"""

from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

try:
    from PyQt6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - exercised only without PyQt6
    from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore[no-redef]

from .constants import APP_NAME, APP_TIMESTAMP, APP_VERSION, CLI_EXE_NAME

Qt = QtCore.Qt
SK = QtGui.QKeySequence.StandardKey
EXIT_EXISTS = 4  # keep in sync with cli.EXIT_EXISTS


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


# Wording + colour for the CLI's "comparison" values (exeinfo.compare).
_COMPARISON = {
    "identical": ("Identical file: replacing it changes nothing.", "#808080"),
    "upgrade": ("The new file is a newer version.", "#2e8b57"),
    "downgrade": ("The new file is an OLDER version (downgrade).", "#c42b1c"),
    "same version": ("Same version number, but the files differ.", "#9d5d00"),
    "unknown": ("The versions can't be compared.", "#808080"),
}

# (row label, key in the CLI's info dict)
_INFO_ROWS = [
    ("Version", "version"), ("Product", "product_name"), ("Company", "company_name"),
    ("Description", "file_description"), ("Built", "build_time"),
    ("Modified", "modified"), ("Size", "size_text"),
]


def _esc(v) -> str:
    return html.escape(str(v)) if v not in (None, "") else "&mdash;"


def comparison_html(comparison: Optional[str]) -> str:
    if not comparison or comparison not in _COMPARISON:
        return ""
    text, color = _COMPARISON[comparison]
    return f'<span style="color:{color}; font-weight:bold;">{html.escape(text)}</span>'


def info_table_html(new: Optional[dict], old: Optional[dict],
                    new_title: str = "New file", old_title: str = "Existing file") -> str:
    """Side-by-side version/date table; rows that differ are bold."""
    rows = [f"<tr><th></th><th align='left'>{new_title}</th>"
            f"<th align='left'>{old_title}</th></tr>"]
    for label, key in _INFO_ROWS:
        a, b = (new or {}).get(key), (old or {}).get(key)
        if a in (None, "") and b in (None, ""):
            continue
        weight = "bold" if a != b else "normal"
        rows.append(f"<tr style='font-weight:{weight}'><td align='right'>{label}:</td>"
                    f"<td>{_esc(a)}</td><td>{_esc(b)}</td></tr>")
    return "<table cellspacing='0' cellpadding='3'>" + "".join(rows) + "</table>"


def default_cli_command() -> list[str]:
    """How to launch the CLI.

    Frozen: ``ExeInstall.exe`` next to ``ExeInstallGui.exe`` (the GUI EXE can
    also act as the CLI with ``--cli`` if the sibling is missing). From source:
    ``python -m exeinstall``.
    """
    if getattr(sys, "frozen", False):
        sibling = Path(sys.executable).with_name(CLI_EXE_NAME)
        return [str(sibling)] if sibling.is_file() else [sys.executable]
    exe = sys.executable
    # Under pythonw.exe there is no console; python.exe works the same for a
    # captured subprocess and CREATE_NO_WINDOW keeps it from flashing.
    if exe.lower().endswith("pythonw.exe"):
        alt = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.exists(alt):
            exe = alt
    return [exe, "-m", "exeinstall"]


class CliError(Exception):
    pass


class CliRunner:
    """Runs the ExeInstall CLI in JSON mode and decodes its reply."""

    def __init__(self, command: Optional[Sequence[str]] = None):
        self.command = list(command) if command else default_cli_command()

    @staticmethod
    def _child_env() -> dict:
        """The user's environment, minus what a frozen GUI added to it.

        A PyInstaller onefile GUI puts its _MEI extraction folder on PATH; the
        CLI would otherwise offer that temp folder as an install directory.
        """
        env = os.environ.copy()
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            root = _norm(bundle)
            env["PATH"] = os.pathsep.join(
                p for p in env.get("PATH", "").split(os.pathsep)
                if p and not (_norm(p) == root or _norm(p).startswith(root + os.sep)))
            # Let a PyInstaller child (ExeInstall.exe) start as a fresh app.
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return env

    def run(self, *args: str) -> tuple[int, dict]:
        cmd = [*self.command, "--cli", "--json", *args]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                creationflags=flags, timeout=120, env=self._child_env(),
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CliError(f"Could not run the ExeInstall CLI: {e}") from e
        try:
            return proc.returncode, json.loads(proc.stdout)
        except json.JSONDecodeError:
            detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
            raise CliError(f"Unexpected output from the CLI:\n{detail}") from None

    def list(self, source: str, name: str, include_all: bool,
             extra_dirs: Sequence[str]) -> dict:
        args = ["--list"]
        if source:
            args.append(source)
        if name:
            args += ["--name", name]
        if include_all:
            args.append("--all")
        for d in extra_dirs:
            args += ["--extra-dir", d]
        return self.run(*args)[1]

    def install(self, source: str, dest: str, name: str, overwrite: bool,
                add_to_path: bool) -> tuple[int, dict]:
        args = [source, "--dest", dest]
        if name:
            args += ["--name", name]
        if overwrite:
            args.append("--force")
        args.append("--add-to-path" if add_to_path else "--no-add-to-path")
        return self.run(*args)


class ExeInstallDialog(QtWidgets.QDialog):
    """Pick an EXE, pick a destination on PATH, install (via the CLI)."""

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        source: Optional[str] = None,
        dest: Optional[str] = None,
        cli_command: Optional[Sequence[str]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME}  v{APP_VERSION}")
        self.resize(820, 520)
        self.cli = CliRunner(cli_command)
        self.result_info: Optional[dict] = None
        self._listing: dict = {}
        self._custom_dirs: list[str] = []
        self._build_ui()
        self._build_menus()
        if dest:
            self._custom_dirs.append(str(Path(dest).expanduser()))
        if source:
            self.source_edit.setText(source)
        self.refresh(select=self._custom_dirs[0] if self._custom_dirs else None)

    # ------------------------------------------------------------------ UI --
    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)

        src_box = QtWidgets.QGroupBox("&1. Executable to install")
        src_lay = QtWidgets.QGridLayout(src_box)
        self.source_edit = QtWidgets.QLineEdit()
        self.source_edit.setPlaceholderText(r"C:\Users\you\Downloads\tool.exe")
        self.source_edit.editingFinished.connect(self.refresh)
        browse = QtWidgets.QPushButton("&Browse...")
        browse.clicked.connect(self.browse_source)
        self.source_info_label = QtWidgets.QLabel()
        self.source_info_label.setWordWrap(True)
        self.source_info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.existing_label = QtWidgets.QLabel()
        self.existing_label.setWordWrap(True)
        self.existing_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        src_lay.addWidget(self.source_edit, 0, 0)
        src_lay.addWidget(browse, 0, 1)
        src_lay.addWidget(self.source_info_label, 1, 0, 1, 2)
        src_lay.addWidget(self.existing_label, 2, 0, 1, 2)
        layout.addWidget(src_box)

        dst_box = QtWidgets.QGroupBox("&2. Install into")
        dst_lay = QtWidgets.QVBoxLayout(dst_box)
        self.dir_tree = QtWidgets.QTreeWidget()
        self.dir_tree.setHeaderLabels(["Directory", "Details"])
        self.dir_tree.setRootIsDecorated(False)
        self.dir_tree.setAlternatingRowColors(True)
        self.dir_tree.header().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.dir_tree.currentItemChanged.connect(lambda *_: self._update_state())
        self.dir_tree.itemDoubleClicked.connect(lambda *_: self.do_install())
        dst_lay.addWidget(self.dir_tree)
        # What is (or isn't) already at the selected destination
        self.dest_info_label = QtWidgets.QLabel()
        self.dest_info_label.setWordWrap(True)
        self.dest_info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dst_lay.addWidget(self.dest_info_label)
        row = QtWidgets.QHBoxLayout()
        self.show_all = QtWidgets.QCheckBox("Show s&ystem and package-managed directories")
        self.show_all.toggled.connect(lambda *_: self.refresh())
        other = QtWidgets.QPushButton("&Other Directory...")
        other.clicked.connect(self.browse_dest)
        row.addWidget(self.show_all)
        row.addStretch()
        row.addWidget(other)
        dst_lay.addLayout(row)
        layout.addWidget(dst_box, 1)

        opt_box = QtWidgets.QGroupBox("&3. Options")
        form = QtWidgets.QFormLayout(opt_box)
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setPlaceholderText("(same as source)")
        self.name_edit.editingFinished.connect(self.refresh)
        name_label = QtWidgets.QLabel("Command &name:")
        name_label.setBuddy(self.name_edit)
        self.overwrite_cb = QtWidgets.QCheckBox("&Replace an existing file without asking")
        self.addpath_cb = QtWidgets.QCheckBox("&Add the directory to my user PATH if it isn't already")
        self.addpath_cb.setChecked(True)
        form.addRow(name_label, self.name_edit)
        form.addRow(self.overwrite_cb)
        form.addRow(self.addpath_cb)
        layout.addWidget(opt_box)

        self.buttons = QtWidgets.QDialogButtonBox()
        self.install_btn = self.buttons.addButton(
            "&Install", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.install_btn.setDefault(True)
        self.buttons.addButton(QtWidgets.QDialogButtonBox.StandardButton.Close)
        self.buttons.accepted.connect(self.do_install)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        # Footer status bar (ATW pattern): messages left, version + date right.
        status_bar = QtWidgets.QStatusBar()
        status_bar.setSizeGripEnabled(False)
        self.status = QtWidgets.QLabel("Ready")
        status_bar.addWidget(self.status, 1)
        self.version_label = QtWidgets.QLabel(f"Ver {APP_VERSION}  ({APP_TIMESTAMP})")
        status_bar.addPermanentWidget(self.version_label)
        layout.addWidget(status_bar)

    def _build_menus(self) -> None:
        bar = QtWidgets.QMenuBar(self)
        self.layout().setMenuBar(bar)

        def act(menu, text, slot, shortcut=None):
            a = QtGui.QAction(text, self)
            if shortcut is not None:
                a.setShortcut(QtGui.QKeySequence(shortcut))
            a.triggered.connect(lambda *_: slot())
            menu.addAction(a)
            return a

        m = bar.addMenu("&File")
        act(m, "&Open Executable...", self.browse_source, SK.Open)
        act(m, "Choose &Directory...", self.browse_dest, "Ctrl+D")
        m.addSeparator()
        act(m, "&Install", self.do_install, "Ctrl+I")
        m.addSeparator()
        act(m, "E&xit", self.reject, "Ctrl+Q")

        m = bar.addMenu("&View")
        act(m, "&Refresh", self.refresh, SK.Refresh)
        show_all = QtGui.QAction("Show &All Directories", self)
        show_all.setCheckable(True)
        show_all.toggled.connect(self.show_all.setChecked)
        self.show_all.toggled.connect(show_all.setChecked)
        m.addAction(show_all)

        m = bar.addMenu("&Help")
        act(m, "&Help", self.show_help, SK.HelpContents)
        act(m, "&About ExeInstall", self.show_about)

    # ------------------------------------------------------------- helpers --
    def _source_text(self) -> str:
        return self.source_edit.text().strip().strip('"')

    def _selected_dir(self) -> Optional[str]:
        item = self.dir_tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet("color: #c42b1c;" if error else "")

    def _busy(self, on: bool) -> None:
        if on:
            QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QtWidgets.QApplication.restoreOverrideCursor()

    # --------------------------------------------------------------- slots --
    def browse_source(self) -> None:
        start = self._source_text()
        if not start:
            downloads = Path.home() / "Downloads"
            start = str(downloads if downloads.is_dir() else Path.home())
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Executable", start, "Executables (*.exe);;All Files (*)")
        if path:
            self.source_edit.setText(os.path.normpath(path))
            self.refresh()

    def browse_dest(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose Install Directory", str(Path.home()))
        if path:
            p = os.path.normpath(path)
            self._custom_dirs.append(p)
            self.refresh(select=p)

    def refresh(self, select: Optional[str] = None) -> None:
        if select is None:
            select = self._selected_dir()
        self._busy(True)
        try:
            data = self.cli.list(self._source_text(), self.name_edit.text().strip(),
                                 self.show_all.isChecked(), self._custom_dirs)
        except CliError as e:
            self._listing = {}
            self._set_status(str(e), error=True)
            self._update_state()
            return
        finally:
            self._busy(False)
        self._listing = data

        info = data.get("source_info")
        self.source_info_label.setText(
            f"<span style='color:gray'>{html.escape(info['summary'])}</span>" if info else "")
        self.source_info_label.setVisible(bool(info))

        name = data.get("target_name")
        existing = data.get("existing", [])
        existing_info = data.get("existing_info") or [None] * len(existing)
        if not name:
            self.existing_label.setText("Choose an .exe file (Ctrl+O).")
        elif existing:
            lines = [f"<b>{html.escape(name)}</b> is already on PATH:"]
            for i, (p, inf) in enumerate(zip(existing, existing_info)):
                ver = f" &nbsp;(version {html.escape(inf['version'])})" \
                    if inf and inf.get("version") else ""
                lines.append(f"&nbsp;&nbsp;{html.escape(p)}{ver}"
                             f"{' &larr; runs now' if i == 0 else ''}")
            self.existing_label.setText("<br>".join(lines))
        else:
            self.existing_label.setText(f"<b>{html.escape(name)}</b> is not currently on PATH.")

        cands = data.get("candidates", [])
        self._fill_tree(cands, select)
        if data.get("source_error"):
            self._set_status(data["source_error"], error=True)
        else:
            n = len(cands)
            self._set_status(f"{n} candidate director{'y' if n == 1 else 'ies'}")
        self._update_state()

    def _fill_tree(self, cands: list[dict], select: Optional[str]) -> None:
        self.dir_tree.clear()
        style = self.style()
        icon = style.standardIcon(QtWidgets.QStyle.StandardPixmap.SP_DirIcon)
        warn = style.standardIcon(QtWidgets.QStyle.StandardPixmap.SP_MessageBoxWarning)
        to_select = None
        for i, c in enumerate(cands):
            notes = list(c["notes"])
            old = c.get("existing_info")
            if old and old.get("version"):
                notes = [f"already has version {old['version']}"
                         if n == "already has this file" else n for n in notes]
            text = ", ".join(notes) + ("  (recommended)" if i == 0 else "")
            item = QtWidgets.QTreeWidgetItem([c["path"], text])
            item.setData(0, Qt.ItemDataRole.UserRole, c["path"])
            item.setData(1, Qt.ItemDataRole.UserRole, c)
            usable = c["writable"] and not c["system"] and not c["managed"]
            item.setIcon(0, icon if usable else warn)
            if not c["on_path"]:
                item.setForeground(1, QtGui.QBrush(QtGui.QColor("#9d5d00")))
            self.dir_tree.addTopLevelItem(item)
            if select and _norm(c["path"]) == _norm(select):
                to_select = item
        if to_select is None and self.dir_tree.topLevelItemCount():
            to_select = self.dir_tree.topLevelItem(0)
        if to_select is not None:
            self.dir_tree.setCurrentItem(to_select)

    def _update_state(self) -> None:
        ok = bool(self._listing.get("source")) and bool(self._selected_dir())
        self.install_btn.setEnabled(ok)
        self._show_dest_info()

    def _show_dest_info(self) -> None:
        """Describe the file at the selected destination: new, or what it replaces."""
        item = self.dir_tree.currentItem()
        name = self._listing.get("target_name")
        if item is None or not name:
            self.dest_info_label.clear()
            return
        cand = item.data(1, Qt.ItemDataRole.UserRole) or {}
        target = html.escape(str(Path(cand.get("path", "")) / name))
        old = cand.get("existing_info")
        if not cand.get("has_same_name"):
            self.dest_info_label.setText(f"Will create <b>{target}</b>")
            return
        text = f"<b>{target}</b> exists and will be <b>replaced</b>:"
        if old:
            text += info_table_html(self._listing.get("source_info"), old,
                                    "New file", "Existing file")
        text += comparison_html(cand.get("comparison"))
        self.dest_info_label.setText(text)

    def do_install(self) -> None:
        src, dest = self._listing.get("source"), self._selected_dir()
        if not src:
            self._set_status("Choose a valid .exe file first.", error=True)
            return
        if not dest:
            self._set_status("Choose a destination directory.", error=True)
            return
        name = self.name_edit.text().strip()
        overwrite = self.overwrite_cb.isChecked()

        while True:
            self._busy(True)
            try:
                code, data = self.cli.install(src, dest, name, overwrite,
                                              self.addpath_cb.isChecked())
            except CliError as e:
                code, data = 1, {"ok": False, "error": str(e)}
            finally:
                self._busy(False)
            if code == EXIT_EXISTS and not overwrite:
                box = QtWidgets.QMessageBox(self)
                box.setWindowTitle("Replace File?")
                box.setIcon(QtWidgets.QMessageBox.Icon.Warning
                            if data.get("comparison") == "downgrade"
                            else QtWidgets.QMessageBox.Icon.Question)
                box.setTextFormat(Qt.TextFormat.RichText)
                box.setText(
                    f"<b>{html.escape(str(data.get('target')))}</b> already exists."
                    + info_table_html(data.get("source_info"), data.get("target_info"))
                    + "<p>" + comparison_html(data.get("comparison")) + "</p>"
                    + "<p>Replace it?</p>")
                box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Yes
                                       | QtWidgets.QMessageBox.StandardButton.No)
                box.setDefaultButton(QtWidgets.QMessageBox.StandardButton.No)
                if box.exec() != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
                overwrite = True
                continue
            break

        if not data.get("ok"):
            err = data.get("error", "Unknown error")
            self._set_status(err, error=True)
            QtWidgets.QMessageBox.critical(self, "Install Failed", err)
            return

        self.result_info = data
        target = data["target"]
        stem = Path(target).stem
        headline = f"{'Replaced' if data['replaced'] else 'Installed'} {target}"
        if data["replaced"]:
            old_v = (data.get("replaced_info") or {}).get("version")
            new_v = (data.get("source_info") or {}).get("version")
            if old_v or new_v:
                headline += f"  ({old_v or 'no version'} → {new_v or 'no version'})"
        msg = [headline, ""]
        msg += data.get("messages", [])
        if data.get("shadowed_by"):
            msg.append(f"Warning: {data['shadowed_by']} comes earlier on PATH and will "
                       f"run instead when you type '{stem}'.")
        elif data.get("on_path"):
            msg.append(f"Run it by typing:  {stem}")
        else:
            msg.append(f"{dest} is not on PATH, so '{stem}' won't work as a command yet.")
        self._set_status(msg[0])
        box = (QtWidgets.QMessageBox.warning if data.get("shadowed_by")
               else QtWidgets.QMessageBox.information)
        box(self, "ExeInstall", "\n".join(msg))
        self.accept()

    def show_help(self) -> None:
        QtWidgets.QMessageBox.information(self, "ExeInstall Help", (
            "1. Choose the .exe to install (File > Open, Ctrl+O).\n"
            "2. Pick a directory. Directories already on your PATH are listed "
            "first. The ones under your home folder (~\\.local\\bin, ~\\bin) are "
            "the usual places for standalone command-line tools.\n"
            "3. Click Install (Enter). If the directory isn't on PATH yet, "
            "ExeInstall can add it to your user PATH.\n\n"
            "Shortcuts: Ctrl+O open, Ctrl+D choose directory, Ctrl+I install, "
            "F5 refresh, F1 help, Esc close.\n\n"
            "Everything here is done by the command-line tool:\n"
            "  python -m exeinstall --help"))

    def show_about(self) -> None:
        QtWidgets.QMessageBox.about(self, f"About {APP_NAME}", (
            f"<b>{APP_NAME}</b>&nbsp; v{APP_VERSION}<br><br>"
            "Installs standalone executables into a directory on your PATH.<br>"
            "GUI front end for <code>python -m exeinstall</code>.<br><br>"
            f"<small>{APP_TIMESTAMP}</small>"))


def run_gui(
    source: Optional[str] = None,
    dest: Optional[str] = None,
    parent: Optional[QtWidgets.QWidget] = None,
    cli_command: Optional[Sequence[str]] = None,
) -> Optional[dict]:
    """Show the dialog modally. Creates a QApplication if none exists.

    Returns the CLI's JSON result as a dict, or None if the user closed the
    dialog without installing.
    """
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
        app.setApplicationName("ExeInstall")
    dlg = ExeInstallDialog(parent=parent, source=source, dest=dest, cli_command=cli_command)
    dlg.exec()
    return dlg.result_info


def run_self_test(report_path: str) -> int:
    """Verify a (frozen) build without user interaction (VTW pattern).

    Builds the dialog offscreen, checks that the CLI it drives can be found
    and answers ``--list --json``. Writes a JSON report (a windowed EXE has no
    console); returns 0 if every check passed.
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    report: dict = {"app": f"ExeInstallGui {APP_VERSION}",
                    "frozen": bool(getattr(sys, "frozen", False)),
                    "checks": {}, "info": {}}
    checks = report["checks"]
    try:
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
        dlg = ExeInstallDialog()
        checks["dialog builds"] = True
        checks["footer shows version"] = APP_VERSION in dlg.version_label.text()
        report["info"]["footer"] = dlg.version_label.text()
        report["info"]["cli command"] = " ".join(dlg.cli.command)
        if report["frozen"]:
            checks["ExeInstall.exe found beside GUI"] = (
                Path(dlg.cli.command[0]).name.lower() == CLI_EXE_NAME.lower())
        code, data = dlg.cli.run("--list")
        checks["CLI answers --list --json"] = code == 0 and "candidates" in data
        report["info"]["candidates"] = len(data.get("candidates", []))
        checks["directory list populated"] = (
            dlg.dir_tree.topLevelItemCount() == len(data.get("candidates", [])))
        dlg.deleteLater()
        app.processEvents()
    except Exception as e:  # noqa: BLE001 - the report must record anything
        checks.setdefault("dialog builds", False)
        report["info"]["error"] = repr(e)
    report["passed"] = bool(checks) and all(checks.values())
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point for ``ExeInstallGui.exe`` / the ``exeinstall-gui`` launcher.

    ``--cli ...`` runs the command-line tool instead (fallback when the GUI
    EXE is used without ExeInstall.exe beside it); ``--self-test REPORT``
    verifies the build.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--self-test"]:
        return run_self_test(args[1] if len(args) > 1 else "selftest.json")
    if "--cli" in args:
        from .cli import main as cli_main
        return cli_main(args)
    source = next((a for a in args if not a.startswith("-")), None)
    return 0 if run_gui(source=source) else 3

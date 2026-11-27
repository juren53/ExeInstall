import json
import os
from pathlib import Path

import pytest

from exeinstall import cli, core


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated home + PATH; registry PATH ignored."""
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = home / "bin"
    bin_dir.mkdir()
    (bin_dir / "other.exe").write_bytes(b"MZ other")
    stale = tmp_path / "does-not-exist"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), str(stale)]))
    monkeypatch.setattr(core, "_registry_path_entries", lambda scope: [])

    src_dir = tmp_path / "downloads"
    src_dir.mkdir()
    exe = src_dir / "tool.exe"
    exe.write_bytes(b"MZ\x90\x00fake")
    return {"home": home, "bin": bin_dir, "exe": exe, "tmp": tmp_path}


def test_validate_rejects_non_exe(env):
    bad = env["tmp"] / "notes.txt"
    bad.write_text("hi")
    with pytest.raises(core.SourceError):
        core.validate_exe(bad)
    fake = env["tmp"] / "fake.exe"
    fake.write_text("not a PE")
    with pytest.raises(core.SourceError, match="MZ"):
        core.validate_exe(fake)
    with pytest.raises(core.SourceError):
        core.validate_exe(env["tmp"] / "missing.exe")


def test_candidates_ranked_and_filtered(env):
    cands = core.find_candidate_dirs("tool.exe")
    paths = [core._norm(c.path) for c in cands]
    assert core._norm(env["bin"]) in paths
    assert core._norm(env["home"] / ".local" / "bin") in paths  # suggested though absent
    assert core._norm(env["tmp"] / "does-not-exist") not in paths  # stale PATH entry
    assert core._norm(cands[0].path) == core._norm(env["bin"])  # on PATH beats absent
    top = cands[0]
    assert top.on_path and top.exe_count == 1


def test_venv_and_site_packages_hidden(env, monkeypatch):
    venv = env["home"] / "proj" / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = x")
    qt = venv / "Lib" / "site-packages" / "PyQt6" / "Qt6" / "bin"
    qt.mkdir(parents=True)
    monkeypatch.setenv("PATH", os.pathsep.join([str(venv / "Scripts"), str(qt), str(env["bin"])]))
    paths = {core._norm(c.path) for c in core.find_candidate_dirs()}
    assert core._norm(venv / "Scripts") not in paths
    assert core._norm(qt) not in paths
    assert core._norm(env["bin"]) in paths


def test_install_copy_and_overwrite(env):
    r = core.install_exe(env["exe"], env["bin"])
    assert r.target.read_bytes() == env["exe"].read_bytes()
    assert r.on_path and not r.replaced
    with pytest.raises(core.TargetExistsError):
        core.install_exe(env["exe"], env["bin"])
    r2 = core.install_exe(env["exe"], env["bin"], overwrite=True)
    assert r2.replaced
    assert not list(env["bin"].glob("*.tmp"))


def test_install_creates_dir_and_renames(env):
    dest = env["home"] / ".local" / "bin"
    r = core.install_exe(env["exe"], dest, name="t")
    assert r.target == dest / "t.exe" and r.target.exists()
    assert not r.on_path


def test_shadowing_detected(env, monkeypatch):
    first = env["tmp"] / "first"
    first.mkdir()
    (first / "tool.exe").write_bytes(b"MZ old")
    monkeypatch.setenv("PATH", os.pathsep.join([str(first), str(env["bin"])]))
    r = core.install_exe(env["exe"], env["bin"])
    assert core._norm(r.shadowed_by) == core._norm(first / "tool.exe")


def test_cli_interactive_pick_first(env, capsys):
    answers = iter(["1", "n"])
    r = cli.run_cli(str(env["exe"]), input_fn=lambda _: next(answers))
    assert r is not None and r.target.parent == env["bin"]
    assert "Installed" in capsys.readouterr().out


def test_cli_interactive_quit(env):
    assert cli.run_cli(str(env["exe"]), input_fn=lambda _: "q") is None


def test_cli_json_list(env, capsys):
    assert cli.main(["--list", "--json", str(env["exe"])]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["source"] and data["target_name"] == "tool.exe"
    assert data["candidates"][0]["on_path"]


def test_cli_json_install_and_exists(env, capsys):
    args = [str(env["exe"]), "--dest", str(env["bin"]), "--json", "--no-add-to-path"]
    assert cli.main(args) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] and Path(data["target"]).exists()
    assert cli.main(args) == cli.EXIT_EXISTS
    data = json.loads(capsys.readouterr().out)
    assert data["error_type"] == "TargetExistsError"
    assert cli.main(args + ["--force"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["replaced"]


def test_cli_yes_requires_source(env, capsys):
    assert cli.main(["--yes", "--cli"]) == cli.EXIT_ERROR

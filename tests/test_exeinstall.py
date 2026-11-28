import json
import os
import struct
import sys
import time
from pathlib import Path

import pytest

from exeinstall import cli, core, exeinfo


def _fake_pe(path: Path, timestamp: int, filler: bytes = b"") -> Path:
    """Minimal MZ + PE header with the given link timestamp (no version resource)."""
    dos = bytearray(64)
    dos[:2] = b"MZ"
    dos[0x3C:0x40] = struct.pack("<I", 64)
    pe = b"PE\0\0" + struct.pack("<HHI", 0x8664, 0, timestamp)
    path.write_bytes(bytes(dos) + pe + filler)
    return path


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


def test_pe_timestamp(tmp_path):
    ts = int(time.mktime((2025, 3, 4, 5, 6, 0, 0, 0, -1)))
    info = exeinfo.get_exe_info(_fake_pe(tmp_path / "a.exe", ts))
    assert info.build_time == "2025-03-04 05:06"
    assert info.version is None
    # Reproducible-build hashes / zero are not dates
    assert exeinfo.get_exe_info(_fake_pe(tmp_path / "b.exe", 0)).build_time is None
    assert exeinfo.get_exe_info(_fake_pe(tmp_path / "c.exe", 0xFFFFFFF0)).build_time is None


@pytest.mark.skipif(sys.platform != "win32", reason="version.dll is Windows-only")
def test_version_resource_of_real_exe():
    info = exeinfo.get_exe_info(sys.executable)  # python.exe carries a version resource
    assert info.fixed_version and info.fixed_version.startswith(
        f"{sys.version_info.major}.{sys.version_info.minor}.")
    assert info.product_name and "Python" in info.product_name
    d = info.to_dict()
    assert d["version"] and d["summary"] and d["size_text"]


@pytest.mark.skipif(sys.platform != "win32", reason="version.dll is Windows-only")
def test_version_resource_relative_path_under_set_dll_directory(tmp_path, monkeypatch):
    """PyInstaller calls SetDllDirectory(), which removes the CWD from the DLL
    search order that GetFileVersionInfo uses for relative names."""
    import ctypes
    import shutil
    shutil.copy2(sys.executable, tmp_path / "py_copy.exe")
    monkeypatch.chdir(tmp_path)
    k32 = ctypes.windll.kernel32
    k32.SetDllDirectoryW(str(tmp_path / "elsewhere"))
    try:
        assert exeinfo.get_exe_info("py_copy.exe").fixed_version
    finally:
        k32.SetDllDirectoryW(None)


def test_compare():
    def mk(path, ver, size=10):
        return exeinfo.ExeInfo(path=str(path), size=size, fixed_version=ver)
    assert exeinfo.compare(mk("x1", "1.2.0.0"), mk("x2", "1.1.9.0", 11)) == "upgrade"
    assert exeinfo.compare(mk("x1", "1.0.0.0"), mk("x2", "1.1.0.0", 11)) == "downgrade"
    assert exeinfo.compare(mk("x1", "1.0.0.0"), mk("x2", "1.0.0.0", 11)) == "same version"
    assert exeinfo.compare(mk("x1", None), mk("x2", "1.0.0.0", 11)) == "unknown"
    # falls back to the version string when there's no fixed version
    a = exeinfo.ExeInfo(path="x1", size=1, file_version="2.0 (build 7)")
    b = exeinfo.ExeInfo(path="x2", size=2, file_version="1.9")
    assert exeinfo.compare(a, b) == "upgrade"


def test_compare_point_release_suffix():
    def mk(path, s, fixed=None, size=10):
        return exeinfo.ExeInfo(path=path, size=size, file_version=s, fixed_version=fixed)
    # pre-0.1.2b builds wrote 0.1.2.0 as the fixed version for 0.1.2, a and b
    v012 = mk("x0", "0.1.2", "0.1.2.0", 1)
    v012a = mk("x1", "0.1.2a", "0.1.2.0", 2)
    v012b = mk("x2", "0.1.2b", "0.1.2.2", 3)
    assert exeinfo.compare(v012a, v012) == "upgrade"
    assert exeinfo.compare(v012b, v012a) == "upgrade"
    assert exeinfo.compare(v012a, v012b) == "downgrade"
    assert exeinfo.compare(mk("x3", "0.1.3", "0.1.3.0"), v012b) == "upgrade"
    assert exeinfo.compare(mk("x4", "0.7.14a"), mk("x5", "0.7.6", size=11)) == "upgrade"


def test_generate_version_info_suffix():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gvi", Path(__file__).resolve().parents[1] / "generate_version_info.py")
    gvi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gvi)
    assert gvi.version_tuple("0.1.2") == (0, 1, 2, 0)
    assert gvi.version_tuple("0.1.2a") == (0, 1, 2, 1)
    assert gvi.version_tuple("0.1.2b") == (0, 1, 2, 2)
    assert gvi.version_tuple("1.0") == (1, 0, 0, 0)
    assert gvi.version_tuple("1.2.3.4") == (1, 2, 3, 4)


def test_replace_reports_old_info_and_identical(env):
    core.install_exe(env["exe"], env["bin"])
    r = core.install_exe(env["exe"], env["bin"], overwrite=True)
    assert r.replaced_info is not None and r.replaced_info.size == env["exe"].stat().st_size
    assert r.comparison == "identical"  # computed before the overwrite, not after


def test_cli_json_includes_version_info(env, capsys):
    ts = int(time.mktime((2024, 1, 2, 3, 4, 0, 0, 0, -1)))
    _fake_pe(env["bin"] / "tool.exe", ts, b"old")
    assert cli.main(["--list", "--json", str(env["exe"])]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["source_info"]["size"] == env["exe"].stat().st_size
    assert data["existing_info"][0]["build_time"] == "2024-01-02 03:04"
    top = data["candidates"][0]
    assert top["has_same_name"] and top["existing_info"]["build_time"] == "2024-01-02 03:04"
    assert top["comparison"] == "unknown"

    args = [str(env["exe"]), "--dest", str(env["bin"]), "--json", "--no-add-to-path"]
    assert cli.main(args) == cli.EXIT_EXISTS
    data = json.loads(capsys.readouterr().out)
    assert data["target_info"]["build_time"] == "2024-01-02 03:04"
    assert data["source_info"] and data["comparison"] == "unknown"
    assert cli.main(args + ["--force"]) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["replaced_info"]["build_time"] == "2024-01-02 03:04"


def test_cli_interactive_shows_comparison(env, capsys):
    _fake_pe(env["bin"] / "tool.exe", 0, b"old")
    answers = iter(["1", "y"])
    r = cli.run_cli(str(env["exe"]), input_fn=lambda _: next(answers),
                    add_to_path=False)
    out = capsys.readouterr().out
    assert r is not None and r.replaced
    assert "already exists:" in out and "new:" in out and "existing:" in out


@pytest.mark.skipif(sys.platform != "win32", reason="version.dll is Windows-only")
def test_cli_replace_message_without_old_version(env, capsys):
    import shutil
    src = env["tmp"] / "downloads" / "tool.exe"
    shutil.copy2(sys.executable, src)          # has a version resource
    _fake_pe(env["bin"] / "tool.exe", 0, b"old")  # has none
    r = cli.run_cli(str(src), str(env["bin"]), overwrite=True, assume_yes=True,
                    add_to_path=False)
    out = capsys.readouterr().out
    assert r is not None and r.replaced
    line = next(l for l in out.splitlines() if l.startswith("Replaced"))
    assert "(no version -> " in line and "?" not in line


def test_cli_yes_requires_source(env, capsys):
    assert cli.main(["--yes", "--cli"]) == cli.EXIT_ERROR

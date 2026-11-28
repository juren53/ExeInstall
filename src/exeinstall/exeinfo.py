"""Read the version and date information embedded in a Windows executable.

Stdlib only. Version strings come from the EXE's version resource (the
Properties > Details tab) via version.dll; the build date is the link
timestamp in the PE file header.

Caveats about the PE timestamp:
- Reproducible builds (Go, many Windows system files) store 0 or a hash there;
  :func:`get_exe_info` reports ``build_time=None`` when the value isn't a
  plausible date.
- Packagers such as PyInstaller ship a prebuilt bootloader, so the timestamp
  is when the bootloader was linked, not when the app was packaged.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, "os.PathLike[str]"]

_STRING_FIELDS = {
    "file_version": "FileVersion",
    "product_version": "ProductVersion",
    "product_name": "ProductName",
    "company_name": "CompanyName",
    "file_description": "FileDescription",
}
_EARLIEST_PLAUSIBLE = _dt.datetime(1990, 1, 1)
_DATE_FMT = "%Y-%m-%d %H:%M"


@dataclass
class ExeInfo:
    """Version and date facts about one executable file."""

    path: str
    size: int
    modified: Optional[str] = None          # file system mtime, "YYYY-MM-DD HH:MM"
    build_time: Optional[str] = None        # PE link timestamp, "YYYY-MM-DD HH:MM"
    file_version: Optional[str] = None      # version-resource string
    product_version: Optional[str] = None
    product_name: Optional[str] = None
    company_name: Optional[str] = None
    file_description: Optional[str] = None
    fixed_version: Optional[str] = None     # numeric "a.b.c.d" from VS_FIXEDFILEINFO

    @property
    def version(self) -> Optional[str]:
        """Best display version: the version string, else the numeric one."""
        return self.file_version or self.product_version or self.fixed_version

    def to_dict(self) -> dict:
        d = asdict(self)
        d["version"] = self.version
        d["size_text"] = format_size(self.size)
        d["summary"] = self.summary()
        return d

    def summary(self) -> str:
        """One line for terminal output."""
        parts = []
        if self.version:
            parts.append(f"version {self.version}")
        name = self.product_name or self.file_description
        if name:
            parts.append(name + (f" ({self.company_name})" if self.company_name else ""))
        if self.build_time:
            parts.append(f"built {self.build_time}")
        if self.modified:
            parts.append(f"modified {self.modified}")
        parts.append(format_size(self.size))
        return ", ".join(parts)


def format_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"  # pragma: no cover


def _pe_timestamp(path: Path) -> Optional[_dt.datetime]:
    try:
        with open(path, "rb") as f:
            dos = f.read(64)
            if len(dos) < 64 or dos[:2] != b"MZ":
                return None
            f.seek(int.from_bytes(dos[0x3C:0x40], "little"))
            hdr = f.read(12)  # "PE\0\0", Machine(2), NumberOfSections(2), TimeDateStamp(4)
    except OSError:
        return None
    if len(hdr) < 12 or hdr[:4] != b"PE\0\0":
        return None
    ts = int.from_bytes(hdr[8:12], "little")
    try:
        when = _dt.datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return None
    if not (_EARLIEST_PLAUSIBLE <= when <= _dt.datetime.now() + _dt.timedelta(days=1)):
        return None  # reproducible-build hash or zero, not a date
    return when


def _version_resource(path: Path) -> dict:
    """Strings + fixed version from the version resource (Windows only)."""
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    try:
        ver = ctypes.WinDLL("version")
    except OSError:
        return {}
    ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                        ctypes.c_void_p]
    ver.GetFileVersionInfoW.restype = wintypes.BOOL
    ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    ver.VerQueryValueW.restype = wintypes.BOOL

    # Always an absolute path: GetFileVersionInfo resolves relative names via the
    # DLL search order, and PyInstaller's SetDllDirectory() drops the CWD from it,
    # so a relative path silently finds nothing in the frozen EXE.
    full = os.path.abspath(path)
    size = ver.GetFileVersionInfoSizeW(full, None)
    if not size:
        return {}
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(full, 0, size, buf):
        return {}

    def query(sub: str):
        ptr, length = ctypes.c_void_p(), wintypes.UINT()
        if ver.VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(length)) \
                and ptr.value and length.value:
            return ptr.value, length.value
        return None, 0

    out: dict = {}
    ptr, length = query("\\")
    if ptr and length >= 6 * 4:
        fixed = (ctypes.c_uint32 * 6).from_address(ptr)
        if fixed[0] == 0xFEEF04BD:  # VS_FIXEDFILEINFO signature
            ms, ls = fixed[2], fixed[3]
            out["fixed_version"] = f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"

    tables = []
    ptr, length = query("\\VarFileInfo\\Translation")
    if ptr:
        pairs = (ctypes.c_uint16 * (length // 2)).from_address(ptr)
        tables = [f"{pairs[i]:04x}{pairs[i + 1]:04x}" for i in range(0, len(pairs) - 1, 2)]
    tables += ["040904b0", "040904e4", "000004b0"]

    for key, name in _STRING_FIELDS.items():
        for table in tables:
            ptr, length = query(f"\\StringFileInfo\\{table}\\{name}")
            if ptr:
                value = ctypes.wstring_at(ptr, length).rstrip("\0").strip()
                if value:
                    out[key] = value
                    break
    return out


def get_exe_info(path: PathLike) -> ExeInfo:
    """Collect version/date info for *path*. Never raises for a readable file;
    fields that can't be determined are None."""
    p = Path(path)
    st = p.stat()
    built = _pe_timestamp(p)
    info = ExeInfo(
        path=str(p),
        size=st.st_size,
        modified=_dt.datetime.fromtimestamp(st.st_mtime).strftime(_DATE_FMT),
        build_time=built.strftime(_DATE_FMT) if built else None,
    )
    for key, value in _version_resource(p).items():
        setattr(info, key, value)
    return info


_SUFFIXED = re.compile(r"^(\d+(?:\.\d+)*)([a-z])$", re.IGNORECASE)


def _parse_version(text: str) -> Optional[tuple]:
    """'1.2.3' -> (1, 2, 3, 0, 0). A trailing point-release letter ranks after
    the plain version: '0.7.14a' -> (0, 7, 14, 0, 1), so 0.1.2 < 0.1.2a < 0.1.2b."""
    token = text.strip().split(" ")[0]
    m = _SUFFIXED.match(token)
    if m:
        nums = [int(n) for n in m.group(1).split(".")][:4]
        letter = ord(m.group(2).lower()) - ord("a") + 1
    else:
        nums = [int(n) for n in re.findall(r"\d+", token)[:4]]
        letter = 0
    if not nums:
        return None
    return tuple(nums + [0] * (4 - len(nums)) + [letter])


def _version_tuple(info: ExeInfo) -> Optional[tuple]:
    text = info.file_version or info.product_version
    # A lettered version string ("0.1.2a") is more precise than the numeric
    # VS_FIXEDFILEINFO, which older builds wrote as 0.1.2.0 for 0.1.2, a and b.
    if text and _SUFFIXED.match(text.strip().split(" ")[0]):
        return _parse_version(text)
    fixed = info.fixed_version
    if fixed and fixed != "0.0.0.0":
        return _parse_version(fixed)
    return _parse_version(text) if text else None


def _same_bytes(a: Path, b: Path, chunk: int = 1 << 20) -> bool:
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(chunk), fb.read(chunk)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def compare(new: ExeInfo, old: ExeInfo) -> str:
    """How *new* relates to the *old* file it would replace.

    One of: ``"identical"`` (same bytes), ``"upgrade"``, ``"downgrade"``,
    ``"same version"`` (version equal, bytes differ), ``"unknown"`` (no
    usable version in one of them).
    """
    if new.size == old.size and _same_bytes(Path(new.path), Path(old.path)):
        return "identical"
    a, b = _version_tuple(new), _version_tuple(old)
    if a is None or b is None:
        return "unknown"
    if a > b:
        return "upgrade"
    if a < b:
        return "downgrade"
    return "same version"


#: Human wording for :func:`compare` results.
COMPARISON_TEXT = {
    "identical": "identical file (nothing would change)",
    "upgrade": "newer version",
    "downgrade": "OLDER version (downgrade)",
    "same version": "same version, different file",
    "unknown": "versions can't be compared",
}

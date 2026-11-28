"""
Generate the Windows version resources (EXE Properties > Details tab) for
ExeInstall.exe and ExeInstallGui.exe from src/exeinstall/constants.py.
Run before building: python generate_version_info.py   (build_exe.ps1 does this)
"""

import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CONSTANTS_PATH = os.path.join(HERE, 'src', 'exeinstall', 'constants.py')

TARGETS = {
    # output file              (EXE file name,        description,            internal name)
    'version_info_cli.txt': ('ExeInstall.exe',    'ExeInstall',           'ExeInstall'),
    'version_info_gui.txt': ('ExeInstallGui.exe', 'ExeInstall (GUI)',     'ExeInstallGui'),
}


def read_constant(name: str) -> str:
    with open(CONSTANTS_PATH, encoding='utf-8') as f:
        text = f.read()
    m = re.search(rf'^{name}\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    if not m:
        raise RuntimeError(f"{name} not found in constants.py")
    return m.group(1)


def version_tuple(v: str) -> tuple:
    """'0.1.2' -> (0, 1, 2, 0); a point-release letter becomes the 4th field:
    '0.1.2a' -> (0, 1, 2, 1), '0.1.2b' -> (0, 1, 2, 2). Keeps the numeric
    FILEVERSION ordered the same way as the ATW/VTW version strings."""
    parts = [int(re.sub(r'[^0-9].*$', '', x) or 0) for x in v.split('.')]
    m = re.search(r'\d([a-z])$', v.strip().lower())
    if m and len(parts) < 4:
        while len(parts) < 3:
            parts.append(0)
        parts.append(ord(m.group(1)) - ord('a') + 1)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def write_version_info(out_name: str, exe: str, desc: str, internal: str,
                       version: str, org: str, year: str) -> None:
    vt = version_tuple(version)
    content = f"""\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [StringStruct(u'CompanyName',      u'{org}'),
           StringStruct(u'FileDescription',  u'{desc}'),
           StringStruct(u'FileVersion',      u'{version}'),
           StringStruct(u'InternalName',     u'{internal}'),
           StringStruct(u'LegalCopyright',   u'Copyright (c) {year} {org}'),
           StringStruct(u'OriginalFilename', u'{exe}'),
           StringStruct(u'ProductName',      u'ExeInstall'),
           StringStruct(u'ProductVersion',   u'{version}')])
      ]),
    VarFileInfo([VarStruct(u'Translation', [0x0409, 1200])])
  ]
)
"""
    with open(os.path.join(HERE, out_name), 'w', encoding='utf-8') as f:
        f.write(content)
    print(f"{out_name} written  ({exe} {version} -> {vt})")


if __name__ == '__main__':
    version = read_constant('APP_VERSION')
    org = read_constant('APP_ORGANIZATION')
    year = read_constant('APP_TIMESTAMP')[:4]
    for out_name, (exe, desc, internal) in TARGETS.items():
        write_version_info(out_name, exe, desc, internal, version, org, year)

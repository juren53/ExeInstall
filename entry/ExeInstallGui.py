"""PyInstaller entry point for ExeInstallGui.exe (windowed Qt6 front end).

The GUI drives ExeInstall.exe, which must sit in the same folder.
"""
import sys

from exeinstall.gui import main

if __name__ == "__main__":
    sys.exit(main())

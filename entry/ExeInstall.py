"""PyInstaller entry point for ExeInstall.exe (console CLI)."""
import sys

from exeinstall.cli import main

if __name__ == "__main__":
    sys.exit(main())

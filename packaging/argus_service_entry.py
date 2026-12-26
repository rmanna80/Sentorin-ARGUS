"""Entry point for the frozen service (PyInstaller)."""
import multiprocessing
import sys
from argus.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())

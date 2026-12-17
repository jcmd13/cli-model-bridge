"""Renamed to cli_model_bridge.py in v1.2.0.

This file only exists so startup shortcuts created by v1.1.0 keep working after an update.
Re-run install-startup.ps1 to switch to the new name; after that this file is not used.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cli_model_bridge import main  # noqa: E402

if __name__ == "__main__":
    main()

"""Separate bundled read-only assets from persistent user data."""
import os
import sys
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
if os.environ.get("SWISSNC_DATA_DIR"):
    DATA = Path(os.environ["SWISSNC_DATA_DIR"])
elif getattr(sys, "frozen", False):
    DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SwissNC"
else:
    DATA = ROOT / "data"


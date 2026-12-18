"""Python runs this by itself at startup in every program that the test suite starts (db_guard.py sets PYTHONPATH)."""

import importlib.util
import os
import sys
import traceback
from pathlib import Path

try:
    spec = importlib.util.spec_from_file_location("db_guard", Path(__file__).resolve().parents[1] / "db_guard.py")
    guard = importlib.util.module_from_spec(spec)
    sys.modules["db_guard"] = guard
    spec.loader.exec_module(guard)
    guard.install()
except BaseException:
    # Python would otherwise print this and continue without protection.
    traceback.print_exc()
    sys.stderr.flush()
    os._exit(3)

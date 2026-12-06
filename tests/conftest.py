"""Tests never touch the real data/tamara.db (audit log, purchases): point the app at a throwaway database
before any project module is imported."""
import os
import tempfile
from pathlib import Path

os.environ["TAMARA_DB"] = str(Path(tempfile.mkdtemp(prefix="tamara-test-")) / "test.db")

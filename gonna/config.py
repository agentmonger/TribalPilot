"""Runtime config — everything else is decided by the agents."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DB_FILE = Path(os.getenv("GONNA_DB", ROOT / "gonna.db"))
UPLOADS_DIR = Path(os.getenv("GONNA_UPLOADS", ROOT / "uploads"))
STATIC = Path(__file__).resolve().parent / "static"

OLLAMA_URL = os.getenv("GONNA_OLLAMA", "http://localhost:11434")
MODEL = os.getenv("GONNA_MODEL", "llama3.1:8b")

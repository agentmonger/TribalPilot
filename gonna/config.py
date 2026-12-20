"""Runtime config — the ONLY place org knobs live.

Everything below reads a GONNA_* environment variable. docker compose
automatically picks up `.env` in the project root, so an org edits
`.env` once (see .env.example) and the whole app follows — no code
changes, no compose edits.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DB_FILE = Path(os.getenv("GONNA_DB", ROOT / "gonna.db"))
UPLOADS_DIR = Path(os.getenv("GONNA_UPLOADS", ROOT / "uploads"))
STATIC = Path(__file__).resolve().parent / "static"

# --- LLM (Ollama) ---
OLLAMA_URL = os.getenv("GONNA_OLLAMA", "http://localhost:11434").rstrip("/")
MODEL = os.getenv("GONNA_MODEL", "llama3.1:8b")
AGENT_OFF = os.getenv("GONNA_AGENT", "").lower() == "off"
AGENT_MAX_STEPS = int(os.getenv("GONNA_AGENT_STEPS", "10"))
AGENT_MAX_SECS = float(os.getenv("GONNA_AGENT_SECS", "90"))
# intake digests whole documents (many tool calls) — it gets a
# larger budget than the answer agent's quick questions
INTAKE_MAX_STEPS = int(os.getenv("GONNA_INTAKE_STEPS", "16"))
INTAKE_MAX_SECS = float(os.getenv("GONNA_INTAKE_SECS", "240"))
WHISPER = os.getenv("GONNA_WHISPER", "base")

# --- org identity + email confirmation ---
# BASE_URL is used inside confirmation links — set it to whatever
# address users reach this deployment on.
BASE_URL = os.getenv("GONNA_BASE_URL", "http://localhost:8200").rstrip("/")
SMTP_HOST = os.getenv("GONNA_SMTP_HOST", "")
SMTP_PORT = int(os.getenv("GONNA_SMTP_PORT", "587"))
SMTP_USER = os.getenv("GONNA_SMTP_USER", "")
SMTP_PASS = os.getenv("GONNA_SMTP_PASS", "")
SMTP_FROM = os.getenv("GONNA_SMTP_FROM", "") or SMTP_USER
SMTP_TLS = os.getenv("GONNA_SMTP_TLS", "1").lower() not in ("0", "false", "no")

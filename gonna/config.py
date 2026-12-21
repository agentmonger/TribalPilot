# Copyright (C) 2026 gonna contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime config — the ONLY place org knobs live.

Everything below reads a GONNA_* environment variable. docker compose
automatically picks up `.env` in the project root, so an org edits
`.env` once (see .env.example) and the whole app follows — no code
changes, no compose edits.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _env(name: str, default: str, cast=int):
    """int/float env var with a safe fallback — a typo'd .env value
    logs a warning instead of crashing the app at import."""
    v = os.getenv(name)
    if v is None:
        return cast(default)
    try:
        return cast(v)
    except ValueError:
        print(f"gonna config: bad {name}={v!r} — using {default}",
              file=sys.stderr)
        return cast(default)


ROOT = Path(__file__).resolve().parent.parent

DB_FILE = Path(os.getenv("GONNA_DB", ROOT / "gonna.db"))
UPLOADS_DIR = Path(os.getenv("GONNA_UPLOADS", ROOT / "uploads"))
STATIC = Path(__file__).resolve().parent / "static"

# --- LLM (Ollama) ---
OLLAMA_URL = os.getenv("GONNA_OLLAMA", "http://localhost:11434").rstrip("/")
MODEL = os.getenv("GONNA_MODEL", "llama3.1:8b")
AGENT_OFF = os.getenv("GONNA_AGENT", "").lower() == "off"
AGENT_MAX_STEPS = _env("GONNA_AGENT_STEPS", "10")
AGENT_MAX_SECS = _env("GONNA_AGENT_SECS", "90", float)
# intake digests whole documents (many tool calls) — it gets a
# larger budget than the answer agent's quick questions
INTAKE_MAX_STEPS = _env("GONNA_INTAKE_STEPS", "16")
INTAKE_MAX_SECS = _env("GONNA_INTAKE_SECS", "240", float)
WHISPER = os.getenv("GONNA_WHISPER", "base")

# --- in-memory state caps (multi-user deployments) ---
MAX_SESSIONS = _env("GONNA_MAX_SESSIONS", "500")   # live chat
                                                           # histories
HISTORY_TURNS = _env("GONNA_HISTORY_TURNS", "20")  # turns kept
                                                           # per session
HISTORY_CHARS = _env("GONNA_HISTORY_CHARS", "500")  # user text stored
                                                           # per turn
MAX_TOKENS = _env("GONNA_MAX_TOKENS", "1000")      # live login
                                                           # tokens

# --- agent context budgets (chars injected into prompts; lower =
# faster CPU inference, higher = more facts the agent sees) ---
CTX_FACTS = _env("GONNA_CTX_FACTS", "3000")    # facts → answer
CTX_DOC = _env("GONNA_CTX_DOC", "12000")       # doc/link → intake
CTX_SEARCH = _env("GONNA_CTX_SEARCH", "8000")  # search results
SNIP_CHARS = _env("GONNA_SNIP_CHARS", "4000")  # text per fact

# --- model + ops ---
TEMPERATURE = _env("GONNA_TEMPERATURE", "0.1", float)
HEALTH_SECS = _env("GONNA_HEALTH_SECS", "30", float)  # ollama up()
                                                         # cache
HEALTH_TIMEOUT = _env("GONNA_HEALTH_TIMEOUT", "3", float)  # up() http
                                                         # timeout

# --- ingestion limits ---
MAX_UPLOAD_MB = _env("GONNA_MAX_UPLOAD_MB", "25")
DOC_CHARS = _env("GONNA_DOC_CHARS", "20000")    # upload text
                                                        # inlined
FETCH_BYTES = _env("GONNA_FETCH_BYTES", "2000000")
FETCH_TIMEOUT = _env("GONNA_FETCH_TIMEOUT", "15")
CLONE_TIMEOUT = _env("GONNA_CLONE_TIMEOUT", "60")
REPO_FILE_BYTES = _env("GONNA_REPO_FILE_BYTES", "200000")
REPO_FILES = _env("GONNA_REPO_FILES", "8")            # files per glob
                                                    # pattern

# --- security ---
PBKDF2_ITERS = _env("GONNA_PBKDF2_ITERS", "60000")
# bootstrap identities — superadmins are auto-provisioned with the
# default password on first open; this set grants them project
# creation + admin-on-everything. Lowercased (usernames are lowered).
SUPERADMINS = {e.strip().lower()
               for e in os.getenv("GONNA_SUPERADMINS", "").split(",")
               if e.strip()}
# accounts are provisioned by admins — no public signup. A new
# account starts on this password and is forced to change it at
# first login. Set a real one in .env — never ship "changeme".
DEFAULT_PASSWORD = os.getenv("GONNA_DEFAULT_PASSWORD", "changeme")

# --- org identity + email confirmation ---
# BASE_URL is used inside confirmation links — set it to whatever
# address users reach this deployment on.
BASE_URL = os.getenv("GONNA_BASE_URL", "http://localhost:8200").rstrip("/")
SMTP_HOST = os.getenv("GONNA_SMTP_HOST", "")
SMTP_PORT = _env("GONNA_SMTP_PORT", "587")
SMTP_USER = os.getenv("GONNA_SMTP_USER", "")
SMTP_PASS = os.getenv("GONNA_SMTP_PASS", "")
SMTP_FROM = os.getenv("GONNA_SMTP_FROM", "") or SMTP_USER
SMTP_TLS = os.getenv("GONNA_SMTP_TLS", "1").lower() not in ("0", "false", "no")

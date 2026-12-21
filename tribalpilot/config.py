# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime config — the ONLY place org knobs live.

Everything below reads a TRIBALPILOT_* environment variable. docker compose
automatically picks up `.env` in the project root, so an org edits
`.env` once (see .env.example) and the whole app follows — no code
changes, no compose edits.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


def _get(name: str) -> str | None:
    return os.getenv(f"TRIBALPILOT_{name}")


def _ostr(name: str, default: str) -> str:
    v = _get(name)
    return v if v is not None else default


def _env(name: str, default: str, cast=int):
    """int/float env var with a safe fallback — a typo'd .env value
    logs a warning instead of crashing the app at import."""
    v = _get(name)
    if v is None:
        return cast(default)
    try:
        return cast(v)
    except ValueError:
        log.warning("config: bad TRIBALPILOT_%s=%r — using %s",
                    name, v, default)
        return cast(default)


ROOT = Path(__file__).resolve().parent.parent

DB_FILE = Path(_ostr("DB", ROOT / "tribalpilot.db"))
UPLOADS_DIR = Path(_ostr("UPLOADS", ROOT / "uploads"))
STATIC = Path(__file__).resolve().parent / "static"

# --- LLM (any provider: ollama | openai-compatible | anthropic) ---
LLM_PROVIDER = _ostr("LLM_PROVIDER", "ollama").lower()
# generic override wins; TRIBALPILOT_LLM_<PROVIDER>_BASE_URL supplies
# the per-provider default (compose sets host.docker.internal for
# ollama); empty hands the adapter its own SDK default
LLM_BASE_URL = _ostr("LLM_BASE_URL", "").rstrip("/")
LLM_PROVIDER_BASE = _ostr(f"LLM_{LLM_PROVIDER.upper()}_BASE_URL",
                        "").rstrip("/")
LLM_API_KEY = _get("LLM_API_KEY") or None    # "" → None so SDK env-var fallbacks still work
# same layering: TRIBALPILOT_MODEL wins, then the provider-scoped
# TRIBALPILOT_LLM_<PROVIDER>_MODEL, then the built-in default —
# which only suits the default provider (prompts are tuned on it)
MODEL = (_get("MODEL")
         or _get(f"LLM_{LLM_PROVIDER.upper()}_MODEL")
         or "llama3.1:8b")
AGENT_OFF = _ostr("AGENT", "").lower() == "off"
AGENT_MAX_STEPS = _env("AGENT_STEPS", "10")
AGENT_MAX_SECS = _env("AGENT_SECS", "90", float)
# intake digests whole documents (many tool calls) — it gets a
# larger budget than the answer agent's quick questions
INTAKE_MAX_STEPS = _env("INTAKE_STEPS", "16")
INTAKE_MAX_SECS = _env("INTAKE_SECS", "240", float)
WHISPER = _ostr("WHISPER", "base")

# --- in-memory state caps (multi-user deployments) ---
MAX_SESSIONS = _env("MAX_SESSIONS", "500")   # live chat
                                                           # histories
HISTORY_TURNS = _env("HISTORY_TURNS", "20")  # turns kept
                                                           # per session
HISTORY_CHARS = _env("HISTORY_CHARS", "500")  # user text stored
                                                           # per turn
MAX_TOKENS = _env("MAX_TOKENS", "1000")      # live login
                                                           # tokens

# --- agent context budgets (chars injected into prompts; lower =
# faster CPU inference, higher = more facts the agent sees) ---
CTX_FACTS = _env("CTX_FACTS", "3000")    # facts → answer
CTX_DOC = _env("CTX_DOC", "12000")       # doc/link → intake
CTX_SEARCH = _env("CTX_SEARCH", "8000")  # search results
SNIP_CHARS = _env("SNIP_CHARS", "4000")  # text per fact

# --- model + ops ---
TEMPERATURE = _env("TEMPERATURE", "0.1", float)
HEALTH_SECS = _env("HEALTH_SECS", "30", float)  # ollama up()
                                                         # cache
HEALTH_TIMEOUT = _env("HEALTH_TIMEOUT", "3", float)  # up() http
                                                         # timeout

# --- ingestion limits ---
MAX_UPLOAD_MB = _env("MAX_UPLOAD_MB", "25")
DOC_CHARS = _env("DOC_CHARS", "20000")    # upload text
                                                        # inlined
FETCH_BYTES = _env("FETCH_BYTES", "2000000")
FETCH_TIMEOUT = _env("FETCH_TIMEOUT", "15")
CLONE_TIMEOUT = _env("CLONE_TIMEOUT", "60")
REPO_FILE_BYTES = _env("REPO_FILE_BYTES", "200000")
REPO_FILES = _env("REPO_FILES", "8")            # files per glob
                                                    # pattern

# --- security ---
PBKDF2_ITERS = _env("PBKDF2_ITERS", "60000")
# bootstrap identities — superadmins are auto-provisioned with the
# default password on first open; this set grants them project
# creation + admin-on-everything. Lowercased (usernames are lowered).
SUPERADMINS = {e.strip().lower()
               for e in _ostr("SUPERADMINS", "").split(",")
               if e.strip()}
# accounts are provisioned by admins — no public signup. A new
# account starts on this password and is forced to change it at
# first login. Set a real one in .env — never ship "changeme".
DEFAULT_PASSWORD = _ostr("DEFAULT_PASSWORD", "changeme")

# --- org identity + email confirmation ---
# BASE_URL is used inside confirmation links — set it to whatever
# address users reach this deployment on.
BASE_URL = _ostr("BASE_URL", "http://localhost:8200").rstrip("/")
SMTP_HOST = _ostr("SMTP_HOST", "")
SMTP_PORT = _env("SMTP_PORT", "587")
SMTP_USER = _ostr("SMTP_USER", "")
SMTP_PASS = _ostr("SMTP_PASS", "")
SMTP_FROM = _ostr("SMTP_FROM", "") or SMTP_USER
SMTP_TLS = _ostr("SMTP_TLS", "1").lower() not in ("0", "false", "no")

# Contributing to TribalPilot

Thanks for helping build TribalPilot — an agentic ops assistant that
learns your applications from an expert and answers questions from the
record. This document covers how to get set up, what we expect in a
contribution, and the contributor license terms (required because the
project is dual-licensed).

## Getting started

```powershell
# Whole stack (FastAPI + agents + UI) — Docker
docker compose up -d --build        # http://localhost:8200
```

Needs an LLM endpoint — Ollama on the host is the default; the container
reaches it via `host.docker.internal`. `TRIBALPILOT_AGENT=off` disables
all agent calls (fallback mode; tests set this automatically).

Every runtime knob is a `TRIBALPILOT_*` env var — copy `.env.example` to
`.env`, edit it, and `docker compose up -d` picks it up.

## Before you open a PR

```bash
python -m pytest tests/ -q          # never touches an LLM
node --check tribalpilot/static/app.js   # if you touched the shared JS
```

- Keep changes focused — one concern per PR.
- Agent *behavior* lives in `tribalpilot/agent/prompts.py` (INTAKE /
  ANSWER); mechanics live in code. Don't move reasoning into code.
- If you change an API contract or a page's inline handlers, extend the
  tests in `tests/` — `test_map_helpers_defined` auto-checks that every
  inline `on*` handler resolves to a defined function.
- Match existing style; don't reformat unrelated code.
- Never commit `.env` files, secrets, or machine-specific config.

## Reporting bugs & requesting features

- **Bugs**: open an issue with repro steps, expected vs actual behavior,
  and your environment (OS, Python version, LLM provider/model).
- **Features**: open an issue or GitHub Discussion first so we can agree
  on direction before you write code.
- **Security**: do NOT open a public issue — see `SECURITY.md`.

## Contributor License Agreement (CLA)

TribalPilot is dual-licensed: **AGPL-3.0** for open-source use, plus a
commercial license for companies that want to embed or re-brand it
without AGPL obligations. For the commercial license to work, the
maintainer must be able to relicense the whole codebase — including
contributions.

By submitting a pull request or otherwise contributing to this
repository, you agree that:

1. **Your contribution is licensed to the project under AGPL-3.0**, like
   the rest of the codebase, so all users keep their AGPL rights.
2. **You grant the TribalPilot maintainer (the `habeshaschool` GitHub
   account owner) a perpetual, worldwide, non-exclusive, royalty-free,
   irrevocable license to use, modify, sublicense, and relicense your
   contribution under any terms**, including commercial/proprietary
   licenses, without further compensation or approval.
3. **You represent that the contribution is your original work** (or
   that you have permission to submit it, e.g. from your employer) and
   that you are legally able to grant the rights above.

If you can't agree to these terms, please don't submit code — issue
reports, docs feedback, and discussions are still welcome.

> Maintainers: we may automate signature collection with the free
> **CLA Assistant** GitHub bot. The terms above are the operative
> agreement either way.

## Style notes

- Python: FastAPI + a Store class over SQLite (`isolation_level=None`
  autocommit — multi-statement ops use explicit `BEGIN IMMEDIATE` +
  `conn.rollback()`; never hold a write txn across an await/stream).
- Frontend: plain HTML/CSS/JS — `app.js`/`app.css` are the shared
  engine; each page is a thin file calling `initShared()` then its own
  init. No framework, no build step.
- Commit messages: imperative, focused on *why* (see `git log` for
  style).

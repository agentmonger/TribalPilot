# <img src="site/logo-agentmonger.png" width="34" align="absmiddle"> TribalPilot — agentic ops assistant

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![CI](https://github.com/agentmonger/TribalPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/agentmonger/TribalPilot/actions/workflows/ci.yml)

A two-agent system that learns one app from an expert and answers
questions about it — any LLM (Ollama, OpenAI-compatible, Claude) +
LangGraph does all the thinking;
code is only persistence, tools, HTTP, and UI.

- **Intake agent** — a signed-in expert teaches via chat, voice,
  files, or doc links. Facts are *staged* in SQLite until the expert
  reviews and hits Apply, so nothing unvetted reaches the registry.
- **Answer agent** — any user question is answered from recorded
  knowledge via read-only tools (Ask is open; Teach requires login).
  Where the record runs out it may reason (connections, org
  conventions, general ops knowledge) — every inferred line is
  labeled `inferred:` and rendered amber in the UI, and a code
  guard relabels any code span that isn't verbatim in the registry.

## Run

```sh
docker compose up -d --build   # http://localhost:8200
```

The app only consumes an LLM endpoint — it installs none. Pick one path:

**a) Have an LLM API already?** Point the app at it in `.env`:

- **Ollama anywhere** — `TRIBALPILOT_LLM_OLLAMA_BASE_URL` (or
  `TRIBALPILOT_LLM_BASE_URL`) = its address (host's Ollama is found
  automatically via `host.docker.internal`; a remote/org server just
  needs the URL)
- **OpenAI-compatible** — `TRIBALPILOT_LLM_PROVIDER=openai` +
  `TRIBALPILOT_LLM_BASE_URL` + `TRIBALPILOT_LLM_API_KEY`
- **Claude** — `TRIBALPILOT_LLM_PROVIDER=anthropic` +
  `TRIBALPILOT_LLM_API_KEY`

Any non-default provider needs a **rebuild**
(`docker compose up -d --build`) — the provider picks which adapter
the image installs; `LLM_PROVIDERS=all` bakes in every adapter.

**b) No LLM ready? Ollama local is two quick commands:**

```sh
# install — any ONE of:
winget install Ollama.Ollama                                   # Windows
curl -fsSL https://ollama.com/install.sh | sh                  # Linux / macOS
docker run -d -p 11434:11434 -v ollama:/root/.ollama ollama/ollama  # any Docker host

# pull the model once (~5 GB — the app itself never downloads one)
ollama pull llama3.1:8b
```

That's the whole setup — `docker compose up` finds a host Ollama
automatically, so you never touch `.env`.

`TRIBALPILOT_AGENT=off` disables all agent calls (fallback mode —
feeds are stored raw).

## Configure

Every runtime knob is a `TRIBALPILOT_*` env var. Copy `.env.example` to
`.env`, edit it, and `docker compose up -d` — compose expands it
automatically:

- **LLM** — `TRIBALPILOT_LLM_PROVIDER`, `TRIBALPILOT_LLM_BASE_URL`, `TRIBALPILOT_LLM_API_KEY`, `TRIBALPILOT_MODEL`, `TRIBALPILOT_WHISPER`
- **Storage** — `TRIBALPILOT_DB`, `TRIBALPILOT_UPLOADS`, `TRIBALPILOT_PORT`
- **Email** — `TRIBALPILOT_BASE_URL` (baked into confirm links) +
  `TRIBALPILOT_SMTP_*` (host/port/user/pass/from/TLS; 587 STARTTLS and
  465 SSL both supported)

Accounts are provisioned, not self-signed-up: a superadmin assigns
project owners, app admins add members, and an unknown email is
created on the spot with `TRIBALPILOT_DEFAULT_PASSWORD` (`changeme` unless
overridden) plus a forced change at first login. Forgot-password
emails a one-shot reset link with SMTP configured; without it the UI
shows the link directly (dev mode).

## Dev

```sh
pip install -e ".[dev]"
python -m pytest          # never touches an LLM
```

## Demo + roadmap

![TribalPilot demo — project map, editor teaches, staged facts, ask](.github/demo.gif)

▶ [Full narrated walkthrough (with audio)](docs/demo.mp4) — projects
& roles, editor teaches, staged facts apply, Ask answers, labeled
inference. Re-record it with the container up:

```sh
python scripts/record_demo.py   # playwright take → demo-take/
python scripts/finish_demo.py   # trim + TTS narration → docs/demo.mp4
```

`docs/ROADMAP.md` lists proposed improvements; `docs/jira-backlog.csv`
is the same backlog in Jira-importable form.

Want a feature? Open a [Discussion](https://github.com/agentmonger/TribalPilot/discussions).
Contributing? See [`CONTRIBUTING.md`](CONTRIBUTING.md) — a CLA applies.

## Licensing

Copyright (C) 2026 TribalPilot contributors.

TribalPilot is free and open source under the **GNU Affero General Public
License v3.0** (AGPL-3.0) — see [`LICENSE`](LICENSE).

**Commercial licenses** are available for companies that want to embed,
re-brand, or host TribalPilot without AGPL obligations. For commercial
licensing inquiries, open a GitHub Discussion or contact the maintainer
via the GitHub profile.

## Attribution

Bring your own LLM — Ollama (default), any OpenAI-compatible
endpoint, or Claude. Model choice and its license are yours.

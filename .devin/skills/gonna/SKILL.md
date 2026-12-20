---
name: gonna
description: How to run, configure, and navigate the gonna two-agent ops-assistant app (FastAPI + LangGraph + Ollama) on this machine.
---

# gonna

Two-agent LangGraph ops assistant: an **intake agent** learns apps from
an expert (chat/voice/files/links → staged facts → Apply commits), an
**answer agent** answers user questions from recorded facts plus
clearly-labeled inference.

## Run

```sh
cd ~/CascadeProjects/gonna
docker compose up -d --build      # http://localhost:8200
```

Requires Ollama on the host with `llama3.1:8b` pulled; the container
reaches it via `host.docker.internal`.

## Configure

Copy `.env.example` → `.env`, edit, `docker compose up -d`. All knobs
are `GONNA_*` vars expanded by compose: LLM (`GONNA_OLLAMA`,
`GONNA_MODEL`, `GONNA_AGENT=off`), budgets (`GONNA_AGENT_STEPS`,
`GONNA_AGENT_SECS` for ask; `GONNA_INTAKE_STEPS`, `GONNA_INTAKE_SECS`
for doc uploads — intake gets more room), whisper (`GONNA_WHISPER`), storage (`GONNA_DB`,
`GONNA_UPLOADS`), and email (`GONNA_BASE_URL`, `GONNA_SMTP_*`).

## Test

```sh
python -m pytest          # GONNA_AGENT=off is set in conftest — never hits Ollama
```

## Verify live

```sh
curl -s http://localhost:8200/api/apps
docker compose exec gonna python -c "from gonna.store import Store; print(Store('/data/gonna.db').apps())"
```

The container has no sqlite3 CLI — inspect the DB with python as above.

## UI

Three tabs: **Ask** (open, session memory, SSE step stream),
**Teach** (login-gated; email signup + confirmation, or "demo user";
facts stage for review → Apply/Discard), **Knowledge** (per-app fact
view). Left rail lists app nodes (hue + abbreviation per name),
`+ new app` (name-twice modal → `POST /api/apps`), and hover-×
delete (type-the-name modal → `DELETE /api/apps/{app}`). Both are
login-gated; the agents never create/delete apps via chat — the
prompts point users at the rail.

## Conventions

- Behavior lives in `gonna/agent/prompts.py` (INTAKE / ANSWER);
  mechanics in code. Agents decide, code only persists/renders.
- Facts are JSON rows keyed by app + free-form category; staged
  buffers live in the `staged` table keyed by user+context.
- Honesty guards: zero-tool answers are re-run; code spans not
  verbatim in the registry are relabeled `inferred:`.

## Demo recording

```sh
python scripts/record_demo.py   # playwright take → demo-take/*.webm
python scripts/finish_demo.py   # trim cuts + SAPI narration → docs/demo.mp4
```

Captions bottom-bar + amber pulses highlight elements; LLM waits are
bracketed as dead-time cuts; narration timestamps shift accordingly.
The take teaches a `cart-svc` app then deletes it via the API —
registry stays clean.

## Backlog

`docs/jira-backlog.csv` — Jira-importable (Admin → System → External
import): done work as closed stories, `docs/ROADMAP.md` items as
open tasks.

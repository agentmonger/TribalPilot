---
name: tribalpilot
description: How to run, configure, and navigate the TribalPilot two-agent ops-assistant app (FastAPI + LangGraph, any LLM) on this machine.
---

# TribalPilot

Two-agent LangGraph ops assistant: an **intake agent** learns apps from
an expert (chat/voice/files/links → staged facts → Apply commits), an
**answer agent** answers user questions from recorded facts plus
clearly-labeled inference.

## Run

```sh
cd ~/CascadeProjects/tribalpilot
docker compose up -d --build      # http://localhost:8200
```

Needs an LLM — Ollama on the host is the default; the container
reaches it via `host.docker.internal`.

## Configure

Copy `.env.example` → `.env`, edit, `docker compose up -d`. All knobs
are `TRIBALPILOT_*` vars expanded by compose: LLM (`TRIBALPILOT_LLM_PROVIDER`/`BASE_URL`/`API_KEY`,
`TRIBALPILOT_MODEL`, `TRIBALPILOT_AGENT=off`), budgets (`TRIBALPILOT_AGENT_STEPS`,
`TRIBALPILOT_AGENT_SECS` for ask; `TRIBALPILOT_INTAKE_STEPS`, `TRIBALPILOT_INTAKE_SECS`
for doc uploads — intake gets more room), whisper (`TRIBALPILOT_WHISPER`), storage (`TRIBALPILOT_DB`,
`TRIBALPILOT_UPLOADS`), and email (`TRIBALPILOT_BASE_URL`, `TRIBALPILOT_SMTP_*`).

## Test

```sh
python -m pytest          # TRIBALPILOT_AGENT=off is set in conftest — never hits an LLM
```

## Verify live

```sh
curl -s http://localhost:8200/api/apps
docker compose exec tribalpilot python -c "from tribalpilot.store import Store; print(Store('/data/tribalpilot.db').apps())"
```

The container has no sqlite3 CLI — inspect the DB with python as above.

## UI

Four pages sharing `tribalpilot/static/app.css` + `app.js`:
**Ask** `/` (open, session memory, SSE step stream),
**Teach** `/teach` (login-gated map scoped to allocated+open apps;
facts stage → Apply/Discard), **Knowledge** `/knowledge` (per-app
fact view, role-gated ✎), **Projects** `/projects` (superadmin only —
select a project from the dropdown, then rename it or
add/remove owners — remove is retype-email confirmed;
`PATCH /api/projects/{name}` also supports replace-all;
unknown owner emails get provisioned).
The map shows draggable app nodes (project-colored, cluster-gravity,
project dropdown + fuzzy search), `+ new app` for reps, hover-× delete
(type-the-name modal). Login lives on the nav — email chip →
change-password/sign-out menu. No public signup: admins provision
accounts (default password, forced change). The agents never
create/delete apps via chat.

## Conventions

- Behavior lives in `tribalpilot/agent/prompts.py` (INTAKE / ANSWER);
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

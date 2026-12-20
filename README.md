# gonna — agentic ops assistant

A two-agent system that learns one app from an expert and answers
questions about it — Llama (Ollama) + LangGraph do all the thinking;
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

Requires Ollama on the host with `llama3.1:8b` pulled; the container
reaches it via `host.docker.internal`. `GONNA_AGENT=off` disables
all agent calls (fallback mode — feeds are stored raw).

## Configure

Every runtime knob is a `GONNA_*` env var. Copy `.env.example` to
`.env`, edit it, and `docker compose up -d` — compose expands it
automatically:

- **LLM** — `GONNA_OLLAMA`, `GONNA_MODEL`, `GONNA_WHISPER`
- **Storage** — `GONNA_DB`, `GONNA_UPLOADS`, `GONNA_PORT`
- **Email** — `GONNA_BASE_URL` (baked into confirm links) +
  `GONNA_SMTP_*` (host/port/user/pass/from/TLS; 587 STARTTLS and
  465 SSL both supported)

Teach access is email signup + password. With SMTP configured the
signup emails a confirmation link; without it the UI shows the link
directly (dev mode). Logins are blocked until confirmed.

## Dev

```sh
pip install -e ".[dev]"
python -m pytest          # never touches Ollama
```

## Demo + roadmap

`docs/demo.mp4` — narrated walkthrough (teach → apply → ask →
labeled inference). Re-record it with the container up:

```sh
python scripts/record_demo.py   # playwright take → demo-take/
python scripts/finish_demo.py   # trim + TTS narration → docs/demo.mp4
```

`docs/ROADMAP.md` lists proposed improvements; `docs/jira-backlog.csv`
is the same backlog in Jira-importable form.

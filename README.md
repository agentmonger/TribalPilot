# gonna — agentic ops assistant

A two-agent system that learns one app from an expert and answers
questions about it — Llama (Ollama) + LangGraph do all the thinking;
code is only persistence, tools, HTTP, and UI.

- **Intake agent** — the expert teaches via chat, voice, files, or
  doc/Confluence/Jira/repo links. The agent saves JSON facts
  (`facts` table, free-form categories) and asks follow-up questions.
- **Answer agent** — any user question is answered from recorded
  knowledge via read-only tools.

## Run

```sh
docker compose up -d --build   # http://localhost:8200
```

Requires Ollama on the host with `llama3.1:8b` pulled; the container
reaches it via `host.docker.internal`. `GONNA_AGENT=off` disables
all agent calls (fallback mode — feeds are stored raw).

## Dev

```sh
pip install -e ".[dev]"
python -m pytest          # never touches Ollama
```

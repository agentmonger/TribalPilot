# Changelog

All notable changes to TribalPilot. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- **LLM is provider-agnostic** — `TRIBALPILOT_LLM_PROVIDER` picks
  `ollama` (default), `openai` (any OpenAI-compatible endpoint:
  OpenAI, Azure, vLLM, LiteLLM…), or `anthropic`; endpoint and key
  via `TRIBALPILOT_LLM_BASE_URL` / `TRIBALPILOT_LLM_API_KEY`
- **Breaking config rename** — `TRIBALPILOT_OLLAMA` is gone; set
  `TRIBALPILOT_LLM_BASE_URL` instead (unset keeps the per-provider
  default: localhost / host.docker.internal for ollama)
- **Provider adapters are pip extras** — `tribalpilot[ollama]`,
  `[openai]`, `[anthropic]` or `[all]`; the Docker build arg
  `LLM_PROVIDERS` (default: `TRIBALPILOT_LLM_PROVIDER`) installs only
  the adapters the image needs

### Added

- Package-wide `logging` — startup config line, warnings on degraded
  paths (bad env value, clone/SMTP/LLM failures), exceptions at error
  boundaries; the LLM health ping logs transitions only
- Landing-page nav carries a `← agentmonger` breadcrumb to the
  umbrella hub at agentmonger.com

## [v0.1.0] — 2026-12-21

First public release. AGPL-3.0.

### Added

- **Two-agent system** (LangGraph + Ollama `llama3.1:8b`) — an intake
  agent learns an app from an expert (chat, voice, files, doc links),
  an answer agent replies from recorded facts plus clearly-labeled
  `inferred:` reasoning
- **Staged facts → expert review** — intake writes to a review buffer;
  nothing reaches the registry until the expert hits Apply
- **Projects + ownership** — apps group into projects; superadmin
  creates/renames projects and assigns owners (`/projects`); owners
  register apps under their project
- **Roles** — superadmin flag plus per-app members
  (admin/editor/viewer); open/memberless apps stay editable by any
  confirmed account
- **Provisioned accounts** — no self-signup; unknown emails are
  provisioned on assignment with a default password + forced change at
  first login; forgot-password reset links (SMTP or dev-mode link)
- **Four-page UI** — Ask `/`, Teach `/teach`, Knowledge `/knowledge`,
  Projects `/projects`; shared engine (`app.js`/`app.css`), nav login
  chip, project-colored app map with cluster gravity + filter
- **Safety modals** — retype-to-confirm on app delete, member remove,
  and owner remove
- **Voice teach/ask** — faster-whisper with silence-hallucination
  guards
- **Honesty guards** — `find_connections` + `get_category_facts`
  tools, verbatim code-span check, amber `inferred:` rendering
- **Narrated demo** — `docs/demo.mp4` + autoplaying `.github/demo.gif`
- **Community** — AGPL-3.0 LICENSE, copyright+SPDX headers,
  CONTRIBUTING.md (dual-license CLA), CODE_OF_CONDUCT, SECURITY,
  FUNDING.yml

### Fixed

- **DB writer-lock leak** — autocommit (`isolation_level=None`) +
  explicit `BEGIN IMMEDIATE`/`conn.rollback()`; a failed write can no
  longer pin the WAL lock and 500 every later write

### Tests

- 43 pytest tests covering store, API, agents, and UI handler wiring

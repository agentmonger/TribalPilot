# Security Policy

## Supported Versions

TribalPilot is pre-1.0. Only the latest `main` branch receives security fixes.

| Version | Supported |
| ------- | --------- |
| `main` (latest) | :white_check_mark: |
| older tags/commits | :x: |

## Reporting a Vulnerability

**Please do not open a public issue for security problems.**

Report privately via either channel:

- **GitHub Security Advisories** (preferred): on the repo page →
  *Security* tab → *Report a vulnerability*. This stays private until a fix
  ships.
- **GitHub**: contact the maintainer via the profile on
  github.com/habeshaschool — include "TribalPilot security" in the
  subject.

Please include:

- Description of the vulnerability and its impact
- Steps to reproduce or a proof of concept
- Affected versions/commit, if known

### What to expect

- **Acknowledgment** within 48 hours
- **Initial assessment** within a week — whether we accept the report and a
  rough fix timeline
- **Credit** in the release notes (unless you'd rather stay anonymous)

We follow coordinated disclosure: we ask that you keep the report private
until we've shipped a fix or mutually agreed on a timeline.

## Scope notes

TribalPilot holds user accounts + bearer tokens (`X-TribalPilot-Token`),
SMTP credentials, an org's private app knowledge, and connects to a
local LLM (Ollama). We especially care about reports involving:

- Credential, token, or registry-data leakage (logs, error messages,
  SSE streams, browser storage)
- Authorization bypasses — acting without a role (teaching on an app
  you're not editor of, managing members/owners, superadmin routes),
  or read/write across account boundaries
- Prompt-injection paths that turn the intake agent's writes into
  unauthorized changes (fact injection into another app, staged-buffer
  manipulation)
- Upload/fetch abuse: file parsing, `fetch_link` SSRF, archive/repo
  ingestion limits
- Any path that lets one session read or mutate another session's data

## Configuration hardening (self-hosters)

- Never commit `.env` — it's gitignored; `.env.example` is the template.
- Set `TRIBALPILOT_SUPERADMINS` and a real `TRIBALPILOT_DEFAULT_PASSWORD`
  (provisioned accounts are forced to change it at first login, but the
  default still gates the first login).
- The container binds `8200` on the host by default; if you expose it,
  put it behind TLS and set `TRIBALPILOT_BASE_URL` to the public URL so
  reset/confirm links use it.

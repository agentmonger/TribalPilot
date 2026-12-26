# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""tribalpilot API — thin HTTP layer over the two agents.

POST /api/ask, /api/ask/stream    → answer agent (stream = SSE steps)
POST /api/transcribe              → audio → editable text only
POST /api/feed, /api/feed/stream  → intake agent, facts staged for review
GET  /api/feed/staged             → pending facts for the session
POST /api/feed/apply, /discard    → commit or drop the staged buffer
GET  /api/apps                    → known apps
GET  /api/knowledge   ?app=       → grouped facts
GET  /                            → static chat UI
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import config
from ..config import (AGENT_MAX_SECS, DB_FILE, DOC_CHARS,
                      HISTORY_CHARS, HISTORY_TURNS, INTAKE_MAX_SECS,
                      MAX_SESSIONS, MAX_TOKENS, MAX_UPLOAD_MB, STATIC,
                      UPLOADS_DIR)
from ..store import Store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = FastAPI(title="TribalPilot", version="0.1.0")
log.info("store: %s | uploads: %s | llm: %s/%s",
         DB_FILE, UPLOADS_DIR, config.LLM_PROVIDER, config.MODEL)


def _ctx() -> Store:
    return Store(DB_FILE)


def _llm():
    try:
        from ..agent.llm import get_llm
        return get_llm()
    except Exception as e:                              # noqa: BLE001
        log.warning("llm unavailable — agent answers off: %s", e)
        return None


# per-session chat memory — user turns + final agent answers only
# (tool chatter is dropped to keep context small); last HISTORY_TURNS.
# OrderedDict = LRU: an active conversation moves to the back on every
# touch, so eviction drops the least-recently-used, never a live one.
from collections import OrderedDict
_SESSIONS: "OrderedDict[str, list]" = OrderedDict()

def _history(sid: str) -> list:
    key = sid or "default"
    h = _SESSIONS.get(key)
    if h is None:
        h = _SESSIONS[key] = []
    else:
        _SESSIONS.move_to_end(key)
    return h


def _staged_ctx(new_app: str, app_hint: str) -> str:
    return "new" if new_app else (app_hint or "")


def _teach_gate(store: Store, user: str, app_hint: str,
                new_app: str) -> str | None:
    """Write-path gate shared by /api/feed + /api/feed/stream.
    Returns an error message or None."""
    if new_app:
        if not store.projects_for_admin(user):
            return ("only project representatives can create apps — "
                    "ask a superadmin to assign you one")
    elif app_hint:
        if app_hint not in store.apps():
            return (f'"{app_hint}" isn\'t registered — a project '
                    "representative creates apps first")
        if not store.can(user, app_hint, "editor"):
            return f'no editor access on "{app_hint}" — ask its admin'
    return None


def _load_staged(store: Store, user: str, ctx: str) -> list:
    """Pending facts hydrated from the DB — survives restarts."""
    return store.stage_list(user, ctx)


def _sync_staged(store: Store, user: str, ctx: str, buf: list) -> None:
    """Persist the buffer after the agent ran: apply deletions the
    agent marked, insert newly proposed facts."""
    live = {s["sid"] for s in store.stage_list(user, ctx)}
    for s in buf:
        if s.get("deleted"):
            store.stage_delete(user, ctx, s["sid"])
        elif s["sid"] not in live:
            store.stage_put(user, ctx, s)


# ---- expert auth: teaching writes the registry, so it needs a login.
# In-memory tokens for now — restart = re-login. Ask stays open.
_TOKENS: "OrderedDict[str, str]" = OrderedDict()


def _user(token: str | None) -> str:
    u = _TOKENS.get(token or "")
    if not u:
        raise HTTPException(401, "login required on the Teach tab")
    if _ctx().needs_pw_change(u):
        # provisioned accounts can't do anything until they've set a
        # real password — /api/auth/password bypasses this on purpose
        raise HTTPException(403, "password change required")
    _TOKENS.move_to_end(token)     # active teachers are never the
    return u                       # LRU eviction candidate


class AuthRequest(BaseModel):
    username: str
    password: str = ""


class PwRequest(BaseModel):
    current: str = ""
    new: str = ""


_RESET_TOKENS: dict[str, str] = {}      # reset token -> email


@app.post("/api/auth/password")
def change_password(req: PwRequest,
                    x_tribalpilot_token: str | None = Header(None)):
    """Set a new password. Forced-change accounts only need `new`
    (their login token is the identity); everyone else must prove the
    current one."""
    name = _TOKENS.get(x_tribalpilot_token or "")
    if not name:
        raise HTTPException(401, "login required")
    store = _ctx()
    if not store.needs_pw_change(name) \
            and store.check_user(name, req.current) != "ok":
        return {"error": "current password is wrong"}
    if len(req.new) < 8:
        return {"error": "need an 8+ char password"}
    if req.new == config.DEFAULT_PASSWORD:
        return {"error": "pick something other than the default"}
    if store.check_user(name, req.new) == "ok":
        return {"error": "new password must differ from the current"}
    store.set_password(name, req.new)
    return {"ok": True}


@app.post("/api/auth/forgot")
def forgot_password(req: AuthRequest):
    """Self-service reset — mails a one-shot token link. Unknown
    emails get the same response (no enumeration)."""
    name = req.username.strip().lower()
    store = _ctx()
    if name in store.all_users():
        token = secrets.token_urlsafe(24)
        if len(_RESET_TOKENS) >= 100:
            _RESET_TOKENS.pop(next(iter(_RESET_TOKENS)))
        _RESET_TOKENS[token] = name
        from ..mail import send_reset
        try:
            dev_link = send_reset(name, token)
            if dev_link is not None:
                return {"ok": True, "dev_reset": dev_link,
                        "message": "no SMTP configured — reset "
                                   "via this link"}
        except Exception as e:                          # noqa: BLE001
            log.exception("password-reset mail to %s failed", name)
            return {"error": f"couldn't send reset mail: {e}"}
    return {"ok": True,
            "message": "if that email is registered, a reset "
                       "link is on its way"}


@app.get("/api/auth/reset", response_class=HTMLResponse)
def reset_form(token: str = ""):
    """The emailed/dev link — a self-contained form that POSTs the
    new password without needing the SPA."""
    if token not in _RESET_TOKENS:
        return HTMLResponse(
            "<p>invalid or already-used reset link</p>",
            status_code=404)
    return HTMLResponse(f"""<p><b>set a new password</b></p>
<form id=f><input id=pw type=password placeholder="new password (8+ chars)" required>
<button>set password</button></form><p id=m></p>
<script>f.onsubmit=async e=>{{e.preventDefault();
const r=await fetch('/api/auth/reset',{{method:'POST',
headers:{{'Content-Type':'application/json'}},
body:JSON.stringify({{token:{token!r},new:pw.value}})}}).then(r=>r.json());
m.innerHTML=r.ok?'password set — <a href="/">log in</a>':(r.error||'failed');}}
</script>""")


class ResetRequest(BaseModel):
    token: str = ""
    new: str = ""


@app.post("/api/auth/reset")
def reset_password(req: ResetRequest):
    name = _RESET_TOKENS.pop(req.token, None)
    if not name:
        return {"error": "invalid or already-used reset link"}
    if len(req.new) < 8 or req.new == config.DEFAULT_PASSWORD:
        return {"error": "need an 8+ char password that isn't "
                         "the default"}
    _ctx().set_password(name, req.new)
    return {"ok": True}


@app.get("/api/auth/confirm", response_class=HTMLResponse)
def confirm(token: str = ""):
    user = _ctx().confirm_user(token)
    if not user:
        return HTMLResponse(
            "<p>invalid or already-used confirmation link</p>",
            status_code=404)
    return HTMLResponse(
        f"<p><b>{user}</b> confirmed — you can log in now.</p>"
        f"<p><a href='/teach'>back to TribalPilot</a></p>")


@app.post("/api/auth/login")
def login(req: AuthRequest):
    name = req.username.strip().lower()
    store = _ctx()
    status = store.check_user(name, req.password)
    if status == "unconfirmed":
        return {"error": "confirm your email first — the link was "
                         "sent when you signed up"}
    if status != "ok":
        return {"error": "wrong email or password"}
    token = secrets.token_hex(16)
    if len(_TOKENS) >= MAX_TOKENS:
        _TOKENS.popitem(last=False)         # evict least-used token
    _TOKENS[token] = name
    return {"token": token, "user": name,
            "must_change": store.needs_pw_change(name)}


@app.post("/api/auth/logout")
def logout(x_tribalpilot_token: str | None = Header(None)):
    _TOKENS.pop(x_tribalpilot_token or "", None)
    return {"ok": True}


def _remember(sid: str, question: str, answer: str):
    from langchain_core.messages import AIMessage, HumanMessage
    h = _history(sid)                # touch first — the active
                                     # session can never evict itself
    while len(_SESSIONS) > MAX_SESSIONS:
        _SESSIONS.popitem(last=False)
    h += [HumanMessage(question), AIMessage(answer)]
    _SESSIONS[sid or "default"] = h[-HISTORY_TURNS:]


class AskRequest(BaseModel):
    question: str
    session_id: str | None = None
    app: str | None = None


def _page(name: str):
    # no-cache = always revalidate (ETag still serves a cheap 304) —
    # browsers must never run a stale UI against a rebuilt container
    return FileResponse(STATIC / name,
                        headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def index():
    return _page("index.html")


@app.get("/teach", include_in_schema=False)
def teach_page():
    return _page("teach.html")


@app.get("/knowledge", include_in_schema=False)
def knowledge_page():
    return _page("knowledge.html")


@app.get("/projects", include_in_schema=False)
def projects_page():
    return _page("projects.html")


def _sse(gen):
    def events():
        for ev in gen:
            yield f"data: {json.dumps(ev, default=str)}\n\n"
    # no-cache + no proxy buffering or SSE stalls behind nginx/docker
    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "X-Accel-Buffering": "no"})


class AppRequest(BaseModel):
    name: str
    project: str = ""


@app.post("/api/apps")
def create_app(req: AppRequest,
               x_tribalpilot_token: str | None = Header(None)):
    """Explicit app creation — the "+ new app" modal. Apps live in a
    project: superadmin creates anywhere, a project admin (rep) only
    in their own projects. The creator becomes the app's admin."""
    user = _user(x_tribalpilot_token)
    name = re.sub(r"\s+", "", req.name.strip().lower())
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", name):
        return {"error": f"\"{req.name}\" isn't a usable app name — "
                         "letters/digits plus -_. and it must start "
                         "with a letter or digit"}
    store = _ctx()
    if name in store.apps():
        return {"error": f'"{name}" already exists'}
    project = req.project.strip().lower()
    # rep check before existence — strangers can't enumerate
    # project names off the error shape
    if project not in store.projects_for_admin(user):
        raise HTTPException(
            403, f'you\'re not a representative of "{project}"')
    if project not in store.projects():
        return {"error": f'no project "{req.project}" — ask a '
                         "superadmin to create it"}
    store.add_app(name, {"created_by": user}, project=project)
    store.set_member(name, user, "admin")
    return {"ok": True, "app": name, "project": project}


@app.post("/api/ask")
def ask(req: AskRequest):
    from ..agent.answer import ask as run
    sid = f"{req.session_id}:{req.app or ''}"
    r = run(req.question, _ctx(), _llm(),
            history=list(_history(sid)), focus=req.app)
    _remember(sid, req.question, r.get("answer", ""))
    return r


@app.post("/api/ask/stream")
def ask_stream(req: AskRequest):
    from ..agent.answer import ask_stream as run
    sid = f"{req.session_id}:{req.app or ''}"

    def gen():
        final = ""
        try:
            for ev in run(req.question, _ctx(), _llm(),
                          history=list(_history(sid)), focus=req.app):
                if ev["type"] == "answer":
                    final = ev.get("text", "")
                yield ev
        finally:
            if final:            # remember even on client disconnect
                _remember(sid, req.question, final)

    return _sse(gen())


_MAX_UPLOAD = MAX_UPLOAD_MB * 1024 * 1024   # audio clips + docs


def _save_upload(up: UploadFile) -> Path | None:
    """Stream an upload to UPLOADS_DIR under a unique sanitized name —
    two users uploading 'notes.md' must not clobber each other.
    Capped at _MAX_UPLOAD. Returns None when over the cap."""
    UPLOADS_DIR.mkdir(exist_ok=True)
    dest = UPLOADS_DIR / (secrets.token_hex(8) + "-" +
                          Path(up.filename or "upload.bin").name)
    size = 0
    with dest.open("wb") as f:
        while chunk := up.file.read(1 << 20):
            size += len(chunk)
            if size > _MAX_UPLOAD:
                dest.unlink(missing_ok=True)
                return None
            f.write(chunk)
    return dest


@app.post("/api/transcribe")
async def transcribe_audio(audio: UploadFile = File(...)):
    """Audio → text only. The UI puts the transcript in the input
    box so the user can fix mishears before sending."""
    dest = _save_upload(audio)
    if dest is None:
        return {"error": f"audio too large ({MAX_UPLOAD_MB} MB cap)"}
    try:
        from ..learn.transcribe import transcribe
        return {"text": transcribe(dest)}
    except Exception as e:                              # noqa: BLE001
        log.exception("audio transcribe failed")
        return {"error": f"couldn't transcribe audio: {e}"}
    finally:
        dest.unlink(missing_ok=True)   # clips aren't kept


def _feed_parts(notes: str, link: str,
                file: UploadFile | None) -> tuple[list, str | None]:
    """notes/link/file → [(text, source)]. Returns ([], err) on
    empty input or an oversized file."""
    parts = []
    if notes.strip():
        parts.append((notes, "expert"))
    if link.strip():
        url = link.strip()
        try:
            # inline the content like a file upload — small models
            # record inlined text far more reliably than they use
            # the fetch_link tool's indirection
            from ..learn.fetch import fetch_text
            body = fetch_text(url)
            if (not body.strip()
                    or body.startswith(("clone failed", "only http"))):
                raise ValueError(body)
            parts.append((f"[link: {url}]\n{body[:DOC_CHARS]}", "link"))
        except Exception:
            # fetch failed — hand the URL to the agent's fetch_link
            # tool instead so it can retry/inspect live
            parts.append((f"Expert shared this link — fetch and "
                          f"learn it: {url}", "link"))
    if file and file.filename:
        dest = _save_upload(file)
        if dest is None:
            return [], f"file too large ({MAX_UPLOAD_MB} MB cap)"
        try:
            # read only what we inline — not the whole upload
            with dest.open("r", errors="replace") as f:
                text = f.read(DOC_CHARS)
        finally:
            dest.unlink(missing_ok=True)   # text is inlined; the
                                           # file itself isn't kept
        parts.append((f"[file: {file.filename}]\n{text}", "file"))
    if not parts:
        return [], "nothing to learn from"
    return parts, None


@app.post("/api/feed")
async def feed(notes: str = Form(""),
               link: str = Form(""),
               app_hint: str = Form(""),
               new_app: str = Form(""),
               session_id: str = Form(""),
               file: UploadFile | None = File(None),
               x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    from ..agent.intake import feed as run
    store = _ctx()
    gate = _teach_gate(store, user, app_hint, new_app)
    if gate:
        return {"error": gate}
    parts, err = _feed_parts(notes, link, file)
    if err:
        return {"error": err}
    llm = _llm()
    ctx = _staged_ctx(new_app, app_hint)
    sid = f"teach:{user}:{session_id}:{ctx}"
    buf = _load_staged(store, user, ctx)
    hint = ("NEW app the expert is starting — do NOT attach facts "
            "to any existing app; ask for its name if they haven't "
            "given it") if new_app else app_hint
    replies, saved, tools = [], [], []
    for text, source in parts:
        if not text.strip():
            continue
        r = run(text, store, llm, source=source, hint=hint,
                history=list(_history(sid)), staged=buf,
                focus=app_hint)
        replies.append(r["reply"])
        saved += r.get("saved", [])
        tools += r.get("tools_used", [])
        _remember(sid, text[:HISTORY_CHARS], r["reply"])
    _sync_staged(store, user, ctx, buf)
    return {"reply": "\n\n".join(replies), "saved": saved,
            "tools_used": tools}


@app.post("/api/feed/stream")
async def feed_stream(notes: str = Form(""),
                      link: str = Form(""),
                      app_hint: str = Form(""),
                      new_app: str = Form(""),
                      session_id: str = Form(""),
                      file: UploadFile | None = File(None),
                      x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    from ..agent.intake import feed_stream as run
    gate = _teach_gate(_ctx(), user, app_hint, new_app)
    if gate:
        def err_gen():
            yield {"type": "answer", "text": gate}
        return _sse(err_gen())
    hint = ("NEW app the expert is starting — do NOT attach facts "
            "to any existing app; ask for its name if they haven't "
            "given it") if new_app else app_hint
    parts, feed_err = _feed_parts(notes, link, file)

    def gen():
        store = _ctx()
        llm = _llm()
        ctx = _staged_ctx(new_app, app_hint)
        sid = f"teach:{user}:{session_id}:{ctx}"
        buf = _load_staged(store, user, ctx)
        if not parts:
            yield {"type": "answer",
                   "text": feed_err or "nothing to learn from"}
            return
        for text, source in parts:
            if not text.strip():
                continue
            yield {"type": "step",
                   "text": f"learning from {source}…"}
            final = ""
            try:
                for ev in run(text, store, llm, source=source,
                              hint=hint,
                              history=list(_history(sid)),
                              staged=buf, focus=app_hint):
                    if ev["type"] == "answer":
                        final = ev.get("text", "")
                    yield ev
            finally:
                # a client disconnect (GeneratorExit) still records
                # the turn + persists staged facts
                _remember(sid, text[:HISTORY_CHARS], final)
                _sync_staged(store, user, ctx, buf)

    return _sse(gen())


# ---- staged-facts review: the intake agent proposes, the expert applies

@app.get("/api/feed/staged")
def feed_staged(app_hint: str = "", new_app: str = "",
                x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    return _ctx().stage_list(user, _staged_ctx(new_app, app_hint))


@app.get("/api/feed/pending")
def feed_pending(x_tribalpilot_token: str | None = Header(None)):
    """Every context with unapplied facts — the resume prompt."""
    return _ctx().stage_pending(_user(x_tribalpilot_token))


@app.post("/api/feed/apply")
def feed_apply(app_hint: str = Form(""), new_app: str = Form(""),
               x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    ctx = _staged_ctx(new_app, app_hint)
    store = _ctx()
    pending = store.stage_list(user, ctx)
    if ctx == "new":
        # a "teach a new app" buffer names an app that may not be
        # registered yet (the + new app modal usually creates it up
        # front, but resumed 'new' sessions predate it) — register
        # under the rep's first project or the facts skip forever
        reps = store.projects_for_admin(user)
        for s in pending:
            if s["app"] not in store.apps() and reps:
                store.add_app(s["app"], {"created_by": user},
                              project=reps[0])
                store.set_member(s["app"], user, "admin")
    # apply only what the user may write: editor+ on a registered
    # (or open/memberless) app — anything else stays staged and is
    # reported back as skipped
    allowed = [s for s in pending if s["app"] in store.apps()
               and store.can(user, s["app"], "editor")]
    saved = []
    for s in allowed:
        if s["data"].get("delete") is not None:
            # a staged deletion proposal — the row's app is the fact's
            # owner, so the `allowed` filter already permission-checked
            store.delete_fact(int(s["data"]["delete"]))
            saved.append({"id": int(s["data"]["delete"]),
                          "app": s["app"], "category": "delete"})
        else:
            saved.append({"id": store.save_fact(
                              s["app"], s["category"], s["data"], user),
                          "app": s["app"], "category": s["category"]})
    for s in allowed:
        store.stage_delete(user, ctx, s["sid"])
    return {"applied": len(saved), "saved": saved,
            "skipped": len(pending) - len(allowed)}


@app.post("/api/feed/discard")
def feed_discard(app_hint: str = Form(""), new_app: str = Form(""),
                 x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    return {"discarded": _ctx().stage_clear(
        user, _staged_ctx(new_app, app_hint))}


@app.get("/api/config")
def client_config():
    """UI-facing knobs — how long the client should wait before
    unlocking a stuck input (server budget + margin for stream/serialize)."""
    return {"agent_secs": AGENT_MAX_SECS,
            "intake_secs": INTAKE_MAX_SECS}


@app.get("/api/apps")
def apps():
    return _ctx().apps()


@app.get("/api/graph")
def graph():
    store = _ctx()
    return {"apps": store.apps(), "links": store.links(),
            "projects": store.app_projects()}


@app.delete("/api/apps/{name}")
def delete_app(name: str, x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if name not in store.apps():
        return {"error": f"no app '{name}'"}
    if not store.can(user, name, "admin"):
        raise HTTPException(403, f'"{name}" needs an app admin')
    r = store.delete_app(name)
    if not r["deleted"]:
        return {"error": f"no app '{name}'"}
    # drop in-memory chat history scoped to the app too
    for k in [k for k in _SESSIONS
              if k.endswith(f":{name}") or f":{name}:" in k]:
        _SESSIONS.pop(k, None)
    return r


@app.get("/api/knowledge")
def knowledge(app: str = "",
              x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if app:
        if not store.can(user, app, "viewer"):
            raise HTTPException(
                403, f'"{app}" isn\'t allocated to you')
        return store.knowledge(app)
    visible = set(store.apps_for(user)) | set(store.open_apps())
    return {a: c for a, c in store.knowledge().items()
            if a in visible}


@app.get("/api/facts")
def app_facts(app: str = "",
              x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if app and store.can(user, app, "viewer"):
        # project only what the UI uses — teacher emails (source)
        # and timestamps never leave the server
        return [{"id": r["id"], "app": r["app"],
                 "category": r["category"], "data": r["data"]}
                for r in store.facts(app)]
    return []


# ---- access model ------------------------------------------------

@app.get("/api/my/access")
def my_access(x_tribalpilot_token: str | None = Header(None)):
    """One call that drives all client-side gating."""
    user = _user(x_tribalpilot_token)
    store = _ctx()
    sup = store.is_super(user)
    apps = store.apps_for(user)
    projects = store.projects_for_admin(user)
    manageable = sup or bool(projects) or "admin" in apps.values()
    return {"super": sup, "apps": apps, "projects": projects,
            "open": store.open_apps(),
            "users": store.all_users() if manageable else []}


@app.get("/api/projects")
def list_projects(x_tribalpilot_token: str | None = Header(None)):
    """Super sees every project; a rep sees only their own."""
    user = _user(x_tribalpilot_token)
    store = _ctx()
    names = (store.projects() if store.is_super(user)
             else store.projects_for_admin(user))
    return [{"name": n, "admins": store.project_admins(n)}
            for n in names]


class ProjectRequest(BaseModel):
    name: str


def _super(store: Store, user: str):
    if not store.is_super(user):
        raise HTTPException(403, "superadmin only")


@app.post("/api/projects")
def create_project(req: ProjectRequest,
                   x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    _super(store, user)
    name = re.sub(r"\s+", "", req.name.strip().lower())
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", name):
        return {"error": "project names follow the app rule — "
                         "letters/digits plus -_."}
    if not store.add_project(name, user):
        return {"error": f'"{name}" already exists'}
    return {"ok": True, "project": name}


class RepRequest(BaseModel):
    username: str


@app.post("/api/projects/{name}/admins")
def add_rep(name: str, req: RepRequest,
            x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    _super(store, user)
    if name not in store.projects():
        return {"error": f'no project "{name}"'}
    rep = req.username.strip().lower()
    provisioned = rep not in store.all_users()
    # no public signup → allocating an email provisions the account
    # (default password, forced change at first login)
    if provisioned and not store.provision_user(rep):
        return {"error": f'"{rep}" isn\'t a usable email'}
    store.set_project_admin(name, rep)
    return {"ok": True, "project": name, "rep": rep,
            "provisioned": provisioned}


@app.delete("/api/projects/{name}/admins/{member}")
def del_rep(name: str, member: str,
            x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    _super(store, user)
    return {"removed": store.remove_project_admin(name, member.lower())}


class ProjectPatch(BaseModel):
    name: str = ""        # rename
    rep: str = ""         # set sole representative ("change owner")


@app.patch("/api/projects/{name}")
def patch_project(name: str, req: ProjectPatch,
                  x_tribalpilot_token: str | None = Header(None)):
    """Superadmin: rename a project and/or replace its rep. Both are
    atomic in the store — apps and member rows move with the name."""
    user = _user(x_tribalpilot_token)
    store = _ctx()
    _super(store, user)
    if name not in store.projects():
        return {"error": f'no project "{name}"'}
    if req.name:
        new = re.sub(r"\s+", "", req.name.strip().lower())
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", new):
            return {"error": "project names follow the app rule — "
                             "letters/digits plus -_."}
        if not store.rename_project(name, new):
            return {"error": f'"{new}" already exists'}
        name = new
    if req.rep:
        rep = req.rep.strip().lower()
        provisioned = rep not in store.all_users()
        # no public signup → naming an owner provisions the account
        # (default password, forced change at first login)
        if provisioned and not store.provision_user(rep):
            return {"error": f'"{rep}" isn\'t a usable email'}
        store.replace_project_admin(name, rep)
        return {"ok": True, "project": name, "rep": rep,
                "provisioned": provisioned}
    return {"ok": True, "project": name}


class MemberRequest(BaseModel):
    username: str
    role: str = "editor"


@app.get("/api/apps/{name}/members")
def get_members(name: str,
                x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if not store.can(user, name, "viewer"):
        raise HTTPException(403, f'"{name}" isn\'t allocated to you')
    return store.members(name)


@app.post("/api/apps/{name}/members")
def add_member(name: str, req: MemberRequest,
               x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if not store.can(user, name, "admin"):
        raise HTTPException(403, f'"{name}" needs an app admin')
    if req.role not in ("admin", "editor", "viewer"):
        return {"error": "role must be admin, editor or viewer"}
    member = req.username.strip().lower()
    provisioned = member not in store.all_users()
    # no public signup → allocating an email provisions the account
    # (default password, forced change at first login)
    if provisioned and not store.provision_user(member):
        return {"error": f'"{member}" isn\'t a usable email'}
    store.set_member(name, member, req.role)
    return {"ok": True, "app": name, "member": member,
            "role": req.role, "provisioned": provisioned}


@app.delete("/api/apps/{name}/members/{member}")
def del_member(name: str, member: str,
               x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    if not store.can(user, name, "admin"):
        raise HTTPException(403, f'"{name}" needs an app admin')
    return {"removed": store.remove_member(name, member.lower())}


class FactUpdate(BaseModel):
    category: str = ""
    data: dict


@app.put("/api/facts/{fact_id}")
def update_fact(fact_id: int, req: FactUpdate,
                x_tribalpilot_token: str | None = Header(None)):
    user = _user(x_tribalpilot_token)
    store = _ctx()
    target = store.fact_app(fact_id)
    if target is None:
        return {"error": f"no fact #{fact_id}"}
    if not store.can(user, target, "editor"):
        raise HTTPException(
            403, f'no editor access on "{target}"')
    store.update_fact(fact_id, req.category, req.data)
    return {"ok": True}


# shared assets (app.css / app.js) for the split pages — after every
# route so /api/* always wins
app.mount("/static", StaticFiles(directory=STATIC), name="static")

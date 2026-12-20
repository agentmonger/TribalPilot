"""gonna API — thin HTTP layer over the two agents.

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
import re
import secrets
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse,
                               StreamingResponse)
from pydantic import BaseModel

from ..config import (AGENT_MAX_SECS, DB_FILE, INTAKE_MAX_SECS,
                      STATIC, UPLOADS_DIR)
from ..store import Store

app = FastAPI(title="gonna")


def _ctx() -> Store:
    return Store(DB_FILE)


def _llm():
    try:
        from ..agent.llm import get_llm
        return get_llm()
    except Exception:                                   # noqa: BLE001
        return None


# per-session chat memory — user turns + final agent answers only
# (tool chatter is dropped to keep context small); last 20 turns
_SESSIONS: dict[str, list] = {}
_MAX_SESSIONS = 500        # bound memory on long-running instances

def _history(sid: str) -> list:
    return _SESSIONS.setdefault(sid or "default", [])


def _staged_ctx(new_app: str, app_hint: str) -> str:
    return "new" if new_app else (app_hint or "")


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
_TOKENS: dict[str, str] = {}
_MAX_TOKENS = 1000


def _user(token: str | None) -> str:
    u = _TOKENS.get(token or "")
    if not u:
        raise HTTPException(401, "login required on the Teach tab")
    return u


class AuthRequest(BaseModel):
    username: str
    password: str = ""


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@app.post("/api/auth/signup")
def signup(req: AuthRequest):
    """Signup is by email — the address is the identity and must be
    confirmed via the emailed link before login works."""
    name = req.username.strip().lower()
    if not _EMAIL.match(name):
        return {"error": "sign up with your email address"}
    if len(req.password) < 4:
        return {"error": "need a 4+ char password"}
    token = secrets.token_urlsafe(24)
    if not _ctx().create_user(name, req.password, confirm_token=token):
        return {"error": "that email is already registered"}
    from ..mail import send_confirmation
    try:
        dev_link = send_confirmation(name, token)
    except Exception as e:                              # noqa: BLE001
        return {"error": f"couldn't send confirmation mail: {e}"}
    if dev_link is not None:
        return {"ok": True, "dev_confirm": dev_link,
                "message": "no SMTP configured — confirm via this link"}
    return {"ok": True,
            "message": "confirmation sent — check your email to log in"}


@app.get("/api/auth/confirm", response_class=HTMLResponse)
def confirm(token: str = ""):
    user = _ctx().confirm_user(token)
    if not user:
        return HTMLResponse(
            "<p>invalid or already-used confirmation link</p>",
            status_code=404)
    return HTMLResponse(
        f"<p><b>{user}</b> confirmed — you can log in on the Teach "
        f"tab now.</p><p><a href='/'>back to gonna</a></p>")


@app.post("/api/auth/login")
def login(req: AuthRequest):
    name = req.username.strip().lower()
    status = _ctx().check_user(name, req.password)
    if status == "unconfirmed":
        return {"error": "confirm your email first — the link was "
                         "sent when you signed up"}
    if status != "ok":
        return {"error": "wrong email or password"}
    token = secrets.token_hex(16)
    if len(_TOKENS) >= _MAX_TOKENS:
        _TOKENS.pop(next(iter(_TOKENS)), None)
    _TOKENS[token] = name
    return {"token": token, "user": name}


@app.post("/api/auth/demo")
def demo():
    """One-click demo expert — auto-created, shared identity."""
    store = _ctx()
    if store.check_user("demo", "demo") != "ok":
        store.create_user("demo", "demo")     # no token → pre-confirmed
    token = secrets.token_hex(16)
    if len(_TOKENS) >= _MAX_TOKENS:
        _TOKENS.pop(next(iter(_TOKENS)), None)
    _TOKENS[token] = "demo"
    return {"token": token, "user": "demo"}


@app.post("/api/auth/logout")
def logout(x_gonna_token: str | None = Header(None)):
    _TOKENS.pop(x_gonna_token or "", None)
    return {"ok": True}


def _remember(sid: str, question: str, answer: str):
    from langchain_core.messages import AIMessage, HumanMessage
    if len(_SESSIONS) >= _MAX_SESSIONS:        # evict oldest first
        _SESSIONS.pop(next(iter(_SESSIONS)), None)
    h = _history(sid)
    h += [HumanMessage(question), AIMessage(answer)]
    _SESSIONS[sid or "default"] = h[-20:]


class AskRequest(BaseModel):
    question: str
    session_id: str | None = None
    app: str | None = None


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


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


@app.post("/api/apps")
def create_app(req: AppRequest,
               x_gonna_token: str | None = Header(None)):
    """Explicit app creation — the rail's "+ new app" modal.
    Apps still also spring from a first applied fact (intake path)."""
    user = _user(x_gonna_token)
    name = re.sub(r"\s+", "", req.name.strip().lower())
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", name):
        return {"error": f"\"{req.name}\" isn't a usable app name — "
                         "letters/digits plus -_. and it must start "
                         "with a letter or digit"}
    store = _ctx()
    if name in store.apps():
        return {"error": f'"{name}" already exists'}
    store.add_app(name, {"created_by": user})
    return {"ok": True, "app": name}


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
        for ev in run(req.question, _ctx(), _llm(),
                      history=list(_history(sid)), focus=req.app):
            if ev["type"] == "answer":
                final = ev.get("text", "")
            yield ev
        _remember(sid, req.question, final)

    return _sse(gen())


_MAX_UPLOAD = 25 * 1024 * 1024     # 25 MB — audio clips + docs


def _save_upload(up: UploadFile) -> Path | None:
    """Stream an upload to UPLOADS_DIR under a sanitized name,
    capped at _MAX_UPLOAD. Returns None when over the cap."""
    UPLOADS_DIR.mkdir(exist_ok=True)
    dest = UPLOADS_DIR / Path(up.filename or "upload.bin").name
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
        return {"error": "audio too large (25 MB cap)"}
    try:
        from ..learn.transcribe import transcribe
        return {"text": transcribe(dest)}
    except Exception as e:                              # noqa: BLE001
        return {"error": f"couldn't transcribe audio: {e}"}


def _feed_parts(notes: str, link: str,
                file: UploadFile | None) -> tuple[list, str | None]:
    """notes/link/file → [(text, source)]. Returns ([], err) on
    empty input or an oversized file."""
    parts = []
    if notes.strip():
        parts.append((notes, "expert"))
    if link.strip():
        parts.append((f"Expert shared this link — fetch and learn "
                      f"it: {link}", "link"))
    if file and file.filename:
        dest = _save_upload(file)
        if dest is None:
            return [], "file too large (25 MB cap)"
        text = dest.read_text(errors="replace")[:20000]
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
               x_gonna_token: str | None = Header(None)):
    user = _user(x_gonna_token)
    from ..agent.intake import feed as run
    parts, err = _feed_parts(notes, link, file)
    if err:
        return {"error": err}
    store = _ctx()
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
                history=list(_history(sid)), staged=buf)
        replies.append(r["reply"])
        saved += r.get("saved", [])
        tools += r.get("tools_used", [])
        _remember(sid, text[:500], r["reply"])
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
                      x_gonna_token: str | None = Header(None)):
    user = _user(x_gonna_token)
    from ..agent.intake import feed_stream as run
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
            for ev in run(text, store, llm, source=source,
                          hint=hint,
                          history=list(_history(sid)),
                          staged=buf):
                if ev["type"] == "answer":
                    final = ev.get("text", "")
                yield ev
            _remember(sid, text[:500], final)
            _sync_staged(store, user, ctx, buf)   # per-part: a client
                                                # disconnect keeps facts

    return _sse(gen())


# ---- staged-facts review: the intake agent proposes, the expert applies

@app.get("/api/feed/staged")
def feed_staged(app_hint: str = "", new_app: str = "",
                x_gonna_token: str | None = Header(None)):
    user = _user(x_gonna_token)
    return _ctx().stage_list(user, _staged_ctx(new_app, app_hint))


@app.get("/api/feed/pending")
def feed_pending(x_gonna_token: str | None = Header(None)):
    """Every context with unapplied facts — the resume prompt."""
    return _ctx().stage_pending(_user(x_gonna_token))


@app.post("/api/feed/apply")
def feed_apply(app_hint: str = Form(""), new_app: str = Form(""),
               x_gonna_token: str | None = Header(None)):
    user = _user(x_gonna_token)
    ctx = _staged_ctx(new_app, app_hint)
    store = _ctx()
    pending = store.stage_list(user, ctx)
    saved = [{"id": store.save_fact(s["app"], s["category"],
                                    s["data"], user),
              "app": s["app"], "category": s["category"]}
             for s in pending]
    store.stage_clear(user, ctx)
    return {"applied": len(saved), "saved": saved}


@app.post("/api/feed/discard")
def feed_discard(app_hint: str = Form(""), new_app: str = Form(""),
                 x_gonna_token: str | None = Header(None)):
    user = _user(x_gonna_token)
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
    return {"apps": store.apps(), "links": store.links()}


@app.delete("/api/apps/{name}")
def delete_app(name: str, x_gonna_token: str | None = Header(None)):
    _user(x_gonna_token)
    r = _ctx().delete_app(name)
    if not r["deleted"]:
        return {"error": f"no app '{name}'"}
    # drop in-memory chat history scoped to the app too
    for k in [k for k in _SESSIONS
              if k.endswith(f":{name}") or f":{name}:" in k]:
        _SESSIONS.pop(k, None)
    return r


@app.get("/api/knowledge")
def knowledge(app: str = ""):
    store = _ctx()
    names = [app] if app else store.apps()
    return {a: {c: [r["data"] for r in store.facts(a, c)]
                for c in store.categories(a)} for a in names}

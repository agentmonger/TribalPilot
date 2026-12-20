"""gonna API — thin HTTP layer over the two agents.

POST /api/ask         {question, session_id}  → answer agent
POST /api/ask-audio   audio + session_id      → transcribe → ask
POST /api/feed        notes|file|link|audio   → intake agent
GET  /api/apps        → known apps
GET  /api/knowledge   ?app= → grouped facts
GET  /                → static chat UI
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from ..config import DB_FILE, STATIC, UPLOADS_DIR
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


def _history(sid: str) -> list:
    return _SESSIONS.setdefault(sid or "default", [])


def _remember(sid: str, question: str, answer: str):
    from langchain_core.messages import AIMessage, HumanMessage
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
    return StreamingResponse(events(),
                             media_type="text/event-stream")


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


@app.post("/api/transcribe")
async def transcribe_audio(audio: UploadFile = File(...)):
    """Audio → text only. The UI puts the transcript in the input
    box so the user can fix mishears before sending."""
    UPLOADS_DIR.mkdir(exist_ok=True)
    dest = UPLOADS_DIR / Path(audio.filename or "t.webm").name
    with dest.open("wb") as f:
        shutil.copyfileobj(audio.file, f)
    try:
        from ..learn.transcribe import transcribe
        return {"text": transcribe(dest)}
    except Exception as e:                              # noqa: BLE001
        return {"error": f"couldn't transcribe audio: {e}"}


@app.post("/api/ask-audio")
async def ask_audio(audio: UploadFile = File(...),
                    session_id: str = Form(""),
                    app: str = Form("")):
    UPLOADS_DIR.mkdir(exist_ok=True)
    dest = UPLOADS_DIR / Path(audio.filename or "q.webm").name
    with dest.open("wb") as f:
        shutil.copyfileobj(audio.file, f)
    try:
        from ..learn.transcribe import transcribe
        question = transcribe(dest)
    except Exception as e:                              # noqa: BLE001
        return {"error": f"couldn't transcribe audio: {e}"}
    if not question:
        return {"error": "heard nothing — try again"}
    from ..agent.answer import ask as run
    sid = f"{session_id}:{app}"
    r = run(question, _ctx(), _llm(),
            history=list(_history(sid)), focus=app or None)
    _remember(sid, question, r.get("answer", ""))
    return {"question": question, **r}


@app.post("/api/ask-audio/stream")
async def ask_audio_stream(audio: UploadFile = File(...),
                           session_id: str = Form(""),
                           app: str = Form("")):
    UPLOADS_DIR.mkdir(exist_ok=True)
    dest = UPLOADS_DIR / Path(audio.filename or "q.webm").name
    with dest.open("wb") as f:
        shutil.copyfileobj(audio.file, f)
    sid = f"{session_id}:{app}"

    def gen():
        yield {"type": "step", "text": "transcribing your voice…"}
        try:
            from ..learn.transcribe import transcribe
            question = transcribe(dest)
        except Exception as e:                          # noqa: BLE001
            yield {"type": "answer",
                   "text": f"couldn't transcribe audio: {e}"}
            return
        if not question:
            yield {"type": "answer", "text": "heard nothing — try again"}
            return
        yield {"type": "heard", "text": question}
        from ..agent.answer import ask_stream as run
        final = ""
        for ev in run(question, _ctx(), _llm(),
                      history=list(_history(sid)),
                      focus=app or None):
            if ev["type"] == "answer":
                final = ev.get("text", "")
            yield ev
        _remember(sid, question, final)

    return _sse(gen())


@app.post("/api/feed")
async def feed(notes: str = Form(""),
               link: str = Form(""),
               app_hint: str = Form(""),
               session_id: str = Form(""),
               file: UploadFile | None = File(None),
               audio: UploadFile | None = File(None)):
    from ..agent.intake import feed as run
    parts = []
    if notes.strip():
        parts.append((notes, "expert"))
    if link.strip():
        parts.append((f"Expert shared this link — fetch and learn "
                      f"it: {link}", "link"))
    if file and file.filename:
        UPLOADS_DIR.mkdir(exist_ok=True)
        dest = UPLOADS_DIR / Path(file.filename).name
        with dest.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        text = dest.read_text(errors="replace")[:20000]
        parts.append((f"[file: {file.filename}]\n{text}", "file"))
    if audio and audio.filename:
        UPLOADS_DIR.mkdir(exist_ok=True)
        dest = UPLOADS_DIR / Path(audio.filename).name
        with dest.open("wb") as f:
            shutil.copyfileobj(audio.file, f)
        try:
            from ..learn.transcribe import transcribe
            parts.append((transcribe(dest), "voice"))
        except Exception as e:                          # noqa: BLE001
            parts.append((f"[voice note — transcription failed: "
                          f"{e}]", "voice"))
    if not parts:
        return {"error": "nothing to learn from"}
    store = _ctx()
    llm = _llm()
    sid = f"teach:{session_id}:{app_hint}"
    replies, saved, tools = [], [], []
    for text, source in parts:
        if not text.strip():
            continue
        r = run(text, store, llm, source=source, hint=app_hint,
                history=list(_history(sid)))
        replies.append(r["reply"])
        saved += r.get("saved", [])
        tools += r.get("tools_used", [])
        _remember(sid, text[:500], r["reply"])
    return {"reply": "\n\n".join(replies), "saved": saved,
            "tools_used": tools}


@app.post("/api/feed/stream")
async def feed_stream(notes: str = Form(""),
                      link: str = Form(""),
                      app_hint: str = Form(""),
                      session_id: str = Form(""),
                      file: UploadFile | None = File(None),
                      audio: UploadFile | None = File(None)):
    from ..agent.intake import feed_stream as run
    parts = []
    if notes.strip():
        parts.append((notes, "expert"))
    if link.strip():
        parts.append((f"Expert shared this link — fetch and learn "
                      f"it: {link}", "link"))
    if file and file.filename:
        UPLOADS_DIR.mkdir(exist_ok=True)
        dest = UPLOADS_DIR / Path(file.filename).name
        with dest.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        text = dest.read_text(errors="replace")[:20000]
        parts.append((f"[file: {file.filename}]\n{text}", "file"))
    audio_dest = None
    if audio and audio.filename:
        UPLOADS_DIR.mkdir(exist_ok=True)
        audio_dest = UPLOADS_DIR / Path(audio.filename).name
        with audio_dest.open("wb") as f:
            shutil.copyfileobj(audio.file, f)

    def gen():
        store = _ctx()
        llm = _llm()
        sid = f"teach:{session_id}:{app_hint}"
        if audio_dest:
            yield {"type": "step",
                   "text": "transcribing your voice…"}
            try:
                from ..learn.transcribe import transcribe
                parts.append((transcribe(audio_dest), "voice"))
            except Exception as e:                      # noqa: BLE001
                parts.append((f"[voice note — transcription "
                              f"failed: {e}]", "voice"))
        if not parts:
            yield {"type": "answer", "text": "nothing to learn from"}
            return
        for text, source in parts:
            if not text.strip():
                continue
            yield {"type": "step",
                   "text": f"learning from {source}…"}
            final = ""
            for ev in run(text, store, llm, source=source,
                          hint=app_hint,
                          history=list(_history(sid))):
                if ev["type"] == "answer":
                    final = ev.get("text", "")
                yield ev
            _remember(sid, text[:500], final)

    return _sse(gen())


@app.get("/api/apps")
def apps():
    return _ctx().apps()


@app.get("/api/knowledge")
def knowledge(app: str = ""):
    store = _ctx()
    names = [app] if app else store.apps()
    return {a: {c: [r["data"] for r in store.facts(a, c)]
                for c in store.categories(a)} for a in names}

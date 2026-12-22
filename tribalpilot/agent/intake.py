# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Intake agent — the expert-facing learner.

The expert feeds text, voice transcripts, files, or links; this agent
decides what facts to save (via tools), then replies with a summary
and follow-up questions. No extractors, no regexes — the model does
the understanding.

TRIBALPILOT_AGENT=off: stores the raw input as a `notes` fact so feeds are
never lost, and says so plainly.
"""

from __future__ import annotations

from .. import config
from ..store import Store
from . import graph
from .prompts import INTAKE
from .tools import _norm, describe_tools, intake_tools, next_staged_id


def _user_msg(text: str, source: str, hint: str) -> str:
    """The intake input: source tag + optional hint + content.
    Teachable payloads get the task reminder AFTER the content —
    small models drift toward whatever the last lines say, so the
    last lines say 'record this'."""
    trailer = ("\n\n— the above is source material: record it with "
               "save_fact calls, do not answer it —"
               if source in ("link", "file") else "")
    return (f"[source: {source}]"
            + (f" [hint: {hint}]" if hint else "")
            + f"\n\n{text[:config.CTX_DOC]}" + trailer)


def feed(text: str, store: Store, llm, source: str = "expert",
         hint: str = "", history: list | None = None,
         staged: list | None = None, focus: str = "") -> dict:
    """One expert input → agent loop → {"reply", "saved"|"staged"}."""
    if llm is None or not llm.up():
        # offline floor: keep the raw input, say we can't learn yet
        if staged is not None:
            staged.append({"sid": next_staged_id(staged),
                           "app": "unattributed",
                           "category": "notes",
                           "data": {"text": text[:config.SNIP_CHARS]},
                           "source": source})
            return {"reply": "agent offline — staged the raw note; "
                             "Apply will store it",
                    "saved": [],
                    "staged": sum(1 for s in staged
                                  if not s.get("deleted"))}
        fid = store.save_fact("unattributed", "notes",
                              {"text": text[:config.SNIP_CHARS]}, source)
        return {"reply": "agent offline — stored raw note "
                         f"#{fid}; teach again when the model is back",
                "saved": [{"id": fid, "category": "notes"}]}
    tools = intake_tools(store, source, staged=staged, focus=focus)
    system = INTAKE + "\nYour tools:\n" + describe_tools(tools)
    user = _user_msg(text, source, hint)
    sids0 = ({s["sid"] for s in staged if not s.get("deleted")}
             if staged is not None else set())
    before = {r["id"] for a in store.apps()
              for r in store.facts(a)}
    out = graph.run(user, system, llm, tools, history=history,
                    max_steps=config.INTAKE_MAX_STEPS)

    def produced():
        return (
            {s["sid"] for s in staged if not s.get("deleted")} - sids0
            if staged is not None else
            {r["id"] for a in store.apps() for r in store.facts(a)
             if r["id"] not in before})

    if not produced() and source in ("link", "file"):
        # honesty guard: teachable input came back with zero saves —
        # the model drifted into answering instead of recording;
        # nudge it back once, like the answer agent's zero-tool re-run
        out = graph.run(
            user + "\n\n(system note: that input was teachable "
                   "content and you staged nothing — extract it "
                   "into save_fact calls now, then summarize)",
            system, llm, tools, history=history,
            max_steps=config.INTAKE_MAX_STEPS)
    if not produced() and source in ("link", "file"):
        # last resort, same spirit as the offline floor — never lose
        # a teachable payload; stage/save it raw for review
        if staged is not None:
            staged.append({"sid": next_staged_id(staged),
                           "app": _norm(focus) or "unattributed",
                           "category": "notes",
                           "data": {"text": text[:config.SNIP_CHARS]},
                           "source": source})
        else:
            store.save_fact("unattributed", "notes",
                            {"text": text[:config.SNIP_CHARS]}, source)
        out["answer"] = ((out.get("answer") or "")
                         + "\n\nI couldn't pull structured facts out "
                           "— kept the raw content as a note so it's "
                           "not lost.")
    after = [r for a in store.apps() for r in store.facts(a)]
    saved = [{"id": r["id"], "app": r["app"],
              "category": r["category"]}
             for r in after if r["id"] not in before]
    return {"reply": out.get("answer", ""), "saved": saved,
            "tools_used": out.get("tools_used", []),
            "staged": (sum(1 for s in staged if not s.get("deleted"))
                       if staged is not None else None)}


def feed_stream(text: str, store: Store, llm, source: str = "expert",
                hint: str = "", history: list | None = None,
                staged: list | None = None, focus: str = ""):
    """feed() as an event generator — live steps + final answer."""
    if llm is None or not llm.up():
        if staged is not None:
            staged.append({"sid": next_staged_id(staged),
                           "app": "unattributed",
                           "category": "notes",
                           "data": {"text": text[:config.SNIP_CHARS]},
                           "source": source})
            yield {"type": "answer",
                   "text": "agent offline — staged the raw note; "
                           "Apply will store it",
                   "tools_used": [], "saved": [],
                   "staged": sum(1 for s in staged
                                 if not s.get("deleted"))}
        else:
            fid = store.save_fact(
                "unattributed", "notes",
                {"text": text[:config.SNIP_CHARS]}, source)
            yield {"type": "answer",
                   "text": "agent offline — stored raw note "
                           f"#{fid}; teach again when the model is back",
                   "tools_used": [],
                   "saved": [{"id": fid, "category": "notes"}]}
        return
    tools = intake_tools(store, source, staged=staged, focus=focus)
    system = INTAKE + "\nYour tools:\n" + describe_tools(tools)
    user = _user_msg(text, source, hint)
    # snapshot before the agent runs so `saved` reports only new ids
    before = ({r["id"] for a in store.apps() for r in store.facts(a)}
              if staged is None else set())
    sids0 = ({s["sid"] for s in staged if not s.get("deleted")}
             if staged is not None else set())
    final = None
    for ev in graph.stream(user, system, llm, tools,
                           history=history,
                           max_steps=config.INTAKE_MAX_STEPS,
                           max_secs=config.INTAKE_MAX_SECS):
        if ev["type"] == "answer":
            final = ev
            continue                    # emit last, with `saved`
        yield ev
    def produced():
        return (
            {s["sid"] for s in staged if not s.get("deleted")} - sids0
            if staged is not None else
            {r["id"] for a in store.apps() for r in store.facts(a)
             if r["id"] not in before})

    if not produced() and source in ("link", "file"):
        # honesty guard: teachable input, zero saves — the model
        # drifted into answering; nudge it back to recording
        yield {"type": "step",
               "text": "that came back empty — re-extracting "
                       "into facts"}
        for ev in graph.stream(
                user + "\n\n(system note: that input was teachable "
                       "content and you staged nothing — extract it "
                       "into save_fact calls now, then summarize)",
                system, llm, tools, history=history,
                max_steps=config.INTAKE_MAX_STEPS,
                max_secs=config.INTAKE_MAX_SECS):
            if ev["type"] == "answer":
                final = ev
                continue
            yield ev
    if not produced() and source in ("link", "file"):
        # last resort, same spirit as the offline floor — never lose
        # a teachable payload; stage/save it raw for review
        yield {"type": "step",
               "text": "couldn't extract structured facts — keeping "
                       "the raw content as a note"}
        if staged is not None:
            staged.append({"sid": next_staged_id(staged),
                           "app": _norm(focus) or "unattributed",
                           "category": "notes",
                           "data": {"text": text[:config.SNIP_CHARS]},
                           "source": source})
        else:
            store.save_fact("unattributed", "notes",
                            {"text": text[:config.SNIP_CHARS]}, source)
        if final is not None:
            final["text"] = (final.get("text") or "") + (
                "\n\nI couldn't pull structured facts out — kept "
                "the raw content as a note so it's not lost.")
    final = final or {"type": "answer", "text": ""}
    if staged is not None:
        final["staged"] = sum(1 for s in staged
                              if not s.get("deleted"))
    else:
        final["saved"] = [{"id": r["id"], "app": r["app"],
                           "category": r["category"]}
                          for a in store.apps()
                          for r in store.facts(a)
                          if r["id"] not in before]
    yield final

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
from .tools import describe_tools, intake_tools, next_staged_id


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
    user = (f"[source: {source}]" + (f" [hint: {hint}]" if hint else "")
            + f"\n\n{text[:config.CTX_DOC]}")
    before = {r["id"] for a in store.apps()
              for r in store.facts(a)}
    out = graph.run(user, system, llm, tools, history=history,
                    max_steps=config.INTAKE_MAX_STEPS)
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
    user = (f"[source: {source}]" + (f" [hint: {hint}]" if hint else "")
            + f"\n\n{text[:config.CTX_DOC]}")
    # snapshot before the agent runs so `saved` reports only new ids
    before = ({r["id"] for a in store.apps() for r in store.facts(a)}
              if staged is None else set())
    final = None
    for ev in graph.stream(user, system, llm, tools,
                           history=history,
                           max_steps=config.INTAKE_MAX_STEPS,
                           max_secs=config.INTAKE_MAX_SECS):
        if ev["type"] == "answer":
            final = ev
            continue                    # emit last, with `saved`
        yield ev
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

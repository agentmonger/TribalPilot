"""Answer agent — the user-facing expert.

Read-only tools over the JSON fact store. The model decides which
facts to pull and composes the answer; commands it includes in
fenced blocks get rendered as copyable boxes by the UI.
"""

from __future__ import annotations

import json

from ..store import Store
from . import graph
from .prompts import ANSWER
from .tools import answer_tools, describe_tools


def ask(question: str, store: Store, llm,
        history: list | None = None,
        focus: str | None = None) -> dict:
    """One user question → agent loop → {"answer", "tools_used"}."""
    if llm is None or not llm.up():
        apps = store.apps()
        facts = {a: store.facts(a) for a in apps}
        return {"answer": "agent offline — raw records:\n```\n"
                          + json.dumps(facts, indent=2)[:3000]
                          + "\n```",
                "tools_used": [], "offline": True}
    tools = answer_tools(store)
    system = ANSWER + "\nYour tools:\n" + describe_tools(tools)
    if focus:
        system += (f"\nThe user's current focus app is \"{focus}\" — "
                   "resolve vague references (\"it\", \"the app\") to it "
                   "unless they name a different app.")
    out = graph.run(question, system, llm, tools, history=history)
    if not out["tools_used"]:
        # honesty guard: a factual answer with zero tool calls is a
        # guess — nudge the model to actually look things up
        out = graph.run(
            question + "\n\n(system note: you haven't consulted the "
                       "registry — call a tool before answering)",
            system, llm, tools, history=history)
    return out


def ask_stream(question: str, store: Store, llm,
               history: list | None = None,
               focus: str | None = None):
    """ask() as an event generator — same honesty guard, live steps."""
    if llm is None or not llm.up():
        apps = store.apps()
        facts = {a: store.facts(a) for a in apps}
        yield {"type": "answer",
               "text": "agent offline — raw records:\n```\n"
                       + json.dumps(facts, indent=2)[:3000] + "\n```",
               "tools_used": [], "offline": True}
        return
    tools = answer_tools(store)
    system = ANSWER + "\nYour tools:\n" + describe_tools(tools)
    if focus:
        system += (f"\nThe user's current focus app is \"{focus}\" — "
                   "resolve vague references (\"it\", \"the app\") to it "
                   "unless they name a different app.")
    used, final = [], None
    for ev in graph.stream(question, system, llm, tools,
                           history=history):
        if ev["type"] == "tool":
            used.append(ev["name"])
        if ev["type"] == "answer":
            final = ev                          # hold until guard passes
        else:
            yield ev
    if not used:
        yield {"type": "step",
               "text": "I answered without checking — re-running "
                       "through the registry"}
        for ev in graph.stream(
                question + "\n\n(system note: you haven't consulted "
                           "the registry — call a tool before "
                           "answering)",
                system, llm, tools, history=history):
            if ev["type"] == "answer":
                final = ev
            else:
                yield ev
    if final:
        yield final

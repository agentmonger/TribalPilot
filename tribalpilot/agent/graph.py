# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""One LangGraph loop, shared by both agents.

agent node (llm + tools bound) ↔ ToolNode — loops while the model
keeps calling tools, ends on a plain text message. Small models'
text-emitted tool calls are promoted via embedded_call so the loop
keeps turning instead of leaking JSON blobs to the user.
"""

from __future__ import annotations

import time

from langchain_core.messages import (AIMessage, HumanMessage,
                                     SystemMessage)
from langgraph.graph import END, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from .. import config
from .llm import embedded_call


def _build(llm, tools: list):
    llm_with_tools = llm.llm.bind_tools(tools)
    tool_node = ToolNode(tools)

    def agent_node(state: MessagesState):
        msg = llm_with_tools.invoke(state["messages"])
        if not msg.tool_calls:            # maybe emitted as text
            if calls := embedded_call(msg.content):
                msg = AIMessage(content="", tool_calls=[
                    {"id": f"call_{i}", "name": n, "args": a}
                    for i, (n, a) in enumerate(calls)])
        return {"messages": [msg]}

    def should_continue(state: MessagesState):
        last = state["messages"][-1]
        if getattr(last, "tool_calls", None):
            return "tools"
        return END

    g = StateGraph(MessagesState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tool_node)
    g.set_entry_point("agent")
    g.add_conditional_edges("agent", should_continue,
                            {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


def _init(question: str, system: str, history: list | None) -> dict:
    return {"messages": [SystemMessage(system),
                         *(history or []),
                         HumanMessage(question)]}


def run(question: str, system: str, llm, tools: list,
        history: list | None = None,
        max_steps: int | None = None) -> dict:
    """Drive one agent loop → {"answer": text, "tools_used": [...]}

    `history` — prior chat messages (HumanMessage/AIMessage) so the
    agent can see earlier turns in the session.
    """
    if llm is None:
        return {}
    app = _build(llm, tools)
    state = app.invoke(
        _init(question, system, history),
        {"recursion_limit": (max_steps or config.AGENT_MAX_STEPS) * 2})
    tools_used = []
    for m in state["messages"]:
        for tc in getattr(m, "tool_calls", None) or []:
            if tc["name"] not in tools_used:
                tools_used.append(tc["name"])
    answer = state["messages"][-1].content or ""
    return {"answer": answer, "tools_used": tools_used}


def stream(question: str, system: str, llm, tools: list,
           history: list | None = None,
           max_steps: int | None = None,
           max_secs: float | None = None):
    """Same loop, yielding live events the UI can render as steps:

    {"type":"step"}    narrative beat (thinking, re-checking…)
    {"type":"tool"}    the agent called a tool (name + args)
    {"type":"result"}  a tool returned (name + preview)
    {"type":"answer"}  final text + tools_used
    """
    if llm is None:
        return
    app = _build(llm, tools)
    tools_used, answer = [], ""
    t0 = time.monotonic()
    secs = max_secs or config.AGENT_MAX_SECS
    yield {"type": "step", "text": "thinking…"}
    for chunk in app.stream(
            _init(question, system, history),
            {"recursion_limit": (max_steps or config.AGENT_MAX_STEPS)
             * 2},
            stream_mode="updates"):
        if time.monotonic() - t0 > secs:
            yield {"type": "step",
                   "text": "reasoning time budget hit — answering "
                           "with what I found"}
            break
        for node, upd in chunk.items():
            msgs = upd.get("messages", [])
            if node == "agent" and msgs:
                msg = msgs[-1]
                for tc in getattr(msg, "tool_calls", None) or []:
                    if tc["name"] not in tools_used:
                        tools_used.append(tc["name"])
                    yield {"type": "tool", "name": tc["name"],
                           "args": tc["args"]}
                if msg.content:
                    answer = msg.content
            elif node == "tools":
                for tm in msgs:
                    yield {"type": "result",
                           "name": getattr(tm, "name", "tool"),
                           "preview": str(getattr(tm, "content",
                                                  ""))[:140]}
    if not answer:
        answer = ("inferred: I hit my reasoning budget before "
                  "finishing — try a narrower question, or raise "
                  "TRIBALPILOT_AGENT_STEPS/TRIBALPILOT_AGENT_SECS")
    yield {"type": "answer", "text": answer, "tools_used": tools_used}

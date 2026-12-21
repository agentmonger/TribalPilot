# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Ollama LLM — the only brain in the system.

ChatOllama drives both LangGraph agents. `up()` is a cached health
ping; TRIBALPILOT_AGENT=off disables every agent call so tests and
offline runs stay deterministic.

llama3.1:8b quirk handled here once: it often writes a tool call as
TEXT ({"name": ..., "parameters": {...}}) instead of the native
tool_calls channel — `embedded_call` promotes that text into a real
tool call so the graph keeps looping.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request

from langchain_ollama import ChatOllama

from .. import config

log = logging.getLogger(__name__)


class AgentLLM:
    def __init__(self, base: str | None = None,
                 model: str | None = None):
        self.base = (base or config.OLLAMA_URL).rstrip("/")
        self.model = model or config.MODEL
        self.llm = ChatOllama(model=self.model, base_url=self.base,
                              temperature=config.TEMPERATURE)
        self._up_at = 0.0
        self._up = None          # tri-state: None until first check —
                                 # so the first failure logs too

    def up(self) -> bool:
        if config.AGENT_OFF:
            return False
        if time.time() - self._up_at < config.HEALTH_SECS:
            return bool(self._up)
        try:
            with urllib.request.urlopen(
                    self.base + "/api/tags",
                    timeout=config.HEALTH_TIMEOUT) as r:
                up = r.status == 200
        except OSError:
            up = False
        if up != self._up:       # log transitions only, not every poll
            if up:
                log.info("ollama reachable at %s", self.base)
            else:
                log.warning("ollama unreachable at %s — "
                            "agent answers degraded", self.base)
        self._up = up
        self._up_at = time.time()
        return self._up


def embedded_call(content: str) -> list[tuple[str, dict]]:
    """llama writing tool calls as text → [(name, args), ...].

    Parses every top-level JSON object in the content (raw_decode, not
    regex — a greedy pattern breaks when the model emits several calls
    in one message). Accepts name/parameters, name/arguments, name/args
    and tool/tool_input shapes.
    """
    if not content:
        return []
    calls, dec, i = [], json.JSONDecoder(), 0
    while True:
        j = content.find("{", i)
        if j < 0:
            break
        try:
            obj, end = dec.raw_decode(content[j:])
        except json.JSONDecodeError:
            i = j + 1
            continue
        i = j + end
        if isinstance(obj, dict):
            name = obj.get("name") or obj.get("tool")
            args = next((obj[k] for k in
                         ("parameters", "arguments", "args",
                          "tool_input")
                         if isinstance(obj.get(k), dict)), None)
            if isinstance(name, str) and args is not None:
                calls.append((name, args))
    return calls


_LLM: AgentLLM | None = None


def get_llm() -> AgentLLM:
    global _LLM
    if _LLM is None:
        _LLM = AgentLLM()
    return _LLM

# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""LLM — the only brain in the system.

One LangChain chat model drives both LangGraph agents. The provider is
chosen by TRIBALPILOT_LLM_PROVIDER:

  ollama    (default) — open models on an Ollama server
  openai    — any OpenAI-compatible endpoint: OpenAI, Azure OpenAI,
              vLLM, LiteLLM proxy, OpenRouter — set
              TRIBALPILOT_LLM_BASE_URL + TRIBALPILOT_LLM_API_KEY
  anthropic — Claude models — set TRIBALPILOT_LLM_API_KEY

`up()` is a cached health ping; TRIBALPILOT_AGENT=off disables every
agent call so tests and offline runs stay deterministic.

Small-model quirk handled here once: local models often write a tool
call as TEXT ({"name": ..., "parameters": {...}}) instead of the
native tool_calls channel — `embedded_call` promotes that text into
a real tool call so the graph keeps looping.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request

from .. import config

log = logging.getLogger(__name__)

def _default_base(provider: str) -> str:
    """Provider endpoint used when TRIBALPILOT_LLM_BASE_URL is unset."""
    if provider == "ollama":
        # inside the container the host's server is reached via the
        # gateway alias (compose maps host.docker.internal); on bare
        # metal it's plain localhost
        from pathlib import Path
        if Path("/.dockerenv").exists():
            return "http://host.docker.internal:11434"
        return "http://localhost:11434"
    if provider == "openai":
        return "https://api.openai.com/v1"
    return ""                          # anthropic: SDK default

# cheap GET endpoints used by the health ping; providers without a
# free probe (anthropic) are assumed up — a bad key surfaces on the
# first real call and is logged there
_PROBES = {
    "ollama": "/api/tags",
    "openai": "/models",
}


def _adapter(mod: str, provider: str):
    """Lazy-import a provider's LangChain adapter; it's an optional
    extra, so a missing one gets a fix-it message, not a bare
    ModuleNotFoundError."""
    import importlib
    try:
        return importlib.import_module(mod)
    except ImportError:
        raise ImportError(
            f"provider {provider!r} needs {mod} — "
            f"pip install tribalpilot[{provider}] or rebuild the "
            f"image with LLM_PROVIDERS={provider}") from None


def _chat_model(provider: str, model: str, base: str,
                key: str | None):
    kw = {"model": model, "temperature": config.TEMPERATURE}
    if provider == "ollama":
        return _adapter("langchain_ollama", provider) \
            .ChatOllama(base_url=base, **kw)
    if provider == "anthropic":
        if base:
            kw["base_url"] = base
        return _adapter("langchain_anthropic", provider) \
            .ChatAnthropic(api_key=key, **kw)
    if provider == "openai":
        if base:
            kw["base_url"] = base
        return _adapter("langchain_openai", provider) \
            .ChatOpenAI(api_key=key, **kw)
    raise ValueError(
        f"unknown TRIBALPILOT_LLM_PROVIDER {provider!r} "
        f"(ollama | openai | anthropic)")


class AgentLLM:
    def __init__(self, base: str | None = None,
                 model: str | None = None):
        self.provider = config.LLM_PROVIDER
        self.base = (base or config.LLM_BASE_URL
                     or _default_base(self.provider)).rstrip("/")
        self.model = model or config.MODEL
        self.llm = _chat_model(self.provider, self.model, self.base,
                               config.LLM_API_KEY)
        self._up_at = 0.0
        self._up = None          # tri-state: None until first check —
                                 # so the first failure logs too

    def up(self) -> bool:
        if config.AGENT_OFF:
            return False
        probe = _PROBES.get(self.provider)
        if probe is None:
            return True
        if time.time() - self._up_at < config.HEALTH_SECS:
            return bool(self._up)
        try:
            req = urllib.request.Request(self.base + probe)
            if config.LLM_API_KEY:
                req.add_header("Authorization",
                               f"Bearer {config.LLM_API_KEY}")
            with urllib.request.urlopen(
                    req, timeout=config.HEALTH_TIMEOUT) as r:
                up = r.status == 200
        except (OSError, ValueError):
            up = False
        if up != self._up:       # log transitions only, not every poll
            if up:
                log.info("llm reachable at %s", self.base)
            else:
                log.warning("llm unreachable at %s — "
                            "agent answers degraded", self.base)
        self._up = up
        self._up_at = time.time()
        return self._up


def embedded_call(content: str) -> list[tuple[str, dict]]:
    """Model writing tool calls as text → [(name, args), ...].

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

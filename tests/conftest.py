# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
import os

os.environ["TRIBALPILOT_AGENT"] = "off"   # never hit an LLM in tests

import pytest

from tribalpilot.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.db")


class FakeLLM:
    """Drives graph.run with scripted tool calls / replies."""

    def __init__(self, replies):
        # replies: list of dicts — {"tool":name,"args":{}} or {"text":...}
        self._replies = list(replies)
        from langchain_core.language_models.fake import FakeListLLM
        self._inner = FakeListLLM(responses=["x"] * 50)
        self.llm = self

    def up(self):
        return True

    def bind_tools(self, tools):
        outer = self
        replies = outer._replies

        class Bound:
            def invoke(self, messages):
                from langchain_core.messages import AIMessage
                step = replies.pop(0) if replies else {"text": "done"}
                if "tool" in step:
                    return AIMessage(content="", tool_calls=[{
                        "id": f"c{len(replies)}", "name": step["tool"],
                        "args": step.get("args", {})}])
                return AIMessage(content=step["text"])
        return Bound()

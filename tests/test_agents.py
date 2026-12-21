# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
from tribalpilot.agent import answer, intake
from tribalpilot.agent.llm import embedded_call

from .conftest import FakeLLM


def test_embedded_call_promotion():
    assert embedded_call(
        '{"name":"save_fact","parameters":{"app":"app1",'
        '"category":"notes","data":{"text":"x"}}}'
    ) == [("save_fact", {"app": "app1", "category": "notes",
                        "data": {"text": "x"}})]
    assert embedded_call("plain reply") == []
    # several calls in one blob (a small-model failure mode)
    assert embedded_call(
        '{"name":"save_fact","parameters":{"app":"a","category":"c",'
        '"data":{}}}{"name":"list_apps","parameters":{}}'
    ) == [("save_fact", {"app": "a", "category": "c", "data": {}}),
          ("list_apps", {})]


def test_intake_saves_via_tool(store):
    llm = FakeLLM([
        {"tool": "save_fact", "args": {
            "app": "app1", "category": "description",
            "data": {"text": "token service"}}},
        {"text": "learned app1 is a token service. "
                 "Where does it run?"},
    ])
    r = intake.feed("app1 is a token service", store, llm)
    assert "token service" in r["reply"]
    assert store.facts("app1", "description")


def test_intake_offline_floor(store):
    r = intake.feed("app1 runs on t-01", store, None)
    assert "offline" in r["reply"]
    assert store.facts("unattributed", "notes")


def test_intake_stream_offline_stages(store):
    # offline + review buffer: stage the note, never write straight
    # into the registry — teach mode requires expert review
    buf = []
    evs = list(intake.feed_stream("app1 runs on t-01", store, None,
                                  staged=buf))
    assert any("staged" in e.get("text", "") for e in evs)
    assert len(buf) == 1 and buf[0]["category"] == "notes"
    assert store.facts("unattributed") == []


def test_intake_stream_offline_direct(store):
    evs = list(intake.feed_stream("app1 runs on t-01", store, None))
    assert evs[-1]["saved"]
    assert store.facts("unattributed", "notes")


def test_answer_reads_facts(store):
    store.save_fact("app1", "description",
                    {"text": "order service"}, "expert")
    llm = FakeLLM([
        {"tool": "get_facts", "args": {"app": "app1"}},
        {"text": "app1 is an order processing service."},
    ])
    r = answer.ask("what does app1 do", store, llm)
    assert "order processing" in r["answer"]
    assert r["tools_used"] == ["get_facts"]


def test_answer_offline(store):
    store.save_fact("app1", "notes", {"text": "hi"}, "expert")
    r = answer.ask("what is app1", store, None)
    assert r["offline"] and "app1" in r["answer"]


def test_tool_normalizes_spaced_name(store):
    # whisper often transcribes "app1" as "app 1"
    from tribalpilot.agent.tools import answer_tools
    store.save_fact("app1", "description", {"text": "order svc"},
                    "expert")
    get_facts = next(t for t in answer_tools(store)
                     if t.name == "get_facts")
    out = get_facts.invoke({"app": "app 1"})
    assert "order svc" in out


def test_delete_fact_tool(store):
    from tribalpilot.agent.tools import intake_tools
    fid = store.save_fact("app1", "notes", {"text": "junk"}, "expert")
    delete_fact = next(t for t in intake_tools(store, "expert")
                       if t.name == "delete_fact")
    assert "deleted" in delete_fact.invoke({"fact_id": fid})
    assert store.facts("app1") == []


def test_flag_invented(store):
    store.save_fact("app1", "commands",
                    {"items": [{"name": "start",
                                "command": "app1ctl start"}]}, "expert")
    # verbatim recorded command → untouched
    out = answer._flag_invented("run it with `app1ctl start`", store)
    assert "inferred" not in out
    # invented inline command → flagged, recorded one untouched
    out = answer._flag_invented(
        "run `rm -rf /` then `app1ctl start`", store)
    assert "rm -rf / (inferred)" in out and "`app1ctl start`" in out
    # invented fenced block → labeled line
    out = answer._flag_invented("try:\n```sh\n./fake.sh\n```", store)
    assert "inferred: ./fake.sh" in out
    # multi-line block: recorded line passes, invented flagged
    out = answer._flag_invented(
        "```sh\napp1ctl start\n./madeup.sh\n```", store)
    assert "app1ctl start" in out and "inferred: ./madeup.sh" in out
    # plain identifier, no command-shape → never flagged
    out = answer._flag_invented("restart `app1` tonight", store)
    assert "inferred" not in out


def test_embedded_call_edge_shapes():
    # tool_input / arguments shapes are accepted
    assert embedded_call(
        '{"tool":"list_apps","tool_input":{}}'
    ) == [("list_apps", {})]
    assert embedded_call(
        '{"name":"get_facts","arguments":{"app":"a"}}'
    ) == [("get_facts", {"app": "a"})]
    # json without name+dict-args is not a call; junk ignored
    assert embedded_call('{"name":"x","parameters":"notdict"}') == []
    assert embedded_call('[1,2,3] {"a":1}') == []
    assert embedded_call("") == []


def test_fetch_scheme_guard():
    # file:// would leak local files into the registry
    from tribalpilot.learn.fetch import fetch_text
    assert "http" in fetch_text("file:///etc/passwd")
    assert "http" in fetch_text("ftp://x/y")
    assert "http" in fetch_text("not a url")


def test_answer_nudge_when_no_tools(store):
    # first reply freelances with zero tool calls → nudged re-run
    store.save_fact("app1", "description", {"text": "order svc"},
                    "expert")
    llm = FakeLLM([
        {"text": "app1 is a payment gateway"},          # no tool
        {"tool": "get_facts", "args": {"app": "app1"}},
        {"text": "app1 is an order svc."},
    ])
    r = answer.ask("what is app1", store, llm)
    assert r["tools_used"] == ["get_facts"]
    assert "order svc" in r["answer"]

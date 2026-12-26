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


def test_intake_focus_blocks_cross_app(store):
    """End-to-end: feed() with focus=app1 → the agent's attempt to
    stage under app2 hits the refusal and lands in the reply instead
    of the buffer."""
    buf = []
    llm = FakeLLM([
        {"tool": "save_fact", "args": {"app": "app2",
                                       "category": "notes",
                                       "data": {"text": "x"}}},
        {"text": "saved app1's facts; the doc also covers app2 — "
                 "that belongs in its own session."},
    ])
    r = intake.feed("doc about app1, mentions app2", store, llm,
                    staged=buf, focus="app1")
    assert buf == []                     # refusal — nothing staged
    assert "app2" in r["reply"]


def test_intake_nudges_when_nothing_saved(store):
    """Teachable input (link/file) with zero saves → nudge re-run —
    the drifted 'helpful answer' failure mode."""
    buf = []
    llm = FakeLLM([
        {"text": "let me explain how GitHub repos work…"},  # drifted
        {"tool": "save_fact", "args": {"app": "pokerpilot",
                                       "category": "description",
                                       "data": {"text": "poker app"}}},
        {"text": "staged 1 fact."},
    ])
    r = intake.feed("doc text", store, llm, source="link", staged=buf)
    assert buf and buf[0]["app"] == "pokerpilot"
    assert r["reply"] == "staged 1 fact."


def test_intake_no_nudge_on_plain_chat(store):
    """A chat turn staging nothing is legitimate — 'expert' source
    doesn't get the re-run."""
    buf = []
    llm = FakeLLM([{"text": "hi there"}, {"text": "nudged"}])
    r = intake.feed("hello", store, llm, source="expert", staged=buf)
    assert r["reply"] == "hi there"


def test_intake_last_resort_stages_raw(store):
    """Both runs drift → the payload lands as a raw notes fact under
    the focus app instead of vanishing."""
    buf = []
    llm = FakeLLM([{"text": "here's how GitHub works…"},
                   {"text": "still explaining…"}])
    r = intake.feed("repo doc text", store, llm, source="link",
                    staged=buf, focus="app1")
    assert len(buf) == 1
    assert buf[0]["app"] == "app1" and buf[0]["category"] == "notes"
    assert buf[0]["data"]["text"] == "repo doc text"
    assert "not lost" in r["reply"]


def test_intake_last_resort_unattributed(store):
    """No focus → the raw note goes to the unattributed catch-all."""
    buf = []
    llm = FakeLLM([{"text": "x"}, {"text": "y"}])
    intake.feed("doc", store, llm, source="file", staged=buf)
    assert buf[0]["app"] == "unattributed"


def test_intake_last_resort_direct_save(store):
    """staged=None → the raw note saves straight to unattributed and
    is reported in `saved`."""
    llm = FakeLLM([{"text": "x"}, {"text": "y"}])
    r = intake.feed("doc body", store, llm, source="link")
    facts = store.facts("unattributed")
    assert len(facts) == 1 and facts[0]["data"]["text"] == "doc body"
    assert r["saved"] and "not lost" in r["reply"]


def test_intake_stream_last_resort(store):
    """The stream variant emits both honesty steps and ends with the
    note + a staged row."""
    buf = []
    llm = FakeLLM([{"text": "drift"}, {"text": "drift again"}])
    evs = list(intake.feed_stream("doc", store, llm, source="link",
                                  staged=buf))
    steps = [e["text"] for e in evs if e["type"] == "step"]
    assert any("re-extracting" in s for s in steps)
    assert any("raw content" in s for s in steps)
    final = evs[-1]
    assert final["type"] == "answer" and "not lost" in final["text"]
    assert buf[0]["category"] == "notes"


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


def test_save_fact_focus_guard(store):
    """An app-scoped session refuses facts filed under other apps —
    the refusal steers the model to record the relationship as the
    focus app's own fact instead."""
    from tribalpilot.agent.tools import intake_tools
    buf = []
    save_fact = next(t for t in intake_tools(
        store, "expert", staged=buf, focus="app1")
        if t.name == "save_fact")
    # another app's fact → refused, nothing staged
    out = save_fact.invoke({"app": "app2", "category": "notes",
                            "data": {"text": "runs on y-01"}})
    assert "refused" in out and buf == []
    # a fact ABOUT app1 that merely mentions app2 stages fine — the
    # mention builds the app1→app2 link edge
    out = save_fact.invoke({"app": "app1", "category": "dependencies",
                            "data": {"text": "expects tokens from app2"}})
    assert "staged" in out
    assert buf[0]["app"] == "app1"
    # whisper spacing still resolves before the guard compares
    out = save_fact.invoke({"app": "app 1", "category": "notes",
                            "data": {"text": "x"}})
    assert "staged" in out
    # no focus → unrestricted (new-app / no-hint sessions)
    buf2 = []
    save_any = next(t for t in intake_tools(
        store, "expert", staged=buf2) if t.name == "save_fact")
    out = save_any.invoke({"app": "app2", "category": "notes",
                           "data": {"text": "x"}})
    assert "staged" in out and buf2[0]["app"] == "app2"


def test_delete_fact_focus_guard(store):
    """Recorded deletes stage proposals — in a scoped session the
    guard must stop a recorded fact of ANOTHER app from even being
    proposed. Reads stay unrestricted either way."""
    from tribalpilot.agent.tools import intake_tools
    mine = store.save_fact("app1", "notes", {"text": "mine"}, "e")
    theirs = store.save_fact("app2", "notes", {"text": "theirs"}, "e")
    buf = []
    delete_fact = next(t for t in intake_tools(
        store, "expert", staged=buf, focus="app1")
        if t.name == "delete_fact")
    # another app's recorded fact → refused, still there, no proposal
    out = delete_fact.invoke({"fact_id": theirs})
    assert "refused" in out and store.facts("app2") and not buf
    # own recorded fact → staged proposal; nothing deleted yet
    out = delete_fact.invoke({"fact_id": mine})
    assert "staged" in out and buf[0]["data"]["delete"] == mine
    assert store.facts("app1")
    # unknown id → "no fact", not a refusal
    assert "no fact" in delete_fact.invoke({"fact_id": 9999})
    # staged ids are the session's own buffer — unaffected by owner
    out = delete_fact.invoke({"fact_id": "s9"})
    assert "no staged fact" in out
    # no focus → cross-app delete PROPOSAL allowed (review is Apply)
    other = store.save_fact("app2", "notes", {"text": "y"}, "e")
    buf2 = []
    unfocused = next(t for t in intake_tools(
        store, "expert", staged=buf2) if t.name == "delete_fact")
    assert "staged" in unfocused.invoke({"fact_id": other})
    assert buf2[0]["data"]["delete"] == other


def test_delete_fact_staged_proposal(store):
    """Recorded deletes stage for review instead of executing —
    the injected-doc wipe vector. Dedupes repeats."""
    from tribalpilot.agent.tools import intake_tools
    fid = store.save_fact("app1", "description",
                          {"text": "order svc"}, "expert")
    buf = []
    delete_fact = next(t for t in intake_tools(
        store, "expert", staged=buf, focus="app1")
        if t.name == "delete_fact")
    assert "staged" in delete_fact.invoke({"fact_id": fid})
    assert (buf[0]["category"] == "delete"
            and buf[0]["app"] == "app1"
            and buf[0]["data"]["delete"] == fid)
    assert store.facts("app1")                 # nothing ran yet
    assert "already" in delete_fact.invoke({"fact_id": fid})


def test_delete_fact_refused_from_source_material(store):
    """link/file payloads can never trigger deletions — only the
    expert's own chat can."""
    from tribalpilot.agent.tools import intake_tools
    fid = store.save_fact("app1", "description", {"text": "x"},
                          "expert")
    buf = []
    delete_fact = next(t for t in intake_tools(
        store, "link", staged=buf, focus="app1")
        if t.name == "delete_fact")
    assert "refused" in delete_fact.invoke({"fact_id": fid})
    assert not buf and store.facts("app1")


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
    # invented inline command → flagged, recorded one promoted to a
    # fenced copyable box
    out = answer._flag_invented(
        "run `rm -rf /` then `app1ctl start`", store)
    assert "rm -rf / (inferred)" in out
    assert "```sh\napp1ctl start\n```" in out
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


def test_promote_recorded_commands(store):
    """Commands recorded verbatim get fenced → copyable boxes — even
    when the model wrote them inline with backticks or quotes."""
    store.save_fact("app1", "commands",
                    {"items": [{"name": "start",
                                "command": "app1ctl start"}]}, "expert")
    # backticked + single-quoted + double-quoted all promote
    out = answer._flag_invented(
        "run 'app1ctl start', then `app1ctl start` "
        'or "app1ctl start" again', store)
    assert out.count("```sh\napp1ctl start\n```") == 3
    # invented commands never promote
    out = answer._flag_invented("try 'rm -rf /'", store)
    assert "```" not in out
    # recorded PROSE is not a command — 'payment gateway' is stored
    # under a non-command key/category, so it stays inline text
    store.save_fact("app1", "description",
                    {"text": "payment gateway"}, "expert")
    out = answer._flag_invented("it's a 'payment gateway'", store)
    assert "```" not in out
    # key-segment matching: 'transcript'/'executive' contain
    # 'script'/'exec' as substrings but aren't command keys
    store.save_fact("app1", "notes",
                    {"transcript": "deploy went fine",
                     "executive": "sara signed off"}, "expert")
    out = answer._flag_invented(
        "'deploy went fine' and 'sara signed off'", store)
    assert "```" not in out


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

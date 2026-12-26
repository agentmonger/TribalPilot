# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Tools — the only way agents touch the world.

Intake tools write to the store; answer tools only read. Each is a
thin LangChain @tool bound to a Store instance — the reasoning stays
in the model, the mechanics stay here.
"""

from __future__ import annotations

import re

from langchain_core.tools import tool

from .. import config
from ..store import Store


def next_staged_id(staged: list) -> str:
    """sN ids must be unique within the buffer across requests —
    tools are rebuilt per call, so derive from what exists."""
    n = max([int(s["sid"][1:]) for s in staged
             if s.get("sid", "").startswith("s")
             and s["sid"][1:].isdigit()] + [0])
    return f"s{n+1}"


def _norm(app: str) -> str:
    # list_apps decorates names with " (project)" — a model copying
    # that back into a lookup drops the suffix here; whisper/voice
    # also yields "app 1" for "app1" — spaces carry no meaning
    app = re.sub(r"\s*\([^)]*\)\s*$", "", app)
    return re.sub(r"\s+", "", app).lower()


def _list_names(store: Store) -> str:
    projs = store.app_projects()
    names = [f"{a} ({projs[a]})" if projs.get(a) else a
             for a in store.apps()]
    return ", ".join(names) if names else "no apps recorded yet"


def intake_tools(store: Store, source: str,
                 staged: list | None = None,
                 focus: str = "") -> list:
    """Write-side tools for the expert-facing agent.

    `staged` — when a list is passed, save_fact/delete_fact operate on
    a review buffer (ids s1, s2…) instead of the real store; the API
    commits the buffer when the expert hits Apply.
    `focus` — the app this session is teaching; when set, save_fact
    refuses any other app name and delete_fact refuses recorded ids
    owned by other apps, so a misfiled write can't land outside the
    session (cross-app relationships still record as the focus app's
    own 'dependencies'-style facts; reads stay unrestricted).
    """

    _PLACEHOLDERS = {"app", "app_name", "appname", "name", "unknown",
                     "unknownapp", "unknown_app", "the_app", "myapp",
                     "application", "service", "it", "this_app"}

    def _staged_rows(app: str = ""):
        return [s for s in staged or ()
                if not s.get("deleted")
                and (not app or s["app"] == app)]

    @tool
    def save_fact(app: str, category: str, data: dict) -> str:
        """Save one fact about an app. `app` is the app name,
        `category` any label (description/commands/location/...),
        `data` a JSON object shaped however fits the fact."""
        name = _norm(app)
        if name in _PLACEHOLDERS:
            return ("refused — that's a placeholder, not a real app "
                    "name; ask the expert which app they mean")
        if focus and name != _norm(focus):
            fn = _norm(focus)
            return (f"refused — this session is teaching '{fn}'; "
                    f"'{name}' is a different app. If {fn} depends on "
                    f"{name}, record that as a {fn} fact (e.g. "
                    f"category 'dependencies'); otherwise name {name} "
                    "in your reply so the expert knows the input "
                    "covers it")
        if staged is not None:
            sid = next_staged_id(staged)
            staged.append({"sid": sid, "app": name,
                           "category": category.strip(),
                           "data": data, "source": source})
            return (f"staged {sid} under {name}/{category} — "
                    "pending expert review")
        fid = store.save_fact(name, category.strip(), data, source)
        return f"saved fact #{fid} under {app}/{category}"

    @tool
    def get_facts(app: str, category: str = "") -> str:
        """Read recorded facts for an app, optionally one category.
        Use to check what's already known before saving or asking.
        Staged (unapplied) facts show up with s-prefixed ids."""
        name = _norm(app)
        rows = store.facts(name, category or None)
        out = ""
        if not rows and category:
            rows = store.facts(name)
            if rows:
                out = (f"no '{category}' category — here is "
                       f"everything recorded for {name}:\n")
        out += _dump(rows) if rows else "nothing recorded"
        pend = [s for s in _staged_rows(name)
                if not category or s["category"] == category]
        if pend:
            out += "\n— staged (not yet applied) —\n" + _dump([
                {"id": s["sid"], "category": s["category"],
                 "data": s["data"]} for s in pend])
        return out

    @tool
    def list_apps() -> str:
        """List every app currently known, each with its project
        in parens — "cart-svc (payments)"."""
        return _list_names(store)

    @tool
    def fetch_link(url: str) -> str:
        """Fetch a documentation/Confluence/Jira/repo URL and return
        its text content for learning."""
        from ..learn.fetch import fetch_text
        return fetch_text(url)[:config.CTX_DOC]

    @tool
    def delete_fact(fact_id: str | int) -> str:
        """Delete a fact — a staged id like `s3` (proposed but not
        applied yet) drops right away; a recorded fact id like `17`
        (shown in get_facts output) stages a deletion proposal the
        expert confirms at Apply. Use when the expert corrects or
        retracts something, or a fact is wrong/junk."""
        fid = str(fact_id).strip().lower()
        if fid.startswith("s") and fid[1:].isdigit():
            if staged is None:
                return f"no staged fact {fid}"
            for s in staged:
                if s["sid"] == fid and not s.get("deleted"):
                    s["deleted"] = True
                    return f"dropped staged fact {fid}"
            return f"no staged fact {fid}"
        if fid.isdigit():
            num = int(fid)
            owner = store.fact_app(num)
            if (focus and owner is not None
                    and _norm(owner) != _norm(focus)):
                return (f"refused — fact #{fid} belongs to '{owner}'; "
                        f"this session only edits '{_norm(focus)}'")
            if owner is None:
                return f"no fact #{fid}"
            if source in ("link", "file"):
                # injection guard: deletions may only follow the
                # expert's own chat — never a doc/link's say
                return ("refused — source material can't trigger "
                        "deletions; the expert must ask in chat")
            if staged is not None:
                # recorded deletes were instant + silent — now they
                # stage like saves so Apply is the review gate
                if any(s["data"].get("delete") == num
                       and not s.get("deleted") for s in staged):
                    return (f"deletion of fact #{fid} already "
                            "proposed")
                sid = next_staged_id(staged)
                staged.append({"sid": sid, "app": owner,
                               "category": "delete",
                               "data": {"delete": num,
                                        "text": f"delete fact "
                                                f"#{num}"},
                               "source": source})
                return (f"staged deletion of fact #{fid} as {sid} — "
                        "pending expert review at Apply")
            return (f"deleted fact #{fid}"
                    if store.delete_fact(num)
                    else f"no fact #{fid}")
        return "pass a fact id like `s3` (staged) or `17` (recorded)"

    return [save_fact, get_facts, list_apps, fetch_link, delete_fact]


def answer_tools(store: Store) -> list:
    """Read-side tools for the user-facing agent."""

    @tool
    def list_apps() -> str:
        """List every app currently known, each with its project
        in parens — "cart-svc (payments)"."""
        return _list_names(store)

    @tool
    def get_facts(app: str, category: str = "") -> str:
        """Read recorded facts for an app, optionally one category.
        Call without a category when unsure which one applies."""
        name = _norm(app)
        rows = store.facts(name, category or None)
        if not rows and category:
            rows = store.facts(name)
            if rows:
                return (f"no '{category}' category — here is "
                        f"everything recorded for {name}:\n"
                        + _dump(rows))
        return _dump(rows)

    @tool
    def search_facts(app: str, query: str) -> str:
        """Search an app's facts by keyword — matches categories
        and content."""
        name = _norm(app)
        rows = store.search(name, query)
        if not rows:  # multi-word query: retry per term, union hits
            seen = {}
            for term in re.findall(r"[a-z0-9_]+", query.lower()):
                if len(term) >= 3:
                    for r in store.search(name, term):
                        seen[r["id"]] = r
            rows = list(seen.values())
        return _dump(rows)

    @tool
    def get_commands(app: str) -> str:
        """Facts in the 'commands' category — runnable commands the
        expert recorded for this app."""
        rows = store.facts(_norm(app), "commands")
        return _dump(rows)

    @tool
    def find_connections(app: str) -> str:
        """Relationship material for an app: other apps its facts
        mention, apps that mention it, identifiers shared with other
        apps (same host/DB/endpoint → shared infrastructure), and
        indirect paths through a third app. Detection is mechanical —
        interpreting what the links mean is your job."""
        name = _norm(app)
        c = store.connections(name)
        parts = []
        if c["mentions"]:
            parts.append(
                f"{name}'s facts mention: {', '.join(c['mentions'])}")
        if c["mentioned_by"]:
            parts.append(
                f"{name} is mentioned in facts of: "
                + ", ".join(c["mentioned_by"]))
        for t, others in c["shared"].items():
            parts.append(
                f"shared identifier '{t}' also in: {', '.join(others)}")
        for p in c["paths"]:
            parts.append("indirect path: " + " → ".join(p))
        return "\n".join(parts) if parts else "no connections detected"

    @tool
    def get_category_facts(category: str) -> str:
        """Every app's facts in one category — the org's standard
        pattern (e.g. 'commands' shows how apps here are typically
        started/stopped, 'location' where they live). Use when the
        asked app's record is thin and company convention likely
        applies — present the pattern as inference, not record."""
        out = []
        for a in store.apps():
            for r in store.facts(a, category.strip().lower()):
                out.append(f"{a} #{r['id']}: {_render(r['data'])}")
        return ("\n".join(out)[:config.CTX_SEARCH] if out
                else f"no '{category}' facts on any app")

    return [list_apps, get_facts, search_facts, get_commands,
            find_connections, get_category_facts]


def describe_tools(tools: list) -> str:
    return "\n".join(f"- {t.name}: {t.description}" for t in tools)


def _render(data) -> str:
    """Flatten arbitrary fact JSON into a readable line — a small
    model quotes literals from this far more reliably than it can
    pick them out of a nested JSON dump."""
    if isinstance(data, dict):
        if set(data) == {"text"}:
            return str(data["text"])
        if "items" in data and isinstance(data["items"], list):
            return "; ".join(_render(i) for i in data["items"])
        return "{ " + ", ".join(f"{k}: {_render(v)}"
                                for k, v in data.items()) + " }"
    if isinstance(data, list):
        return "; ".join(_render(i) for i in data)
    return str(data)


def _dump(rows: list[dict]) -> str:
    if not rows:
        return "nothing recorded"
    lines = [f"#{r['id']} [{r['category']}] {_render(r['data'])}"
             for r in rows]
    return "\n".join(lines)[:config.CTX_SEARCH]

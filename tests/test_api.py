# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
from fastapi.testclient import TestClient


def _login(c, db_path, user="expert@corp.com", pw="pw1234"):
    """Seed a confirmed account straight into the store, then log in
    through the real endpoint."""
    from tribalpilot.store import Store
    Store(db_path).create_user(user, pw)
    tok = c.post("/api/auth/login",
                 json={"username": user, "password": pw}
                 ).json()["token"]
    return {"X-TribalPilot-Token": tok}


def test_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    # the module read DB_FILE at import — rebuild store bound to tmp
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # Teach needs a login
    assert c.post("/api/feed", data={"notes": "x"}).status_code == 401
    H = _login(c, tmp_path / "api.db")

    r = c.post("/api/feed", data={"notes": "app1 is a thing"},
               headers=H)
    assert r.status_code == 200 and "reply" in r.json()

    r = c.post("/api/ask", json={"question": "what is app1"})
    assert r.status_code == 200 and "answer" in r.json()

    # staged facts stay out of the registry until Apply —
    # 'unattributed' the app is always seeded, but it has no facts
    assert not c.get("/api/knowledge", headers=H).json().get(
        "unattributed")
    r = c.post("/api/feed/apply", data={}, headers=H)
    assert r.json()["applied"] >= 1
    k = c.get("/api/knowledge", headers=H).json()
    assert "unattributed" in k and "notes" in k["unattributed"]


def test_update_fact_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # auth-gated like every write path
    assert c.put("/api/facts/1", json={"data": {}}).status_code == 401
    H = _login(c, tmp_path / "api.db")

    from tribalpilot.store import Store
    fid = Store(tmp_path / "api.db").save_fact(
        "app1", "notes", {"text": "old"}, "test")
    rows = c.get("/api/facts?app=app1", headers=H).json()
    assert rows[0]["id"] == fid
    # unauthenticated callers get nothing at all now
    assert c.get("/api/facts?app=app1").status_code == 401
    # and teacher emails/timestamps never leave the server
    assert "source" not in rows[0] and "created_at" not in rows[0]

    r = c.put(f"/api/facts/{fid}",
              json={"category": "description",
                    "data": {"text": "new"}}, headers=H)
    assert r.json()["ok"]
    k = c.get("/api/knowledge?app=app1", headers=H).json()
    assert k["app1"]["description"][0]["text"] == "new"
    assert "notes" not in k["app1"]

    # unknown id → error, not a crash
    assert "error" in c.put("/api/facts/9999",
                            json={"data": {}}, headers=H).json()


def test_provision_forced_change(tmp_path, monkeypatch):
    """No public signup: admins provision accounts with the default
    password; first login must change it before anything else works."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # signup is gone entirely
    assert c.post("/api/auth/signup", json={
        "username": "e@x.co", "password": "pw1234"}).status_code in (
        404, 405)

    # provisioning happens through Store (admin member/rep adds use it)
    from tribalpilot.store import Store
    from tribalpilot import config
    store = Store(tmp_path / "api.db")
    assert store.provision_user("expert@corp.com")
    assert not store.provision_user("expert@corp.com")   # duplicate
    assert not store.provision_user("not-an-email")      # bad email
    store.db.close()      # don't hold a second conn across the API calls

    # first login works on the default password but flags must_change
    r = c.post("/api/auth/login", json={
        "username": "expert@corp.com",
        "password": config.DEFAULT_PASSWORD}).json()
    assert r["token"] and r["must_change"] is True
    h = {"X-TribalPilot-Token": r["token"]}

    # everything else is 403 while the flag is up — even read paths
    assert c.get("/api/my/access", headers=h).status_code == 403
    assert c.get("/api/knowledge", headers=h).status_code == 403

    # forced change: bad candidates rejected
    assert c.post("/api/auth/password", headers=h, json={
        "new": "short"}).json()["error"]
    assert c.post("/api/auth/password", headers=h, json={
        "new": config.DEFAULT_PASSWORD}).json()["error"]
    # the real change clears the flag — no current needed (token auth)
    assert c.post("/api/auth/password", headers=h, json={
        "new": "real-password-9"}).json()["ok"]

    # now the world opens; relogin shows must_change cleared
    assert c.get("/api/my/access", headers=h).status_code == 200
    r = c.post("/api/auth/login", json={
        "username": "expert@corp.com",
        "password": "real-password-9"}).json()
    assert r["must_change"] is False
    assert c.post("/api/auth/login", json={
        "username": "expert@corp.com",
        "password": config.DEFAULT_PASSWORD}).json()["error"]

    # a logged-in (unflagged) user must prove the current password
    h = {"X-TribalPilot-Token": r["token"]}
    assert c.post("/api/auth/password", headers=h, json={
        "current": "wrong", "new": "another-pw-1"}).json()["error"]
    assert c.post("/api/auth/password", headers=h, json={
        "current": "real-password-9",
        "new": "another-pw-1"}).json()["ok"]


def test_create_app_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    assert c.post("/api/apps", json={"name": "app9"}).status_code == 401
    H = _login(c, tmp_path / "api.db")
    # only project representatives create apps — rep check precedes
    # existence so strangers can't enumerate project names
    r = c.post("/api/apps", json={"name": "App 9", "project": "core"},
               headers=H)
    assert r.status_code == 403
    assert "representative" in r.json()["detail"]
    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.add_project("core", "seed")
    s.set_project_admin("core", "expert@corp.com")
    r = c.post("/api/apps", json={"name": "App 9", "project": "core"},
               headers=H)
    assert r.json() == {"ok": True, "app": "app9", "project": "core"}
    r = c.post("/api/apps", json={"name": "app9", "project": "core"},
               headers=H)
    assert "already exists" in r.json()["error"]
    assert [a for a in c.get("/api/apps").json()
            if a != "unattributed"] == ["app9"]


def test_feed_rejects_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed", data={}, headers=H)
    assert r.json()["error"]


def test_feed_stream_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed/stream", data={}, headers=H)
    assert r.status_code == 200
    assert "nothing to learn" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_session_lru_never_self_evicts(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    saved_sessions = app_mod._SESSIONS
    app_mod._SESSIONS = __import__("collections").OrderedDict()
    try:
        for i in range(app_mod.MAX_SESSIONS):
            app_mod._remember(f"s{i}", "q", "a")
        # s0 is the LRU — remembering into it must not wipe its
        # history (it moves to the back before eviction runs)
        app_mod._remember("s0", "q2", "a2")
        assert len(app_mod._SESSIONS["s0"]) == 4
        # a brand-new session evicts s1 — now the true LRU
        app_mod._remember("new", "q", "a")
        assert len(app_mod._SESSIONS) == app_mod.MAX_SESSIONS
        assert "s0" in app_mod._SESSIONS
        assert "s1" not in app_mod._SESSIONS
    finally:
        app_mod._SESSIONS = saved_sessions


def test_config_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    j = c.get("/api/config").json()
    assert j["agent_secs"] > 0 and j["intake_secs"] > 0


def test_graph_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    # seed two linked apps straight into the store the API will open
    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.save_fact("order-api", "dependencies",
                {"text": "calls pay-ui via edge-gw"}, "expert")
    s.save_fact("pay-ui", "dependencies",
                {"text": "front-end; api is order-api"}, "expert")
    s.save_fact("etl-batch", "description",
                {"text": "standalone job"}, "expert")
    c = TestClient(app_mod.app)
    j = c.get("/api/graph").json()
    assert set(j["apps"]) == {"order-api", "pay-ui", "etl-batch",
                              "unattributed"}
    assert "pay-ui" in j["links"]["order-api"]
    assert "order-api" in j["links"]["pay-ui"]
    assert j["links"]["etl-batch"] == []


def test_graph_projects(tmp_path, monkeypatch):
    """/api/graph emits the app→project map the dropdown + scoped
    search on the map toolbar are built from."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.add_project("pay", "boss@x.co")
    s.add_app("pay-a", project="pay")
    s.add_app("pay-b", project="pay")
    s.save_fact("loose", "notes", {"text": "x"}, "e")
    c = TestClient(app_mod.app)
    j = c.get("/api/graph").json()
    assert j["projects"]["pay-a"] == "pay"
    assert j["projects"]["pay-b"] == "pay"
    # unprojected apps + the unattributed catch-all stay '' — the
    # frontend renders them grey and never lists them as options
    assert j["projects"]["loose"] == ""
    assert j["projects"]["unattributed"] == ""
    assert set(j["projects"]) == set(j["apps"])


def test_project_filter_ui():
    """Map toolbar: project dropdown precedes find-app on both map
    pages and scopes the fuzzy search (regression guard on markup)."""
    from pathlib import Path
    static = Path(__file__).parent.parent / "tribalpilot" / "static"
    for page, sel, box in (("index.html", "psel-ask", "asearch-ask"),
                           ("teach.html", "psel-feed", "asearch-feed")):
        html = (static / page).read_text("utf-8")
        assert f'id="{sel}"' in html
        assert html.index(f'id="{sel}"') < html.index(f'id="{box}"')
    js = (static / "app.js").read_text("utf-8")
    assert ">all projects</option>" in js
    # appMatch rejects out-of-project apps → search finds only inside
    # the selected project; OPEN_KEY keeps the unprojected 'open'
    # option from colliding with the '' all-projects value
    assert "projKey(name)!==projFilter" in js
    assert "OPEN_KEY" in js
    # hidden until a second project exists — small registries stay
    # uncluttered
    assert "projs.length<2" in js


def test_map_helpers_defined():
    """Every function an inline on*= handler names must exist on
    its page (or in app.js) — an undefined redrawEdges once left
    edges detached from nodes, and the page split multiplied the
    places a handler can drift from its definition."""
    import re
    from pathlib import Path
    static = Path(__file__).parent.parent / "tribalpilot" / "static"
    js = (static / "app.js").read_text("utf-8")
    pages = ("index.html", "teach.html", "knowledge.html",
             "projects.html")
    for page in pages:
        html = (static / page).read_text("utf-8")
        names = set(re.findall(r'on\w+="([a-zA-Z_]+)\(', html))
        names.discard("if")          # onclick="if(cond)fn()"
        for name in names:
            assert (f"function {name}" in html + js), \
                f"{page}: handler {name}() is not defined"
    # same check for markup app.js injects at runtime (nmenu, nov…)
    # — those handlers land on whichever page hosts the element
    injected = set(re.findall(r'on\w+="([a-zA-Z_]+)\(', js))
    injected.discard("if")
    allsrc = js + "".join((static / p).read_text("utf-8")
                          for p in pages)
    for name in injected:
        assert f"function {name}" in allsrc, \
            f"app.js injects a handler {name}() nothing defines"
    # and the map pipeline pieces called only from JS internals
    for fn in ("redrawEdges", "positionStage", "stageApps",
               "edgeSvg", "edgePairs", "fitMap"):
        assert f"function {fn}" in js


def test_pages_and_nav():
    """The UI is four pages sharing app.css/app.js — every page wires
    the shared nav + userbox and its own stage markup."""
    from pathlib import Path
    static = Path(__file__).parent.parent / "tribalpilot" / "static"
    for page, tab in (("index.html", "tab-ask"),
                      ("teach.html", "tab-feed"),
                      ("knowledge.html", "tab-know"),
                      ("projects.html", "tab-admin")):
        html = (static / page).read_text("utf-8")
        assert 'src="/static/app.js"' in html
        assert 'href="/static/app.css"' in html
        assert 'id="userbox"' in html          # login/email chip lives
        assert f'id="{tab}" class="active"' in html   # right tab lit
    # auth overlay is injected once by app.js — login + forgot + menu
    js = (static / "app.js").read_text("utf-8")
    for fn in ("openLogin", "openUmenu", "changePw", "doLogout",
               "buildAuthDom", "initShared"):
        assert f"function {fn}" in js


def test_delete_app_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    assert c.delete("/api/apps/app1").status_code == 401
    H = _login(c, tmp_path / "api.db")

    # memberless (open) apps can be edited but not deleted — admin
    # role required, and memberless grants none
    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.save_fact("app1", "notes", {"text": "x"}, "e")
    assert c.delete("/api/apps/app1", headers=H).status_code == 403
    s.set_member("app1", "expert@corp.com", "admin")
    r = c.delete("/api/apps/app1", headers=H)
    assert r.json()["deleted"] and r.json()["facts"] >= 1
    assert "app1" not in c.get("/api/apps").json()
    r = c.delete("/api/apps/app1", headers=H)
    assert "no app" in r.json()["error"]


def test_access_enforcement(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.add_project("core", "seed")
    s.set_project_admin("core", "expert@corp.com")
    s.add_app("app1", project="core")
    s.set_member("app1", "viewer@corp.com", "viewer")

    H = _login(c, tmp_path / "api.db")            # expert = rep
    HV = _login(c, tmp_path / "api.db",
                user="viewer@corp.com")           # viewer on app1
    HX = _login(c, tmp_path / "api.db",
                user="stranger@corp.com")         # nobody

    # /api/my/access reflects allocation
    assert c.get("/api/my/access", headers=HV).json()["apps"] == {
        "app1": "viewer"}
    assert c.get("/api/my/access", headers=HX).json()["apps"] == {}

    # viewer sees knowledge, stranger gets 403 on allocated app
    assert c.get("/api/knowledge?app=app1", headers=HV).status_code == 200
    assert c.get("/api/knowledge?app=app1", headers=HX).status_code == 403

    # viewer can't teach, editor-level rep can
    r = c.post("/api/feed", data={"notes": "x", "app_hint": "app1"},
               headers=HV)
    assert "no editor access" in r.json()["error"]
    r = c.post("/api/feed", data={"notes": "x", "app_hint": "app1"},
               headers=H)
    assert "reply" in r.json() or r.json().get("saved") is not None \
        or "error" not in r.json()

    # viewer can't manage members; rep (project admin) can
    r = c.post("/api/apps/app1/members",
               json={"username": "stranger@corp.com", "role": "editor"},
               headers=HV)
    assert r.status_code == 403
    r = c.post("/api/apps/app1/members",
               json={"username": "stranger@corp.com", "role": "editor"},
               headers=H)
    assert r.json()["ok"]
    # member list visible to members
    ms = c.get("/api/apps/app1/members", headers=HV).json()
    assert {m["username"] for m in ms} >= {
        "viewer@corp.com", "stranger@corp.com"}

    # projects: only superadmin
    assert c.post("/api/projects", json={"name": "p2"},
                  headers=H).status_code == 403


def test_patch_project(tmp_path, monkeypatch):
    """Superadmin renames a project (apps + reps move atomically) and
    swaps its owner — an unknown owner email gets provisioned."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("TRIBALPILOT_SUPERADMINS", "boss@corp.com")
    from tribalpilot import config
    monkeypatch.setattr(config, "SUPERADMINS", {"boss@corp.com"})
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.add_project("pay", "boss@corp.com")
    s.set_project_admin("pay", "rep@corp.com")
    s.add_app("pay-a", project="pay")
    s.add_app("pay-b", project="pay")
    # the superadmin bootstrap already provisioned the boss account on
    # the default password — set a real one so _login works
    s.set_password("boss@corp.com", "pw1234")
    s.db.close()

    HS = _login(c, tmp_path / "api.db", user="boss@corp.com")
    H = _login(c, tmp_path / "api.db", user="rep@corp.com")

    # reps can't touch project admin — super only
    assert c.patch("/api/projects/pay", json={"name": "payments"},
                   headers=H).status_code == 403

    # rename: apps + rep rows follow, old name gone
    r = c.patch("/api/projects/pay", json={"name": "payments"},
                headers=HS)
    assert r.json() == {"ok": True, "project": "payments"}
    names = [p["name"] for p in
             c.get("/api/projects", headers=HS).json()]
    # 'core' is the ACL backfill project; 'pay' became 'payments'
    assert names == ["core", "payments"]
    g = c.get("/api/graph").json()["projects"]
    assert g["pay-a"] == g["pay-b"] == "payments"
    # the rep keeps admin through the rename
    assert c.get("/api/my/access", headers=H).json()["projects"] == [
        "payments"]
    # name collision → error, nothing moved
    assert c.patch("/api/projects/payments", json={"name": "core"},
                   headers=HS).json()["error"]
    assert c.get("/api/projects", headers=HS).json()

    # change owner: replaces all reps, provisions a new account
    r = c.patch("/api/projects/payments", json={"rep": "new@corp.com"},
                headers=HS)
    assert r.json()["rep"] == "new@corp.com"
    assert r.json()["provisioned"] is True
    projs = {p["name"]: p for p in
             c.get("/api/projects", headers=HS).json()}
    assert projs["payments"]["admins"] == ["new@corp.com"]
    # old rep lost the project; new owner can log in on the default
    assert c.get("/api/my/access", headers=H).json()["projects"] == []
    from tribalpilot import config as _c
    j = c.post("/api/auth/login", json={"username": "new@corp.com",
               "password": _c.DEFAULT_PASSWORD}).json()
    assert j["must_change"] is True


def test_apply_skips_unallocated(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.save_fact("locked-app", "notes", {"text": "x"}, "e")
    s.set_member("locked-app", "other@corp.com", "admin")
    # stage two facts for the user: one on locked-app, one on the
    # open 'unattributed' bucket
    s.stage_put("expert@corp.com", "ctx", {
        "sid": "s1", "app": "locked-app", "category": "notes",
        "data": {"text": "denied"}, "source": "e"})
    s.stage_put("expert@corp.com", "ctx", {
        "sid": "s2", "app": "unattributed", "category": "notes",
        "data": {"text": "ok"}, "source": "e"})
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed/apply", data={"app_hint": "ctx"}, headers=H)
    assert r.json()["applied"] == 1 and r.json()["skipped"] == 1
    # the denied fact stays staged, the applied one is gone
    pending = s.stage_list("expert@corp.com", "ctx")
    assert [p["app"] for p in pending] == ["locked-app"]
    assert s.facts("unattributed")


def test_apply_executes_delete_proposals(tmp_path, monkeypatch):
    """Staged {'delete': id} rows run store.delete_fact at Apply —
    same permission check as saves (row app = the fact's owner)."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    fid = s.save_fact("app1", "notes", {"text": "x"}, "e")
    s.stage_put("expert@corp.com", "ctx", {
        "sid": "s1", "app": "app1", "category": "delete",
        "data": {"delete": fid, "text": f"delete fact #{fid}"},
        "source": "e"})
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed/apply", data={"app_hint": "ctx"}, headers=H)
    assert r.json()["applied"] == 1
    assert not s.facts("app1")
    # a proposal for an app the user can't edit stays staged
    fid2 = s.save_fact("locked", "notes", {"text": "y"}, "e")
    s.set_member("locked", "other@corp.com", "admin")
    s.stage_put("expert@corp.com", "ctx", {
        "sid": "s2", "app": "locked", "category": "delete",
        "data": {"delete": fid2}, "source": "e"})
    r = c.post("/api/feed/apply", data={"app_hint": "ctx"}, headers=H)
    assert r.json()["skipped"] == 1
    assert s.facts("locked")                   # untouched


def test_apply_new_ctx_registers_app(tmp_path, monkeypatch):
    """A 'new app' buffer names an unregistered app — apply registers
    it under the rep's first project + makes them admin, so the
    facts don't skip forever."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    s = Store(tmp_path / "api.db")
    s.add_project("core", "seed")
    s.set_project_admin("core", "expert@corp.com")
    s.stage_put("expert@corp.com", "new", {
        "sid": "s1", "app": "brand-new", "category": "notes",
        "data": {"text": "hello"}, "source": "e"})
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed/apply", data={"new_app": "1"}, headers=H)
    assert r.json()["applied"] == 1 and r.json()["skipped"] == 0
    assert "brand-new" in s.apps()
    assert s.app_project("brand-new") == "core"
    assert s.role_of("expert@corp.com", "brand-new") == "admin"
    assert s.facts("brand-new")
    # a non-rep's 'new' buffer can't conjure apps — stays staged
    s.stage_put("viewer@corp.com", "new", {
        "sid": "s1", "app": "sneaky", "category": "notes",
        "data": {"text": "x"}, "source": "e"})
    HV = _login(c, tmp_path / "api.db", user="viewer@corp.com")
    r = c.post("/api/feed/apply", data={"new_app": "1"}, headers=HV)
    assert r.json()["skipped"] == 1
    assert "sneaky" not in s.apps()


def test_confirm_token_single_use(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    monkeypatch.delenv("TRIBALPILOT_SMTP_HOST", raising=False)
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    from tribalpilot.store import Store
    Store(tmp_path / "api.db").create_user("e@x.co", "pw1234")

    # forgot → dev reset link (no SMTP) → one-shot token form
    j = c.post("/api/auth/forgot",
               json={"username": "e@x.co"}).json()
    assert j["ok"] and j["dev_reset"]
    tok = j["dev_reset"].split("token=")[1]
    assert c.get(f"/api/auth/reset?token={tok}").status_code == 200
    r = c.post("/api/auth/reset",
               json={"token": tok, "new": "brand-new-pw-9"})
    assert r.json()["ok"]
    # replayed link → gone (token was consumed)
    assert c.get(f"/api/auth/reset?token={tok}").status_code == 404
    assert c.post("/api/auth/reset",
                  json={"token": tok, "new": "another-9"}
                  ).json()["error"]
    # old password dead, new one live
    assert c.post("/api/auth/login",
                  json={"username": "e@x.co",
                        "password": "pw1234"}).json()["error"]
    assert c.post("/api/auth/login",
                  json={"username": "e@x.co",
                        "password": "brand-new-pw-9"}).json()["token"]
    # unknown email → identical shape (no account enumeration)
    j2 = c.post("/api/auth/forgot",
                json={"username": "ghost@x.co"}).json()
    assert j2["ok"] and "dev_reset" not in j2


def test_feed_parts_link_handling(tmp_path, monkeypatch):
    """_feed_parts inlines fetched link content like a file upload;
    fetch failures and empty bodies fall back to the fetch_link
    tool instruction."""
    monkeypatch.setenv("TRIBALPILOT_DB", str(tmp_path / "api.db"))
    from tribalpilot.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    import tribalpilot.learn.fetch as fetch_mod

    monkeypatch.setattr(fetch_mod, "fetch_text",
                        lambda u: "# readme\nstuff")
    parts, err = app_mod._feed_parts("", "https://x/y", None)
    assert err is None and parts[0][1] == "link"
    assert parts[0][0].startswith("[link: https://x/y]")
    assert "# readme" in parts[0][0]

    for bad in ("clone failed: nope", "only http(s) links can be "
                "fetched", ""):
        monkeypatch.setattr(fetch_mod, "fetch_text", lambda u: bad)
        parts, err = app_mod._feed_parts("", "https://x/y", None)
        assert err is None
        assert parts[0][0].startswith("Expert shared this link")
        assert "https://x/y" in parts[0][0]

from fastapi.testclient import TestClient


def _login(c, db_path, user="expert@corp.com", pw="pw1234"):
    """Seed a confirmed account straight into the store, then log in
    through the real endpoint."""
    from gonna.store import Store
    Store(db_path).create_user(user, pw)
    tok = c.post("/api/auth/login",
                 json={"username": user, "password": pw}
                 ).json()["token"]
    return {"X-Gonna-Token": tok}


def test_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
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

    # staged facts stay out of the registry until Apply
    assert "unattributed" not in c.get("/api/apps").json()
    r = c.post("/api/feed/apply", data={}, headers=H)
    assert r.json()["applied"] >= 1
    assert "unattributed" in c.get("/api/apps").json()
    k = c.get("/api/knowledge").json()
    assert "unattributed" in k and "notes" in k["unattributed"]


def test_update_fact_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # auth-gated like every write path
    assert c.put("/api/facts/1", json={"data": {}}).status_code == 401
    H = _login(c, tmp_path / "api.db")

    from gonna.store import Store
    fid = Store(tmp_path / "api.db").save_fact(
        "app1", "notes", {"text": "old"}, "test")
    rows = c.get("/api/facts?app=app1").json()
    assert rows[0]["id"] == fid
    # unauthenticated callers must never see teacher emails/timestamps
    assert "source" not in rows[0] and "created_at" not in rows[0]

    r = c.put(f"/api/facts/{fid}",
              json={"category": "description",
                    "data": {"text": "new"}}, headers=H)
    assert r.json()["ok"]
    k = c.get("/api/knowledge?app=app1").json()
    assert k["app1"]["description"][0]["text"] == "new"
    assert "notes" not in k["app1"]

    # unknown id → error, not a crash
    assert "error" in c.put("/api/facts/9999",
                            json={"data": {}}, headers=H).json()


def test_signup_confirm_login(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    monkeypatch.delenv("GONNA_SMTP_HOST", raising=False)
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # signup is by email; without SMTP the API returns the dev link
    r = c.post("/api/auth/signup",
               json={"username": "expert@corp.com", "password": "pw1234"})
    j = r.json()
    assert j["ok"] and j["dev_confirm"] and "token" not in j

    # unconfirmed login is blocked
    r = c.post("/api/auth/login",
               json={"username": "expert@corp.com", "password": "pw1234"})
    assert "confirm" in r.json()["error"]

    # hit the emailed link → confirmed → login works
    tok_param = j["dev_confirm"].split("token=")[1]
    assert c.get(f"/api/auth/confirm?token={tok_param}").status_code == 200
    r = c.post("/api/auth/login",
               json={"username": "expert@corp.com", "password": "pw1234"})
    assert r.json()["token"] and r.json()["user"] == "expert@corp.com"

    # non-email signup rejected
    r = c.post("/api/auth/signup",
               json={"username": "notanemail", "password": "pw1234"})
    assert r.json()["error"]


def test_create_app_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    assert c.post("/api/apps", json={"name": "app9"}).status_code == 401
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/apps", json={"name": "App 9"}, headers=H)
    assert r.json() == {"ok": True, "app": "app9"}   # normalized
    r = c.post("/api/apps", json={"name": "app9"}, headers=H)
    assert "already exists" in r.json()["error"]
    assert c.get("/api/apps").json() == ["app9"]


def test_feed_rejects_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed", data={}, headers=H)
    assert r.json()["error"]


def test_feed_stream_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    H = _login(c, tmp_path / "api.db")
    r = c.post("/api/feed/stream", data={}, headers=H)
    assert r.status_code == 200
    assert "nothing to learn" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_session_lru_never_self_evicts(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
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
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    j = c.get("/api/config").json()
    assert j["agent_secs"] > 0 and j["intake_secs"] > 0


def test_graph_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    # seed two linked apps straight into the store the API will open
    from gonna.store import Store
    s = Store(tmp_path / "api.db")
    s.save_fact("order-api", "dependencies",
                {"text": "calls pay-ui via edge-gw"}, "expert")
    s.save_fact("pay-ui", "dependencies",
                {"text": "front-end; api is order-api"}, "expert")
    s.save_fact("etl-batch", "description",
                {"text": "standalone job"}, "expert")
    c = TestClient(app_mod.app)
    j = c.get("/api/graph").json()
    assert set(j["apps"]) == {"order-api", "pay-ui", "etl-batch"}
    assert "pay-ui" in j["links"]["order-api"]
    assert "order-api" in j["links"]["pay-ui"]
    assert j["links"]["etl-batch"] == []


def test_delete_app_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    assert c.delete("/api/apps/app1").status_code == 401
    H = _login(c, tmp_path / "api.db")

    c.post("/api/feed", data={"notes": "app1 is a thing"},
           headers=H)
    c.post("/api/feed/apply", data={}, headers=H)
    # unattributed was created by the offline-floor apply
    assert "unattributed" in c.get("/api/apps").json()
    r = c.delete("/api/apps/unattributed", headers=H)
    assert r.json()["deleted"] and r.json()["facts"] >= 1
    assert "unattributed" not in c.get("/api/apps").json()
    r = c.delete("/api/apps/unattributed", headers=H)
    assert "no app" in r.json()["error"]


def test_confirm_token_single_use(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    monkeypatch.delenv("GONNA_SMTP_HOST", raising=False)
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    j = c.post("/api/auth/signup",
               json={"username": "e@x.co", "password": "pw1234"}
               ).json()
    tok_param = j["dev_confirm"].split("token=")[1]
    assert c.get(
        f"/api/auth/confirm?token={tok_param}").status_code == 200
    # replayed link → 404 (token was cleared)
    assert c.get(
        f"/api/auth/confirm?token={tok_param}").status_code == 404
    assert c.get("/api/auth/confirm").status_code == 404
    # duplicate signup → error, not a silent overwrite
    r = c.post("/api/auth/signup",
               json={"username": "e@x.co", "password": "pw9999"})
    assert "already registered" in r.json()["error"]

from fastapi.testclient import TestClient


def test_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    # the module read DB_FILE at import — rebuild store bound to tmp
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)

    # Teach needs a login; demo user is one click
    assert c.post("/api/feed", data={"notes": "x"}).status_code == 401
    tok = c.post("/api/auth/demo").json()["token"]
    H = {"X-Gonna-Token": tok}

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
    tok = c.post("/api/auth/demo").json()["token"]
    H = {"X-Gonna-Token": tok}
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
    tok = c.post("/api/auth/demo").json()["token"]
    r = c.post("/api/feed", data={},
               headers={"X-Gonna-Token": tok})
    assert r.json()["error"]


def test_feed_stream_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    tok = c.post("/api/auth/demo").json()["token"]
    r = c.post("/api/feed/stream", data={},
               headers={"X-Gonna-Token": tok})
    assert r.status_code == 200
    assert "nothing to learn" in r.text
    assert r.headers["cache-control"] == "no-cache"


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
    tok = c.post("/api/auth/demo").json()["token"]
    H = {"X-Gonna-Token": tok}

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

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


def test_feed_rejects_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("GONNA_DB", str(tmp_path / "api.db"))
    from gonna.api import app as app_mod
    monkeypatch.setattr(app_mod, "DB_FILE", tmp_path / "api.db")
    c = TestClient(app_mod.app)
    tok = c.post("/api/auth/demo").json()["token"]
    r = c.post("/api/feed", data={},
               headers={"X-Gonna-Token": tok})
    assert r.json()["error"]

def test_apps_and_facts(store):
    store.save_fact("app1", "description",
                    {"text": "order service"}, "expert")
    store.save_fact("app1", "commands",
                    {"items": [{"name": "status",
                                "command": "appctl status"}]}, "expert")
    store.save_fact("app2", "location",
                    {"hosts": ["t-02"]}, "link")
    assert store.apps() == ["app1", "app2"]
    assert len(store.facts("app1")) == 2
    cmds = store.facts("app1", "commands")
    assert cmds[0]["data"]["items"][0]["command"] == "appctl status"
    assert cmds[0]["source"] == "expert"
    assert store.categories("app1") == ["commands", "description"]


def test_search(store):
    store.save_fact("app1", "logs",
                    {"path": "/var/log/app1.log"}, "expert")
    store.save_fact("app1", "config",
                    {"path": "/etc/app1.yml"}, "expert")
    hits = store.search("app1", "log")
    assert len(hits) == 1 and hits[0]["category"] == "logs"


def test_links(store):
    store.save_fact("app1", "dependencies",
                    {"text": "needs token from app2"}, "expert")
    store.save_fact("app2", "description", {"text": "idp"}, "expert")
    store.save_fact("app10", "description", {"text": "x"}, "expert")
    links = store.links()
    assert "app2" in links["app1"]
    assert "app1" not in links["app2"]      # mention is one-directional
    assert "app10" not in links["app1"]     # word-boundary: "app1" ⊄ "app10"


def test_links_refresh_after_update(store):
    # a data-only UPDATE changes no row counts — the links() cache
    # must still invalidate (bumped _ver), else map edges go stale
    fid = store.save_fact("app1", "notes", {"text": "nothing"},
                          "expert")
    store.save_fact("app2", "description", {"text": "idp"}, "expert")
    assert "app2" not in store.links()["app1"]
    store.update_fact(fid, "notes", {"text": "calls app2 now"})
    assert "app2" in store.links()["app1"]


def test_connections(store):
    store.save_fact("app1", "location", {"hosts": ["shared_h1"]}, "e")
    store.save_fact("app2", "location", {"hosts": ["shared_h1"]}, "e")
    store.save_fact("app2", "notes", {"text": "calls app3"}, "e")
    store.save_fact("app3", "notes", {"text": "calls app4"}, "e")
    store.save_fact("app4", "notes", {"text": "leaf"}, "e")
    c = store.connections("app1")
    assert c["shared"].get("shared_h1") == ["app2"]
    assert c["mentions"] == [] and c["paths"] == []
    c2 = store.connections("app2")
    assert "app3" in c2["mentions"]         # recorded edge
    assert "shared_h1" in c2["shared"]      # shared infra detected
    assert ["app2", "app3", "app4"] in c2["paths"]   # transitive
    c3 = store.connections("app3")
    assert "app2" in c3["mentioned_by"]     # reverse edge
    assert store.connections("ghost") == {
        "mentions": [], "mentioned_by": [], "shared": {}, "paths": []}


def test_category_case_folds(store):
    # model may title-case categories — queries are lowercase
    fid = store.save_fact("app1", "Commands",
                          {"text": "xctl start"}, "expert")
    assert store.facts("app1", "commands")[0]["id"] == fid
    assert store.categories("app1") == ["commands"]
    # migration folds pre-existing mixed-case rows on reopen
    store.db.execute("UPDATE facts SET category='LoGs' WHERE id=?",
                     (fid,))
    store.db.commit()
    from gonna.store import Store
    reopened = Store(store.db.execute("PRAGMA database_list")
                     .fetchone()["file"])
    assert reopened.categories("app1") == ["logs"]
    assert reopened.facts("app1", "logs")[0]["id"] == fid


def test_users(store):
    assert store.create_user("a@b.co", "pw1234",
                             confirm_token="tok1")
    assert store.check_user("a@b.co", "pw1234") == "unconfirmed"
    assert store.check_user("a@b.co", "wrong") == "bad"
    assert store.check_user("ghost@x.co", "pw1234") == "bad"
    assert store.confirm_user("tok1") == "a@b.co"
    assert store.check_user("a@b.co", "pw1234") == "ok"
    # token is single-use — a second hit finds nothing
    assert store.confirm_user("tok1") is None
    assert store.confirm_user("") is None
    # duplicate email rejected; case folds
    assert not store.create_user("A@B.CO", "pw1234")


def test_staged_lifecycle(store):
    store.stage_put("u", "app1", {"sid": "s1", "app": "app1",
                                  "category": "notes",
                                  "data": {"text": "a"},
                                  "source": "expert"})
    store.stage_put("u", "app1", {"sid": "s2", "app": "app1",
                                  "category": "commands",
                                  "data": {"text": "b"},
                                  "source": "expert"})
    store.stage_put("u", "app2", {"sid": "s1", "app": "app2",
                                  "category": "notes",
                                  "data": {"text": "c"},
                                  "source": "expert"})
    # same sid in another ctx is a different row
    assert len(store.stage_list("u", "app1")) == 2
    assert len(store.stage_list("u", "app2")) == 1
    assert {p["ctx"] for p in store.stage_pending("u")} == {
        "app1", "app2"}
    # other users see nothing
    assert store.stage_pending("v") == []
    assert store.stage_delete("u", "app1", "s1")
    assert not store.stage_delete("u", "app1", "s1")  # gone
    assert store.stage_clear("u", "app1") == 1        # s2 remains
    assert store.stage_clear("u", "app1") == 0        # idempotent


def test_delete_app_cascade(store):
    store.save_fact("app1", "notes", {"text": "x"}, "e")
    store.stage_put("u", "app1", {"sid": "s1", "app": "app1",
                                  "category": "notes",
                                  "data": {"text": "y"},
                                  "source": "e"})
    r = store.delete_app("app1")
    assert r == {"deleted": True, "facts": 1, "staged": 1}
    assert store.apps() == [] and store.stage_pending("u") == []
    assert store.delete_app("app1")["deleted"] is False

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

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

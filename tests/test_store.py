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

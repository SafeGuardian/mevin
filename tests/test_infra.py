import asyncio

import pytest
from fastapi.testclient import TestClient

from mevin import config, infra, main


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    main.init(tmp_path)
    with TestClient(main.app) as c:
        assert c.post("/api/login", json={"password": "pw"}).status_code == 200
        yield c


def test_parse_and_alerts():
    d = infra.parse("load=0.5\ncpus=4\nmem=1000|500\ndisk=/|100|99\ngpu=Tesla P40, 88, 1303, 100, 20000, 23040, 151.6\n"
                    "ct=strata|Up 2 minutes (healthy)\nct=old|Exited (1) 3 hours ago\nfailed=foo.service")
    assert d["cpus"] == 4 and d["mem"] == {"total": 1024000, "avail": 512000} and d["gpus"][0]["temp"] == 88
    keys = {k for k, _ in infra.alerts({}, d)}
    assert keys == {"disk:/", "gpu0", "ct:old", "unit:foo.service"}
    assert "gpu0" not in {k for k, _ in infra.alerts({"infraAlerts": {"gpuTemp": 90}}, d)}


def test_bot_sees_only_granted_servers():
    h = {"id": "h1", "name": "gpu"}
    assert infra.allowed(None, h) and infra.allowed({"bot": True, "infra": ["h1"]}, h)
    assert not infra.allowed({"bot": True, "infra": []}, h)
    assert not infra.allowed({"bot": True, "infra": ["gpu"]}, h)  # a grant is by id: a new server under an old name is not granted


def test_outage_keeps_alerts_and_old_units_are_quiet(client):
    from mevin import bots
    st = main.store
    mon, h = infra.Monitor(st, None), {"id": "h1", "name": "gpu"}
    ok = {"disks": [{"mount": "/", "total": 100, "used": 99}], "failed": ["old.service"]}
    mon._alert(h, ok)
    assert set(mon.active["h1"]) == {"disk:/"}
    for _ in range(3):
        mon._alert(h, {"error": "timeout"})
    assert set(mon.active["h1"]) == {"disk:/", "down"}
    assert not any("в норме" in i["title"] for i in bots.inbox(st))
    mon._alert(h, {"disks": [{"mount": "/", "total": 100, "used": 10}], "failed": ["old.service", "new.service"]})
    assert set(mon.active["h1"]) == {"unit:new.service"}
    mon._alert(h, {"failed": []})
    mon._alert(h, {"failed": ["old.service"]})
    assert "unit:old.service" in mon.active["h1"]


def test_revoked_grant_applies_mid_run(client):
    main.store.save_settings({"agents": [{"id": "b1", "bot": True, "infra": []}]})
    assert infra.live(main.store, {"id": "b1", "bot": True, "infra": ["h1"]})["infra"] == []
    assert infra.live(main.store, {"id": "gone", "bot": True, "infra": ["h1"]})["infra"] == []


def test_map_is_cleaned_and_shown_to_bots(client):
    r = client.put("/api/infra/map", json={"nodes": [{"id": "nr", "label": "Роутер", "kind": "router"}, {"id": "bad id", "kind": "x"}],
                                           "links": [{"a": "nr", "b": "local", "label": "LAN"}, {"a": "local", "b": "nr"}, {"a": "nr", "b": "nr"}],
                                           "pos": {"nr": {"x": 10, "y": -5}}}).json()
    assert [n["id"] for n in r["nodes"]] == ["nr"] and len(r["links"]) == 1 and r["pos"]["nr"] == {"x": 10, "y": 0}
    got = client.get("/api/infra").json()["maps"]
    assert list(got.values())[0]["links"][0]["label"] == "LAN"
    s = main.store.settings()
    assert "Роутер — Сервер Mevin (LAN)" in infra.map_text(s, infra.all_hosts(s))


def test_several_maps_share_servers(client):
    r1 = client.put("/api/infra/map", json={"id": "mone", "name": "Проект А", "nodes": [{"id": "n1", "label": "Роутер", "kind": "router"}], "links": [], "pos": {}}).json()
    assert r1["id"] == "mone" and r1["name"] == "Проект А" and r1["rev"] == 1
    r2 = client.put("/api/infra/map", json={"id": "mtwo", "name": "Проект Б", "nodes": [{"id": "n9", "label": "ПК", "kind": "pc"}], "links": [{"a": "local", "b": "n9", "label": ""}], "pos": {}}).json()
    assert r2["rev"] == 1
    assert client.put("/api/infra/map", json={"id": "mone", "rev": 5, "nodes": [], "links": [], "pos": {}}).status_code == 409
    assert client.put("/api/infra/map", json={"id": "mone", "rev": 1, "name": "Проект А2", "nodes": [], "links": [], "pos": {}}).json()["rev"] == 2
    got = client.get("/api/infra").json()["maps"]
    assert set(got) == {"mone", "mtwo"} and got["mone"]["name"] == "Проект А2" and got["mone"]["nodes"] == []
    s = main.store.settings()
    assert 'Карта «Проект Б»: Сервер Mevin — ПК' in infra.map_text(s, infra.all_hosts(s))
    assert client.delete("/api/infra/map/mtwo").status_code == 200
    assert set(client.get("/api/infra").json()["maps"]) == {"mone"}


def test_ssh_entry_takes_key_from_vault(client):
    v = main.runner.vault
    v.put({"id": "k1", "name": "shared", "kind": "ssh", "secret": "pw1"}, 1)
    e = infra.ssh_entry(v, {"id": "h1", "name": "gpu", "host": "10.0.0.1", "port": 2224, "user": "debian", "key": "shared"})
    assert (e["host"], e["port"], e["user"], e["secret"]) == ("10.0.0.1", 2224, "debian", "pw1")
    with pytest.raises(ValueError):
        infra.ssh_entry(v, {"id": "h2", "name": "x", "host": "h", "key": "missing"})


def test_api_hosts_local_check_and_alert_flow(client):
    assert client.get("/api/settings").json()["infraSection"] is True
    main.runner.vault.put({"id": "k1", "name": "shared", "kind": "ssh", "secret": "pw1"}, 1)
    assert client.put("/api/infra/hosts/h1", json={"name": "gpu", "host": "10.0.0.1", "port": 2224, "key": "nokey"}).status_code == 400
    r = client.put("/api/infra/hosts/h1", json={"name": "gpu", "host": "10.0.0.1", "port": 2224, "user": "debian", "key": "shared"})
    assert r.status_code == 200 and r.json()["port"] == 2224
    hs = client.get("/api/infra").json()["hosts"]
    assert [h["id"] for h in hs] == ["local", "h1"]
    d = client.post("/api/infra/hosts/local/check").json()["last"]
    assert "error" not in d and d["mem"]["total"] > 0 and d["disks"]
    assert client.get("/api/infra/hosts/local/history").json()
    mon, h = main.runner.infra, {"id": "h1", "name": "gpu"}
    for _ in range(2):
        mon._alert(h, {"error": "timeout"})
    assert not mon.active.get("h1")
    mon._alert(h, {"error": "timeout"})
    assert "down" in mon.active["h1"]
    assert any("gpu" in i["title"] for i in client.get("/api/inbox").json())
    assert client.delete("/api/infra/hosts/h1").status_code == 200
    assert [h["id"] for h in client.get("/api/infra").json()["hosts"]] == ["local"]


def test_infra_status_tool(client):
    prof = {"bot": True, "infra": []}
    t = next(x for x in infra.infra_tools(main.runner.infra, main.store, prof) if x.name == "infra_status")
    assert "Нет сервера" in asyncio.run(t.run({"server": "Сервер Mevin"}))
    owner = next(x for x in infra.infra_tools(main.runner.infra, main.store, None) if x.name == "infra_status")
    assert "Сервер Mevin" in asyncio.run(owner.run({"fresh": True}))


def test_ssh_name_prefers_server_over_hostless_key(client):
    from mevin.vault import vault_tools
    v = main.runner.vault
    v.put({"id": "k2", "name": "gpu", "kind": "ssh", "secret": "pw"}, 1)
    seen = []

    def server(name):
        seen.append(name)
        return {"id": "h1", "name": "gpu", "host": "127.0.0.1", "port": 1, "user": "u", "secret": "pw"}
    t = next(t for t in vault_tools(v, main.store, None, server) if t.name == "ssh_exec")
    with pytest.raises(OSError):
        asyncio.run(t.run({"server": "gpu", "command": "true", "timeout": 1}))
    assert seen == ["gpu"]


def test_server_through_jump_server(client):
    v = main.runner.vault
    v.put({"id": "k1", "name": "shared", "kind": "ssh", "secret": "-----BEGIN OPENSSH PRIVATE KEY-----\nx\n-----END OPENSSH PRIVATE KEY-----"}, 1)
    assert client.put("/api/infra/hosts/hj", json={"name": "jump", "host": "1.2.3.4", "key": "shared"}).status_code == 200
    assert client.put("/api/infra/hosts/hi", json={"name": "inner", "host": "10.0.0.5", "key": "shared", "via": "hj"}).status_code == 200
    assert client.put("/api/infra/hosts/hj", json={"name": "jump", "host": "1.2.3.4", "key": "shared", "via": "hi"}).status_code == 400
    assert client.put("/api/infra/hosts/hx", json={"name": "x", "host": "h", "key": "shared", "via": "nope"}).status_code == 400
    assert client.delete("/api/infra/hosts/hj").status_code == 400
    for hid, via in [("h3", "hi"), ("h4", "h3")]:
        assert client.put(f"/api/infra/hosts/{hid}", json={"name": hid, "host": "10.0.0.9", "key": "shared", "via": via}).status_code == 200
    assert client.put("/api/infra/hosts/h0", json={"name": "h0", "host": "1.1.1.1", "key": "shared"}).status_code == 200
    assert client.put("/api/infra/hosts/hj", json={"name": "jump", "host": "1.2.3.4", "key": "shared", "via": "h0"}).status_code == 400
    s = main.store.settings()
    e = infra.ssh_entry(v, infra.find(s, "inner"), s)
    assert e["host"] == "10.0.0.5" and e["via"]["host"] == "1.2.3.4" and "via" not in e["via"]


def test_bot_draws_map_only_around_its_servers(client):
    main.store.save_settings({"infraHosts": [{"id": "h1", "name": "gpu", "host": "a"}, {"id": "h2", "name": "db", "host": "b"}],
                              "agents": [{"id": "b1", "bot": True, "infra": ["h1"]}, {"id": "b2", "bot": True, "infra": []}]})
    run = lambda prof, **a: asyncio.run(next(t for t in infra.infra_tools(main.runner.infra, main.store, prof) if t.name == "infra_map").run(a))
    b1, b2 = {"id": "b1", "bot": True}, {"id": "b2", "bot": True}
    assert "Добавлен" in run(b1, action="add_node", label="Роутер", kind="router")
    assert "Связаны" in run(b1, action="link", a="Роутер", b="gpu", label="LAN")
    assert "Нет узла" in run(b1, action="link", a="Роутер", b="db")
    assert "не этот бот" in run(b2, action="remove_node", a="Роутер")
    s = main.store.settings()
    assert "Роутер — gpu (LAN)" in infra.map_text(s, infra.all_hosts(s))
    mid, mp = next(iter(s["infraMaps"].items()))
    main.store.save_settings({"infraMaps": {mid: {**mp, "nodes": mp["nodes"] + [{"id": "nu1", "label": "ПК", "kind": "pc"}, {"id": "nu2", "label": "ПК", "kind": "pc"}],
                                                  "links": mp["links"] + [{"a": "nu1", "b": "nu2", "label": ""}]}}})
    assert "Нет узла" in run(b1, action="unlink", a="nu1", b="nu2")
    assert "несколько" in run(None, action="unlink", a="ПК", b="gpu")
    assert "Нет своего узла" in run(None, action="remove_node")
    assert "Связь убрана" in run(None, action="unlink", a="nu1", b="nu2")
    assert "Удалён" in run(b1, action="remove_node", a="Роутер")
    assert list(main.store.settings()["infraMaps"].values())[0]["links"] == []

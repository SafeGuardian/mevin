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
    assert infra.allowed(None, h) and infra.allowed({"bot": True, "infra": ["GPU"]}, h)
    assert not infra.allowed({"bot": True, "infra": []}, h)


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
    t = infra.infra_tools(main.runner.infra, main.store, prof)[0]
    assert "Нет сервера" in asyncio.run(t.run({"server": "Сервер Mevin"}))
    owner = infra.infra_tools(main.runner.infra, main.store, None)[0]
    assert "Сервер Mevin" in asyncio.run(owner.run({"fresh": True}))

import asyncio
import importlib.util
import time
from pathlib import Path

from fastapi.testclient import TestClient

from mevin import bots, main
from mevin.remote import Remote, dangerous, remote_tools
from test_api import client  # noqa: F401


def load_pc():
    spec = importlib.util.spec_from_file_location("mevin_pc", Path(main.__file__).parent / "pc_agent" / "mevin_pc.py")
    pc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pc)
    return pc


def wire(pc, c: TestClient):
    def request(server, token, path, body=None, method=None, raw=None, timeout=40):
        m = method or ("POST" if raw is not None or body is not None else "GET")
        r = c.request(m, path, headers={"X-PC-Token": token}, content=raw, json=body if raw is None else None)
        if r.status_code >= 400:
            import urllib.error
            raise urllib.error.HTTPError(path, r.status_code, r.text, {}, None)
        return r.content
    pc.request = request


def test_tokens_are_per_machine_and_revocable(client):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    a = client.post("/api/pc/token", json={"name": "laptop", "folder": "proj"}).json()
    b = client.post("/api/pc/token", json={"name": "server", "folder": None}).json()
    h = lambda t: {"X-PC-Token": t}  # noqa: E731
    assert client.get("/api/pc/sync/manifest", headers=h(a["token"])).status_code == 200
    assert client.get("/api/pc/sync/manifest", headers=h(b["token"])).status_code == 409
    a2 = client.post("/api/pc/token", json={"name": "laptop", "folder": "proj"}).json()
    assert a2["id"] == a["id"] and client.get("/api/pc/sync/manifest", headers=h(a["token"])).status_code == 401
    assert client.get("/api/pc/sync/file?path=../x", headers=h(a2["token"])).status_code == 400
    assert {m["name"] for m in client.get("/api/pc").json()["machines"]} == {"laptop", "server"}
    client.delete(f"/api/pc/{b['id']}")
    assert client.get("/api/pc/sync/manifest", headers=h(b["token"])).status_code == 401


def test_two_way_workspace_sync(client, tmp_path):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    tok = client.post("/api/pc/token", json={"name": "laptop", "folder": "proj"}).json()["token"]
    pc = load_pc()
    wire(pc, client)
    vm = main.store.workspace / "proj"
    local = tmp_path / "pcws"
    (local / "src").mkdir(parents=True)
    (local / "src/a.py").write_text("print(1)\n")
    (local / "node_modules").mkdir()
    (local / "node_modules/big.js").write_text("x")
    vm.mkdir(parents=True)
    (vm / "vm.txt").write_text("from vm")
    s = pc.Sync("http://t", tok, local)
    st = s.once()
    assert (vm / "src/a.py").read_text() == "print(1)\n" and (local / "vm.txt").read_text() == "from vm"
    assert not (vm / "node_modules").exists() and st["up"] == 1 and st["down"] == 1

    (vm / "vm.txt").write_text("edited in vm")
    (local / "src/a.py").unlink()
    time.sleep(0.01)
    st = s.once()
    assert (local / "vm.txt").read_text() == "edited in vm"
    assert not (vm / "src/a.py").exists() and list((main.store.workspace / ".mevin-trash").rglob("a.py"))

    (vm / "vm.txt").write_text("vm side")
    (local / "vm.txt").write_text("pc side")
    st = s.once()
    assert st["conflicts"] == ["vm.txt"] and (vm / "vm.txt").read_text() == "pc side" and (local / "vm.txt.conflict-vm").read_text() == "vm side"
    assert any("Конфликт" in i["title"] for i in bots.inbox(main.store))
    assert s.once() == {"up": 1, "down": 0, "deleted": 0, "conflicts": []}  # the conflict copy goes up once
    assert s.once() == {"up": 0, "down": 0, "deleted": 0, "conflicts": []}


def test_dangerous_pc_command_needs_approval(client):  # noqa: F811
    assert dangerous("rm -rf build") and dangerous("git push --force origin main") and dangerous("sudo systemctl restart nginx")
    assert not dangerous("ls -la") and not dangerous("git push origin main") and not dangerous("pytest -q")
    asked = []

    async def confirm(machine, command, cwd):
        asked.append(command)
        return "на подтверждении"

    async def go():
        r = Remote()
        by = {t.name: t for t in remote_tools(r, confirm=confirm, machines=lambda: {"laptop": {"folder": "proj"}})}
        assert await by["pc_exec"].run({"machine": "laptop", "command": "rm -rf ~/x"}) == "на подтверждении"
        await asyncio.wait_for(r.poll("laptop", "Linux", wait=0.01), 1)
        assert "/workspace/proj" in await by["pc_list"].run({})
    asyncio.run(go())
    assert asked == ["rm -rf ~/x"]


def test_approved_command_runs_and_reports(client, monkeypatch):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    c = main.store.create_chat("t")
    it = bots.add(main.store, None, c["id"], "permission", "Команда", "rm", ["Выполнить", "Отклонить"],
                  action={"type": "pc_exec", "machine": "laptop", "command": "rm -rf build", "cwd": ""})
    ran, sent = [], []

    async def fake_run(name, command, cwd="", timeout=120, kind="exec"):
        ran.append((name, command))
        return "ok\n[код выхода 0]"
    monkeypatch.setattr(main.runner.remote, "run", fake_run)
    monkeypatch.setattr(main.runner, "send", lambda cid, text, **k: sent.append(text) or True)
    assert client.post(f"/api/inbox/{it['id']}/answer", json={"answer": "Выполнить"}).json() == {"ok": True}
    for _ in range(50):
        if sent:
            break
        time.sleep(0.02)
    assert ran == [("laptop", "rm -rf build")] and "подтвердил" in sent[0]


def test_batched_sync_and_cache_excludes(client, tmp_path, monkeypatch):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    tok = client.post("/api/pc/token", json={"name": "box", "folder": "many"}).json()["token"]
    pc = load_pc()
    wire(pc, client)
    monkeypatch.setattr(pc, "BATCH_FILES", 7)
    calls = []
    req = pc.request
    pc.request = lambda server, token, path, *a, **k: calls.append(path.split("?")[0]) or req(server, token, path, *a, **k)
    vm = main.store.workspace / "many"
    for i in range(30):
        (vm / f"d{i % 3}").mkdir(parents=True, exist_ok=True)
        (vm / f"d{i % 3}/f{i}.txt").write_text(f"vm {i}")
    (vm / ".npm/_cacache").mkdir(parents=True)
    (vm / ".npm/_cacache/x").write_text("cache")
    (vm / "go/pkg/mod").mkdir(parents=True)
    (vm / "go/pkg/mod/m.go").write_text("dep")
    (vm / "go/src").mkdir(parents=True)
    (vm / "go/src/main.go").write_text("package main")
    local = tmp_path / "ws"
    (local / "up").mkdir(parents=True)
    for i in range(10):
        (local / f"up/u{i}.txt").write_text(f"pc {i}")
    s = pc.Sync("http://t", tok, local)
    st = s.once()
    assert st == {"up": 10, "down": 31, "deleted": 0, "conflicts": []}
    assert calls.count("/api/pc/sync/pull") == 5 and calls.count("/api/pc/sync/push") == 2 and "/api/pc/sync/file" not in calls
    assert (local / "d1/f4.txt").read_text() == "vm 4" and (local / "go/src/main.go").exists()
    assert not (local / ".npm").exists() and not (local / "go/pkg").exists()
    assert (vm / "up/u9.txt").read_text() == "pc 9"
    assert s.once() == {"up": 0, "down": 0, "deleted": 0, "conflicts": []}

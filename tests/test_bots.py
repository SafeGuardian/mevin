import asyncio

from mevin import agent, bots, main
from test_api import client  # noqa: F401


def login(c):
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200


def test_bot_lifecycle_and_inbox(client):  # noqa: F811
    login(client)
    b = client.post("/api/bots", json={"template": "ops"}).json()
    assert b["bot"] and b["name"] == "Дежурный по серверам" and "ssh_exec" in b["role"]
    assert main.store.chat(b["chatId"])["agentId"] == b["id"]
    assert client.post("/api/bots", json={"template": "ops"}).status_code == 400
    b = client.put(f"/api/bots/{b['id']}", json={"secrets": ["prod"], "mcp": ["gh"], "name": "Ops"}).json()
    assert b["secrets"] == ["prod"] and main.store.chat(b["chatId"])["title"] == "Ops"
    assert client.get(f"/api/bots/{b['id']}/template").json() == {"name": "Ops", "description": b["description"], "instructions": b["role"]}

    sent = []
    main.runner.send = lambda cid, text, **k: sent.append((cid, text)) or True
    by = {t.name: t for t in bots.bot_tools(main.store, main.sched, b, b["chatId"])}
    out = asyncio.run(by["bot_automation"].run({"title": "Диск", "prompt": "проверь df -h", "schedule": "every 2h"}))
    task = next(t for t in main.sched.list() if t["agent"] == b["id"])
    assert not task["enabled"] and task["id"] in out
    assert main.store.chat(task["chat_id"])["parentId"] == b["chatId"]
    perm = client.get("/api/inbox").json()[0]
    assert perm["kind"] == "permission" and perm["recommended"] == "Включить"
    assert client.get("/api/bots").json()["bots"][0]["inbox"] == 1
    client.post(f"/api/inbox/{perm['id']}/answer", json={"answer": "Включить"})
    assert main.sched.get(task["id"])["enabled"] and main.sched.get(task["id"])["next_run"]
    assert sent[-1][0] == b["chatId"] and "Автоматизация включена" in sent[-1][1]

    asyncio.run(by["needs_you"].run({"kind": "decision", "title": "Какой Postgres?", "options": ["15", "16"], "recommended": "16"}))
    d = client.get("/api/inbox").json()[0]
    client.post(f"/api/inbox/{d['id']}/snooze", json={"hours": 1})
    assert client.get("/api/inbox").json() == []
    assert len(client.get("/api/inbox?all=1").json()) == 2

    client.put(f"/api/bots/{b['id']}/memory", json={"content": "- prod: debian 12"})
    assert "debian" in client.get(f"/api/bots/{b['id']}/memory").json()["content"]
    p = agent.system_prompt(main.store, set(), [], None, b)
    assert "Ты — бот" in p and "debian 12" in p
    assert "memory-" + b["id"] not in agent.system_prompt(main.store, {"fs_list"}, [], None)

    client.delete(f"/api/bots/{b['id']}")
    assert client.get("/api/bots").json()["bots"] == [] and not main.sched.get(task["id"])["enabled"]


def test_bot_sees_only_its_secrets_and_mcp(client):  # noqa: F811
    v = main.runner.vault
    for n in ("prod", "home"):
        v.put({"id": n, "name": n, "secret": "s3cret-" + n}, 1)
    sv = bots.ScopedVault(v, ["prod"])
    assert [e["name"] for e in sv.list()] == ["prod"] and sv.get("home") is None and sv.get("prod")["secret"] == "s3cret-prod"
    assert len(bots.ScopedVault(v, None).list()) == 2
    servers = [{"name": "gh"}, {"name": "fs"}]
    assert bots.scoped_mcp(servers, {"bot": True, "mcp": ["gh"]}) == [{"name": "gh"}]
    assert bots.scoped_mcp(servers, {"id": "x"}) == servers

import asyncio
import json

from mevin import agent, llm, main
from test_api import client  # noqa: F401


def test_role_agent_gets_own_prompt_model_and_delegation(client, monkeypatch):  # noqa: F811
    s = main.store.settings()
    main.store.save_settings({**s, "subagents": True, "autoMemory": False,
                              "agents": [{"id": "r1", "name": "Исследователь", "role": "Ищешь и проверяешь факты.", "model": "small"}]})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        sysm, names = messages[0]["content"], {t["function"]["name"] for t in tools}
        if "## Твоя роль" in sysm:
            seen.append(("role", settings["model"], "agent_memory_update" in names))
            return {"content": "факт найден", "reasoning": "", "tool_calls": []}
        assert "Исследователь" in sysm and "agent=<имя>" in sysm
        if messages[-1]["role"] == "user":
            return {"content": "", "reasoning": "", "tool_calls": [{"id": "c1", "name": agent.DELEGATE, "arguments": json.dumps({"task": "найди", "agent": "исследователь"})}]}
        return {"content": "готово", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "узнай")
        await main.runner.tasks[c["id"]]
        return c["id"]

    cid = asyncio.run(go())
    assert seen == [("role", "small", True)]
    child = next(c for c in main.store.chats() if c.get("parentId") == cid)
    assert child["agentId"] == "r1"
    tool = next(m for m in main.store.chat(cid)["messages"] if m["role"] == "tool")
    assert tool["content"].startswith("факт найден")


def test_create_chat_with_agent(client):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    c = client.post("/api/chats", json={"agentId": "r1"}).json()
    assert c["agentId"] == "r1"


def test_group_chat_routes_mentions_and_agent_handoff(client, monkeypatch):  # noqa: F811
    s = main.store.settings()
    main.store.save_settings({**s, "autoMemory": False, "agents": [
        {"id": "a1", "name": "Погодник", "role": "Погода."}, {"id": "a2", "name": "Финансист", "role": "Деньги."}]})
    order = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        sysm = messages[0]["content"]
        if sysm.startswith("Ты маршрутизатор"):
            order.append("router")
            return {"content": '{"agents": ["Погодник"]}', "reasoning": "", "tool_calls": []}
        me = "Погодник" if "Ты — Погодник" in sysm else "Финансист"
        order.append(me)
        if me == "Погодник":
            return {"content": "Будет дождь. @Финансист, сколько стоит зонт?", "reasoning": "", "tool_calls": []}
        assert any(m["role"] == "user" and m["content"].startswith("[Погодник]:") for m in messages)
        return {"content": "Около 500 ₽.", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.update(c["id"], lambda x: x.update(members=["a1", "a2"]))
        main.runner.send(c["id"], "что завтра?")
        await main.runner.tasks[c["id"]]
        return c["id"]

    cid = asyncio.run(go())
    assert order == ["router", "Погодник", "Финансист"]
    authors = [m.get("author") for m in main.store.chat(cid)["messages"] if m["role"] == "assistant"]
    assert authors == ["Погодник", "Финансист"]


def test_members_endpoint(client):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    c = client.post("/api/chats", json={"members": ["main", "a1"]}).json()
    assert c["members"] == ["main", "a1"]
    assert client.put(f"/api/chats/{c['id']}/members", json={"members": ["a1", "a2"]}).json()["members"] == ["a1", "a2"]


def test_drain_stops_between_steps_and_keeps_run_for_resume(client, monkeypatch):  # noqa: F811
    calls = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        calls.append(1)
        if len(calls) == 1:
            main.runner.drain(limit=30)  # the update arrives while the model is answering
            await asyncio.sleep(0.05)
        return {"content": "", "reasoning": "", "tool_calls": [{"id": f"c{len(calls)}", "name": "fs_list", "arguments": "{}"}]}

    monkeypatch.setattr(llm, "chat", fake)
    active = main.store.root / "active.json"

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "посмотри файлы")
        await main.runner.tasks[c["id"]]
        other = main.store.create_chat()
        assert main.runner.start(other["id"]) and other["id"] not in main.runner.running()  # queued for after the restart
        for _ in range(40):
            if (main.store.root / "drained").exists():
                break
            await asyncio.sleep(0.1)
        return c["id"], other["id"]

    try:
        cid, oid = asyncio.run(go())
    finally:
        main.runner.draining = False
    assert len(calls) == 1 and (main.store.root / "drained").exists()
    tool = [m for m in main.store.chat(cid)["messages"] if m["role"] == "tool"]
    assert tool and tool[-1]["toolStatus"] == "DONE"  # the step in progress finished, the next one did not start
    assert {cid, oid} <= set(json.loads(active.read_text()))


def test_drain_lets_run_with_callback_finish(client, monkeypatch):  # noqa: F811
    calls = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        calls.append(1)
        if len(calls) == 1:
            main.runner.drain(limit=30)
            return {"content": "", "reasoning": "", "tool_calls": [{"id": "c1", "name": "fs_list", "arguments": "{}"}]}
        return {"content": "готово", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)
    done = []

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "посмотри файлы", on_done=lambda st, fin: done.append((st, fin)))  # Telegram, a schedule
        await main.runner.tasks[c["id"]]

    try:
        asyncio.run(go())
    finally:
        main.runner.draining = False
    assert done == [("ok", "готово")]  # not drained: the callback cannot survive a restart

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

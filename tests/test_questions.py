import asyncio
import json

from mevin import agent, llm, main
from test_api import client  # noqa: F401


def test_ask_user_ends_turn_and_answer_continues(client, monkeypatch):  # noqa: F811
    s = main.store.settings()
    main.store.save_settings({**s, "autoMemory": False})
    calls = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        calls.append(messages[-1]["role"])
        assert agent.ASK in {t["function"]["name"] for t in tools}
        if messages[-1]["role"] == "user" and messages[-1]["content"] == "закажи пиццу":
            return {"content": "", "reasoning": "", "tool_calls": [{"id": "q1", "name": agent.ASK, "arguments": json.dumps({"question": "Какую?", "kind": "choice", "options": ["Маргарита", "Пепперони"]})}]}
        return {"content": "Заказал " + messages[-1]["content"], "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "закажи пиццу")
        await main.runner.tasks[c["id"]]
        assert calls == ["user"]
        main.runner.send(c["id"], "Пепперони")
        await main.runner.tasks[c["id"]]
        return c["id"]

    cid = asyncio.run(go())
    ms = main.store.chat(cid)["messages"]
    assert [m["role"] for m in ms] == ["user", "assistant", "tool", "user", "assistant"]
    assert ms[-1]["content"] == "Заказал Пепперони"


def test_user_poll_agents_vote(client, monkeypatch):  # noqa: F811
    s = main.store.settings()
    main.store.save_settings({**s, "autoMemory": False, "agents": [
        {"id": "a1", "name": "Повар", "role": "Еда."}, {"id": "a2", "name": "Финансист", "role": "Деньги."}]})

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        sysm = messages[0]["content"]
        assert "Проголосуй" in sysm and "Пицца" in messages[-1]["content"]
        return {"content": '{"choice": [1], "reason": "вкусно"}' if "Повар" in sysm else 'Мой голос: {"choice": ["2"], "reason": "дешевле"}', "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    c = client.post("/api/chats", json={"members": ["a1", "a2"]}).json()
    assert client.post(f"/api/chats/{c['id']}/poll", json={"question": "Что на ужин?", "options": ["Пицца"]}).status_code == 400
    m = client.post(f"/api/chats/{c['id']}/poll", json={"question": "Что на ужин?", "options": ["Пицца", "Суп"]}).json()

    import time
    for _ in range(100):
        if len(next(x for x in main.store.chat(c["id"])["messages"] if x["id"] == m["id"])["poll"]["votes"]) == 2:
            break
        time.sleep(0.05)
    p = next(x for x in main.store.chat(c["id"])["messages"] if x["id"] == m["id"])["poll"]
    assert p["votes"]["a1"] == {"choice": [0], "reason": "вкусно", "author": "Повар"}
    assert p["votes"]["a2"]["choice"] == [1]
    assert "Голос Повар: Пицца" in agent.poll_text({"poll": p})


def test_history_after_compression_inside_autonomous_turn():
    from mevin.agent import history
    msgs = [{"role": "user", "content": "проверь сервер"},
            {"role": "summary", "content": "конспект"},
            {"role": "assistant", "content": "", "toolCalls": [{"id": "a", "name": "ssh_exec", "arguments": "{}"}]},
            {"role": "tool", "toolCallId": "a", "toolName": "ssh_exec", "content": "x" * 50000},
            {"role": "assistant", "content": "", "toolCalls": [{"id": "b", "name": "vault_list", "arguments": "{}"}]},
            {"role": "tool", "toolCallId": "b", "toolName": "vault_list", "content": "- mirage-server"}]
    out = history(msgs, 10000)
    assert out[0]["content"].endswith("конспект")
    assert [m.get("tool_call_id") for m in out if m["role"] == "tool"] == ["b"]

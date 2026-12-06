import asyncio
import json

from mevin import agent, llm, main
from mevin.tools import build_tools
from test_api import client  # noqa: F401


def test_apply_memory():
    cur = "# Память\n- Живёт в Москве\n- Любит чай\n"
    out = agent.apply_memory(cur, {"add": ["Переехал в Казань", "любит чай"], "remove": ["Живёт в Москве"]})
    assert out == "# Память\n- Любит чай\n- Переехал в Казань\n"
    assert agent.apply_memory(cur, {"add": [], "remove": []}) is None


def test_reflection_updates_memory_after_turn(client, monkeypatch):  # noqa: F811
    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"] == agent.MEMORY_SYSTEM:
            assert "меня зовут Август" in messages[1]["content"]
            return {"content": json.dumps({"add": ["Зовут Август"], "remove": []}), "reasoning": "", "tool_calls": []}
        return {"content": "Приятно познакомиться", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "меня зовут Август")
        await main.runner.tasks[c["id"]]
        for _ in range(50):
            if "Август" in main.store.read_kb("memory.md"):
                break
            await asyncio.sleep(0.02)
        return c["id"]

    cid = asyncio.run(go())
    assert "- Зовут Август" in main.store.read_kb("memory.md")
    assert main.store.chat(cid)["memoryAt"] == 2


def test_chat_search_and_read(client):  # noqa: F811
    c = main.store.create_chat("Поездка")
    main.runner.update(c["id"], lambda c: c["messages"].extend([agent.msg("user", "Купи билеты в Сочи на поезд"), agent.msg("assistant", "Нашёл поезд 102")]))
    by = {t.name: t for t in build_tools(main.store)}
    r = asyncio.run(by["chat_search"].run({"query": "сочи"}))
    assert c["id"] in r and "Сочи" in r
    assert "поезд 102" in asyncio.run(by["chat_read"].run({"chat_id": c["id"]}))


def test_memory_confidence_levels(tmp_path):
    import asyncio
    from mevin.store import Store
    from mevin.tools import build_tools
    st = Store(tmp_path)
    st.write_kb("memory.md", "")
    mu = {t.name: t for t in build_tools(st)}["memory_update"]
    asyncio.run(mu.run({"text": "Деплой через deploy.sh"}))
    assert "confidence: low" in st.read_kb("memory.md")
    asyncio.run(mu.run({"text": "", "mode": "confirm", "old": "deploy.sh"}))
    assert "confidence: medium; used:" in st.read_kb("memory.md")
    asyncio.run(mu.run({"text": "", "mode": "doubt", "old": "deploy.sh"}))
    asyncio.run(mu.run({"text": "", "mode": "doubt", "old": "deploy.sh"}))
    assert "deploy.sh" not in st.read_kb("memory.md")

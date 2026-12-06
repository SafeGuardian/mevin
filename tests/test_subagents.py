import asyncio
import json

from mevin import agent, llm, main
from test_api import client  # noqa: F401


def test_subagents_run_in_parallel_and_report_back(client, monkeypatch):  # noqa: F811
    s = main.store.settings()
    main.store.save_settings({**s, "subagents": True})
    live = {"now": 0, "max": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        names = {t["function"]["name"] for t in tools}
        first = messages[1]["content"]
        if first.startswith(agent.SUB_PREFIX):
            assert agent.DELEGATE not in names
            live["now"] += 1; live["max"] = max(live["max"], live["now"])
            await asyncio.sleep(0.05)
            live["now"] -= 1
            return {"content": "итог " + first[-1], "reasoning": "", "tool_calls": []}
        assert agent.DELEGATE in names
        if messages[-1]["role"] == "user":
            return {"content": "", "reasoning": "", "tool_calls": [
                {"id": k, "name": agent.DELEGATE, "arguments": json.dumps({"task": "задача " + k, "title": k})} for k in "AB"]}
        return {"content": "готово", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай")
        await main.runner.tasks[c["id"]]
        return c["id"]

    cid = asyncio.run(go())
    tools = [m for m in main.store.chat(cid)["messages"] if m["role"] == "tool"]
    assert sorted(m["content"].split("\n")[0] for m in tools) == ["итог A", "итог B"]
    assert live["max"] == 2
    subs = [c for c in main.store.chats() if c.get("parentId") == cid]
    assert sorted((c["title"], c["parentCallId"]) for c in subs) == [("A", "A"), ("B", "B")]
    assert main.store.chat(cid)["messages"][-1]["content"] == "готово"


def test_compress_cut_inside_one_long_turn():
    m = lambda role, n: {"role": role, "content": "x" * n}
    msgs = [m("user", 50)] + [r for _ in range(10) for r in (m("assistant", 10), m("tool", 5000))]
    cut = agent.compress_cut(msgs, 0, 12000)
    assert cut is not None and msgs[cut]["role"] == "assistant" and 0 < cut < len(msgs)
    assert sum(len(x["content"]) for x in msgs[cut:]) >= 12000
    assert agent.compress_cut([m("user", 10)], 0, 12000) is None

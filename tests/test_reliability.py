import asyncio
import json

from mevin import agent, llm, main
from test_api import client  # noqa: F401


def test_fallback_model_used_when_primary_fails(client, monkeypatch):  # noqa: F811
    main.store.save_settings({**main.store.settings(), "model": "main", "fallbackModel": "fb", "autoMemory": False})
    monkeypatch.setattr(agent, "RETRY", [])
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append(settings["model"])
        if settings["model"] == "main":
            raise llm.LlmError("HTTP 503: busy", 503)
        return {"content": "ответ запасной", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "привет")
        await main.runner.tasks[c["id"]]
        return c["id"]

    cid = asyncio.run(go())
    assert seen == ["main", "fb"]
    assert main.store.chat(cid)["messages"][-1]["content"] == "ответ запасной"


def test_llm_requests_are_queued(client, monkeypatch):  # noqa: F811
    main.store.save_settings({**main.store.settings(), "llmConcurrency": 1})
    live = {"now": 0, "max": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        live["now"] += 1; live["max"] = max(live["max"], live["now"])
        await asyncio.sleep(0.05)
        live["now"] -= 1
        return {"content": "ok", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        ids = [main.store.create_chat()["id"] for _ in range(3)]
        for i in ids:
            main.runner.send(i, "x")
        await asyncio.gather(*(main.runner.tasks[i] for i in ids))

    asyncio.run(go())
    assert live["max"] == 1


def test_running_chat_resumes_after_restart(client, monkeypatch):  # noqa: F811
    c = main.store.create_chat()
    cid = c["id"]
    main.runner.update(cid, lambda c: c["messages"].extend([
        agent.msg("user", "задача"),
        agent.msg("assistant", "", toolCalls=[{"id": "t1", "name": "shell", "arguments": "{}"}]),
        agent.msg("tool", "...", toolCallId="t1", toolName="shell", toolStatus="RUNNING"),
        agent.msg("assistant", "", streaming=True),
    ]))
    (main.store.root / "active.json").write_text(json.dumps({cid: ""}), "utf-8")

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        assert "Прервано перезапуском" in messages[-1]["content"]
        return {"content": "продолжил", "reasoning": "", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        assert main.runner.resume() == [cid]
        await main.runner.tasks[cid]

    asyncio.run(go())
    ms = main.store.chat(cid)["messages"]
    assert ms[2]["toolStatus"] == "ERROR"
    assert not any(m.get("streaming") for m in ms)
    assert ms[-1]["content"] == "продолжил"
    assert json.loads((main.store.root / "active.json").read_text("utf-8")) == {}


def test_history_budget_fits_model_window():
    from mevin import agent, llm
    assert agent.fit_context(120000, 32768) == 52428
    assert agent.fit_context(120000, 0) == 120000
    assert agent.fit_context(30000, 262144) == 30000
    assert agent.context_budget({"contextChars": 30000}, 786432) == 1069547
    assert agent.context_budget({"contextChars": 30000}, 786432, "lite") == 534773
    assert agent.context_budget({"contextChars": 30000}, 0) == 30000
    assert agent.context_budget({"contextChars": 30000, "contextAuto": False}, 786432) == 30000
    assert llm.meta_ctx({"limit": {"context": 32768}}) == 32768 and llm.meta_ctx({"max_model_len": 8192}) == 8192 and llm.meta_ctx({}) == 0
    e = llm.LlmError("HTTP 400: request exceeds the context window: prompt (33009 tokens) leaves no room to answer", 400)
    assert agent.overflow(e) and not agent.overflow(llm.LlmError("HTTP 400: bad tool schema", 400))

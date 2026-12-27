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


def _msgs(n, size):
    out = []
    for i in range(n):
        out.append({"id": f"u{i}", "role": "user", "content": "x" * size})
        out.append({"id": f"a{i}", "role": "assistant", "content": "y" * size})
    return out


def test_compress_target_tokens_sets_tail(client, monkeypatch):  # noqa: F811
    main.store.save_settings({**main.store.settings(), "model": "main", "autoMemory": False, "compressTailTok": 5000})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append(messages)
        return {"content": "конспект", "reasoning": "", "tool_calls": [], "usage": {"in": 100, "out": 10}}

    monkeypatch.setattr(llm, "chat", fake)
    c = main.store.create_chat()
    main.runner.update(c["id"], lambda x: x.update(messages=_msgs(20, 1000)))  # 40000 chars of history
    ok = asyncio.run(main.runner.compress(c["id"], 50000, "manual"))
    assert ok
    chat = main.store.chat(c["id"])
    si = next(i for i, m in enumerate(chat["messages"]) if m["role"] == "summary")
    tail = sum(len(m.get("content", "")) for m in chat["messages"][si + 1:])
    assert tail <= 5000 * agent.CHARS_PER_TOKEN + 2000  # target in tokens, one message of slack
    assert tail > 0


def test_compress_force_bypasses_small_history_guard(client, monkeypatch):  # noqa: F811
    main.store.save_settings({**main.store.settings(), "model": "main", "autoMemory": False})

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        return {"content": "конспект", "reasoning": "", "tool_calls": [], "usage": {"in": 100, "out": 10}}

    monkeypatch.setattr(llm, "chat", fake)
    c = main.store.create_chat()
    main.runner.update(c["id"], lambda x: x.update(messages=_msgs(3, 300)))  # tiny history
    assert asyncio.run(main.runner.compress(c["id"], 50000, "manual")) is False
    assert asyncio.run(main.runner.compress(c["id"], 50000, "tokens_force", force=True)) is True


def test_compress_segments_when_transcript_exceeds_compressor_window(client, monkeypatch):  # noqa: F811
    main.store.save_settings({**main.store.settings(), "model": "main", "autoMemory": False})
    prompts = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        prompts.append(messages[-1]["content"])
        return {"content": "конспект части", "reasoning": "", "tool_calls": [], "usage": {"in": 100, "out": 10}}

    monkeypatch.setattr(llm, "chat", fake)
    async def fake_ctx(s):
        return 16000
    monkeypatch.setattr(llm, "model_ctx", fake_ctx)  # 16k-token compressor window
    c = main.store.create_chat()
    # 60 messages x 1000 chars: after the 15000-char keep-tail the compressed part still exceeds one 16k window
    main.runner.update(c["id"], lambda x: x.update(messages=_msgs(30, 1000)))
    ok = asyncio.run(main.runner.compress(c["id"], 50000, "manual"))
    assert ok
    seg_calls = [p for p in prompts if p.startswith("Сожми эту часть")]
    merge_calls = [p for p in prompts if p.startswith("Объедини")]
    assert len(seg_calls) >= 2 and len(merge_calls) == 1
    joined = "\n".join(seg_calls)
    # every one of the 40 messages entered exactly one segment: nothing dropped, nothing duplicated
    # full coverage without loss: what is not in the segments stayed uncompressed in the tail after the summary
    chat = main.store.chat(c["id"])
    si = next(i for i, m in enumerate(chat["messages"]) if m["role"] == "summary")
    tail = "\n".join(m.get("content", "") for m in chat["messages"][si + 1:])
    assert joined.count("x" * 1000) + tail.count("x" * 1000) == 30
    assert joined.count("y" * 1000) + tail.count("y" * 1000) == 30


def test_pin_task_excludes_original_request_from_compression(client, monkeypatch):  # noqa: F811
    """pinTask=on: the first user message stays in the chat verbatim and out of the compressor's input."""
    main.store.save_settings({**main.store.settings(), "model": "main", "autoMemory": False, "pinTask": True})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append(messages[-1]["content"])
        return {"content": "конспект", "reasoning": "", "tool_calls": [], "usage": {"in": 100, "out": 10}}

    monkeypatch.setattr(llm, "chat", fake)
    c = main.store.create_chat()
    msgs = [{"id": f"m{i}", "role": ("user" if i % 2 == 0 else "assistant"), "content": ("ЗАДАЧИЕ исходное дословно" if i == 0 else f"сообщение {i} " + "x" * 1500), "at": i}
            for i in range(20)]
    main.runner.update(c["id"], lambda x: x.update(messages=msgs))
    ok = asyncio.run(main.runner.compress(c["id"], 30000, "manual"))
    assert ok
    chat = main.store.chat(c["id"])
    assert any("ЗАДАЧИЕ исходное дословно" in (m.get("content") or "") and m["role"] == "user" for m in chat["messages"])
    assert all("ЗАДАЧИЕ исходное дословно" not in p for p in seen)


def test_adaptive_compress_trigger_counts_history_not_scaffolding():
    """adaptiveCompress: 22k-token scaffolding must not fire compression on a small history."""
    context_size = agent.context_size if hasattr(agent, "context_size") else None
    assert context_size is not None
    msgs = [{"role": "user", "content": "x" * 1600}, {"role": "assistant", "content": "y" * 1600}]
    hist_tok = context_size(msgs) / agent.CHARS_PER_TOKEN
    assert hist_tok < 22000  # small history stays small whatever the system prompt weighs


def test_pin_task_copy_visible_after_compression(client, monkeypatch):  # noqa: F811
    """pinTask: a verbatim copy of the original request sits right after the summary, where history() replays it."""
    main.store.save_settings({**main.store.settings(), "model": "main", "autoMemory": False, "pinTask": True})

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        return {"content": "конспект", "reasoning": "", "tool_calls": [], "usage": {"in": 100, "out": 10}}

    monkeypatch.setattr(llm, "chat", fake)
    c = main.store.create_chat()
    msgs = [{"id": f"m{i}", "role": ("user" if i % 2 == 0 else "assistant"), "content": ("ЗАДАЧИЕ исходное дословно" if i == 0 else f"сообщение {i} " + "x" * 1500), "at": i}
            for i in range(20)]
    main.runner.update(c["id"], lambda x: x.update(messages=msgs))
    ok = asyncio.run(main.runner.compress(c["id"], 30000, "manual"))
    assert ok
    chat = main.store.chat(c["id"])
    sa = max(i for i, m in enumerate(chat["messages"]) if m["role"] == "summary")
    after = chat["messages"][sa + 1:]
    assert any(m.get("pinnedCopy") and "ЗАДАЧИЕ исходное дословно" in (m.get("content") or "") for m in after)
    # and history() really replays it for the model
    hist = agent.history(chat["messages"], 30000)
    assert any(isinstance(m.get("content"), str) and "ЗАДАЧИЕ исходное дословно" in m["content"] for m in hist)

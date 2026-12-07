import asyncio
import json

import httpx

from mevin import inference, llm
from mevin.store import Store


def test_step_budget():
    s = {}
    assert inference.step([{"role": "user", "content": "сделай"}], False, s) == ("high", None)
    read = [{"role": "assistant"}, {"role": "tool", "toolName": "fs_read", "content": "x"}]
    assert inference.step(read, False, s) == ("low", inference.LOW)
    assert inference.step(read, True, s) == ("high", None)
    edit = [{"role": "assistant"}, {"role": "tool", "toolName": "fs_edit", "content": "ok"}]
    assert inference.step(edit, False, {"thinkBudgetMedium": 2000}) == ("medium", 2000)
    bad = [{"role": "assistant"}, {"role": "tool", "toolName": "shell_exec", "content": "boom\n[код выхода 1]"}]
    assert inference.step(bad, False, s) == ("high", None)
    for quiet in ("Патч не применён, ни один файл не изменён", "Фрагмент old не найден в файле", "Компьютер «pc» не на связи",
                  "run_checks: FAILED\n{}", "Traceback (most recent call last):\n  x",
                  "exit 2\npython3: can't open file 'nonexistent.py'"):
        m = [{"role": "assistant"}, {"role": "tool", "toolName": "fs_read", "content": quiet}]
        assert inference.step(m, False, s) == ("high", None), quiet
    denied = [{"role": "assistant"}, {"role": "tool", "toolName": "fs_read", "toolStatus": "DENIED", "content": "нет"}]
    assert inference.step(denied, False, s) == ("high", None)
    assert inference.route({"model": "big", "fastModel": "small"})["model"] == "small"
    assert inference.route({"model": "big"})["model"] == "big"
    assert not inference.enabled({}) and inference.enabled({"inferenceController": True})


def test_context_from_prefill_speed():
    u = {"2026-12-07": {"m": {"pf": {"m@http://a/v1": [10000, 100000]}}}}  # 100 tok/s on server a
    a = {"model": "m", "baseUrl": "http://a/v1/"}
    assert inference.context_chars({**a, "contextChars": 200000}, u) == 42000
    assert inference.context_chars({**a, "contextChars": 30000}, u) == 30000
    assert inference.context_chars({"model": "other", "baseUrl": "http://a/v1", "contextChars": 200000}, u) == 200000
    assert inference.context_chars({"model": "m", "baseUrl": "http://b/v1", "contextChars": 200000}, u) == 200000


def test_chat_reads_llamacpp_timings_and_budget(monkeypatch, tmp_path):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        chunks = [{"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {"content": "hi"}}]},
                  {"choices": [{"delta": {}, "finish_reason": "stop"}], "timings": {"cache_n": 900, "prompt_n": 300, "prompt_ms": 150.0,
                   "prompt_per_second": 2000.0, "predicted_n": 20, "predicted_ms": 400.0, "predicted_per_second": 50.0}},
                  {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 900}}}]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    monkeypatch.setattr(llm, "client", lambda s, t: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m", "_thinkBudget": 1024}, [{"role": "user", "content": "q"}], [], None, "low"))
    assert seen["body"]["reasoning_budget_tokens"] == 1024 and seen["body"]["reasoning_effort"] == "low"
    p = r["perf"]
    assert p["cached"] == 900 and p["prefill_tps"] == 2000.0 and p["decode_tps"] == 50.0 and p["ttft_ms"] is not None
    st = Store(tmp_path)
    st.add_usage("m", r["usage"], p, "m@http://x/v1")
    day = next(iter(st.usage().values()))["m"]
    assert day["pf"] == {"m@http://x/v1": [300, 150.0]}
    assert day["cached"] == 900 and day["pf_tok"] == 300 and day["dec_tok"] == 20 and day["perf_n"] == 1
    asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], None, None))
    assert "reasoning_budget_tokens" not in seen["body"]


def test_service_jobs_only_go_to_fast_model(monkeypatch, tmp_path):
    from mevin.agent import Runner
    seen = []

    async def fake(s, messages, specs, on_delta, effort, temp):
        seen.append(s["model"])
        return {"content": "ok", "usage": None}
    monkeypatch.setattr(llm, "chat", fake)
    st = Store(tmp_path)
    r = Runner(st)
    s = {**st.settings(), "model": "big", "fastModel": "small", "inferenceController": True}
    asyncio.run(r._llm(s, [], [], None, effort="none"))  # the task itself with thinking off
    asyncio.run(r._llm(s, [], [], None, effort="none", service=True))
    assert seen == ["big", "small"]


def test_ttft_skips_role_chunk(monkeypatch):
    def handler(req):  # a stream that only opens with the role and ends: no token came, so no TTFT
        chunks = [{"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
        return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
    monkeypatch.setattr(llm, "client", lambda s, t: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], None, None))
    assert r["perf"]["ttft_ms"] is None

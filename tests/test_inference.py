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
    assert inference.route({"model": "big", "fastModel": "small"})["model"] == "small"
    assert inference.route({"model": "big"})["model"] == "big"
    assert not inference.enabled({}) and inference.enabled({"inferenceController": True})


def test_context_from_prefill_speed():
    u = {"2026-12-07": {"m": {"pf_tok": 10000, "pf_ms": 100000}}}  # 100 tok/s
    assert inference.context_chars({"model": "m", "contextChars": 200000}, u) == 42000
    assert inference.context_chars({"model": "m", "contextChars": 30000}, u) == 30000
    assert inference.context_chars({"model": "other", "contextChars": 200000}, u) == 200000


def test_chat_reads_llamacpp_timings_and_budget(monkeypatch, tmp_path):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        chunks = [{"choices": [{"delta": {"content": "hi"}}]},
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
    st.add_usage("m", r["usage"], p)
    day = next(iter(st.usage().values()))["m"]
    assert day["cached"] == 900 and day["pf_tok"] == 300 and day["dec_tok"] == 20 and day["perf_n"] == 1
    asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], None, None))
    assert "reasoning_budget_tokens" not in seen["body"]

import asyncio
import json

import httpx

from mevin import inference, llm
from mevin.store import Store


def A():
    return {"role": "assistant"}


def T(name, content="ok", **k):
    return {"role": "tool", "toolName": name, "content": content, **k}


REQ = [{"role": "user", "content": "сделай"}]


def test_progressive_budget_up_and_down():
    s = {}
    p = inference.plan(REQ, s)
    assert (p["budget"], p["effort"], p["reason"]) == (2048, "medium", "новый запрос")
    down = REQ + [A(), T("fs_edit")]
    assert inference.plan(down, s)["budget"] == 1024  # a working step that succeeded
    assert inference.plan(down + [A(), T("apply_patch")], s)["budget"] == 512
    assert inference.plan(down + [A(), T("apply_patch")] * 3, s)["budget"] == 256  # floor
    one = REQ + [A(), T("shell_exec", "boom\n[код выхода 1]")]
    p = inference.plan(one, s)
    assert p["budget"] == 2048 and "первая" in p["reason"]  # one error: no automatic full budget
    two = one + [A(), T("shell_exec", "exit 2\nnope")]
    assert inference.plan(two, s)["budget"] == 4096 and "2-я подряд" in inference.plan(two, s)["reason"]
    assert inference.plan(two + [A(), T("fs_write")], s)["budget"] == 2048  # success after repair steps down again
    reads = REQ + [A(), T("fs_read")] * 3
    p = inference.plan(reads, s)
    assert p["budget"] == 4096 and "без подтверждённого прогресса" in p["reason"]
    assert inference.plan(REQ + [A(), T("fs_read")] * 2, s)["budget"] == 2048
    critic = REQ + [A(), {"role": "user", "system": True, "content": "[Проверка перед завершением] не готово"}]
    assert inference.plan(critic, s)["budget"] == 2048  # the critic's first remark does not max it out


def test_progressive_classes_cap_time_and_escalation():
    c = lambda txt, name="run_checks": inference.classify(T(name, txt))
    assert c("ok") is None
    assert c("Патч не применён", "apply_patch") == "tool"
    assert c("run_checks: FAILED (full)\nsrc/a.py:3:1: SyntaxError: invalid syntax") == "compile"
    assert c("run_checks: FAILED (full)\nFAILED tests/test_a.py::test_x - AssertionError") == "test"
    assert c("ImportError: cannot import name 'x' (most likely due to a circular import)") == "arch"
    many = "run_checks: FAILED\n" + "\n".join(f"pkg/f{i}.go:1:1: error: undefined: X" for i in range(4))
    assert c(many) == "arch"
    arch = REQ + [A(), T("run_checks", "run_checks: FAILED\nimport cycle not allowed")] * 2
    assert inference.plan(arch, {"thinkStart": 512})["budget"] == 2048  # architecture jumps two levels
    s = {"thinkMax": 1024}
    fail = [A(), T("shell_exec", "[код выхода 1]")]
    p = inference.plan(REQ + fail * 6, s)
    assert p["budget"] == 1024 and p["effort"] == "medium" and p["escalate"]  # capped even when it keeps failing
    assert not inference.plan(REQ + fail * 2, {})["escalate"]
    s = {"thinkLevels": [100, 300, 900], "thinkStart": 300}
    assert inference.plan(REQ, s)["budget"] == 300 and inference.plan(REQ + fail * 2, s)["budget"] == 900
    model = {"model": "m", "baseUrl": "http://x/v1", "thinkMaxSec": 30}
    usage = {"2026-12-07": {"m": {"dc": {"m@http://x/v1": [1000, 100000]}}}}  # 10 tok/s
    p = inference.plan(REQ, model, usage)
    assert p["budget"] == 300 and "30 с" in p["reason"]
    assert inference.plan(REQ, {**model, "baseUrl": "http://other/v1"}, usage)["budget"] == 2048  # speed is per endpoint
    assert inference.route({"model": "big", "fastModel": "small"})["model"] == "small"
    assert inference.route({"model": "big"})["model"] == "big"
    assert not inference.enabled({}) and inference.enabled({"inferenceController": True})
    for quiet in ("Патч не применён, ни один файл не изменён", "Фрагмент old не найден в файле", "Компьютер «pc» не на связи",
                  "run_checks: FAILED\n{}", "Traceback (most recent call last):\n  x", "exit 2\npython3: can't open file 'x.py'"):
        assert inference.failed(T("fs_read", quiet)), quiet
    assert inference.failed(T("fs_read", "нет", toolStatus="DENIED"))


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
        chunks = [{"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {"reasoning_content": "hmm"}}]}, {"choices": [{"delta": {"content": "hi"}}]},
                  {"choices": [{"delta": {}, "finish_reason": "stop"}], "timings": {"cache_n": 900, "prompt_n": 300, "prompt_ms": 150.0,
                   "prompt_per_second": 2000.0, "predicted_n": 20, "predicted_ms": 400.0, "predicted_per_second": 50.0}},
                  {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 900}, "completion_tokens_details": {"reasoning_tokens": 7}}}]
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
    assert p["think_n"] == 7 and p["think_ms"] is not None and day["dc"] == {"m@http://x/v1": [20, 400.0]}
    asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], None, None))
    assert "reasoning_budget_tokens" not in seen["body"]
    asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m", "_thinkBudget": 512, "thinkBudgetParam": "thinking_budget"}, [{"role": "user", "content": "q"}], [], None, "low"))
    assert seen["body"]["thinking_budget"] == 512 and "reasoning_budget_tokens" not in seen["body"]
    asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m", "_thinkBudget": 512, "thinkBudgetParam": "none"}, [{"role": "user", "content": "q"}], [], None, "low"))
    assert "thinking_budget" not in seen["body"] and "reasoning_budget_tokens" not in seen["body"] and seen["body"]["reasoning_effort"] == "low"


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

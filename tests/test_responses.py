import asyncio
import json

import pytest

from mevin import llm

TOOLS = [{"type": "function", "function": {"name": "ls", "description": "d", "parameters": {"type": "object"}}}]
CONFLICT = ("On this model, function tools conflict with the requested 'reasoning_effort' in Chat Completions. To disable reasoning in Chat, "
            "set 'reasoning_effort' to 'none'. For reasoning across tool turns, check whether /v1/responses supports your model and settings.")


def serve(monkeypatch, replies):
    """Fake model API: each request takes the next reply, an (status, error text) pair or a list of stream events."""
    seen = []

    def handle(request):
        seen.append((request.url.path, json.loads(request.content)))
        reply = replies.pop(0)
        if isinstance(reply, tuple):
            return llm.httpx.Response(reply[0], json={"error": {"message": reply[1], "param": reply[2] if len(reply) > 2 else None}})
        return llm.httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in reply))

    monkeypatch.setattr(llm, "client", lambda s, timeout: llm.httpx.AsyncClient(transport=llm.httpx.MockTransport(handle)))
    for name, empty in (("RESPONSES", set()), ("RESPONSES_OFF", {}), ("NO_BUDGET", set())):
        monkeypatch.setattr(llm, name, empty)
    return seen


def ask(messages, tools=TOOLS, effort="high", on_delta=None, **settings):
    s = {"baseUrl": "http://x/v1", "model": "m", **settings}
    return asyncio.run(llm.chat(s, messages, tools, on_delta, effort))


def done(**response):
    return {"type": "response.completed", "response": response}


CALL = [
    {"type": "response.reasoning_summary_part.added"},
    {"type": "response.reasoning_summary_text.delta", "delta": "думаю"},
    {"type": "response.output_item.done", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "ENC"}},
    {"type": "response.output_item.added", "output_index": 1, "item": {"type": "function_call", "call_id": "c1", "name": "ls", "arguments": ""}},
    {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '{"path":'},
    {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '"/"}'},
    {"type": "response.output_item.done", "output_index": 1, "item": {"type": "function_call", "call_id": "c1", "name": "ls", "arguments": '{"path":"/"}'}},
    done(usage={"input_tokens": 10, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 4}, "output_tokens_details": {"reasoning_tokens": 3}}),
]
TEXT = [{"type": "response.output_text.delta", "delta": "гото"}, {"type": "response.output_text.delta", "delta": "во"}, done()]


def test_falls_back_to_responses_with_tools_reasoning_and_usage(monkeypatch):
    seen = serve(monkeypatch, [(400, "Unknown parameter: 'reasoning_budget_tokens'."), (400, CONFLICT), CALL, TEXT])
    deltas = []
    q = [{"role": "system", "content": "sys"}, {"role": "user", "content": [{"type": "text", "text": "q"}, {"type": "image_url", "image_url": {"url": "data:x"}}]}]
    r = ask(q, on_delta=lambda c, t: deltas.append((c, t)), _thinkBudget=1024)
    assert [p for p, _ in seen] == ["/v1/chat/completions", "/v1/chat/completions", "/v1/responses"]
    assert "reasoning_budget_tokens" in seen[0][1] and "reasoning_budget_tokens" not in seen[1][1]
    body = seen[2][1]
    assert body["reasoning"] == {"effort": "high", "summary": "auto"} and body["store"] is False and "reasoning_budget_tokens" not in body
    assert body["tools"] == [{"type": "function", "strict": False, **TOOLS[0]["function"]}]
    assert body["input"][1]["content"] == [{"type": "input_text", "text": "q"}, {"type": "input_image", "image_url": "data:x"}]
    assert r["tool_calls"][0] | {"extra": None} == {"id": "c1", "name": "ls", "arguments": '{"path":"/"}', "extra": None}
    assert r["reasoning"] == "думаю" and deltas == [("", "думаю")] and r["finish"] == "tool_calls"
    assert r["usage"] == {"in": 10, "out": 5} and r["perf"]["cached"] == 4 and r["perf"]["think_n"] == 3

    call = r["tool_calls"][0]
    history = q + [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "ls", "arguments": call["arguments"]},
                                                                     "extra_content": call["extra"]}]},
                   {"role": "tool", "tool_call_id": "c1", "content": "a.txt"}]
    r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m", "_thinkBudget": 1024}, history, TOOLS, None, "high"))
    assert r["content"] == "готово" and r["finish"] == "stop" and len(seen) == 4 and seen[3][0] == "/v1/responses"
    assert seen[3][1]["input"][2:] == [{"type": "reasoning", "summary": [], "encrypted_content": "ENC"},
                                       {"type": "function_call", "call_id": "c1", "name": "ls", "arguments": '{"path":"/"}'},
                                       {"type": "function_call_output", "call_id": "c1", "output": "a.txt"}]


def test_other_models_get_no_responses_reasoning(monkeypatch):
    seen = serve(monkeypatch, [[{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}]])
    saved = {"openai_reasoning": {"model": "other", "items": [{}]}}
    ask([{"role": "assistant", "content": "", "tool_calls": [{"id": "c", "type": "function", "function": {"name": "ls", "arguments": "{}"}, "extra_content": saved}]}])
    assert seen[0][0] == "/v1/chat/completions" and "extra_content" not in seen[0][1]["messages"][0]["tool_calls"][0]
    assert llm.responses.input_items([{"role": "assistant", "content": "", "tool_calls": [{"id": "c", "function": {"name": "ls", "arguments": "{}"}, "extra_content": saved}]}], "m")[0]["type"] == "function_call"


def test_rejected_optional_parameters_are_dropped(monkeypatch):
    seen = serve(monkeypatch, [(404, "This model is only supported in v1/responses and not in v1/chat/completions."),
                               (400, "Your organization must be verified to generate reasoning summaries."),
                               (400, "Unsupported parameter: 'temperature' is not supported with this model."), TEXT])
    r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], None, "low", 0.2))
    assert r["content"] == "готово" and seen[-1][1]["reasoning"] == {"effort": "low"} and "temperature" not in seen[-1][1]


def test_errors_and_length_limit(monkeypatch):
    seen = serve(monkeypatch, [(400, CONFLICT), [{"type": "response.failed", "response": {"error": {"message": "context window exceeded"}}}],
                        (400, CONFLICT), [{"type": "response.output_text.delta", "delta": "a"}, {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}],
                        (400, "bad request")])
    q = [{"role": "user", "content": "q"}]
    with pytest.raises(llm.LlmError, match="context window exceeded"):
        ask(q)
    assert not llm.RESPONSES
    assert ask(q)["finish"] == "length" and seen[2][0] == "/v1/chat/completions"
    with pytest.raises(llm.LlmError, match="bad request"):
        ask(q)


def test_effort_rejected_only_in_error_param(monkeypatch):
    seen = serve(monkeypatch, [(400, CONFLICT), (400, "Unsupported value.", "reasoning.effort"), TEXT])
    assert ask([{"role": "user", "content": "q"}])["content"] == "готово"
    assert seen[-1][1]["reasoning"] == {"summary": "auto"}


def test_truncated_tool_calls_are_dropped(monkeypatch):
    def added(i, name):
        return {"type": "response.output_item.added", "output_index": i, "item": {"type": "function_call", "call_id": name, "name": "ls", "arguments": ""}}

    def item_done(i, name, status, arguments):
        return {"type": "response.output_item.done", "output_index": i, "item": {"type": "function_call", "call_id": name, "name": "ls", "status": status, "arguments": arguments}}

    cut = {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}
    serve(monkeypatch, [(400, CONFLICT), [added(0, "ok"), item_done(0, "ok", "completed", "{}"), added(1, "empty"), added(2, "part"),
                                          {"type": "response.function_call_arguments.delta", "output_index": 2, "delta": '{"pa'},
                                          item_done(2, "part", "incomplete", '{"pa'), item_done(3, "whole", "incomplete", ""), cut]])
    r = ask([{"role": "user", "content": "q"}])
    assert [t["id"] for t in r["tool_calls"]] == ["ok"] and r["finish"] == "length"


def test_rejected_temperature_is_dropped_in_chat_completions(monkeypatch):
    error = "Unsupported value: 'temperature' does not support 0.1 with this model. Only the default (1) value is supported."
    reply = [{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}]
    seen = serve(monkeypatch, [(400, error), reply, reply])
    for _ in range(2):
        r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "fixed-temperature"}, [{"role": "user", "content": "q"}], [], None, None, 0.1))
        assert r["content"] == "ok"
    assert ["temperature" in body for _, body in seen] == [True, False, False]

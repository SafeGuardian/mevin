"""OpenAI /v1/responses: builds the request from chat-completion messages and turns its stream events into chat chunks."""

KEY = "openai_reasoning"  # in a tool call's extra: the reasoning items the next step has to send back


def chat_messages(messages: list) -> list:
    """History for /chat/completions: without the reasoning items only /responses understands."""
    out = []
    for m in messages:
        calls = m.get("tool_calls") or []
        if any(KEY in (t.get("extra_content") or {}) for t in calls):
            clean = []
            for t in calls:
                extra = {k: v for k, v in (t.get("extra_content") or {}).items() if k != KEY}
                t = {k: v for k, v in t.items() if k != "extra_content"}
                clean.append({**t, "extra_content": extra} if extra else t)
            m = {**m, "tool_calls": clean}
        out.append(m)
    return out


def _parts(content):
    if not isinstance(content, list):
        return content or ""
    out = []
    for p in content:
        if p.get("type") == "text":
            out.append({"type": "input_text", "text": p.get("text") or ""})
        elif p.get("type") == "image_url":
            out.append({"type": "input_image", "image_url": p["image_url"]["url"]})
    return out


def input_items(messages: list, model: str) -> list:
    items = []
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": m.get("tool_call_id"), "output": _parts(content)})
            continue
        calls = m.get("tool_calls") or []
        for t in calls:
            saved = (t.get("extra_content") or {}).get(KEY) or {}
            if saved.get("model") == model:  # encrypted reasoning is readable only by the model that wrote it
                items += saved["items"]
        if role != "assistant":
            items.append({"role": role, "content": _parts(content)})
        elif content:
            text = content if isinstance(content, str) else "".join(p.get("text") or "" for p in content)
            items.append({"role": role, "content": text})
        items += [{"type": "function_call", "call_id": t["id"], "name": t["function"]["name"], "arguments": t["function"]["arguments"]} for t in calls]
    return items


def body(model: str, messages: list, tools: list, effort, temperature, json_mode: bool, off: tuple) -> dict:
    """`off` names the optional parameters this model has rejected."""
    b = {"model": model, "input": input_items(messages, model), "stream": True, "store": False}
    if tools:
        b["tools"] = [{"type": "function", "strict": False, **t["function"]} for t in tools]
    reasoning = {}
    if effort and "effort" not in off:
        reasoning["effort"] = effort
    if "summary" not in off:
        reasoning["summary"] = "auto"
    if reasoning and "reasoning" not in off:
        b["reasoning"] = reasoning
    if "include" not in off:
        b["include"] = ["reasoning.encrypted_content"]
    if temperature is not None and "temperature" not in off:
        b["temperature"] = temperature
    if json_mode:
        b["text"] = {"format": {"type": "json_object"}}
    return b


def rejected(text: str, sent: dict) -> str:
    """Which optional parameter a HTTP 400 complains about ('' if none)."""
    t = text.lower()
    for name, marks, key in (("include", ("encrypted", "'include"), "include"), ("summary", ("summar",), "reasoning"),
                             ("effort", ("reasoning.effort", "reasoning_effort"), "reasoning"), ("reasoning", ("'reasoning",), "reasoning"),
                             ("temperature", ("temperature",), "temperature"), ("json", ("json_object", "text.format"), "text")):
        if key in sent and any(m in t for m in marks):
            return name
    return ""


class Stream:
    """One response: event() returns the chat-completion chunk for a stream event, or None."""

    def __init__(self):
        self.reasoning, self.streamed, self.parts, self.calls = [], set(), 0, False
        self.unfinished = set()  # announced tool calls whose arguments are not complete yet

    def event(self, ev: dict):
        kind, i = ev.get("type") or "", ev.get("output_index", 0)
        item, delta = ev.get("item") or {}, ev.get("delta")
        if kind in ("response.output_text.delta", "response.refusal.delta"):
            return _chunk({"content": delta})
        if kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
            return _chunk({"reasoning": delta})
        if kind == "response.reasoning_summary_part.added":
            self.parts += 1
            return _chunk({"reasoning": "\n\n"}) if self.parts > 1 else None
        if kind == "response.output_item.added" and item.get("type") == "function_call":
            self.calls = True
            self.unfinished.add(i)
            return _call(i, id=item.get("call_id"), name=item.get("name"))
        if kind == "response.function_call_arguments.delta":
            self.streamed.add(i)
            return _call(i, arguments=delta)
        if kind == "response.function_call_arguments.done":
            self.unfinished.discard(i)
        if kind == "response.output_item.done":
            if item.get("type") == "function_call":
                (self.unfinished.add if item.get("status") == "incomplete" else self.unfinished.discard)(i)
            if item.get("type") == "reasoning" and item.get("encrypted_content"):
                self.reasoning.append({"type": "reasoning", "summary": item.get("summary") or [], "encrypted_content": item["encrypted_content"]})
            elif item.get("type") == "function_call" and i not in self.streamed:
                self.calls = True
                return _call(i, id=item.get("call_id"), name=item.get("name"), arguments=item.get("arguments"))
        if kind in ("response.completed", "response.incomplete"):
            res = ev.get("response") or {}
            finish = "tool_calls" if self.calls else "stop"
            if kind == "response.incomplete":
                finish = "length" if (res.get("incomplete_details") or {}).get("reason") == "max_output_tokens" else "content_filter"
            u = res.get("usage")
            usage = u and {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens"),
                           "prompt_tokens_details": u.get("input_tokens_details"), "completion_tokens_details": u.get("output_tokens_details")}
            dropped = self.unfinished if kind == "response.incomplete" else set()
            return {"choices": [{"delta": {}, "finish_reason": finish}], "usage": usage, "dropped": dropped}
        if kind in ("response.failed", "error"):
            e = (ev.get("response") or {}).get("error") or ev.get("error") or ev
            return {"error": e.get("message") or e.get("code") or "ошибка ответа модели"}
        return None


def _chunk(delta: dict) -> dict:
    return {"choices": [{"delta": delta}]}


def _call(index, id=None, name=None, arguments=None) -> dict:
    return _chunk({"tool_calls": [{"index": index, "id": id, "function": {"name": name, "arguments": arguments}}]})

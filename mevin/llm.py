import asyncio
import json
import time
import os
import shutil
import tempfile
from pathlib import Path
from contextvars import ContextVar

import httpx

OPS_CONTEXT = ContextVar('mevin_ops_context',default=None)

SEP = "|"
PROVIDER_URLS = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "anthropic": "https://api.anthropic.com/v1",
}
PROVIDER_TYPES = ("openai", "gemini", "anthropic", "compat", "gigacode", "kimi")


def provider_url(p: dict) -> str:
    return ((p.get("baseUrl") or "").strip() or PROVIDER_URLS.get(p.get("type") or "", "")).rstrip("/")


def resolve(s: dict, model: str | None = None) -> dict:
    """Settings for one call. A model "provider|name" picks that provider's URL, key and proxy; a plain name uses the main endpoint."""
    m = (s.get("model") if model is None else model) or ""
    pid, _, name = m.partition(SEP)
    p = next((p for p in s.get("providers") or [] if p.get("id") == pid), None) if name else None
    if p is None:
        return {**s, "model": m}
    return {**s, "model": name, "baseUrl": provider_url(p), "apiKey": p.get("apiKey") or "", "proxy": (p.get("proxy") or "").strip(), "providerType": p.get("type") or "compat", "command": (p.get("command") or "").strip()}


def headers_for(s: dict) -> dict:
    h = {}
    if s.get("apiKey"):
        h["Authorization"] = f"Bearer {s['apiKey']}"
        if s.get("providerType") == "anthropic":
            h["x-api-key"] = s["apiKey"]
    if s.get("providerType") == "anthropic":
        h["anthropic-version"] = "2023-06-01"
    return h


def client(s: dict, timeout) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, proxy=(s.get("proxy") or "").strip() or None, trust_env=not s.get("_ops_no_proxy", False))


CHAT_MODES = {"chat", "responses", "completion"}
CAPS_CACHE: dict = {}  # (baseUrl, model) -> {"caps": [...], "ctx": int} from Ollama /api/show
CTX_CACHE: dict = {}  # (baseUrl, model) -> context window in tokens reported by /models (0 = unknown)


def meta_ctx(meta: dict) -> int:
    lim = meta.get("limit") if isinstance(meta.get("limit"), dict) else {}
    for v in (meta.get("max_input_tokens"), meta.get("context_length"), meta.get("max_model_len"), meta.get("max_context_length"), lim.get("context")):
        if isinstance(v, int) and v > 0:
            return v
    return 0


def known_ctx(s: dict) -> int:
    """The window model_ctx has already learned (0 if not yet), without a request."""
    r = resolve(s)
    key = (r.get("baseUrl"), r["model"])
    return (CAPS_CACHE.get(key) or {}).get("ctx") or CTX_CACHE.get(key) or 0


async def model_ctx(s: dict) -> int:
    """The chat model's context window in tokens, from Ollama's /api/show or the provider's /models; 0 when it is not reported."""
    r = resolve(s)
    key = (r.get("baseUrl"), r["model"])
    if (CAPS_CACHE.get(key) or {}).get("ctx"):
        return CAPS_CACHE[key]["ctx"]
    if key not in CTX_CACHE:
        CTX_CACHE[key] = 0
        try:
            async with client(r, httpx.Timeout(10, connect=5)) as c:
                resp = await c.get((r.get("baseUrl") or "").rstrip("/") + "/models", headers=headers_for(r))
                for m in resp.json().get("data", []) if resp.status_code == 200 else []:
                    if (m.get("id") or "").removeprefix("models/") == r["model"]:
                        CTX_CACHE[key] = meta_ctx(m)
        except Exception:
            pass
    return CTX_CACHE[key]
_GUESS = {
    "tools": ("gpt-4", "gpt-5", "o3", "o4", "claude", "gemini", "grok", "qwen", "deepseek", "llama-3.1", "llama-3.3", "llama-4", "mistral",
              "kimi", "glm", "gpt-oss", "devstral", "command-r", "nemotron", "minimax"),
    "thinking": ("gpt-5", "o1", "o3", "o4", "thinking", "reason", "-r1", "qwq", "claude-3-7", "claude-3.7", "sonnet-4", "opus-4", "haiku-4",
                 "gemini-2.5", "gemini-3", "qwen3", "deepseek-v3.1", "deepseek-v3.2", "glm-4.5", "glm-4.6", "magistral", "gpt-oss", "grok-3-mini", "grok-4", "kimi-k2"),
    "vision": ("gpt-4o", "gpt-4.1", "gpt-5", "claude", "gemini", "vision", "-vl", "llava", "pixtral", "grok-4", "llama-4", "qwen3.5", "qwen3.6",
               "gemma3", "gemma-3", "minicpm-v", "mistral-medium", "mistral-small-3"),
    "search": ("search", "sonar", "perplexity", "online"),
}


def guess_caps(model: str) -> list:
    n = model.lower().split(SEP)[-1]
    caps = [c for c, keys in _GUESS.items() if any(k in n for k in keys)]
    if "claude" in n and "claude-3" not in n and "thinking" not in caps:
        caps.insert(1, "thinking")
    return caps


def model_info(full: str, model: str, meta: dict, show: dict | None, override) -> dict:
    """Capabilities shown in the model picker: Ollama's own list when available, else a guess by name; settings.modelCaps wins."""
    caps, src = (show["caps"], "server") if show else (guess_caps(model), "guess")
    if isinstance(override, list):
        caps, src = override, "manual"
    ctx = (show or {}).get("ctx") or meta_ctx(meta)
    return {"caps": caps, "src": src, "ctx": ctx}


async def ollama_caps(c, ss: dict, models: list):
    """Ollama tells capabilities (tools, thinking, vision, audio) via /api/show; cached per process."""
    root = ss["baseUrl"].rstrip("/").removesuffix("/v1")
    sem = asyncio.Semaphore(6)

    async def one(m):
        if (ss["baseUrl"], m) in CAPS_CACHE:
            return
        async with sem:
            try:
                r = await c.post(root + "/api/show", json={"model": m}, headers=headers_for(ss), timeout=10)
                d = r.json() if r.status_code == 200 else {}
            except Exception:
                d = {}
        if "capabilities" in d:
            ctx = next((v for k, v in (d.get("model_info") or {}).items() if k.endswith(".context_length")), 0)
            CAPS_CACHE[(ss["baseUrl"], m)] = {"caps": [x for x in d["capabilities"] if x not in ("completion", "insert")], "ctx": ctx}

    await asyncio.gather(*(one(m) for m in models[:80]))


async def list_models(s: dict) -> list[dict]:
    """Models of the main endpoint and of every provider: [{id, name, models: ["provider|model", ...], error?}]."""
    srcs = [("", "Основной (" + (httpx.URL(s.get("baseUrl") or "http://x").host or "") + ")", {**s, "providerType": "compat"}, [])]
    for p in s.get("providers") or []:
        if p.get("id") and p.get("enabled", True):
            srcs.append((p["id"], p.get("name") or p["id"], resolve(s, p["id"] + SEP + "x"), [m.strip() for m in p.get("models") or [] if m.strip()]))

    async def one(pid, name, ss, manual):
        g = {"id": pid, "name": name, "models": []}
        found, meta = [], {}
        if ss.get("providerType") == "gigacode":
            manual = manual or ["default"]
            if not gigacode_cmd(ss):
                g["error"] = "gigacode не найден: установите GigaCode CLI или укажите путь в поле «Команда»"
            ss = {**ss, "baseUrl": "gigacode://"}
        try:
            if ss.get("providerType") == "gigacode":
                raise _Skip
            async with client(ss, httpx.Timeout(15, connect=10)) as c:
                r = await c.get(ss["baseUrl"].rstrip("/") + "/models", headers=headers_for(ss))
                r.raise_for_status()
                data = [m for m in r.json().get("data", []) if m.get("id")]
                found = [m["id"].removeprefix("models/") for m in data if ("mode" not in m and not pid) or m.get("mode", "chat") in CHAT_MODES]
                meta = {m["id"].removeprefix("models/"): m for m in data}
                if not pid:
                    await ollama_caps(c, ss, found)
        except _Skip:
            pass
        except Exception as e:
            g["error"] = str(e)[:200]
        ids = list(dict.fromkeys(manual + sorted(found)))
        g["models"] = [(pid + SEP + m) if pid else m for m in ids]
        over = s.get("modelCaps") or {}
        g["info"] = {full: model_info(full, m, meta.get(m) or {}, CAPS_CACHE.get((ss["baseUrl"], m)), over.get(full))
                     for full, m in zip(g["models"], ids)}
        return g

    return list(await asyncio.gather(*(one(*x) for x in srcs)))


def has_cap(s: dict, cap: str) -> bool:
    """A capability set only by hand in settings.modelCaps (e.g. "prefix")."""
    over = (s.get("modelCaps") or {}).get(s.get("model") or "")
    return isinstance(over, list) and cap in over


def has_vision(s: dict) -> bool:
    """Whether the chat's model takes images: manual modelCaps, then Ollama's /api/show, then a guess by name."""
    full = s.get("model") or ""
    over = (s.get("modelCaps") or {}).get(full)
    if isinstance(over, list):
        return "vision" in over
    r = resolve(s)
    show = CAPS_CACHE.get((r.get("baseUrl"), r["model"]))
    return "vision" in (show["caps"] if show else guess_caps(r["model"]))


class LlmError(Exception):
    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


async def chat(settings: dict, messages: list, tools: list, on_delta=None, reasoning_effort: str | None = None, temperature=None) -> dict:
    """Streams an OpenAI-compatible chat completion; returns {content, reasoning, tool_calls, finish}."""
    engine=OPS_CONTEXT.get()
    # Planner, critic and other direct model calls share the runtime's transport policy.
    if engine is not None and not callable(settings.get("_ops_count")) and (engine.on("providers") or engine.on("data_policy")):
        resolved=resolve(settings)
        async with engine.provider_slot(resolved,count=False):
            return await chat({**resolved,"_ops_resolved":True,"_ops_count":engine.provider_request,
                               "_ops_guard":engine.data_guard},messages,tools,on_delta,reasoning_effort,temperature)
    settings = settings if settings.get("_ops_resolved") is True else resolve(settings)
    settings = {**settings, "_ops_resolved": True}
    guard = settings.get("_ops_guard")
    if callable(guard):
        settings["_ops_no_proxy"] = bool(guard(settings))
    if settings.get("providerType") == "gigacode":
        return await gigacode_chat(settings, messages, tools, on_delta)
    if settings.get("providerType") == "kimi":
        return await kimi_chat(settings, messages, tools, on_delta, temperature)
    if not (settings.get("baseUrl") or "").strip() or not settings.get("model"):
        raise LlmError("Модель не настроена: откройте «Настройки» и укажите адрес API, ключ и модель")
    native = settings.get("providerType") in (None, "openai", "compat")
    body = {"model": settings["model"], "messages": messages, "stream": True}
    if tools:
        body["tools"] = tools
    if temperature is not None:
        body["temperature"] = temperature
    if reasoning_effort and native:
        body["reasoning_effort"] = reasoning_effort
    param = settings.get("thinkBudgetParam") or "reasoning_budget_tokens"  # Strata's name; "none": the API takes only reasoning_effort
    if settings.get("_thinkBudget") and native and param != "none":
        body[param] = int(settings["_thinkBudget"])
    if native and not settings.get("_nousage"):
        body["stream_options"] = {"include_usage": True}
    if settings.get("_json") and not tools:
        body["response_format"] = {"type": "json_object"}
    headers = {"Accept": "text/event-stream", **headers_for(settings)}
    content, reasoning, calls, finish, done, usage = [], [], {}, None, False, None
    in_think, timings, t0, first, th, cut = False, None, time.time(), None, [None, None], False
    hard = float(settings.get("_thinkSec") or 0)
    counter=settings.get("_ops_count")
    if callable(counter):
        counter(settings)
    async with client(settings, httpx.Timeout(600, connect=20)) as c:
        async with c.stream("POST", settings["baseUrl"].rstrip("/") + "/chat/completions", json=body, headers=headers) as r:
            if r.status_code >= 400:
                text = (await r.aread()).decode(errors="replace")
                try:
                    e = json.loads(text).get("error")
                    text = e.get("message", str(e)) if isinstance(e, dict) else str(e)
                except Exception:
                    pass
                if r.status_code == 400 and "stream_options" in body and "stream_options" in text.lower():
                    return await chat({**settings, "_nousage": True}, messages, tools, on_delta, reasoning_effort, temperature)
                if r.status_code == 400 and "response_format" in body:
                    # Backend without JSON mode: ask again in plain mode, the prompt already demands JSON.
                    return await chat({k: v for k, v in settings.items() if k != "_json"}, messages, tools, on_delta, reasoning_effort, temperature)
                raise LlmError(f"HTTP {r.status_code}: {text[:500]}", r.status_code)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done = True
                    break
                if not data:
                    continue
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if obj.get("error"):
                    raise LlmError(str(obj["error"]))
                if obj.get("usage"):
                    usage = obj["usage"]
                if isinstance(obj.get("timings"), dict):
                    timings = obj["timings"]
                ch = (obj.get("choices") or [{}])[0]
                dl = ch.get("delta") or {}
                if first is None and (dl.get("content") or dl.get("reasoning") or dl.get("reasoning_content") or dl.get("tool_calls")):
                    first = time.time()  # the first real token, not the opening chunk that only carries the role
                finish = ch.get("finish_reason") or finish
                d = ch.get("delta") or ch.get("message") or {}
                r_ = d.get("reasoning") or d.get("reasoning_content") or ""
                if r_:
                    th[0], th[1] = th[0] or time.time(), time.time()
                    reasoning.append(r_)
                    on_delta and on_delta("", r_)
                txt = d.get("content") or ""
                while txt:
                    tag = "</think>" if in_think else "<think>"
                    i = txt.find(tag)
                    part, txt = (txt[:i], txt[i + len(tag):]) if i >= 0 else (txt, "")
                    if part:
                        if in_think:
                            th[0], th[1] = th[0] or time.time(), time.time()
                        (reasoning if in_think else content).append(part)
                        on_delta and (on_delta("", part) if in_think else on_delta(part, ""))
                    if i >= 0:
                        in_think = not in_think
                if hard and th[0] and not content and not calls and time.time() - th[0] > hard:
                    cut = True  # closing the stream stops the generation on the server
                    break
                for i, tc in enumerate(d.get("tool_calls") or []):
                    slot = calls.setdefault(tc.get("index", i), {"id": "", "name": "", "arguments": ""})
                    if tc.get("extra_content"):
                        slot["extra"] = tc["extra_content"]
                    if tc.get("id") and not slot["id"]:
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name") and not slot["name"].endswith(fn["name"]):
                        slot["name"] += fn["name"]
                    a = fn.get("arguments")
                    if isinstance(a, str):
                        slot["arguments"] += a
                    elif isinstance(a, dict):
                        slot["arguments"] += json.dumps(a, ensure_ascii=False)
    if cut and not settings.get("_thinkCut"):
        # Reasoning ran past its hard limit: ask again without reasoning, giving the model what it already thought.
        part = "".join(reasoning).strip()
        note = {"role": "user", "content": f"[Подсказка системы] Время на размышления ({hard:g} с) вышло. Ты успел обдумать:\n{part[-6000:]}\n\n"
                "Теперь действуй без долгих размышлений: вызови нужный инструмент или дай ответ."}
        r2 = await chat({**settings, "_thinkCut": True, "_thinkBudget": None}, messages + [note], tools, on_delta, "none", temperature)
        r2["reasoning"] = (part + f"\n\n[размышления остановлены через {hard:g} с]\n\n" + r2["reasoning"]).strip()
        r2["perf"] = {**r2.get("perf", {}), "think_cut": True, "think_ms": round((th[1] - th[0]) * 1000) + (r2.get("perf") or {}).get("think_ms", 0),
                      "think_n": len(part) // 4 + (r2.get("perf") or {}).get("think_n", 0), "think_est": True}
        return r2
    if cut:
        finish = "think_timeout"
    elif not done and finish is None:
        raise httpx.ReadError("поток ответа оборвался до завершения")
    tcs = [{"id": v["id"] or f"call_{k}_{id(v)}", "name": v["name"], "arguments": v["arguments"] or "{}", **({"extra": v["extra"]} if v.get("extra") else {})} for k, v in sorted(calls.items()) if v["name"]]
    out = {"content": "".join(content).strip(), "reasoning": "".join(reasoning).strip(), "tool_calls": tcs, "finish": finish}
    out["usage"] = token_usage(usage, messages, out)
    from .inference import perf
    out["perf"] = perf(t0, first, time.time(), timings, usage, (th[1] - th[0]) * 1000 if th[0] else None, len(out["reasoning"]))
    return out


def token_usage(usage: dict | None, messages: list, out: dict) -> dict:
    """Provider-reported tokens; otherwise a ~4 chars/token estimate marked est."""
    if usage and usage.get("prompt_tokens") is not None:
        return {"in": int(usage.get("prompt_tokens") or 0), "out": int(usage.get("completion_tokens") or 0)}
    n_in = sum(len(m["content"] if isinstance(m.get("content"), str) else json.dumps(m.get("content") or "", ensure_ascii=False)) for m in messages)
    n_out = len(out["content"]) + len(out["reasoning"]) + sum(len(t["arguments"]) for t in out["tool_calls"])
    return {"in": n_in // 4, "out": n_out // 4, "est": True}


class _Skip(Exception):
    pass


# ---- GigaCode CLI as a model provider ----
# GigaCode has no public model API, so Mevin runs the user's own logged-in `gigacode` binary in headless mode
# (`--output-format json`) and reads the answer. The CLI is started in plan mode in an empty folder so it does not
# run its own tools; Mevin's tools are described in the prompt and come back as JSON (see agent.recover_tool_calls).
GIGACODE_ARG_MAX = 100_000


def kimi_render(messages: list, tools: list) -> str:
    """Canonical Kimi-Linear chat format (from moonshotai's chat_template.jinja), rendered directly:
    ollama's own rendering of the embedded template loses the tool-call format in practice."""
    out = []
    if tools:
        spec = [{"type": "function", "function": {"name": t["function"]["name"], "description": t["function"].get("description", ""),
                "parameters": t["function"].get("parameters", {})}} for t in tools if t.get("function")]
        out.append("<|im_system|>tool_declare<|im_middle|>" + json.dumps(spec, separators=(",", ":"), ensure_ascii=False) + "<|im_end|>")
    for m in messages:
        role, content = m.get("role"), _text(m.get("content"))
        if role == "user":
            out.append(f"<|im_user|>user<|im_middle|>{content}<|im_end|>")
        elif role == "assistant":
            tcs = m.get("tool_calls") or []
            body = content
            if tcs:
                body += "<|tool_calls_section_begin|>"
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or "{}"
                    if not isinstance(args, str):
                        args = json.dumps(args, ensure_ascii=False)
                    tid = tc.get("id") or (fn.get("name") or "tool") + ":0"
                    body += f"<|tool_call_begin|>{tid}<|tool_call_argument_begin|>{args}<|tool_call_end|>"
                body += "<|tool_calls_section_end|>"
            out.append(f"<|im_assistant|>assistant<|im_middle|>{body}<|im_end|>")
        elif role == "tool":
            out.append(f"<|im_system|>tool<|im_middle|>## Return of {m.get('tool_call_id') or 'tool'}\n{content}<|im_end|>")
        else:
            out.append(f"<|im_system|>{role}<|im_middle|>{content}<|im_end|>")
    out.append("<|im_assistant|>assistant<|im_middle|>")
    return "".join(out)


async def kimi_chat(s: dict, messages: list, tools: list, on_delta=None, temperature=None) -> dict:
    """Kimi-Linear through ollama's raw completion: the prompt is rendered by kimi_render (canonical format),
    the reply comes back as plain text; name:id{json} tool calls in it are recovered downstream in agent.recover_tool_calls."""
    base = (s.get("baseUrl") or "").strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    if not base or not s.get("model"):
        raise LlmError("Kimi: укажите адрес ollama (например http://host:11435/v1) и модель")
    prompt = kimi_render(messages, tools)
    if os.environ.get("MEVIN_KIMI_DEBUG"):
        open(os.environ["MEVIN_KIMI_DEBUG"], "w").write(prompt)
    body = {"model": s["model"], "prompt": prompt, "raw": True, "stream": True,
            "options": {"num_predict": int(s.get("maxTokens") or 4096), "num_ctx": int(s.get("numCtx") or 65536)}}
    body["options"]["temperature"] = float(temperature) if temperature is not None else 0.0
    headers = headers_for(s)
    content, usage, timings, t0, first = [], None, None, time.time(), None
    counter = s.get("_ops_count")
    if callable(counter):
        counter(s)
    async with client(s, httpx.Timeout(600, connect=20)) as c:
        async with c.stream("POST", base + "/api/generate", json=body, headers=headers) as r:
            if r.status_code >= 400:
                text = (await r.aread()).decode(errors="replace")
                raise LlmError(f"HTTP {r.status_code}: {text[:500]}", r.status_code)
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("error"):
                    raise LlmError(str(obj["error"]))
                chunk = obj.get("response") or ""
                if chunk:
                    if first is None:
                        first = time.time()
                    content.append(chunk)
                    on_delta and on_delta(chunk, "")
                if obj.get("done"):
                    ec, ed = obj.get("eval_count") or 0, obj.get("eval_duration") or 0
                    pc, pd = obj.get("prompt_eval_count") or 0, obj.get("prompt_eval_duration") or 0
                    usage = {"completion_tokens": ec, "prompt_tokens": pc,
                             "total_tokens": ec + pc,
                             "_decode_ns": ed, "_prefill_ns": pd}
                    timings = {"predicted_per_second": ec / (ed / 1e9) if ed else None,
                               "prompt_per_second": pc / (pd / 1e9) if pd else None}
    text = "".join(content)
    out = {"content": text.strip(), "reasoning": "", "tool_calls": [], "finish": "stop"}
    out["usage"] = token_usage(usage, messages, out)
    from .inference import perf
    out["perf"] = perf(t0, first, time.time(), timings, usage, None, 0)
    return out


def gigacode_cmd(s: dict) -> str:
    for c in ((s.get("command") or "").strip(), os.environ.get("GIGACODE_CMD", ""), str(Path.home() / ".gigacode" / "bin" / "gigacode"), "gigacode"):
        if c and (Path(c).is_file() or shutil.which(c)):
            return c
    return ""


def _text(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(x.get("text", "") if x.get("type") == "text" else "[изображение]" for x in c if isinstance(x, dict))
    return json.dumps(c, ensure_ascii=False) if c else ""


def gigacode_prompt(messages: list, tools: list) -> str:
    out = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            out.append("# Инструкции\n" + _text(m.get("content")))
            continue
        body = _text(m.get("content"))
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            body += "\n" + json.dumps({"name": fn.get("name"), "arguments": json.loads(fn.get("arguments") or "{}")}, ensure_ascii=False)
        out.append({"user": "## Пользователь", "assistant": "## Ты", "tool": "## Результат инструмента"}.get(role, "## " + str(role)) + "\n" + body.strip())
    if tools:
        spec = [{"name": t["function"]["name"], "description": t["function"].get("description", ""), "parameters": t["function"].get("parameters", {})} for t in tools if t.get("function")]
        out.append("# Инструменты\nТвои собственные инструменты отключены. Используй только эти:\n" + json.dumps(spec, ensure_ascii=False)
                   + '\n\nЧтобы вызвать инструмент, ответь одним JSON-объектом {"name": "<инструмент>", "arguments": {...}} без другого текста. '
                     "Результат придёт следующим сообщением. Когда задача выполнена, ответь обычным текстом.")
    out.append("## Ты")
    return "\n\n".join(out)


def gigacode_parse(stdout: str) -> tuple[str, dict]:
    t = stdout.strip()
    try:
        ev = json.loads(t)
    except ValueError:
        ev = []
        for line in t.splitlines():  # stream-json: one event per line
            try:
                ev.append(json.loads(line))
            except ValueError:
                pass
        if not ev:
            return t, {}
    ev = ev if isinstance(ev, list) else [ev]
    res = next((e for e in ev if isinstance(e, dict) and e.get("type") == "result"), None)
    if res and isinstance(res.get("result"), str):
        return res["result"].strip(), res.get("usage") or {}
    parts = [c.get("text", "") for e in ev if isinstance(e, dict) and e.get("type") == "assistant"
             for c in (e.get("message") or {}).get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    return "\n".join(parts).strip(), {}


async def gigacode_chat(s: dict, messages: list, tools: list, on_delta=None) -> dict:
    cmd = gigacode_cmd(s)
    if not cmd:
        raise RuntimeError("GigaCode CLI не найден. Установите его (gitverse.ru → GigaCode), войдите командой gigacode и укажите путь в провайдере, если он не в PATH.")
    prompt = gigacode_prompt(messages, tools)
    with tempfile.TemporaryDirectory(prefix="mevin-gigacode-") as wd:
        arg = prompt
        if len(prompt) > GIGACODE_ARG_MAX:  # one argv string is limited to 128 KiB on Linux; pass long prompts as a file
            (Path(wd) / "prompt.md").write_text(prompt)
            arg = "Прочитай @prompt.md и ответь на последний запрос оттуда, следуя его инструкциям."
        args = [cmd, "--output-format", "json", "--approval-mode", "plan"]
        if s.get("model") and s["model"] != "default":
            args += ["--model", s["model"]]
        p = await asyncio.create_subprocess_exec(*args, arg, cwd=wd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                 env={**os.environ, "GIGACODE_SANDBOX_DISABLED": "true", "NO_COLOR": "1"})
        try:
            out, err = await asyncio.wait_for(p.communicate(), timeout=int(os.environ.get("MEVIN_GIGACODE_TIMEOUT", "600")))
        except asyncio.TimeoutError:
            p.kill()
            raise RuntimeError("GigaCode CLI не ответил вовремя") from None
        except asyncio.CancelledError:
            p.kill()
            raise
    if p.returncode:
        raise RuntimeError(f"GigaCode CLI завершился с кодом {p.returncode}: {err.decode(errors='replace').strip()[-500:]}")
    content, usage = gigacode_parse(out.decode(errors="replace"))
    if on_delta and content:
        on_delta(content, "")
    r = {"content": content, "reasoning": "", "tool_calls": [], "finish": "stop"}
    u = {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens")} if usage.get("input_tokens") is not None else None
    r["usage"] = token_usage(u, [{"content": prompt}], r)
    return r

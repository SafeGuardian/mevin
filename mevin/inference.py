"""Inference Controller (settings.inferenceController, off by default): per step it picks how long the model may think,
sends side jobs (compression, memory, routing) to a fast model, and sizes the history to the model's measured prefill
speed. The speed numbers come from the provider: llama.cpp/Strata `timings` and `usage.prompt_tokens_details`."""
import re

READ_ONLY = ("fs_read", "fs_list", "grep", "glob", "code_symbols", "code_def", "code_refs", "code_deps", "project_info",
             "web_search", "web_fetch", "pc_list", "chat_read", "skill_load", "kb_read", "browser_snapshot")
LOW, MEDIUM = 1024, 4096
PREFILL_SEC = 120


def enabled(s: dict) -> bool:
    return s.get("inferenceController") is True


# Tools report many failures as plain text with status DONE, so the text is read too.
FAIL_START = ("Ошибка", "Error", "ERROR", "Патч не применён", "Патч откатан", "Фрагмент old", "Нет папки", "Файла ", "Таймаут",
              "Не уложилось", "Неизвестный инструмент", "Укажи ", "Нужно ", "Чат не найден", "Не удалось", "Отказано")
FAIL_IN = re.compile(r"\Aexit (?!0\b)-?\d+\b|\[код выхода (?!0\])-?\d+\]|Traceback \(most recent call last\)|не на связи|не ответил|Permission denied|command not found")


def failed(m: dict) -> bool:
    t = (m.get("content") or "").lstrip()
    return (m.get("toolStatus") in ("ERROR", "DENIED") or t.startswith(FAIL_START) or "FAILED" in t.split("\n", 1)[0]
            or bool(FAIL_IN.search(t)))


def step(messages: list, escalated: bool, s: dict) -> tuple:
    """(reasoning_effort, thinking budget in tokens or None) for the next model call."""
    last = []
    for m in reversed(messages):
        if m["role"] == "tool":
            last.append(m)
        elif m["role"] == "user" and not last:
            return "high", None  # a new request or an answer: plan it properly
        elif m["role"] in ("assistant", "user", "summary"):
            break
    if escalated or not last or any(failed(m) for m in last):
        return "high", None  # something broke: think it through
    if all((m.get("toolName") or "") in READ_ONLY for m in last):
        return "low", int(s.get("thinkBudgetLow") or LOW)  # reading results: decide the next call
    return "medium", int(s.get("thinkBudgetMedium") or MEDIUM)


def route(s: dict) -> dict:
    """Side jobs (compression, memory, the group router) go to fastModel when one is set."""
    fm = (s.get("fastModel") or "").strip()
    return {**s, "model": fm} if fm else s


def endpoint(s: dict) -> str:
    """Speed belongs to a model on one server: the same name on two servers is two different speeds."""
    return f"{s.get('model', '')}@{(s.get('baseUrl') or '').rstrip('/')}"


def prefill_tps(usage: dict, model: str, ep: str = "") -> float:
    tok = ms = 0
    for day in sorted(usage)[-2:]:
        r = ((usage[day] or {}).get(model) or {}).get("pf") or {}
        tok, ms = tok + (r.get(ep) or [0, 0])[0], ms + (r.get(ep) or [0, 0])[1]
    return tok / ms * 1000 if tok >= 4096 and ms > 0 else 0.0


def context_chars(s: dict, usage: dict) -> int:
    tps, cur = prefill_tps(usage, s.get("model", ""), endpoint(s)), int(s["contextChars"])
    if not tps:
        return cur
    return min(cur, max(16000, int(tps * float(s.get("prefillBudgetSec") or PREFILL_SEC) * 3.5)))


def perf(t0: float, first: float | None, end: float, timings: dict | None, usage: dict | None) -> dict:
    t, u = timings or {}, usage or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
    p = {"ttft_ms": round((first - t0) * 1000) if first else None, "total_ms": round((end - t0) * 1000)}
    if cached is None and "cache_n" in t:
        cached = t["cache_n"]
    if cached is not None:
        p["cached"] = int(cached)
    if t.get("prompt_n") is not None:
        p |= {"prefill_n": int(t["prompt_n"]), "prefill_ms": float(t.get("prompt_ms") or 0), "prefill_tps": t.get("prompt_per_second")}
    if t.get("predicted_n") is not None:
        p |= {"decode_n": int(t["predicted_n"]), "decode_ms": float(t.get("predicted_ms") or 0), "decode_tps": t.get("predicted_per_second")}
    return p

"""Inference Controller (settings.inferenceController, off by default): per step it picks how long the model may think,
sends side jobs (compression, memory, routing) to a fast model, and sizes the history to the model's measured prefill
speed. The speed numbers come from the provider: llama.cpp/Strata `timings` and `usage.prompt_tokens_details`."""
import re

READ_ONLY = ("fs_read", "fs_list", "grep", "glob", "code_symbols", "code_def", "code_refs", "code_deps", "project_info",
             "web_search", "web_fetch", "pc_list", "chat_read", "skill_load", "kb_read", "browser_snapshot")
PREFILL_SEC = 120


def enabled(s: dict) -> bool:
    return s.get("inferenceController") is True


# Tools report many failures as plain text with status DONE, so the text is read too.
FAIL_START = ("Ошибка", "Error", "ERROR", "Патч не применён", "Патч откатан", "Фрагмент old", "Нет папки", "Файла ", "Таймаут",
              "Не уложилось", "Неизвестный инструмент", "Укажи ", "Нужно ", "Чат не найден", "Не удалось", "Отказано")
FAIL_IN = re.compile(r"(?m)^[A-Z]\w*(?:Error|Exception): |\Aexit (?!0\b)-?\d+\b|\[код выхода (?!0\])-?\d+\]|Traceback \(most recent call last\)|не на связи|не ответил|Permission denied|command not found")


def failed(m: dict) -> bool:
    t = (m.get("content") or "").lstrip()
    return (m.get("toolStatus") in ("ERROR", "DENIED") or t.startswith(FAIL_START) or "FAILED" in t.split("\n", 1)[0]
            or bool(FAIL_IN.search(t)))


# Progressive Adaptive Reasoning: the budget moves one level at a time. A new request starts at thinkStart, a working
# step that succeeded steps down, a repeated failure (or several steps with no confirmed progress) steps up, and a
# failure that keeps coming back at the ceiling hands the step to a stronger model instead of thinking longer.
DEFAULTS = {"thinkLevels": [256, 512, 1024, 2048, 4096], "thinkStart": 2048, "thinkMax": 4096, "thinkMaxSec": 90,
            "thinkNoProgressSteps": 3, "thinkEscalateAfter": 2, "thinkArchFiles": 4}
KINDS = {"tool": ("ошибка инструмента", 1), "compile": ("ошибка сборки", 1), "test": ("падение тестов", 1),
         "verify": ("замечание проверки итога", 1), "arch": ("архитектурная проблема", 2)}
RANK = ("tool", "verify", "compile", "test", "arch")
ARCH = re.compile(r"circular import|import cycle|cyclic (?:dependency|import)|does not implement|not assignable to|incompatible types|"
                  r"конфликт|merge conflict|CONFLICT \(", re.I)
BUILD = re.compile(r"SyntaxError|IndentationError|NameError|ModuleNotFoundError|ImportError|error\[E\d+\]|error TS\d+|cannot find symbol|"
                   r"undefined: |\[build failed\]|compilation (?:failed|terminated)|BUILD FAILED|could not compile|: error:|"
                   r"\"(?:build|lint)[^\"]*\": \{\"status\": \"FAILED", re.I)
TESTS = re.compile(r"--- FAIL|FAILED [\w/.-]+::|\b[1-9]\d* failed|AssertionError|Tests? failed|panicked at|\"test[^\"]*\": \{\"status\": \"FAILED", re.I)


def cfg(s: dict) -> dict:
    c = {k: s[k] if s.get(k) not in (None, "", []) else v for k, v in DEFAULTS.items()}
    cap = int(c["thinkMax"])
    lv = sorted({int(x) for x in c["thinkLevels"] if int(x) > 0 and int(x) <= cap}) or [max(1, min(cap, 256))]
    return {**c, "thinkLevels": lv}


def classify(m: dict, s: dict | None = None) -> str | None:
    """None for a result that worked, else tool / compile / test / arch."""
    if not failed(m):
        return None
    t = m.get("content") or ""
    files = set(re.findall(r"([\w./-]+\.[A-Za-z]\w*):\d+", t))
    if ARCH.search(t) or len(files) >= int(cfg(s or {})["thinkArchFiles"]) and BUILD.search(t):
        return "arch"  # the same break across many files, cycles, interfaces, colliding branches
    if BUILD.search(t):
        return "compile"
    if TESTS.search(t) or m.get("toolName") == "run_checks":
        return "test"
    return "tool"


def decode_tps(usage: dict, model: str, ep: str = "") -> float:
    tok = ms = 0
    for day in sorted(usage or {})[-2:]:
        r = ((usage[day] or {}).get(model) or {}).get("dc") or {}
        tok, ms = tok + (r.get(ep) or [0, 0])[0], ms + (r.get(ep) or [0, 0])[1]
    return tok / ms * 1000 if tok >= 256 and ms > 0 else 0.0


def plan(messages: list, s: dict, usage: dict | None = None) -> dict:
    """The next call's reasoning: {effort, budget, level, reason, kind, escalate}. Replays the run since the last request."""
    c = cfg(s)
    lv_ = c["thinkLevels"]
    top = len(lv_) - 1
    first = 0
    for i in range(len(messages) - 1, -1, -1):
        if messages[i]["role"] == "user" and not messages[i].get("system"):
            first = i
            break
    lv = max([i for i, x in enumerate(lv_) if x <= int(c["thinkStart"])] or [0])
    fails = noprog = atcap = 0
    why, kind = "новый запрос", None
    steps, cur = [], None
    for m in messages[first + 1:]:
        if m["role"] == "assistant":
            cur = []
            steps.append(cur)
        elif m["role"] == "tool" and cur is not None:
            cur.append(m)
        elif m["role"] == "user" and m.get("system") and (m.get("content") or "").startswith("[Проверка перед завершением]"):
            steps.append([{"role": "tool", "toolName": "_verify", "content": "FAILED"}])
            cur = None
    for tools in steps:
        if not tools:
            continue
        bad = ["verify" if m.get("toolName") == "_verify" else classify(m, s) for m in tools]
        bad = [k for k in bad if k]
        if bad:
            kind = max(bad, key=RANK.index)
            name, up = KINDS[kind]
            fails += 1
            noprog += 1
            atcap = atcap + 1 if lv == top else 0
            if fails >= 2:
                lv = min(top, lv + up)
                why = f"{name}, {fails}-я подряд: бюджет выше"
            else:
                why = f"{name}, первая: бюджет прежний"
        elif any((m.get("toolName") or "") not in READ_ONLY for m in tools):
            lv, fails, noprog, atcap, kind = max(0, lv - 1), 0, 0, 0, None
            why = "успешный рабочий шаг: бюджет ниже"
        else:
            noprog += 1
            why = "чтение"
            if noprog >= int(c["thinkNoProgressSteps"]):
                lv, noprog = min(top, lv + 1), 0
                why = f"{c['thinkNoProgressSteps']} шага без подтверждённого прогресса: бюджет выше"
    budget = lv_[lv]
    tps = decode_tps(usage or {}, s.get("model", ""), endpoint(s))
    sec = float(c["thinkMaxSec"])
    if tps and sec > 0 and budget > tps * sec:
        budget = max(lv_[0], int(tps * sec))
        why += f"; не дольше {sec:g} с при {tps:.0f} ток/с"
    esc = atcap >= int(c["thinkEscalateAfter"]) and fails >= 2
    if esc:
        why += "; на потолке ошибки повторяются: эскалация модели"
    return {"effort": "low" if budget <= 512 else "medium" if budget <= 2048 else "high", "budget": budget, "level": lv,
            "reason": why, "kind": kind, "escalate": esc}


def step(messages: list, escalated: bool, s: dict) -> tuple:
    p = plan(messages, s)
    return p["effort"], p["budget"]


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


def perf(t0: float, first: float | None, end: float, timings: dict | None, usage: dict | None,
         think_ms: float | None = None, think_chars: int = 0) -> dict:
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
    rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if rt is not None:
        p["think_n"] = int(rt)
    elif think_chars:
        p |= {"think_n": think_chars // 4, "think_est": True}
    if think_ms is not None:
        p["think_ms"] = round(think_ms)
    return p

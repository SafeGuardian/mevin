import asyncio
import shutil
import re
import secrets
import hashlib
import json
import logging
import time
from contextlib import AsyncExitStack
from datetime import date, datetime
from pathlib import Path

import httpx

from . import bots, images, llm, mcp_tools, socials
from .store import Jail, Store, new_id, now_ms
from .browser import Browser, browser_tools
from .scheduler import task_tools
from .vault import Vault, redact, vault_tools
from .tools import P, Tool, build_tools, make_tool
from .policy import maximum
from . import config
from .devin_tools import MESSAGE, WAIT, plan_text, session_tools
from .shells import Shells
from . import inference, smart

log = logging.getLogger("mirage.agent")
RETRY = [1, 3, 6, 12, 20, 30]
COMPRESS_SYSTEM = ("Ты сжимаешь историю работы агента в конспект, по которому он продолжит работу без потерь. Пиши по-русски, Markdown, без вступлений, строго по разделам:\n"
                   "## Задача — что просил пользователь (исходное задание дословно; если оно длинное — дословно все требования, ограничения и критерии приёмки)\n"
                   "## Сделано — что уже сделано и проверено (команды, результаты тестов)\n"
                   "## Файлы — пути изменённых файлов и папок, и что в них изменено\n"
                   "## Решения и факты — принятые архитектурные решения, найденные факты об окружении\n"
                   "## Параметры — все численные параметры, ограничения и единицы измерения (передаточные числа, массы, мощности, размеры, пороги, адреса, порты) — переноси точно, без округления и без потери единиц\n"
                   "## Ошибки — какие ошибки были, как их исправили, какие не решены\n"
                   "## Осталось — текущий план и незавершённые задачи\n"
                   "## Сейчас — чем агент был занят в последний момент и какой следующий шаг")


def msg(role: str, content: str = "", **kw) -> dict:
    return {"id": new_id(), "role": role, "content": content, "createdAt": now_ms(), **kw}


def agent_of(s: dict, aid) -> dict | None:
    return next((a for a in s.get("agents") or [] if aid and a.get("id") == aid), None)


def find_agent(s: dict, name: str) -> dict | None:
    n = (name or "").strip().casefold()
    return next((a for a in s.get("agents") or [] if n and n in (a.get("id", "").casefold(), a.get("name", "").strip().casefold())), None)


MAIN = "main"
ROUTER_SYSTEM = ("Ты маршрутизатор группового чата пользователя с командой агентов. По последним сообщениям реши, кто из участников должен ответить "
                 "(обычно один, несколько — только если вопрос явно затрагивает несколько ролей). Ответь только JSON: {\"agents\": [\"Имя\", ...]}.")


def members_of(s: dict, c: dict) -> list:
    """Group participants as (id, name, role, profile|None); MAIN is the user's main agent."""
    out = []
    for mid in c.get("members") or []:
        if mid == MAIN:
            out.append((MAIN, s.get("agentName") or "Мой агент", s.get("agentDescription") or "Главный агент: общие вопросы и всё, что не подходит другим", None))
        elif (p := agent_of(s, mid)):
            out.append((mid, p.get("name"), p.get("role") or "", p))
    return out


def mentions(text: str, members: list, skip=None) -> list:
    t = (text or "").casefold()
    return [m[0] for m in members if m[0] != skip and "@" + (m[1] or "").casefold() in t]


def group_view(messages: list, me: str) -> list:
    """Other participants' replies are shown to the speaker as user-side lines «[Имя]: …» without their tool traffic."""
    out, hidden = [], set()
    for m in messages:
        if m["role"] == "assistant" and m.get("author") and (m.get("agentId") or MAIN) != me:
            hidden |= {t["id"] for t in m.get("toolCalls") or []}
            if (m.get("content") or "").strip() and not m.get("streaming"):
                out.append({**m, "role": "user", "content": f"[{m['author']}]: {m['content']}", "toolCalls": []})
        elif m["role"] == "tool" and m.get("toolCallId") in hidden:
            continue
        else:
            out.append(m)
    return out


def system_prompt(store: Store, tool_names: set, mcp_names: list, task: str | None, prof: dict | None = None, group: list | None = None, me: str | None = None, focus: str = "") -> str:
    s = store.settings()
    budget = int(s.get("memoryChars") or 6000)
    out = [store.read_kb("persona.md").strip(), "",
           f"Тебя зовут «{s['agentName']}». {s['agentDescription']}"] if not prof else [
           f"Тебя зовут «{prof.get('name')}». Ты — агент из команды пользователя со своей ролью и памятью; главный агент — «{s['agentName']}».",
           "## Твоя роль", (prof.get("role") or "").strip(), ""]
    out += [

           f"Ты — автономный агент Mirage, сейчас работаешь на сервере (без телефона под рукой). Сегодня {datetime.now().strftime('%A, %d.%m.%Y')}; точное время — в служебной заметке [Состояние].",
           *([f"Пользователь сейчас примерно здесь: {s['location']}. Используй это по умолчанию для погоды, местного времени и вопросов «рядом со мной», если не сказано другое."]
             if s.get("shareLocation") and s.get("location") else []),
           "Решай задачи по шагам, вызывая инструменты, пока задача не будет выполнена; потом дай краткий итог. Пользователь может не отвечать — принимай разумные решения сам.",
           "Если пользователь сообщает о себе что-то, что стоит помнить, сохрани это через memory_update. Прошлые разговоры ищи через chat_search и читай через chat_read.", ""]
    if group:
        name = next((g[1] for g in group if g[0] == me), "")
        out += ["## Групповой чат", f"Это общий чат пользователя с несколькими агентами. Ты — {name}. Участники:"] + [f"- {g[1]}: {(g[2] or '').strip().splitlines()[0][:200] if (g[2] or '').strip() else ''}" for g in group] + [
            "Реплики других агентов видны как «[Имя]: …». Отвечай только по своей роли, не повторяй то, что уже сказали другие. "
            "Чтобы передать слово или задать вопрос другому участнику, упомяни его как @Имя — он ответит следующим. Если тебе нечего добавить, ответь коротко.", ""]
    if task:
        out += ["## Фоновая задача", f"Ты выполняешь фоновую задачу по расписанию: «{task}». Результат кратко изложи в финальном ответе — он придёт уведомлением на телефон.", ""]
    rules = smart.relevant(store.read_kb("rules.md").strip(), focus, 2500 if s.get("slimRules") else max(budget, 8000))
    if rules:
        out += [rules, ""]
    folders = store.folders()
    if "fs_list" in tool_names:
        out += ["## Файлы", "- workspace/ — рабочая папка сервера: проекты, код, git. Терминал (shell_exec, shell_start, git) по умолчанию работает в ней: "
                "файл workspace/proj/a.py в терминале — это proj/a.py (cwd=proj)."]
        out += [f"- {f}/ — папка телефона, изменения синхронизируются на телефон" for f in folders] + ["Пути в fs_* начинаются с имени папки, например \"workspace/proj/main.py\".", ""]
    if mcp_names:
        out += ["## MCP-серверы", f"Подключены: {', '.join(mcp_names)}. Их инструменты имеют префикс mcp_<сервер>__.", ""]
    skills = [k for k in store.skills() if k["enabled"]]
    if skills:
        # Skills stay out of the prompt (stable prefix, small context): the model finds them with tools.
        out += ["## Навыки (skills)", f"Установлено навыков: {len(skills)}. Их список здесь не показан: перед нетривиальной задачей найди подходящие через skill_search "
                "(по ключевым словам), затем загрузи нужный через skill_load и следуй ему. Новые навыки из магазина Claude — skill_market_search и skill_install.", ""]
    kb = [k for k in store.kb_index() if k["name"] not in ("persona.md", "rules.md", "memory.md", LESSONS) and not k["name"].startswith("memory-")]
    if kb:
        out.append("## База знаний")
        for k in kb:
            out += [f"### {k['name']}", smart.relevant(store.read_kb(k["name"]).strip(), focus, budget)] if k.get("inPrompt", True) and not s.get("kbIndexOnly") else [f"- {k['name']}: {k.get('description', '')} (kb_read)"]
        out.append("")
    team = [a for a in s.get("agents") or [] if not prof or a.get("id") != prof.get("id")]
    if team and "delegate_task" in tool_names:
        out += ["## Команда агентов", "Поручай задачи по ролям через delegate_task с параметром agent=<имя>. Без agent — обычный субагент без роли."] + \
               [f"- {a.get('name')}: {(a.get('role') or '').strip().splitlines()[0][:200] if (a.get('role') or '').strip() else ''}" for a in team] + [""]
    if prof and prof.get("bot"):
        out += ["## Ты — бот", f"Ты постоянный бот «{prof.get('name')}»: владеешь своим участком работы и ведёшь его сам. Твой главный чат — для целей и отчётов. "
                "Отдельные задачи выполняй в дочерних сессиях (delegate_task), следи за ними и коротко докладывай итог. Что требует решения, ревью, мёржа или нового доступа — "
                "клади в «Нужно вам» (needs_you) с рекомендацией и продолжай другую работу. Регулярную работу оформляй через bot_automation. "
                "Важное, что надо помнить между сессиями, записывай в свою память.", ""]
    if prof:
        out += [f"## Твоя рабочая память (memory-{prof['id']}.md, меняй через agent_memory_update)", (store.read_kb(f"memory-{prof['id']}.md").strip() or "(пока пусто)")[:20000], ""]
    les = smart.relevant(store.read_kb(LESSONS).strip(), focus, 2500) if focus else ""
    if les and les.count("\n") > 0:
        out += ["## Уроки прошлых задач (lessons.md — записаны после прошлых задач, учитывай их)", les, ""]
    out += ["## Память о пользователе (memory.md, общая для всех агентов)", smart.relevant(store.read_kb("memory.md").strip(), focus, 2000 if s.get("slimRules") else budget) or "(пока пусто)"]
    return "\n".join(out).strip()


ASK = "ask_user"
SPILL = ".mevin-out"  # full tool outputs that were cut for the prompt
LESSONS = "lessons.md"
V2_PROMPT = ("\n\n## Как работать с пользователем\n"
             "- Многошаговую задачу начинай с plan_update и обновляй статусы шагов по ходу.\n"
             "- Промежуточные новости пиши через message_user. Если без решения пользователя не продолжить — message_user с block=true и сразу заверши ход: "
             "ответ придёт следующим сообщением, токены пока не тратятся.\n"
             "- Серверы, сборки и долгие команды запускай через shell_start, а дождаться их можно через wait(shell_id=…), не опрашивая в цикле.\n"
             "- Для git и PR используй инструменты git и github_pr. Повторяющиеся сценарии сохраняй через playbook_save.\n"
             "- Сообщения вида [Пробуждение: …] — это не пользователь, а событие, по которому тебя разбудили: продолжай работу с того места.")


def poll_text(m: dict) -> str:
    p = m.get("poll") or {}
    opts = p.get("options") or []
    lines = [f"[Опрос пользователя{' (можно несколько вариантов)' if p.get('multi') else ''}] {p.get('question', '')}"] + [f"{i + 1}. {o}" for i, o in enumerate(opts)]
    for v in (p.get("votes") or {}).values():
        ch = ", ".join(opts[i] for i in v.get("choice") or [] if 0 <= i < len(opts))
        lines.append(f"Голос {v.get('author') or 'агент'}: {ch or '—'}. {v.get('reason') or ''}".strip())
    return "\n".join(lines)


FOLD_AFTER = 0.6  # models with a prompt cache: below this share of the budget, old results stay whole and the prefix stays cached


def history(messages: list, budget: int, vision: bool = False, store_root=None, notes: bool = False) -> list:
    """notes: replay each message's saved state note (models marked "prefix" in modelCaps)."""
    sa = max((i for i, m in enumerate(messages) if m["role"] == "summary" and not m.get("streaming")), default=-1)
    summary = messages[sa]["content"] if sa >= 0 else ""
    usable = [m for m in messages[sa + 1:] if m["role"] in ("user", "assistant", "tool") and not m.get("streaming") and not m.get("queued")]
    # Prefer starting at a user turn; inside one long autonomous turn after compression there may be none,
    # then start at the oldest assistant step that fits so recent tool calls stay visible.
    size, start, step = 0, len(usable), len(usable)
    for i in range(len(usable) - 1, -1, -1):
        m = usable[i]
        size += len(m.get("content", "")) + len(m.get("toolArgs") or "") + (len(m.get("stateNote") or "") if notes else 0) + sum(len(t["arguments"]) for t in m.get("toolCalls", [])) + 200
        if m["role"] == "user":
            start = i
        elif m["role"] == "assistant" and (size <= budget or step == len(usable)):
            step = i
        if size > budget and start < len(usable):
            break
    if start == len(usable):
        start = step
    sl = usable[start:]
    answered = {m.get("toolCallId") for m in sl if m["role"] == "tool"}
    shown = {m["id"] for m in [x for x in sl if x["role"] == "tool" and x.get("images")][-images.KEEP_SHOWN:]}
    on_server = [x for x in sl if x["role"] == "user" and x.get("images") and store_root and any((Path(store_root) / "images" / Path(n).name).is_file() for n in x["images"])]
    shown_u = {m["id"] for m in on_server[-images.KEEP_SHOWN:]} if vision else set()
    out = []
    if summary:
        out += [{"role": "user", "content": "[Сжатый контекст предыдущей части разговора]\n" + summary}, {"role": "assistant", "content": "Понял, продолжаю с учётом этого контекста."}]
    for m in sl:
        if m["role"] == "user":
            extra = (f"\n\n[Описание изображений (сделано vision-моделью, ты их не видишь)]:\n{m['imageText']}" if m.get("imageText")
                     else f"\n[изображений: {len(m['images'])}, на сервере не показаны]" if m.get("images") else "")
            pre = "[Пользователь написал, пока ты работал. Если это вопрос или просьба — сначала коротко ответь (message_user, если есть), затем учти и продолжай]\n" if m.get("midRun") else ""
            body = pre + (poll_text(m) if m.get("poll") else m["content"])
            note = "\n\n" + m["stateNote"] if notes and m.get("stateNote") else ""
            if m["id"] in shown_u:
                parts = [{"type": "text", "text": body or "[изображение]"}]
                parts += [{"type": "image_url", "image_url": {"url": u}} for u in (images.data_url(store_root, n) for n in m["images"]) if u]
                parts += [{"type": "text", "text": m["stateNote"]}] if note else []
                out.append({"role": "user", "content": parts})
            else:
                out.append({"role": "user", "content": body + extra + note})
        elif m["role"] == "assistant":
            o = {"role": "assistant", "content": m.get("content", "")}
            if m.get("toolCalls"):
                o["tool_calls"] = [{"id": t["id"], "type": "function", "function": {"name": t["name"], "arguments": t["arguments"]}, **({"extra_content": t["extra"]} if t.get("extra") else {})} for t in m["toolCalls"]]
            out.append(o)
            for t in m.get("toolCalls", []):
                if t["id"] not in answered:
                    out.append({"role": "tool", "tool_call_id": t["id"], "name": t["name"], "content": "Вызов был прерван и не выполнен."})
        else:
            out.append({"role": "tool", "tool_call_id": m.get("toolCallId"), "name": m.get("toolName"),
                        "content": m.get("content", "") + (f"\n\n[Описание изображений (сделано vision-моделью)]:\n{m['imageText']}" if m.get("imageText") else "")
                        + ("\n\n" + m["stateNote"] if notes and m.get("stateNote") else "")})
            if vision and store_root and m.get("images") and m["id"] in shown:
                parts = [{"type": "text", "text": f"[Изображение из {m.get('toolName')}]"}]
                parts += [{"type": "image_url", "image_url": {"url": u}} for u in (images.data_url(store_root, n) for n in m["images"]) if u]
                if len(parts) > 1:
                    out.append({"role": "user", "content": parts, "_img": True})
    return alternate(smart.fold(out, after=int(budget * FOLD_AFTER) if notes else 0))


TOOL_TEXT_KEYS = (("name", "arguments"), ("name", "parameters"), ("tool", "arguments"), ("tool", "parameters"), ("tool_name", "arguments"))


def recover_tool_calls(r: dict, names: set) -> dict:
    """Some local models (Gemma/Nemotron via Ollama) sometimes print a tool call as JSON text instead of a real tool_call.
    Turn such JSON for a known tool back into tool_calls, so the step runs and the history teaches the proper format."""
    text = r.get("content") or ""
    if r.get("tool_calls") or "{" not in text or not names:
        return r
    dec, calls, spans, i = json.JSONDecoder(), [], [], 0
    while (i := text.find("{", i)) >= 0:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get("function"), dict):
            obj = obj["function"]
        for nk, ak in TOOL_TEXT_KEYS:
            if isinstance(obj, dict) and obj.get(nk) in names:
                a = obj.get(ak, {})
                calls.append({"id": f"txt_{new_id()[:8]}", "name": obj[nk], "arguments": a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)})
                spans.append((i, end))
                break
        i = end if spans and spans[-1][1] == end else i + 1
    if not calls:
        return r
    rest, prev = [], 0
    for a, b in spans:
        rest.append(text[prev:a])
        prev = b
    rest.append(text[prev:])
    clean = re.sub(r"```(?:json|tool_call|tool_code)?\s*```", "", "".join(rest))
    clean = re.sub(r"</?tool_call>", "", clean).strip()
    return {**r, "content": clean, "tool_calls": calls}


def sub_done(chat: dict, result) -> tuple:
    """(done, why not): the critic's PASSED, or UNVERIFIED/no critic with no code changed since the last full check.
    A text reply alone does not mean the task is done."""
    if not result:
        return False, "нет итога"
    last = next((m for m in reversed(chat.get("messages") or []) if m["role"] == "assistant"), {})
    v, t = last.get("verification"), chat.get("task") or {}
    if v == "PASSED":
        return True, ""
    if v not in (None, "UNVERIFIED"):
        return False, f"проверка итога: {v}"
    if (t.get("checks") or {}).get("status") == "FAILED":
        return False, "последний run_checks: FAILED"
    if t.get("dirty"):
        return False, "код менялся после последней полной проверки"
    return True, ""


def drained(e: BaseException | None) -> bool:
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, Drained):
            return True
        if isinstance(e, BaseExceptionGroup):
            return any(drained(x) for x in e.exceptions)
        e = e.__cause__ or e.__context__
    return False


def root_error(e: BaseException) -> str:
    while isinstance(e, BaseExceptionGroup) and len(e.exceptions) == 1:
        e = e.exceptions[0]
    if isinstance(e, httpx.TransportError):
        return "Связь с моделью оборвалась и не восстановилась после повторов. Нажмите «Продолжить», когда модель освободится."
    return str(e) or type(e).__name__


def alternate(out: list) -> list:
    """Strict chat templates (Mistral, Gemma) reject two user or two assistant turns in a row: drop empty assistant
    turns and merge neighbours of the same role, so queued messages, wakes and failed replies never break the request."""
    res = []
    for m in out:
        if m["role"] == "assistant" and not (m.get("content") or "").strip() and not m.get("tool_calls"):
            continue
        prev = res[-1] if res else None
        if prev and prev["role"] == m["role"] == "user":
            if isinstance(prev["content"], list) or isinstance(m["content"], list):
                as_parts = lambda c: c if isinstance(c, list) else [{"type": "text", "text": c}]
                prev["content"] = as_parts(prev["content"]) + as_parts(m["content"])
            else:
                prev["content"] = (prev["content"] + "\n\n" + m["content"]).strip()
            continue
        if prev and prev["role"] == m["role"] == "assistant" and not prev.get("tool_calls"):
            res[-1] = {**m, "content": "\n\n".join(x for x in ((prev.get("content") or "").strip(), (m.get("content") or "").strip()) if x)}
            continue
        m = {k: v for k, v in m.items() if k != "_img"}
        res.append(m)
    if res and res[0]["role"] == "assistant":
        res.insert(0, {"role": "user", "content": "Продолжай."})
    return res


def compress_cut(msgs: list, frm: int, keep: int) -> int | None:
    """Index to compress up to: keeps ~[keep] chars of the newest turns verbatim, cutting only at a user/assistant
    message so tool calls stay paired with their results (works inside one long autonomous turn too)."""
    size, cut = 0, len(msgs)
    for i in range(len(msgs) - 1, frm, -1):
        m = msgs[i]
        size += len(m.get("content", "")) + len(m.get("toolArgs") or "") + len(m.get("stateNote") or "")
        if m["role"] in ("user", "assistant") and not m.get("streaming"):
            cut = i
        if size >= keep and cut == i:
            break
    return cut if frm < cut < len(msgs) else None


CHARS_PER_TOKEN = 1.6
AUTO_SHARE = 0.85


def fit_context(chars: int, ctx_tokens: int) -> int:
    """History budget in characters that leaves room for the system prompt, tool schemas and the answer in a ctx_tokens window."""
    return min(chars, max(16000, int(ctx_tokens * CHARS_PER_TOKEN))) if ctx_tokens else chars


def context_budget(s: dict, ctx_tokens: int, mode: str = "") -> int:
    """contextAuto: 85% of the model's window (half in lite mode); otherwise, or when the window is unknown, the manual contextChars."""
    if s.get("contextAuto", True) and ctx_tokens:
        full = max(16000, int(ctx_tokens * CHARS_PER_TOKEN * AUTO_SHARE))
        return max(16000, full // 2) if mode == "lite" else full
    return fit_context(s["contextChars"], ctx_tokens)


def overflow(e: Exception) -> bool:
    t = str(e).lower()
    return getattr(e, "code", None) in (400, 413) and any(k in t for k in ("context window", "context length", "context_length", "maximum context", "too long", "too many tokens"))


def context_size(messages: list) -> int:
    sa = max((i for i, m in enumerate(messages) if m["role"] == "summary"), default=0)
    return sum(len(m.get("content", "")) + len(m.get("toolArgs") or "") + len(m.get("stateNote") or "") for m in messages[sa:])


def folded_context_size(messages: list, keep: int = 6) -> int:
    """What the model actually reads: older tool results reach it as ~600-char stubs (smart.fold),
    so a threshold measured in prompt tokens must count them folded, not in full."""
    sa = max((i for i, m in enumerate(messages) if m["role"] == "summary"), default=0)
    msgs = messages[sa:]
    tool_idx = [i for i, m in enumerate(msgs) if m["role"] == "tool"]
    fresh = set(tool_idx[-keep:])
    total = 0
    for i, m in enumerate(msgs):
        c = len(m.get("content", "")) + len(m.get("toolArgs") or "") + len(m.get("stateNote") or "")
        if m["role"] == "tool" and i not in fresh and c > 640:
            c = 640
        total += c
    return total


def add_chat_usage(c: dict, u: dict, perf: dict | None = None, change: dict | None = None):
    t = c.setdefault("usage", {"in": 0, "out": 0, "calls": 0})
    t["in"] = t.get("in", 0) + u.get("in", 0)
    t["out"] = t.get("out", 0) + u.get("out", 0)
    t["calls"] = t.get("calls", 0) + 1
    for k in ("cached", "prefill_n", "prefill_ms", "decode_n", "decode_ms"):
        if (perf or {}).get(k):
            t[k] = round(t.get(k, 0) + perf[k], 1)
    if change:
        t.setdefault("prompt", {})[change["why"]] = t.get("prompt", {}).get(change["why"], 0) + 1


def prompt_change(prev: tuple | None, specs: list, messages: list, compressed: bool = False) -> tuple[tuple, dict]:
    """Where this request's prompt first differs from the previous one in the chat, i.e. what the model server has to
    read again: "append" (only new messages), "tools", "system" or "history" (at message `at`)."""
    h = lambda x: hashlib.md5(json.dumps(x, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    cur = (h(specs), [h(m) for m in messages])
    if prev is None:
        return cur, {"why": "first"}
    if prev[0] != cur[0]:
        return cur, {"why": "tools"}
    i = next((k for k, (a, b) in enumerate(zip(prev[1], cur[1])) if a != b), min(len(prev[1]), len(cur[1])))
    if i >= len(prev[1]):
        return cur, {"why": "append"}
    return cur, {"why": "system" if i == 0 else "compressed" if compressed else "history", "at": i, "of": len(cur[1])}


class Runner:
    def __init__(self, store: Store):
        self.store = store
        from .ops import Engines
        self.engines = Engines(store)
        self.browser = Browser(store.root)
        self.vault = Vault(store.root)
        from .infra import Monitor
        self.infra = Monitor(store, self.vault)
        self.sched = None
        self.socials = None
        self.browser.redact = lambda t: redact(t, self.vault)
        self.browser.maximum = lambda: maximum(store)
        self.redact = lambda t: redact(t, self.vault)
        from .policy import Policy
        self.policy = Policy(store, self.redact)
        self.shells = Shells(store)
        self.shells.redact = lambda t: redact(t, self.vault)
        self.shells.on_exit = self._shell_exit
        self.prefix_keep: dict = {}  # chat id -> the system prompt and tool selection a "prefix" model last saw
        self.prompt_seen: dict = {}  # chat id -> hashes of the last prompt, for telemetry of what the server re-reads
        self.halt: set[str] = set()
        self.pending: dict = {}
        self.task_finished: dict = {}
        self.tasks: dict[str, asyncio.Task] = {}
        from .remote import Remote
        self.remote = Remote()
        self.asked: set[str] = set()
        self.shutting_down = False
        self.draining = False  # an update is waiting: runs stop at the next step and continue after the restart
        self.callbacks: set = set()  # chats whose run reports to someone (Telegram, a schedule): a drain lets them finish
        self._gate: asyncio.Semaphore | None = None
        self._gate_n = 0

    def running(self) -> list:
        return [k for k, t in self.tasks.items() if not t.done()]

    def update(self, chat_id: str, fn, touch=True):
        with self.store.lock:
            c = self.store.chat(chat_id)
            if c is None:
                return None
            fn(c)
            c["updatedAt"] = now_ms()
            self.store.save_chat(c, touch=touch)
            return c

    def set_msg(self, chat_id, mid, touch=False, **kw):
        def f(c):
            for m in c["messages"]:
                if m["id"] == mid:
                    m.update(kw)
        self.update(chat_id, f, touch=touch)

    def send(self, chat_id: str, text: str, task_title: str | None = None, system: bool = False, on_done=None, expand_macros=True, images: list | None = None) -> bool:
        if not system and expand_macros:
            text = smart.expand_macro(self.store.settings(), text)
        def f(c):
            if not c.get("members") and not any(m["role"] == "user" for m in c["messages"]):
                c["title"] = (task_title or (text.splitlines() or ["Изображение"])[0])[:48] or c["title"]
            q = {"queued": True} if busy and (text.strip() or images) else {}
            if images:
                q["images"] = list(images)
            if c.get("waiting") and not task_title and not system:
                q["answer"] = True  # the reply to the agent's question continues its task, it is not a new goal
            c["messages"] = [m for m in c["messages"] if m["role"] != "error"] + [msg("user", text.strip(), **({"system": True} if system else {}), **q)]
            c.pop("waiting", None)
            c.pop("sleep", None)
        busy = chat_id in self.running()
        if self.update(chat_id, f) is None:
            return False
        if busy:
            return True
        self._waits(chat_id, None)
        return self.start(chat_id, task_title, on_done)

    # ---- waiting for the user, sleeping until an event ----
    def _waits(self, chat_id: str | None = None, value=False) -> dict:
        """waits.json: chat_id -> wake conditions; survives restarts. value=None removes, a dict sets, False only reads."""
        p = self.store.root / "waits.json"
        with self.store.lock:
            try:
                d = json.loads(p.read_text("utf-8"))
            except Exception:
                d = {}
            if value is not False and chat_id:
                if value is None:
                    if d.pop(chat_id, None) is None:
                        return d
                else:
                    d[chat_id] = value
                self.store._write(p, json.dumps(d, ensure_ascii=False))
            return d

    def block(self, chat_id: str, text: str):
        self.asked.add(chat_id)
        self.halt.add(chat_id)
        self.update(chat_id, lambda c: c.update(waiting=text[:2000]))

    def sleep(self, chat_id: str, minutes=None, shell=None, hook=False, task=None, reason="") -> dict:
        w = {"createdAt": now_ms(), "reason": reason[:300]}
        if minutes:
            w["until"] = now_ms() + int(float(minutes) * 60_000)
            w["untilText"] = datetime.fromtimestamp(w["until"] / 1000).strftime("%d.%m %H:%M:%S")
        if shell:
            w["shell"] = shell
        if task:
            w["task"] = task
        if hook:
            w["hook"] = secrets.token_urlsafe(24)
            w["hookUrl"] = f"{config.PUBLIC_URL}/api/hooks/{w['hook']}"
        self.halt.add(chat_id)
        self._waits(chat_id, w)
        self.update(chat_id, lambda c: c.update(sleep={k: v for k, v in w.items() if k != "hook"}))
        return w

    def wake(self, chat_id: str, why: str) -> bool:
        if chat_id not in self._waits() or chat_id in self.running():
            return False
        return self.send(chat_id, f"[Пробуждение: {why}]", system=True)

    def wake_hook(self, token: str, payload: str) -> bool:
        cid = next((k for k, w in self._waits().items() if token and w.get("hook") == token), None)
        return bool(cid) and self.wake(cid, "пришёл вебхук" + (f"\n\n{payload[:4000]}" if payload.strip() else ""))

    def _shell_exit(self, sid, code):
        for cid, w in self._waits().items():
            if w.get("shell") == sid:
                self._wake_due(cid, w)

    def _on_task_machine(self, chat_id, call, by):
        """shell_exec goes to the computer the request named (pc_exec there) while it is online, unless server=true."""
        m = ((self.store.chat(chat_id) or {}).get("task") or {}).get("machine")
        if not m or call["name"] != "shell_exec" or "pc_exec" not in by or m not in self.remote.online():
            return call
        try:
            a = json.loads(call["arguments"] or "{}")
        except ValueError:
            return call
        if not isinstance(a, dict) or list(a) == ["raw"] or a.get("server") in (True, "true") or a.get("vm") or a.get("secrets"):
            return call
        from .remote import pcs
        cwd = smart.pc_cwd(str(a.get("cwd") or ""), (pcs(self.store).get(m) or {}).get("folder"))
        if cwd is None:  # a folder that is not synced with that PC
            return call
        b = {"machine": m, **{k: a[k] for k in ("command", "timeout") if k in a}, **({"cwd": cwd} if cwd else {})}
        return {**call, "name": "pc_exec", "arguments": json.dumps(b, ensure_ascii=False)}

    def task_done(self, tid, status):
        self.task_finished[tid] = (now_ms(), status)
        for cid, w in self._waits().items():
            if w.get("task") == tid:
                self._wake_due(cid, w)

    def _wake_due(self, cid: str, w: dict) -> bool:
        """Wakes the chat if one of its conditions is met; a chat still finishing its turn is retried on the next waker tick."""
        if self.store.chat(cid) is None:
            self._waits(cid, None)
            return False
        sid = w.get("shell")
        if sid and not self.shells.running(sid):
            try:
                r = self.shells.read(sid, tail=3000)
                why = f"сессия {sid} завершилась с кодом {r['exitCode']}" + (f" ({r['note']})" if r.get("note") else "") + f"\n\n```\n{self.redact(r['text'])}\n```"
            except KeyError:
                why = f"сессия {sid} больше не существует"
            return self.wake(cid, why)
        done = self.task_finished.get(w.get("task") or "")
        if done and done[0] >= w.get("createdAt", 0):
            return self.wake(cid, f"задача расписания {w['task']} выполнена ({done[1]})")
        if w.get("until") and w["until"] <= now_ms():
            return self.wake(cid, f"прошло время ожидания{': ' + w['reason'] if w.get('reason') else ''}")
        return False

    async def waker(self):
        while True:
            try:
                for cid, w in self._waits().items():
                    self._wake_due(cid, w)
            except Exception:
                log.exception("waker tick failed")
            await asyncio.sleep(5)

    def status(self, c: dict, run=None, waits=None) -> str:
        run = self.running() if run is None else run
        waits = self._waits() if waits is None else waits
        if c["id"] in run:
            return "working"
        if c["id"] in waits:
            return "sleeping"
        if c.get("waiting"):
            return "waiting"
        ms = c.get("messages") or []
        if ms and ms[-1].get("role") == "error":
            return "error"
        return "done"

    def start(self, chat_id: str, task_title: str | None = None, on_done=None) -> bool:
        if chat_id in self.running():
            return False
        old = self.pending.pop(chat_id, None)
        if old and on_done is None:
            # A paused scheduled run (waiting for the user or asleep) continues with its title and completion callback.
            task_title, on_done = task_title or old[0], old[1]
        elif old and old[1]:
            old[1]("superseded", "")
        if self.draining and not on_done:
            self._active(chat_id, task_title or "")  # resume() starts it on the new version
            return True
        self.asked.discard(chat_id)
        self.tasks[chat_id] = asyncio.get_running_loop().create_task(self._run(chat_id, task_title, on_done))
        self._active(chat_id, task_title or "")
        return True

    def _active(self, chat_id: str, title: str | None):
        """Chats that were running are kept in active.json so a server restart resumes them."""
        p = self.store.root / "active.json"
        with self.store.lock:
            try:
                d = json.loads(p.read_text("utf-8"))
            except Exception:
                d = {}
            if title is None:
                d.pop(chat_id, None)
            else:
                d[chat_id] = title
            p.write_text(json.dumps(d, ensure_ascii=False), "utf-8")

    def resume(self) -> list:
        """After a restart: closes messages left half-written and restarts the chats that were running."""
        def fix(c):
            c["messages"] = [m for m in c["messages"] if not (m["role"] == "assistant" and m.get("streaming") and not (m.get("content") or "").strip() and not m.get("toolCalls"))]
            for m in c["messages"]:
                if m.get("streaming"):
                    m["streaming"] = False
                    m["notice"] = ""
                m.pop("queued", None)
                if m["role"] == "tool" and m.get("toolStatus") == "RUNNING":
                    m.update(toolStatus="ERROR", content="Прервано перезапуском сервера. Если шаг нужен, повтори его.")
        for c in self.store.chats():
            if any(m.get("streaming") or m.get("queued") or (m["role"] == "tool" and m.get("toolStatus") == "RUNNING") for m in c.get("messages", [])):
                self.update(c["id"], fix, touch=False)
        try:
            d = json.loads((self.store.root / "active.json").read_text("utf-8"))
        except Exception:
            d = {}
        out = []
        for cid, title in d.items():
            c = self.store.chat(cid)
            self._active(cid, None)
            done = self.sched.resumed(cid) if title and self.sched else None
            if c and not c.get("parentId") and not c.get("workflowRun") and self.start(cid, title or None, done):
                out.append(cid)
        return out

    def drain(self, limit: float = 900):
        """SIGUSR1 from the deploy script: let every run finish its current step, keep them in active.json, then write
        `drained` so the service can restart on the new version and resume them; the panel stays up meanwhile."""
        if self.draining:
            return
        self.draining = True
        log.info("draining before an update")

        async def wait():
            end = time.time() + limit
            while self.running() and time.time() < end:
                await asyncio.sleep(0.5)
            (self.store.root / "drained").write_text(str(int(time.time())), "utf-8")
            log.info("drained, %d runs still busy", len(self.running()))
        asyncio.get_running_loop().create_task(wait())

    def stop(self, chat_id: str):
        t = self.tasks.get(chat_id)
        if t and not t.done():
            t.cancel()

    async def _group(self, chat_id, task_title) -> str:
        s = self.store.settings()
        c = self.store.chat(chat_id)
        group = members_of(s, c)
        if not group:
            return await self._loop(chat_id, task_title)
        last_user = next((m for m in reversed(c["messages"]) if m["role"] == "user"), {})
        queue = mentions(last_user.get("content", ""), group) or await self._route(s, c, group)
        final, turns = "", 0
        while queue and turns < int(s.get("groupTurns", 6)):
            sp = queue.pop(0)
            turns += 1
            final = await self._loop(chat_id, task_title, speaker=sp)
            if chat_id in self.asked:
                break
            group = members_of(self.store.settings(), self.store.chat(chat_id))
            queue += [m for m in mentions(final, group, sp) if m not in queue]
        return final

    def poll(self, chat_id: str, question: str, options: list, multi: bool) -> dict | None:
        if chat_id in self.running():
            return None
        m = msg("user", "📊 " + question + "".join(f"\n{i + 1}. {o}" for i, o in enumerate(options)), poll={"question": question, "options": options, "multi": multi, "votes": {}})
        if self.update(chat_id, lambda c: c["messages"].append(m)) is None:
            return None
        t = self.tasks[chat_id] = asyncio.get_running_loop().create_task(self._votes(chat_id, m["id"]))
        t.add_done_callback(lambda _: self.deliver(chat_id) and not self.shutting_down and self.start(chat_id))
        return m

    async def _votes(self, chat_id: str, mid: str):
        s = self.store.settings()
        c = self.store.chat(chat_id) or {}
        group = members_of(s, c) or [(MAIN, s.get("agentName") or "Мой агент", s.get("agentDescription") or "", None)]
        pm = next((m for m in c.get("messages", []) if m["id"] == mid), None)
        if not pm:
            return
        p = pm["poll"]
        recent = [m for m in c["messages"] if m["role"] in ("user", "assistant") and (m.get("content") or "").strip() and m["id"] != mid][-8:]
        tr = "\n".join(f"{m.get('author') or ('Пользователь' if m['role'] == 'user' else 'Агент')}: {m['content'][:800]}" for m in recent)
        ask = f"Вопрос: {p['question']}\n" + "\n".join(f"{i + 1}. {o}" for i, o in enumerate(p["options"]))

        async def vote(g):
            gid, name, role, prof = g
            ss = {**s, "model": (prof or {}).get("model", "").strip() or s["model"]}
            sysm = (f"Ты {name}. Твоя роль: {role}\nПользователь создал опрос в групповом чате. Проголосуй исходя из своей роли и опыта. "
                    + ("Можно выбрать несколько вариантов. " if p.get("multi") else "Выбери ровно один вариант. ")
                    + 'Ответь только JSON: {"choice": [номера вариантов с 1], "reason": "обоснование в 1-2 предложениях по-русски"}')
            try:
                r = await self._llm(ss, [{"role": "system", "content": sysm}, {"role": "user", "content": (f"Недавний разговор:\n{tr}\n\n" if tr else "") + ask}], [], None, effort="none", service=True)
                j = json.loads(re.search(r"\{.*\}", r["content"], re.S).group(0))
                ch = j.get("choice")
                ch = [int(x) - 1 for x in (ch if isinstance(ch, list) else [ch]) if str(x).strip().isdigit()]
                ch = [x for x in dict.fromkeys(ch) if 0 <= x < len(p["options"])][: None if p.get("multi") else 1]
                v = {"choice": ch, "reason": str(j.get("reason") or "")[:400], "author": name}
            except Exception as e:
                log.warning("poll vote failed", exc_info=True)
                v = {"choice": [], "reason": f"Не смог проголосовать: {e or type(e).__name__}", "author": name}

            def f(c):
                for m in c["messages"]:
                    if m["id"] == mid:
                        m["poll"].setdefault("votes", {})[gid] = v
            self.update(chat_id, f)
        await asyncio.gather(*(vote(g) for g in group))

    async def _route(self, s, c, group) -> list:
        if len(group) == 1:
            return [group[0][0]]
        recent = [m for m in c["messages"] if m["role"] in ("user", "assistant") and (m.get("content") or "").strip()][-6:]
        tr = "\n".join(f"{m.get('author') or ('Пользователь' if m['role'] == 'user' else 'Агент')}: {m['content'][:1500]}" for m in recent)
        roster = "\n".join(f"- {g[1]}: {(g[2] or '')[:300]}" for g in group)
        try:
            r = await self._llm(s, [{"role": "system", "content": ROUTER_SYSTEM}, {"role": "user", "content": f"Участники:\n{roster}\n\nРазговор:\n{tr}"}], [], None, effort="none", service=True)
            names = json.loads(re.search(r"\{.*\}", r["content"], re.S).group(0)).get("agents") or []
            ids = [g[0] for n in names for g in group if isinstance(n, str) and n.strip().casefold() == (g[1] or "").casefold()]
            if ids:
                return list(dict.fromkeys(ids))
        except Exception:
            log.warning("group routing failed", exc_info=True)
        return [group[0][0]]

    async def _run(self, chat_id, task_title, on_done):
        token=llm.OPS_CONTEXT.set(self.engines)
        try:
            return await self._run_inner(chat_id,task_title,on_done)
        finally:
            llm.OPS_CONTEXT.reset(token)

    async def _run_inner(self, chat_id, task_title, on_done):
        status, final = "ok", ""
        if on_done:
            self.callbacks.add(chat_id)  # the callback cannot survive a restart
        try:
            final = await (self._group(chat_id, task_title) if (self.store.chat(chat_id) or {}).get("members") else self._loop(chat_id, task_title))
        except Drained:
            status = "drained"
        except asyncio.CancelledError:
            if self.shutting_down:
                raise
            status = "stopped"
            self.update(chat_id, lambda c: [m.update(streaming=False, content=m.get("content") or "_(остановлено)_") for m in c["messages"] if m.get("streaming")])
        except Exception as e:
            if drained(e):  # raised inside a task group (MCP clients): still a drain, not a failure
                status = "drained"
            else:
                status, final = "error", root_error(e)
                log.exception("run failed")
                self.update(chat_id, lambda c: ([m.update(streaming=False) for m in c["messages"] if m.get("streaming")], c["messages"].append(msg("error", final))))
        finally:
            self.callbacks.discard(chat_id)
            if self.shutting_down or status == "drained":
                return status  # stays in active.json: resume() continues it after the restart
            self._active(chat_id, None)
            if self.deliver(chat_id) and status in ("ok", "paused"):
                # A message arrived after the last step: answer it in a fresh run right after this one ends.
                asyncio.get_running_loop().call_soon(self.start, chat_id)
            c = self.store.chat(chat_id) or {}
            paused = status == "ok" and bool(c.get("waiting") or c.get("sleep"))
            if c.get("waiting") and status == "ok":
                self.store.add_event("waiting", chat_id, (c.get("title") or "Mirage") + " — ждёт ответа", c["waiting"])
            elif not paused:
                self.store.add_event("finished" if status == "ok" else status, chat_id, task_title or c.get("title", "Mirage"), final or status)
            if paused:
                status = "paused"
                if on_done or task_title:
                    self.pending[chat_id] = (task_title, on_done)
            else:
                if on_done:
                    on_done(status, final)
                if c.get("workflowRun"):
                    try:
                        self.engines.workflow_finish(c,status,final)
                    except Exception:
                        log.exception("workflow completion bookkeeping failed")
            if status == "ok":
                asyncio.get_running_loop().create_task(self._reflect_quiet(chat_id))
        return status

    async def _reflect_quiet(self, chat_id):
        try:
            await self.reflect(chat_id)
        except Exception:
            log.warning("memory reflection failed", exc_info=True)
        try:
            await self.learn(chat_id)
        except Exception:
            log.warning("lessons failed", exc_info=True)

    async def learn(self, chat_id: str) -> bool:
        """After a finished multi-step task: 0–3 lessons go to lessons.md; relevant ones are shown in similar future tasks."""
        s, c = self.store.settings(), self.store.chat(chat_id)
        s = smart.apply_mode(s, c or {})
        if not s.get("lessons", True) or not s.get("autoMemory", True) or not c or c.get("parentId"):
            return False
        ms = c["messages"][int(c.get("lessonsAt") or 0):]
        if sum(m["role"] == "tool" for m in ms) < 5:
            return False
        self.update(chat_id, lambda x: x.update(lessonsAt=len(c["messages"])), touch=False)
        new = await smart.lessons(s, ms)
        if new:
            self.store.write_kb(LESSONS, smart.add_lessons(self.store.read_kb(LESSONS), new))
        return bool(new)

    async def reflect(self, chat_id: str) -> bool:
        """After a finished turn: lets the model add/remove long-term facts in memory.md."""
        s = self.store.settings()
        c = self.store.chat(chat_id)
        if not s.get("autoMemory", True) or not c or c.get("parentId") or c.get("social"):
            return False
        msgs, n = c["messages"], len(c["messages"])
        new = [m for m in msgs[int(c.get("memoryAt") or 0):] if m["role"] in ("user", "assistant") and (m.get("content") or "").strip()]
        if not any(m["role"] == "user" for m in new):
            return False
        transcript = "\n\n".join(f"[{m['role']}] {m['content'][:3000]}" for m in new)[-12000:]
        cur = self.store.read_kb("memory.md")
        r = await self._llm(s, [{"role": "system", "content": MEMORY_SYSTEM},
                                {"role": "user", "content": f"Текущая память:\n{cur[-8000:]}\n\nФрагмент разговора:\n{transcript}"}], [], None, effort="none", service=True)
        self.update(chat_id, lambda c: c.update(memoryAt=n), touch=False)
        t = r["content"]
        i, j = t.find("{"), t.rfind("}")
        try:
            ops = json.loads(t[i:j + 1]) if 0 <= i < j else {}
        except Exception:
            return False
        nxt = apply_memory(self.store.read_kb("memory.md"), ops)
        if nxt is None:
            return False
        self.store.write_kb("memory.md", nxt)
        return True

    async def _llm(self, s, messages, specs, on_delta, notice_cb=None, effort=None, service=False):
        """service: a side job (memory, compression, routing), never the user's task, even when thinking is off."""
        if service and inference.enabled(s):
            s = inference.route(s)
        try:
            return await self._llm_try(s, messages, specs, on_delta, notice_cb, effort, RETRY)
        except (httpx.TransportError, llm.LlmError) as e:
            fb = (s.get("fallbackModel") or "").strip()
            if not fb or getattr(e, "code", None) == 400:
                raise
            notice_cb and notice_cb(f"Основная модель недоступна, отвечает запасная: {fb}")
            if llm.SEP in fb:
                fs = {**s, "model": fb}  # another provider: llm.resolve picks its URL, key and proxy
            else:
                fs = {**s, "model": fb, "baseUrl": (s.get("fallbackBaseUrl") or "").strip() or s["baseUrl"], "apiKey": (s.get("fallbackApiKey") or "").strip() or s.get("apiKey", "")}
            return await self._llm_try(fs, messages, specs, on_delta, notice_cb, effort, RETRY[:2])

    def gate(self, s) -> asyncio.Semaphore:
        n = max(1, int(s.get("llmConcurrency") or 2))
        if self._gate is None or self._gate_n != n:
            self._gate, self._gate_n = asyncio.Semaphore(n), n
        return self._gate

    async def _llm_try(self, s, messages, specs, on_delta, notice_cb, effort, retry):
        for attempt in range(len(retry) + 1):
            try:
                gate = self.gate(s)
                if gate.locked() and notice_cb:
                    notice_cb("В очереди к модели: она занята другими чатами…")
                async with gate:
                    resolved = llm.resolve(s)
                    async with self.engines.provider_slot(resolved,count=False):
                        r = await llm.chat({**s, "_ops_resolved": False, "_ops_count": self.engines.provider_request, "_ops_guard": self.engines.data_guard, "_ops_no_proxy": self.engines.on("data_policy")}, messages, specs, on_delta, effort, s.get("temperature"))
                self.store.add_usage(s.get("model", ""), r.get("usage"), r.get("perf"), inference.endpoint(s))
                return r
            except (httpx.TransportError, llm.LlmError) as e:
                transient = isinstance(e, httpx.TransportError) or getattr(e, "code", None) in (408, 425, 429, 500, 502, 503, 504)
                if not transient or attempt >= len(retry):
                    raise
                notice_cb and notice_cb(f"Связь прервалась — переподключаюсь… ({attempt + 1}/{len(retry)})")
                await asyncio.sleep(retry[attempt])

    async def compress(self, chat_id: str, chars: int | None = None, reason: str = "manual", force: bool = False) -> bool:
        s = self.store.settings()
        if chars:
            s = {**s, "contextChars": chars}
        c = self.store.chat(chat_id)
        msgs = c["messages"]
        frm = max((i for i, m in enumerate(msgs) if m["role"] == "summary"), default=0)
        if s.get("pinTask") and frm == 0:
            # the original request stays in the active context verbatim: a compressed paraphrase loses exact numbers and constraints
            first_user = next((i for i, m in enumerate(msgs) if m["role"] == "user" and not m.get("system")), None)
            if first_user is not None:
                frm = first_user + 1
        target_tok = int(s.get("compressTailTok") or 0)
        keep = int(target_tok * CHARS_PER_TOKEN) if target_tok else int(s["contextChars"] * 0.3)
        cut = compress_cut(msgs, frm, keep)
        if cut is None:
            return False
        part = [m for m in msgs[frm:cut] if m["role"] in ("summary", "user", "assistant", "tool")]
        if not any(m["role"] != "summary" for m in part):
            return False
        if not force and chars and sum(len(m.get("content") or "") + len(m.get("stateNote") or "") for m in part) < s["contextChars"] * 0.2:
            return False  # a summary would be about as long as what it replaces
        last_user = next((m for m in reversed(msgs) if m["role"] == "user"), None)
        carry = msgs.index(last_user) < cut if last_user else False
        rs = inference.route(s) if inference.enabled(s) else s  # the summarising model may have a smaller window
        if self.engines.on("data_policy"):
            self.engines.data_guard(llm.resolve(rs))  # the metadata request carries the key: same rule as the chat call
            rs = {**rs, "_ops_no_proxy": True}
        comp_t0 = time.time()
        nseg = 1
        win = await llm.model_ctx(rs)
        cap = fit_context(max(s["contextChars"] * 2, 20000), win)
        rendered = [f"[{m['role']}{(' ' + m.get('toolName', '')) if m['role'] == 'tool' else ''}] {m.get('content', '')[:4000]}" for m in part]
        seg_tok = int(s.get("compressSegTok") or 0)
        over = sum(len(x) + 2 for x in rendered)
        auto_cap = max(4000, int(cap * 0.65))  # the rest of the window is for the instruction and the answer
        want = int(seg_tok * CHARS_PER_TOKEN)
        # an oversized compressSegTok must not abort the run: it is clamped to the probed compressor window
        seg_cap = (min(want, auto_cap) if win else want) if want else auto_cap
        one_pass = (over <= (seg_cap if seg_tok else cap))
        if one_pass:
            r = await self._llm(s, [{"role": "system", "content": COMPRESS_SYSTEM}, {"role": "user", "content": "Сожми эту историю диалога в конспект:\n\n" + "\n\n".join(rendered)}], [], None, effort="none", service=True)
        else:
            # The transcript outgrows the compressor's window (e.g. a 22k-token compression point with a 16k compressor):
            # cutting it to size would silently drop the oldest messages from the summary. Instead the history is condensed
            # segment by segment — every message enters exactly one segment — and the partial summaries are merged in a final pass.
            segments, cur, size = [], [], 0
            for x in rendered:
                if cur and size + len(x) + 2 > seg_cap:
                    segments.append(cur)
                    cur, size = [], 0
                cur.append(x)
                size += len(x) + 2
            if cur:
                segments.append(cur)
            nseg = len(segments)
            partials = []
            for seg in segments:
                pr = await self._llm(s, [{"role": "system", "content": COMPRESS_SYSTEM}, {"role": "user", "content": "Сожми эту часть истории диалога в конспект:\n\n" + "\n\n".join(seg)}], [], None, effort="none", service=True)
                partials.append(pr["content"].strip())
            merge_cap = int(cap * 0.7) if win else 10**9
            while len(partials) > 1:
                # merge in batches small enough for the compressor's window; a long history iterates down to one summary
                batches, cur_b, bs = [], [], 0
                for p in partials:
                    if cur_b and bs + len(p) + 40 > merge_cap:
                        batches.append(cur_b)
                        cur_b, bs = [], 0
                    cur_b.append(p)
                    bs += len(p) + 40
                if cur_b:
                    batches.append(cur_b)
                if len(batches) == 1 and len(batches[0]) == len(partials) and bs <= merge_cap:
                    joined = "\n\n".join(f"[часть {i + 1} из {len(partials)}] {p}" for i, p in enumerate(partials))
                    r = await self._llm(s, [{"role": "system", "content": COMPRESS_SYSTEM}, {"role": "user", "content": "Объедини эти конспекты частей одного диалога в единый конспект, ничего не теряя:\n\n" + joined}], [], None, effort="none", service=True)
                    partials = [r["content"].strip()]
                    break
                nxt = []
                merged_any = False
                for b in batches:
                    if len(b) == 1:
                        nxt.append(b[0])
                        continue
                    joined = "\n\n".join(f"[часть {i + 1} из {len(b)}] {p}" for i, p in enumerate(b))
                    mr = await self._llm(s, [{"role": "system", "content": COMPRESS_SYSTEM}, {"role": "user", "content": "Объедини эти конспекты частей одного диалога в единый конспект, ничего не теряя:\n\n" + joined}], [], None, effort="none", service=True)
                    nxt.append(mr["content"].strip())
                    merged_any = True
                if not merged_any:
                    break  # every partial alone already exceeds the window: joining verbatim beats hanging the loop forever
                partials = nxt
            body = "\n\n".join(partials) if len(partials) > 1 else partials[0]
            if len(body) > seg_cap:
                # an oversized summary would overflow every later chat prompt and kill the chat: keep the recent end
                body = "[старшая часть конспекта усечена — не вместилась в окно]\n\n" + body[-seg_cap:]
            r = {"content": body}
        text = (r["content"].strip() + (f"\n\n**Текущий запрос пользователя (дословно):** {last_user['content']}" if carry else "")
                + f"\n\n_Полная история до сжатия сохранена: chat_read(chat_id=\"{chat_id}\")._")
        sm = msg("summary", text, notice=f"Сжато сообщений: {len(part)}")
        gone = smart.used_tools(part)
        before_chars = sum(len(m.get("content", "")) + len(m.get("stateNote") or "") for m in part)
        # key-fact preservation, measurable part: significant numbers (3+ digits) from the compressed messages
        norm = lambda t: re.sub(r"\s", "", t)
        nums = {norm(n) for m in part for n in re.findall(r"\d[\d\s]*[.,]?\d+", m.get("content") or "") if len(norm(n)) >= 3}
        ntext = norm(text)
        kept = sum(1 for n in nums if n in ntext)
        stat = {"at": int(time.time()), "reason": reason, "msgs": len(part), "charsBefore": before_chars,
                "summaryChars": len(text), "ms": int((time.time() - comp_t0) * 1000), "segments": nseg,
                "nums": len(nums), "numsKept": kept}
        def done(c):
            c["messages"].insert(cut, sm)
            if s.get("pinTask"):
                orig = next((m for m in c["messages"][:cut] if m["role"] == "user" and not m.get("system") and not m.get("pinnedCopy")), None)
                if orig is not None and not any(m.get("pinnedCopy") for m in c["messages"][cut:]):
                    # history() replays only what follows the summary: the original request would drop out of the
                    # model's context, so a verbatim copy goes right after the summary (the original stays for the record)
                    pin = dict(orig)
                    pin.update(id=orig["id"] + "-pin", pinnedCopy=True, midRun=False)
                    pin["content"] = "[Исходное задание — дословно, всегда актуально]\n" + (orig.get("content") or "")
                    c["messages"].insert(cut + 1, pin)
            c.update(usedTools=sorted(gone | set(c.get("usedTools") or [])), compressions=(c.get("compressions") or [])[-99:] + [stat], lastIn=0)
            u = c.setdefault("usage", {"in": 0, "out": 0, "calls": 0})
            u.setdefault("compress", {})[reason] = u.get("compress", {}).get(reason, 0) + 1
        self.update(chat_id, done)
        if chat_id in self.prefix_keep:
            self.prefix_keep[chat_id]["rules_for"] = None  # the note that carried the project's rules and lessons was compressed away
        return True

    async def subagent(self, task: str, title: str, parent: str | None = None, call_id: str | None = None, agent_name: str | None = None,
                       repo: str = "", outcome: dict | None = None, root: str = "") -> str:
        """Runs a subtask in its own chat (shown inside the parent chat) and returns its final reply.
        repo: the sub-agent works in its own git worktree of that repo, on branch mevin/…, and its changes are committed there."""
        if not task.strip():
            raise ValueError("Не указан параметр 'task'")
        if repo.strip():
            from . import workspace
            w = await workspace.create(self.store, repo.strip(), title or task.strip().splitlines()[0][:40])
            wrel, name = workspace.rel_of(self.store, w["path"]), title or task.strip().splitlines()[0][:40]
            task = (f"[Твой workspace — отдельный git worktree репозитория {workspace.rel_of(self.store, w['root'])} на ветке {w['branch']}: "
                    "пути workspace/… и команды работают в нём, другие папки сервера тебе недоступны. "
                    "Коммитить не нужно: изменения закоммитятся автоматически, если задача выполнена.]\n\n" + task)
            out: dict = {}
            try:
                res = await self.subagent(task, title, parent, call_id, agent_name, outcome=out, root=str(w["path"]))
            finally:
                if out.get("chat"):
                    shutil.rmtree(self.store.root / "vm-layers" / out["chat"], ignore_errors=True)
            if not out.get("ok"):
                return (f"{res}\n\n[Workspace] Субагент не выполнил задачу ({out.get('why') or 'ошибка или остановка'}), поэтому изменения в {wrel} (ветка {w['branch']}) не закоммичены. "
                        f"Посмотри их или удали: workspace_drop(repo=\"{workspace.rel_of(self.store, w['root'])}\", branch=\"{w['branch']}\").")
            return f"{res}\n\n{await workspace.finish(self.store, w, name)}"
        s = self.store.settings()
        prof = find_agent(s, agent_name) if agent_name else None
        if agent_name and not prof:
            return f"Агент «{agent_name}» не найден. Есть: " + (", ".join(a.get("name", "") for a in s.get("agents") or []) or "нет агентов")
        title = title or task.strip().splitlines()[0][:40]
        child = self.store.create_chat(title)
        cid = child["id"]
        self.update(cid, lambda c: (c.update(parentId=parent, parentCallId=call_id, agentId=prof["id"] if prof else None, **({"workspaceRoot": root} if root else {})), c["messages"].append(msg("user", SUB_PREFIX + task))))
        if outcome is not None:
            outcome["chat"] = cid
        t = asyncio.get_running_loop().create_task(self._loop(cid, None, depth=1))
        self.tasks[cid] = t
        try:
            await asyncio.wait({t})
        except asyncio.CancelledError:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            self._interrupted(cid)
            raise
        if t.cancelled():
            self._interrupted(cid)
            return f"Пользователь остановил субагента «{title}»."
        if t.exception():
            err = root_error(t.exception())
            self.update(cid, lambda c: ([m.update(streaming=False) for m in c["messages"] if m.get("streaming")], c["messages"].append(msg("error", err))))
            return f"Субагент «{title}» завершился с ошибкой: {err}"
        res = t.result() or "Субагент не дал текстового итога."
        if outcome is not None:
            outcome["ok"], outcome["why"] = sub_done(self.store.chat(cid) or {}, t.result())
        return smart.clip(res, 3000) + (f"\n[полный отчёт: chat_read(chat_id=\"{cid}\")]" if len(res) > 3000 else "")

    def deliver(self, chat_id: str) -> bool:
        """Hands queued user messages to the model: moved after the finished step so tool results stay right after their call."""
        got = []

        def f(c):
            q = [m for m in c["messages"] if m.get("queued")]
            if q:
                c["messages"] = [m for m in c["messages"] if not m.get("queued")] + [{**{k: v for k, v in m.items() if k != "queued"}, "midRun": True} for m in q]
                got.extend(q)
        self.update(chat_id, f)
        return bool(got)

    async def _plan_first(self, chat_id: str, s: dict):
        """With plannerModel set, a bigger model writes the plan for a new multi-step task; the main model executes it."""
        c = self.store.chat(chat_id) or {}
        task = smart.task_of(c.get("messages", [])[-3:])
        if c.get("plan") or len(task) < 150:
            return
        d = await smart.plan_with(s, task)
        if d:
            self.update(chat_id, lambda x: x.update(plan=[{"title": t, "status": "pending"} for t in d["steps"]], planTips=d["tips"]))

    def _policy_gate(self, chat_id, prof, bot_id, jail, name, args):
        """Maximum level: the policy engine decides. None = run as is, dict = run with these args, str = the reply instead of running."""
        if not maximum(self.store):
            return None
        from . import policy
        from .vm import vm_ready
        ctx = policy.Ctx(chat_id, prof["id"] if prof else None, bot_id, jail, vm_ready(self.store))
        d = self.policy.check(name, args, ctx)
        if d.effect == policy.DENY:
            return "Отказано политикой безопасности: " + d.reason
        if d.effect == policy.ASK:
            if (self.store.chat(chat_id) or {}).get("parentId"):
                # A sub-agent cannot pause for the user: its parent waits for its result (and a worktree is committed only then).
                return (f"Отказано политикой безопасности: «{d.reason}» требует подтверждения пользователя, а субагент его ждать не может. "
                        "Не делай этого; в итоге напиши главному агенту, что нужно сделать и с какими аргументами.")
            shown = json.dumps(args, ensure_ascii=False, indent=1)  # in full: the approval runs exactly these arguments
            it = bots.add(self.store, bot_id, chat_id, "permission", f"Разрешить агенту: {d.reason}", f"`{name}`\n```json\n{self.redact(shown)}\n```",
                          ["Разрешить", "Отклонить"], "", action={"type": "policy", "key": self.policy.key(ctx, name), "tool": name, "args": args})
            self.block(chat_id, f"Подтверждение в «Нужно вам»: {d.reason}")
            return (f"Максимальный уровень безопасности: «{d.reason}» требует подтверждения пользователя (id {it['id']} в «Нужно вам»). "
                    f"Заверши ход. Когда он разрешит, придёт сообщение; тогда вызови {name} ещё раз: выполнится ровно то, что он одобрил. "
                    "Не обходи подтверждение другими инструментами.")
        return d.args or None

    def _interrupted(self, cid):
        self.update(cid, lambda c: [m.update(streaming=False, content=m.get("content") or "_(остановлено)_") for m in c["messages"] if m.get("streaming")])

    async def _loop(self, chat_id, task_title, depth=0, speaker=None) -> str:
        s = self.store.settings()
        group = members_of(s, self.store.chat(chat_id) or {}) if speaker else None
        selected = speaker if speaker else (self.store.chat(chat_id) or {}).get("agentId")
        prof = agent_of(s, selected)
        if (self.engines.on("permissions") or (self.store.chat(chat_id) or {}).get("workflowRun")) and selected not in (None, "", MAIN) and not prof:
            raise PermissionError("Unknown agent profile; refusing to fall back to main")
        tag = {"agentId": speaker, "author": next((g[1] for g in group if g[0] == speaker), "")} if speaker else {}
        if prof and (prof.get("model") or "").strip():
            s = {**s, "model": prof["model"].strip()}
        if not speaker and ((self.store.chat(chat_id) or {}).get("model") or "").strip():
            s = {**s, "model": self.store.chat(chat_id)["model"].strip()}
        mchat = (self.store.chat(chat_id) or {}) if not speaker else {}
        s = smart.apply_mode(s, mchat)
        if self.engines.on("data_policy"):
            self.engines.data_guard(llm.resolve(s))
            s = {**s, "_ops_no_proxy": True}
        s = {**s, "contextChars": context_budget(s, await llm.model_ctx(s), mchat.get("mode") or s.get("defaultMode") or "")}
        jroot = (self.store.chat(chat_id) or {}).get("workspaceRoot")
        st = Jail(self.store, jroot, self.store.root / "vm-layers" / chat_id) if jroot else self.store  # a sub-agent in a worktree sees only that folder
        async with AsyncExitStack() as stack:
            vault = bots.ScopedVault(self.vault, prof.get("secrets"), prof.get("name") or prof["id"]) if prof and prof.get("bot") else self.vault
            from .tools import strict
            if vault is self.vault and strict(self.store):  # enhanced level: a secret given to a bot is that bot's only
                owned = {str(x).casefold() for b in bots.bots(s) for x in (b.get("secrets") or [])}
                vault = bots.ScopedVault(self.vault, [e["name"] for e in self.vault.list() if e["name"].casefold() not in owned and (e.get("id") or "").casefold() not in owned])
            bot_id = prof.get("id") if prof and prof.get("bot") else None

            async def ask_exec(kind, target, command, cwd, label="", **extra):
                name = label or target
                title = {"pc": f"Команда на компьютере «{name}»", "host": "Команда на сервере Mevin вне VM", "ssh": f"Команда на сервере «{name}» по SSH"}[kind]
                it = bots.add(self.store, bot_id, chat_id, "permission", title, f"```\n{command}\n```" + (f"\nПапка: {cwd}" if cwd else ""),
                              ["Выполнить", "Отклонить"], "", action={"type": kind + "_exec", "machine": target, "command": command, "cwd": cwd, **extra})
                why = {"pc": "может удалить или перезапустить что-то на реальной машине", "host": "выполняется вне VM, с доступом к данным Mevin",
                       "ssh": "может удалить или перезапустить что-то на удалённом сервере"}[kind]
                return (f"Команда {why}, поэтому отправлена пользователю на подтверждение (id {it['id']} в «Нужно вам»). "
                        "Результат придёт сообщением в этот чат после его решения. Не повторяй команду и не обходи подтверждение.")
            tools = build_tools(st, vault, ask_exec)
            tools += images.image_tools(st, self.remote if s.get("sshTool", True) and not jroot else None)
            if prof:
                tools.append(agent_memory_tool(self.store, prof["id"]))
            mtools, mnames = await mcp_tools.load(stack, bots.scoped_mcp(self.store.mcp(), prof))
            tools += mtools
            if s.get("browserTool", True):
                tools += browser_tools(self.browser, chat_id, vault)
            if s.get("sshTool", True) and not jroot:
                from . import infra
                on = s.get("infraSection", True)

                def server(name, prof=prof):
                    h = infra.find(self.store.settings(), name) if on else None
                    return infra.ssh_entry(self.vault, h, self.store.settings()) if h and not h.get("local") and infra.allowed(infra.live(self.store, prof), h) else None
                tools += vault_tools(vault, self.store, ask_exec, server)
                if on:
                    tools += infra.infra_tools(self.infra, self.store, prof)
                from .remote import remote_tools
                from .remote import pcs
                tools += remote_tools(self.remote, self.redact, lambda: pcs(self.store), lambda m, c, cwd: ask_exec("pc", m, c, cwd))
            from .code import code_tools
            ct = code_tools(st, self.remote if s.get("sshTool", True) else None, shell=s.get("shellTool", True))  # jailed: PC builds/tests only
            tools += ct
            if s.get("shellTool", True) and not jroot:
                from .workspace import workspace_tools
                tools += workspace_tools(self.store, next((t for t in ct if t.name == "run_checks"), None))
            if s.get("subagents") and depth == 0:
                tools.append(Delegate(self))
            if depth == 0:
                tools.append(AskUser())
                tools += bots.bot_tools(self.store, self.sched, prof, chat_id)
                tools += socials.social_tools(self.socials, prof)
            if s.get("sessionTools", True):
                tools += session_tools(self, chat_id, depth, shell=s.get("shellTool", True) and not jroot, vault=vault, confirm=ask_exec)
            if self.sched and s.get("scheduleTool", True) and depth == 0:
                tools += task_tools(self.sched, s.get("agents") or [], prof, chat_id, approve=self.engines.on("workflows"))
            profile_id = prof["id"] if prof else None
            if not jroot:
                tools += self.engines.task_tools(profile_id, chat_id)
                tools += self.engines.memory_tools(profile_id)
            tools += self.engines.artifact_tools(profile_id,chat_id,st.workspace)
            self.engines.catalog(chat_id, profile_id, tools)
            tools = socials.guard_tools(self.store, chat_id, [t for t in tools if self.engines.permission(profile_id, t.name)])
            scheduled = self.sched.note(chat_id) if self.sched and depth == 0 and any(t.name == "schedule_task" for t in tools) else ""
            pinned: set = {"schedule_task"} if scheduled else set()  # tools found with tool_search: their schemas are sent from the next step on
            if s.get("toolSelect", True) and len(tools) > 14 + len(smart.CORE):
                async def tool_search(a, pool=list(tools)):
                    hit, text = smart.find_tools(pool, a.get("query") or "", a.get("names") or [])
                    pinned.update(t.name for t in hit)
                    return text
                tools.append(make_tool("tool_search", "Найти инструмент из «Других инструментов» и узнать его описание и параметры: query — что нужно сделать, "
                                       "names — точные имена. Найденные инструменты со следующего шага доступны полностью.",
                                       {"query": P("string", "Что нужно сделать (ключевые слова)"), "names": {"type": "array", "items": {"type": "string"}, "description": "Точные имена инструментов"}},
                                       [], tool_search))
            by = {t.name: t for t in tools}
            specs = [t.spec() for t in tools]
            last, guard, critic_rounds, nudges, ctx_retry, empty_retries = "", smart.LoopGuard(), 0, 0, False, 0
            # nudges/empty/cut-off retries count failures in a row and reset after a successful tool call;
            # recoveries is the budget for the whole run, so a model that keeps stalling still stops.
            recoveries, cut_retries, unverified, plan_nudges = 0, 0, False, 0
            last_in = int((self.store.chat(chat_id) or {}).get("lastIn") or 0)  # prompt tokens of the last step as the model server counted them, kept across turns: a one-step turn never re-checks compression otherwise
            focus = smart.task_of((self.store.chat(chat_id) or {}).get("messages", []))
            sp, sel, rest, stage, sp_project = None, None, [], None, None
            # the prompt's inputs: a saved setting, persona or rule rebuilds the system prompt on the next run
            pkey = (s.get("model"), sorted(by), date.today().isoformat(), hashlib.md5(json.dumps(
                [self.store.settings(), self.store.read_kb("persona.md"), self.store.read_kb("rules.md")],
                ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest())
            kept = self.prefix_keep.get(chat_id) if llm.has_cap(s, "prefix") and not speaker else None
            sp_base = None  # the project the system prompt was built for
            rules_for = None  # "prefix" models: the project whose rules (and the task's lessons) the notes already carry
            if kept and kept["key"] == pkey:
                # A new run in the same chat (an answer, a system hint) keeps the prompt start the model server has cached.
                sp, stage, sp_project, sp_base = kept["sp"], kept["stage"], kept["project"], kept.get("base", kept["project"])
                rules_for = kept.get("rules_for")
                sel = None if kept["sel"] is None else [by[n] for n in kept["sel"]]
                rest = [by[n] for n in kept["rest"] if n in by]
            run_start = len((self.store.chat(chat_id) or {}).get("messages", []))
            ms0 = (self.store.chat(chat_id) or {}).get("messages", [])
            goal = next((m.get("content") or "" for m in reversed(ms0) if m["role"] == "user" and not m.get("system")), "")
            if goal and ms0 and ms0[-1]["role"] == "user" and not ms0[-1].get("system"):
                # A new request (a scheduled repeat too) starts a fresh task state; a run resumed after a restart or a wake-up keeps it,
                # and an answer to the agent's question is added to the current goal instead of replacing it.
                def set_goal(c):
                    t = c.get("task") or {}
                    if ms0[-1].get("answer") and t.get("goal"):
                        c["task"] = {**t, "updates": ((t.get("updates") or []) + [goal[:500]])[-3:]}
                    else:
                        c["task"] = {"goal": goal[:1500], "request": goal[:6000], "since": ms0[-1]["id"],
                                     **{k: t[k] for k in ("where", "project") if t.get(k)}}  # the project stays where it was
                    from .remote import pcs
                    names = list(pcs(self.store))  # the latest answer that names a PC wins over the request
                    for text in [*reversed(c["task"].get("updates") or []), c["task"].get("goal", "")]:
                        if m := smart.task_machine(text, names):
                            c["task"]["machine"] = m
                            break
                self.update(chat_id, set_goal, touch=False)
            top = depth == 0 and not speaker
            if top and (s.get("plannerModel") or "").strip():
                await self._plan_first(chat_id, s)
            deadline = time.time() + 60 * float(s.get("maxRunMinutes") or 0) if s.get("maxRunMinutes") else None
            if inference.enabled(s) and not llm.has_cap(s, "prefix"):  # with a prompt cache only the new tail is read, whatever the history size
                s = {**s, "contextChars": inference.context_chars(s, self.store.usage())}
            for _ in range(int(s.get("maxSteps", 30)) if not task_title else max(int(s.get("maxSteps", 30)), 60)):
                if self.draining and depth == 0 and chat_id not in self.callbacks:
                    raise Drained()  # between steps: nothing half-done is lost
                if deadline and time.time() > deadline:
                    raise RunLimit(f"Достигнут лимит времени запуска ({s.get('maxRunMinutes')} мин). Напишите «продолжай».")
                if self.deliver(chat_id):
                    guard = smart.LoopGuard()  # a new user instruction may legitimately ask to undo an edit
                c = self.store.chat(chat_id)
                compressed = False
                win = llm.known_ctx(s)
                # A small window also needs room for the answer: a file the model writes in a tool call is cut at the window's end.
                reserve = int(s.get("answerReserveTok") or 0) or min(6144, win // 6)
                tight = bool(win and last_in and last_in + reserve > win and context_size(c["messages"]) > s["contextChars"] * 0.4)
                # Token-exact triggers (in real prompt tokens as the model server counted them) override nothing but add to the
                # char-ratio budget: compressStartTok is the soft point, compressForceTok compresses even a small history.
                start_tok, force_tok = int(s.get("compressStartTok") or 0), int(s.get("compressForceTok") or 0)
                if s.get("adaptiveCompress"):
                    # thresholds count the conversation, not the fixed scaffolding: otherwise a big system prompt
                    # fires compression on a tiny history, where it only loses data and saves almost no window
                    hist_tok = folded_context_size(c["messages"]) / CHARS_PER_TOKEN
                    tok_hit = "force" if force_tok and hist_tok >= force_tok else "start" if start_tok and hist_tok >= start_tok else ""
                else:
                    tok_hit = "force" if force_tok and last_in >= force_tok else "start" if start_tok and last_in >= start_tok else ""
                over_budget = context_size(c["messages"]) > s["contextChars"] * 0.85
                if s.get("autoCompress", True) and (over_budget or tight or tok_hit):
                    reason = "tokens_" + tok_hit if tok_hit else "budget" if over_budget else "answer_room"
                    compressed = await self.compress(chat_id, s["contextChars"], reason, force=tok_hit == "force")
                    last_in = 0
                    self.update(chat_id, lambda c: c.update(lastIn=0), touch=False)
                    c = self.store.chat(chat_id)
                # The system prompt and tool list stay byte-identical between steps (the model server reuses its prompt cache);
                # they are rebuilt only after compression or when the plan moves to another step. Volatile state goes to the tail.
                project = jroot or (c.get("task") or {}).get("project") or ""
                notes = llm.has_cap(s, "prefix") and not speaker
                late_rules = ""
                if sp is None or (compressed and not notes) or (project != sp_project and not notes):
                    # A "prefix" model gets one system prompt in every chat (the model server reuses it across chats): what depends on the
                    # task (the matching lessons, the project's rules) goes into the note instead.
                    sp = system_prompt(self.store, set(by), mnames, task_title, prof, group, speaker, focus="" if notes else focus or smart.recent_text(c["messages"]))
                    if scheduled:
                        sp += "\n\n## Расписание и доставка\n" + scheduled
                    if MESSAGE in by:
                        sp += V2_PROMPT
                    sp_project = sp_base = project
                    pr = None if notes else smart.project_rules(Path(jroot) if jroot else self.store.workspace / project if project else None)
                    if pr:
                        sp += f"\n\n## Правила проекта {'(твой worktree)' if jroot else 'workspace/' + project} (из его AGENTS.md / CLAUDE.md — соблюдай их)\n{pr}"
                if notes and (rules_for is None or rules_for != project or compressed):
                    old = (f"Работа перешла из workspace/{rules_for} в workspace/{project or '…'}: правила workspace/{rules_for} больше не действуют."
                           if rules_for and rules_for != project else "")
                    pr = smart.project_rules(Path(jroot) if jroot else self.store.workspace / project if project else None)
                    les = smart.relevant(self.store.read_kb(LESSONS).strip(), focus, 2500) if focus and (rules_for is None or compressed) else ""
                    late_rules = "\n".join(x for x in (
                        old, f"Правила проекта {'(твой worktree)' if jroot else 'workspace/' + project} (из его AGENTS.md / CLAUDE.md — соблюдай их):\n{pr}" if pr else "",
                        f"Уроки прошлых задач (lessons.md — учитывай их):\n{les}" if les.count("\n") > 0 else "") if x)
                    rules_for = project
                if s.get("toolSelect", True):
                    # A "prefix" model rereads the whole prompt whenever the tool list changes: there the selection is made once
                    # and only grows by the tools the model calls or finds.
                    cur = next((x.get("title") for x in c.get("plan") or [] if x.get("status") == "in_progress"), None)
                    if sel is None or (cur != stage and not notes):
                        stage = cur
                        ptools = s["prefixTools"] if "prefixTools" in s else (list(smart.SLIM_PREFIX_TOOLS) if s.get("slimPrefixTools") else None)
                        fresh, rest = (smart.stable_tools(tools, ptools) if notes else
                                       smart.select_tools(tools, c["messages"], c.get("plan"), earlier=c.get("usedTools") or ()))
                        sel = [t for t in sel or [] if t in fresh] + [t for t in fresh if t not in (sel or [])]
                    used = smart.used_tools(c["messages"], c.get("usedTools"))
                    sel += [t for t in tools if (t.name in used or t.name in pinned) and t not in sel]  # a tool the model already called or found keeps its schema
                    specs = [t.spec() for t in sel]
                    rest = rest if notes else [t for t in rest if t not in sel]
                if notes:
                    self.prefix_keep[chat_id] = {"key": pkey, "sp": sp, "stage": stage, "project": sp_project, "base": sp_base, "rules_for": rules_for,
                                                 "sel": None if sel is None else [t.name for t in sel], "rest": [t.name for t in rest]}
                full = sp + ("\n\n## Другие инструменты\nИх описание и параметры здесь не показаны: узнай через tool_search (names=[…] или query=…), потом вызывай. Имена: " + ", ".join(t.name for t in rest) if rest else "")
                if not llm.has_vision(s) and (s.get("visionModel") or "").strip():
                    for um in [m for m in c["messages"] if m["role"] == "user" and m.get("images") and "imageText" not in m][-images.KEEP_SHOWN:]:
                        try:
                            d = await images.describe(s, self.store.root, um["images"], um.get("content") or "")
                        except Exception as e:
                            d = f"(модель для изображений не ответила: {root_error(e)})"
                        if d:
                            d = self.redact(d) if maximum(self.store) else d
                            self.set_msg(chat_id, um["id"], imageText=d)
                            um["imageText"] = d
                hist = history(group_view(c["messages"], speaker) if speaker else c["messages"], s["contextChars"], llm.has_vision(s), self.store.root, notes)
                step_s, extra = s, ""
                pm = (s.get("plannerModel") or "").strip()
                eff = {"off": "none"}.get(s.get("reasoningEffort"), s.get("reasoningEffort"))
                par = inference.plan(c["messages"], s) if inference.enabled(s) and eff in (None, "auto") else None
                em = ((s.get("escalateModel") or "").strip() or pm) if par and par["escalate"] else pm
                if guard.escalate() and pm and pm != s["model"]:
                    step_s, extra = {**s, "model": pm}, f"Этот шаг выполняет более сильная модель ({pm}), потому что работа застопорилась: разберись в причине и наметь правильный путь."
                elif par and par["escalate"] and em and em != s["model"]:
                    step_s, extra = {**s, "model": em}, f"Этот шаг выполняет более сильная модель ({em}): ошибка повторяется, хотя размышления уже на пределе бюджета. Разберись в причине и наметь другой путь."
                lastm = next((m for m in reversed(c["messages"]) if m["role"] in ("user", "tool")), None)
                if top and lastm and lastm["role"] == "user" and s.get("skillHints", True):
                    hint = smart.skill_hints(self.store.skills(), c["messages"])
                    extra = (extra + "\n" + hint).strip() if hint else extra
                if s.get("situationHints", True):
                    extra = "\n".join([extra, *smart.situation(c["messages"], c.get("plan"), MESSAGE in by)]).strip()
                if late_rules:
                    extra = (extra + "\n" + late_rules).strip()
                sa = max((i for i, m in enumerate(c["messages"]) if m["role"] in ("summary", "user")), default=0)
                brief = notes and any(m.get("stateNote") for m in c["messages"][sa:])  # a full note once per request
                note = smart.state_note(c.get("plan"), c.get("planTips") or "", context_size(c["messages"]), s["contextChars"], extra, c.get("task"), brief)
                keep = notes and lastm and hist and hist[-1]["role"] == lastm["role"] and not hist[-1].get("_img")
                if not note or (keep and lastm.get("stateNote")):
                    pass  # "prefix" models: the note already in the history stays as it was, so the prompt only grows
                elif keep:
                    # A server that reuses only a prompt it saw whole (Inkling on Strata) keeps each step's note in the history.
                    lid = lastm["id"]
                    self.update(chat_id, lambda c: [x.__setitem__("stateNote", note) for x in c["messages"] if x["id"] == lid], touch=False)
                    hc = hist[-1].get("content") or ""
                    hist[-1] = {**hist[-1], "content": hc + [{"type": "text", "text": note}] if isinstance(hc, list) else hc + "\n\n" + note}
                elif hist and hist[-1]["role"] in ("user", "tool"):
                    hc = hist[-1].get("content") or ""
                    hist[-1] = {**hist[-1], "content": hc + [{"type": "text", "text": note}] if isinstance(hc, list) else hc + "\n\n" + note}
                else:
                    hist.append({"role": "user", "content": note})
                messages = [{"role": "system", "content": full}] + hist
                self.prompt_seen[chat_id], change = prompt_change(self.prompt_seen.get(chat_id), specs, messages, compressed)
                a = msg("assistant", streaming=True, reasoning="", toolCalls=[], **tag, **({"escalated": step_s["model"]} if step_s is not s else {}))
                self.update(chat_id, lambda c: c["messages"].append(a))
                buf, rbuf, last_push, last_touch = [], [], [0.0], [0.0]

                def on_delta(ct, rs):
                    buf.append(ct); rbuf.append(rs)
                    if time.time() - last_push[0] > 0.3:
                        last_push[0] = time.time()
                        # Bumping the sync revision every couple of seconds lets phones see the text as it streams.
                        touch = time.time() - last_touch[0] > 2
                        if touch:
                            last_touch[0] = time.time()
                        self.set_msg(chat_id, a["id"], touch=touch, content="".join(buf), reasoning="".join(rbuf), notice="")
                if par:
                    par = inference.timed(par, step_s, self.store.usage(), s)
                    eff, budget = par["effort"], par["budget"]
                    # A prefix model keeps one effort and lets the server end thinking at the budget: a new effort or a
                    # thinking-time retry would change the prompt start and re-read the whole conversation.
                    pin = notes and (s.get("thinkBudgetParam") or "reasoning_budget_tokens") != "none"
                    step_s = {**step_s, "_thinkBudget": budget, "_thinkSec": None if pin else par["hardSec"]}
                    self.set_msg(chat_id, a["id"], effort=eff, thinkBudget=budget, thinkWhy=par["reason"])
                try:
                    call_llm = self._llm(step_s, messages, specs, on_delta, lambda n: self.set_msg(chat_id, a["id"], notice=n), None if eff in (None, "auto") or (par and pin) else eff)
                    try:
                        r = await (asyncio.wait_for(call_llm, max(1.0, deadline - time.time())) if deadline else call_llm)
                    except asyncio.TimeoutError:
                        raise RunLimit(f"Достигнут лимит времени запуска ({s.get('maxRunMinutes')} мин). Напишите «продолжай».")
                except llm.LlmError as e:
                    if not overflow(e) or ctx_retry:
                        raise
                    # The model server refused a prompt that does not fit its window: shrink the history and retry the step once.
                    ctx_retry = True
                    s = {**s, "contextChars": max(12000, s["contextChars"] * 2 // 3)}
                    self.update(chat_id, lambda c: c["messages"].remove(next(m for m in c["messages"] if m["id"] == a["id"])))
                    await self.compress(chat_id, s["contextChars"], "overflow")
                    sp = None
                    continue
                ctx_retry = False
                r = smart.unwrap_raw_calls(recover_tool_calls(r, set(by)))
                self.update(chat_id, lambda c, u=r.get("usage") or {}: add_chat_usage(c, u, r.get("perf"), change), touch=False)
                last_in = 0 if (r.get("usage") or {}).get("est") else int((r.get("usage") or {}).get("in") or 0)
                self.update(chat_id, lambda c: c.update(lastIn=last_in), touch=False)
                cut = smart.cut_calls(r)
                if cut and cut_retries < 2 and recoveries < 8:
                    # The call's arguments end mid-way at the generation limit: running it would write half a file.
                    cut_retries += 1; recoveries += 1
                    self.update(chat_id, lambda c: c["messages"].remove(next(m for m in c["messages"] if m["id"] == a["id"])))
                    self.update(chat_id, lambda c: c["messages"].append(msg("user", f"[Подсказка системы] Вызов {', '.join(cut)} оборвался на лимите длины ответа: "
                                                                             "в окне модели не осталось места, аргументы не дошли целиком, ничего не выполнено. "
                                                                             "Пиши большой файл частями (fs_write с первыми ~100 строками, потом дописывай следующими кусками) "
                                                                             "или правь точечно (fs_edit, apply_patch).", system=True)))
                    await self.compress(chat_id, s["contextChars"], "cut_call")
                    last_in, sp = 0, None
                    continue
                self.set_msg(chat_id, a["id"], touch=True, content=r["content"], reasoning=r["reasoning"], toolCalls=r["tool_calls"], streaming=False, notice="", promptChange=change,
                             **({"perf": r["perf"]} if r.get("perf") else {}))
                if r["content"]:
                    last = r["content"]
                if not r["tool_calls"] and any(m.get("queued") for m in self.store.chat(chat_id)["messages"]):
                    continue  # delivered at the next step, or by _run's restart if the step limit is reached
                if not r["tool_calls"] and r.get("finish") == "length" and (cut_retries >= 2 or recoveries >= 8):
                    self.set_msg(chat_id, a["id"], truncated=True)
                if not r["tool_calls"] and r.get("finish") == "length" and cut_retries < 2 and recoveries < 8:
                    # The answer hit the generation limit mid-way: not a normal end of the step.
                    cut_retries += 1; recoveries += 1
                    self.update(chat_id, lambda c: c["messages"].append(msg("user", "[Подсказка системы] Ответ оборвался на лимите длины генерации. "
                                                                             "Продолжи с места обрыва короче: сразу сделай следующее действие вызовом инструмента или закончи итог.", system=True)))
                    continue
                nm = "" if r["tool_calls"] or nudges >= 2 or recoveries >= 8 else smart.text_call(r["content"], set(by)) or ("…" if smart.stalled(r["content"]) else "")
                if nm:
                    nudges += 1; recoveries += 1
                    hint = (f"Ты написал вызов {nm} текстом, и он не выполнился. Вызови инструмент настоящим вызовом инструмента (tool call), а не JSON в тексте ответа."
                            if nm != "…" else "Ты описал следующее действие, но не выполнил его, и ход закончился. Выполни его сейчас вызовом инструмента; "
                            "если задача уже готова, дай итог без обещаний.")
                    self.update(chat_id, lambda c: c["messages"].append(msg("user", "[Подсказка системы] " + hint, system=True)))
                    continue
                if not r["tool_calls"] and not (r["content"] or "").strip() and empty_retries < 2 and recoveries < 8:
                    # Thinking models sometimes end a step with reasoning only (often when the reasoning budget runs out): ask once
                    # for the action; with no reasoning either, the prompt probably did not fit, so shrink the history and retry.
                    empty_retries += 1; recoveries += 1
                    if (r["reasoning"] or "").strip() and empty_retries == 1:
                        self.update(chat_id, lambda c: c["messages"].append(msg("user", "[Подсказка системы] Ход закончился одними размышлениями, без ответа и без вызова инструмента. "
                                                                                 "Сделай следующее действие вызовом инструмента или дай итог.", system=True)))
                    else:
                        self.update(chat_id, lambda c: c["messages"].remove(next(m for m in c["messages"] if m["id"] == a["id"])))
                        s = {**s, "contextChars": max(12000, s["contextChars"] * 2 // 3)}
                        await self.compress(chat_id, s["contextChars"], "empty_answer")
                        sp = None
                    continue
                if not r["tool_calls"] and not (r["content"] or "").strip():
                    self.update(chat_id, lambda c: c["messages"].append(msg("error", "Модель вернула пустой ответ. Обычно это значит, что запрос не влез в окно контекста модели: "
                                                                              f"системный промпт сейчас {len(sp)} символов. Сожмите контекст или уменьшите базу знаний и навыки.")))
                    return last
                left = smart.plan_left(self.store.chat(chat_id).get("plan")) if not r["tool_calls"] and top else []
                run_tools = sum(m["role"] == "tool" for m in self.store.chat(chat_id)["messages"][run_start:])
                # The critic judges the work by the journal: a plan left unticked costs no extra round, a passed check ticks it.
                judged = top and s.get("critic", True) and critic_rounds < 2 and run_tools >= 3
                if left and not judged and plan_nudges < 1 and recoveries < 8 and run_tools >= 1:
                    plan_nudges += 1; recoveries += 1
                    hint = ("[Подсказка системы] Ты заканчиваешь ход, а в плане остались невыполненные шаги: " + "; ".join(left[:5])
                            + ". Доделай их или, если они больше не нужны или ждут пользователя, обнови план (plan_update) и тогда дай итог.")
                    self.update(chat_id, lambda c: c["messages"].append(msg("user", hint, system=True)))
                    continue
                if not r["tool_calls"]:
                    ms = self.store.chat(chat_id)["messages"]
                    t0 = self.store.chat(chat_id).get("task") or {}
                    start = run_start - 1 if run_start and ms[run_start - 1]["role"] == "user" else run_start
                    # A run resumed after a restart or an answer to the agent's question is judged with the whole task since its request.
                    start = min(start, next((i for i, m in enumerate(ms) if t0.get("since") and m.get("id") == t0["since"]), start))
                    if top and s.get("critic", True) and critic_rounds < 2 and sum(m["role"] == "tool" for m in ms[start:]) >= 3:
                        self.set_msg(chat_id, a["id"], notice="Проверяю результат…")
                        req = (t0.get("request") or ms[start].get("content") or "") if start < run_start else ""
                        req = req[:6000] + ("\n\nУточнения: " + "; ".join(t0["updates"]) if req and t0.get("updates") else "")
                        vm = (smart.views_missing(req, ms[start:]) if "browser_screenshot" in by else []) + smart.claims_unbacked(r["content"], ms[start:])
                        cv = smart.checks_verdict(t0) or ({"status": smart.FAILED, "missing": vm} if vm else None)
                        v = cv or await smart.verify(s, ms[start:], self.store.chat(chat_id).get("plan"), r["content"], task=smart.task_with_checks(req, t0))
                        if v["status"] == smart.UNVERIFIED and not unverified and not cv:
                            unverified = True  # one more try: a flaky judge call should not leave the result unchecked
                            v = await smart.verify(s, ms[start:], self.store.chat(chat_id).get("plan"), r["content"], task=smart.task_with_checks(req, t0))
                        missing = v["missing"] if v["status"] == smart.FAILED else []
                        if v["status"] == smart.PASSED and left:
                            self.update(chat_id, lambda c: c.update(plan=[{**x, "status": "done"} for x in c.get("plan") or []]))
                        self.set_msg(chat_id, a["id"], notice="", verification=v["status"], **({"verifyNote": v["reason"]} if v.get("reason") else {}))
                        if missing:
                            critic_rounds += 1
                            note = "[Проверка перед завершением] Задача выполнена не полностью:\n" + "\n".join(f"- {x}" for x in missing) + "\nДоделай это и проверь (запусти/прочитай), потом дай итог."
                            self.update(chat_id, lambda c: c["messages"].append(msg("user", note, system=True)))
                            continue
                    return last
                async def run_call(call):
                    call = self._on_task_machine(chat_id, call, by)
                    started = time.monotonic()
                    tm = msg("tool", by[call["name"]].description[:60] if call["name"] in by else call["name"], toolCallId=call["id"], toolName=call["name"], toolArgs=call["arguments"], toolStatus="RUNNING")
                    self.update(chat_id, lambda c: c["messages"].append(tm))
                    status, text = "DONE", ""
                    try:
                        tool = by.get(call["name"])
                        args, bad = smart.validate(tool, call["arguments"]) if tool else ({}, "")
                        if not self.engines.permission(profile_id, call["name"]):
                            status, text = "DENIED", "Инструмент запрещён политикой профиля"
                        elif tool is None:
                            status, text = "ERROR", f"Неизвестный инструмент {call['name']}. Доступны: {', '.join(sorted(by))[:1500]}"
                        elif bad:
                            status, text = "ERROR", bad
                        elif (gate := self._policy_gate(chat_id, prof, bot_id, bool(jroot), call["name"], args)) and isinstance(gate, str):
                            status, text = ("DENIED" if gate.startswith("Отказано") else "DONE"), gate
                        else:
                            args = gate or args
                            from .tools import PROGRESS
                            last_p = [0.0]

                            def show(p, mid=tm["id"]):
                                if time.monotonic() - last_p[0] >= 1 or p.get("final"):
                                    last_p[0] = time.monotonic()
                                    if maximum(self.store):
                                        p = {k: self.redact(v) if isinstance(v, str) else v for k, v in p.items()}
                                    self.set_msg(chat_id, mid, progress=p)
                            ptok = PROGRESS.set(show)
                            try:
                                text = await (self.subagent(args.get("task") or "", (args.get("title") or "").strip(), chat_id, call["id"], args.get("agent"), args.get("repo") or "") if call["name"] == DELEGATE else tool.run(args))
                            finally:
                                PROGRESS.reset(ptok)
                    except asyncio.CancelledError:
                        self.set_msg(chat_id, tm["id"], toolStatus="DENIED", content="Остановлено пользователем")
                        raise
                    except Exception as e:
                        status, text = "ERROR", f"Ошибка: {e or type(e).__name__}"
                    imgs = re.findall(r"\[\[image:([\w.-]+)\]\]", text or "")
                    if imgs:
                        text = re.sub(r"\n?\[\[image:[\w.-]+\]\]", "", text)
                        self.set_msg(chat_id, tm["id"], images=imgs)
                        if not llm.has_vision(s):
                            if (s.get("visionModel") or "").strip():
                                try:
                                    d = await images.describe(s, self.store.root, imgs, args.get("question") or "")
                                except Exception as e:
                                    d = f"(модель для изображений не ответила: {root_error(e)})"
                                self.set_msg(chat_id, tm["id"], imageText=self.redact(d) if maximum(self.store) else d)
                            else:
                                text += "\n[Модель чата не видит изображения, а модель для изображений в Настройках не задана — содержимое картинки тебе недоступно]"
                    if maximum(self.store):
                        text = self.redact(text or "")  # data policy: no secret value leaves a tool, whatever the tool
                    text = smart.spill(text, min(int(s.get("toolOutputChars") or 12000), max(4000, s["contextChars"] // 8)), None if jroot else self.store.workspace / SPILL, tm["id"], f"workspace/{SPILL}")
                    if tool is not None and sel is not None and tool not in sel:
                        sel.append(tool)  # called by name from "other tools": send its schema from now on (appended, prefix unchanged)
                    text += guard.note(call["name"], call["arguments"], status, text)
                    ms = int((time.monotonic() - started) * 1000)
                    self.set_msg(chat_id, tm["id"], touch=True, toolStatus=status, content=text, ms=ms)

                    def account(c):
                        c.update(task=smart.task_state(c.get("task"), call["name"], call["arguments"], status, text))
                        u = c.setdefault("usage", {"in": 0, "out": 0, "calls": 0})
                        u["tool_n"], u["tool_ms"] = u.get("tool_n", 0) + 1, u.get("tool_ms", 0) + ms
                    self.update(chat_id, account, touch=False)
                    self.engines.metric(call["name"] if call["name"] in by else "(unknown)", status, time.monotonic() - started)
                    oks.append(status == "DONE")
                oks: list = []
                # Sub-agent calls from one reply run in parallel; everything else stays sequential.
                for call in r["tool_calls"]:
                    if call["name"] != DELEGATE:
                        await run_call(call)
                subs = [c for c in r["tool_calls"] if c["name"] == DELEGATE]
                if subs:
                    await asyncio.gather(*(run_call(c) for c in subs))
                if any(oks):
                    nudges = empty_retries = cut_retries = 0
                if any(c["name"] == ASK for c in r["tool_calls"]) and not any(m.get("queued") for m in self.store.chat(chat_id)["messages"]):
                    self.asked.add(chat_id)
                    q = next((json.loads(c["arguments"] or "{}").get("question") for c in r["tool_calls"] if c["name"] == ASK), "") or "Нужен ответ"
                    self.update(chat_id, lambda c: c.update(waiting=q))
                    return last
                if chat_id in self.halt:
                    self.halt.discard(chat_id)
                    if any(m.get("queued") for m in self.store.chat(chat_id)["messages"]):
                        # The user already wrote while the agent was pausing: keep going instead of waiting.
                        self._waits(chat_id, None)
                        self.asked.discard(chat_id)
                        self.update(chat_id, lambda c: (c.pop("waiting", None), c.pop("sleep", None)))
                        continue
                    return last
            self.update(chat_id, lambda c: c["messages"].append(msg("error", f"Достигнут лимит шагов ({s.get('maxSteps', 30)}). Напишите «продолжай».")))
            return last


class Drained(Exception):
    """The server is about to restart for an update; the run continues after it."""


class RunLimit(RuntimeError):
    """The run hit its time limit: reported as an error, so a waiting schedule does not see success."""


class AskUser(Tool):
    name = ASK
    description = ("Задать пользователю вопрос карточкой в чате, когда без его решения не продолжить. kind: choice — один вариант из options, "
                   "multi — несколько вариантов, text — свободный ответ, form — несколько полей fields. После вызова сразу заверши ход: "
                   "ответ придёт следующим сообщением пользователя.")
    params = {"question": P("string", "Вопрос"),
              "kind": {"type": "string", "enum": ["choice", "multi", "text", "form"], "description": "Тип ответа"},
              "options": {"type": "array", "items": {"type": "string"}, "description": "Варианты для choice/multi"},
              "fields": {"type": "array", "items": {"type": "string"}, "description": "Названия полей для form"},
              "allowOther": {"type": "boolean", "description": "Разрешить ввести свой вариант (choice/multi)"}}
    required = ["question"]

    async def run(self, args: dict) -> str:
        return "Вопрос показан пользователю. Заверши ход и жди ответа."


def agent_memory_tool(store: Store, aid: str):
    from .tools import make_tool

    async def run(a):
        name, text = f"memory-{aid}.md", a.get("text", "")
        cur = store.read_kb(name)
        store.write_kb(name, text if a.get("mode") == "rewrite" else cur.rstrip() + "\n" + text.strip() + "\n", "Рабочая память агента", False)
        return "Рабочая память обновлена"
    return make_tool("agent_memory_update", "Записать в свою рабочую память (опыт по своей роли: что сработало, договорённости, контекст задач). mode=append|rewrite.",
                     {"text": P("string", "Текст"), "mode": P("string", "append|rewrite")}, ["text"], run)


MEMORY_SYSTEM = ("Ты ведёшь долговременную память персонального агента о пользователе (memory.md). По свежему фрагменту разговора реши, что стоит запомнить надолго: "
                 "факты о пользователе, предпочтения, проекты, договорённости, исправления от пользователя. Не записывай разовые задачи, временное состояние, "
                 "то, что уже есть в памяти, и секреты (пароли, ключи, токены). Если строка памяти устарела или противоречит новому — удали её. "
                 'Ответь только JSON: {"add": ["короткий факт", ...], "remove": ["точная строка из памяти", ...]}. Если менять нечего — {"add": [], "remove": []}.')


def apply_memory(cur: str, ops: dict) -> str | None:
    def key(x):
        return x.strip().lstrip("-").strip()
    lines = cur.rstrip("\n").split("\n")
    rm = {key(r) for r in ops.get("remove") or [] if isinstance(r, str) and key(r)}
    kept = [x for x in lines if not (x.strip().startswith("-") and key(x) in rm)]
    have = {key(x).lower() for x in kept}
    add = list(dict.fromkeys(key(a) for a in ops.get("add") or [] if isinstance(a, str) and key(a) and key(a).lower() not in have))
    if len(kept) == len(lines) and not add:
        return None
    return "\n".join(kept + ["- " + a for a in add]) + "\n"


DELEGATE = "delegate_task"
SUB_PREFIX = ("[Задача от главного агента. Ты субагент: выполни её сам с помощью инструментов, не задавая вопросов пользователю. "
              "В конце дай краткий самодостаточный итог (до 15 строк): что сделано, результаты, пути к файлам; без пересказа хода работы.]\n\n")


class Delegate(Tool):
    name = DELEGATE
    description = ("Поручить подзадачу субагенту. Он работает в отдельном чате с чистой историей и теми же инструментами, сам выполняет задачу и возвращает итог. "
                   "Несколько вызовов в одном ответе выполняются параллельно: используй это для независимых частей большой задачи (исследование, разные файлы, параллельный поиск). "
                   "Субагент не видит этот разговор, поэтому формулируй задачу полно и самодостаточно, со всеми нужными путями и данными.")
    params = {"task": P("string", "Полная самодостаточная формулировка подзадачи и ожидаемого результата"),
              "title": P("string", "Короткое название подзадачи (3–6 слов)"),
              "agent": P("string", "Имя агента из команды, которому поручить (необязательно)"),
              "repo": P("string", "Git-репозиторий в workspace (например workspace/app): субагент работает в своём worktree на ветке mevin/…, "
                                  "не мешая параллельным; потом слей ветки через workspace_merge (необязательно)")}
    required = ["task"]

    def __init__(self, runner):
        self.runner = runner

    async def run(self, args: dict) -> str:
        return await self.runner.subagent(args.get("task") or "", (args.get("title") or "").strip(), repo=args.get("repo") or "")

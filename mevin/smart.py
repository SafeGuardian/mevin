"""Harness tricks that make small local models behave better: per-step tool selection, argument validation,
loop detection, a critic before "done", an optional bigger planner model and a prompt trimmed to what is relevant."""
import json
import logging
import posixpath
import re
from pathlib import Path
from datetime import datetime

log = logging.getLogger("mirage.smart")

from . import llm

CORE = {"tool_search", "message_user", "ask_user", "plan_update", "wait", "fs_read", "fs_edit", "fs_write", "fs_list", "grep", "shell_exec",
        "skill_search", "skill_load", "memory_update", "agent_memory_update", "delegate_task", "kb_read", "repo_map", "task_propose", "task_record", "task_records", "task_update"}
WORD = re.compile(r"[\wа-яё]{3,}", re.I)
HINTS = {  # Russian task words → tool name fragments they usually need
    "браузер": "browser", "сайт": "browser", "страниц": "browser", "кликни": "browser", "ssh": "ssh", "сервер": "ssh",
    "git": "git", "коммит": "git", "репозит": "git", "pull": "github", "pr": "github", "фон": "shell_", "сборк": "shell_",
    "погод": "weather", "крипт": "crypto", "биткоин": "crypto", "картин": "image", "изображ": "image", "замет": "notes",
    "напомин": "task", "расписан": "task", "кажд": "task", "плейбук": "playbook", "сценари": "playbook", "памят": "memory",
    "переимен": "fs_rename", "перемест": "fs_rename", "удали": "fs_delete", "папк": "fs_mkdir", "найди": "fs_search", "интернет": "web_fetch",
    "ссылк": "web_fetch", "url": "web_fetch", "http": "web_fetch", "прошл": "chat_", "вспомни": "chat_", "навык": "skill",
    "функци": "code_", "класс": "code_", "метод": "code_", "определ": "code_", "использ": "code_", "импорт": "code_", "рефактор": "code_",
    "код": "code_", "тип": "code_diagnostics", "lsp": "code_", "проект": "code_", "патч": "apply_patch", "diff": "apply_patch", "дифф": "apply_patch",
    "ветк": "workspace_", "слей": "workspace_", "слия": "workspace_", "worktree": "workspace_", "мерж": "workspace_", "merge": "workspace_",
}

PC_WORDS = re.compile(r"(?<![\wа-яё])(пк|pc|компьютер\w*|ноутбук\w*|ноут\w*|десктоп\w*|ai-agent-server)(?![\wа-яё])", re.I)


def words(text: str) -> set:
    return {w.lower()[:6] for w in WORD.findall(text or "")}


def recent_text(messages: list, n: int = 6) -> str:
    out = [m.get("content") or "" for m in messages if m["role"] == "user"][-2:]
    out += [m.get("content") or "" for m in messages if m["role"] == "assistant"][-n:]
    return "\n".join(out)[-6000:]


def used_tools(messages: list, earlier=()) -> set:
    """Tools called anywhere in the chat, including those whose results were compressed away."""
    return set(earlier or ()) | {m.get("toolName") for m in messages if m.get("role") == "tool" and m.get("toolName")}


def select_tools(tools: list, messages: list, plan: list | None, limit: int = 14, earlier=()) -> tuple[list, list]:
    """Returns (tools sent with schemas, other tools listed by name only). Core tools, tools used in this chat and
    tools matching the task words are kept; the model can still call any listed tool by name."""
    if len(tools) <= limit + len(CORE):
        return tools, []
    ctx = recent_text(messages) + "\n" + "\n".join(x.get("title", "") for x in plan or [])
    low, ws = ctx.lower(), words(ctx)
    used = used_tools(messages, earlier)
    keep, scored = [], []
    for t in tools:
        if t.name in CORE or t.name in used:
            keep.append(t)
            continue
        sc = sum(2 for k, frag in HINTS.items() if k in low and frag in t.name)
        if t.name.startswith("pc_") and PC_WORDS.search(ctx):
            sc += 10
        sc += len(ws & words(t.name.replace("_", " ") + " " + t.description))
        scored.append((sc, t))
    scored.sort(key=lambda x: -x[0])
    extra = [t for sc, t in scored[:limit] if sc > 0]
    rest = [t for sc, t in scored if t not in extra]
    return keep + extra, rest


# "prefix" models: tools whose schemas every chat gets besides CORE (settings.prefixTools replaces this list)
PREFIX_TOOLS = ("apply_patch", "run_checks", "project_info", "code_symbols", "code_def", "code_refs", "shell_start", "shell_output",
                "shell_input", "shell_kill", "git", "web_fetch", "web_search", "chat_read", "chat_search", "fs_search", "fs_mkdir",
                "fs_delete", "fs_rename", "view_image")


def stable_tools(tools: list, names=None) -> tuple[list, list]:
    """(tools sent with schemas, other tools) for a model that reuses a cached prompt start: the same set in every chat, whatever the task."""
    if len(tools) <= 14 + len(CORE):
        return tools, []  # a catalog this small has no tool_search: every tool keeps its schema, as in select_tools
    want = CORE | set(names if isinstance(names, list) else PREFIX_TOOLS)
    return [t for t in tools if t.name in want], [t for t in tools if t.name not in want]


def find_tools(tools: list, query: str = "", names=()) -> tuple[list, str]:
    """tool_search: the description and parameters of tools the model sees only by name (up to 8)."""
    if isinstance(names, str):
        names = names.split(",")
    want = {str(n).strip() for n in names or () if str(n).strip()}
    if want:
        hit = [t for t in tools if t.name in want]
    else:
        ws, low = words(query), (query or "").strip().lower()
        scored = sorted(((len(ws & words(t.name.replace("_", " ") + " " + t.description)) + 3 * bool(low and low in t.name), t) for t in tools),
                        key=lambda x: -x[0])
        hit = [t for sc, t in scored[:8] if sc > 0]
    if not hit:
        return [], "Ничего не нашёл. Попробуй другие слова (query) или точные имена (names)."
    out = []
    for t in hit[:8]:
        req = set(t.required or [])
        ps = "; ".join(f"{k} ({v.get('type', '?')}{', обязательно' if k in req else ''}): {str(v.get('description', ''))[:150]}"
                       for k, v in (t.params or {}).items()) or "без параметров"
        out.append(f"### {t.name}\n{t.description[:600]}\nПараметры: {ps}")
    return hit[:8], "\n\n".join(out) + "\n\nСо следующего шага эти инструменты доступны полностью: вызывай их обычным вызовом."


def normalize_plan(items: list) -> tuple[list, str]:
    """Exactly one step in progress while any step is left: extra in_progress steps go back to pending,
    and with none in progress the first pending step starts. Returns (items, what was corrected)."""
    items = [dict(x) for x in items]
    cur = [i for i, x in enumerate(items) if x.get("status") == "in_progress"]
    fix = ""
    for i in cur[1:]:
        items[i]["status"] = "pending"
        fix = "В работе может быть только один шаг: остальные возвращены в pending."
    if not cur:
        nxt = next((i for i, x in enumerate(items) if x.get("status") != "done"), None)
        if nxt is not None:
            items[nxt]["status"] = "in_progress"
            fix = f"Шаг {nxt + 1} отмечен как in_progress (в работе всегда один шаг)."
    return items, fix


def plan_step(plan: list | None) -> str:
    """"Шаг 2 из 5: …" for the step in progress."""
    plan = plan or []
    i = next((i for i, x in enumerate(plan) if x.get("status") == "in_progress"), None)
    if i is None:
        return f"Все шаги плана ({len(plan)}) выполнены." if plan and all(x.get("status") == "done" for x in plan) else ""
    return f"Шаг {i + 1} из {len(plan)}: {plan[i].get('title', '')}"


def plan_left(plan: list | None) -> list:
    return [x.get("title", "") for x in plan or [] if x.get("status") != "done"]


STALE_PLAN = 8


def situation(messages: list, plan: list | None, message_tool: bool = True) -> list:
    """Short reminders for the situation right now: the last step failed, the plan was not updated for a while,
    a question the user asked during the run is still unanswered."""
    out = []
    last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "assistant" and messages[i].get("toolCalls")), None)
    if last is not None:
        bad = [m for m in messages[last + 1:] if m["role"] == "tool" and m.get("toolStatus") == "ERROR"]
        if bad:
            head = re.sub(r"\s+", " ", (bad[-1].get("content") or ""))[:200]
            out.append(f"Прошлый шаг завершился ошибкой ({bad[-1].get('toolName')}: {head}). Сначала разберись в причине, не повторяй тот же вызов вслепую.")
    if plan_left(plan):
        steps = 0
        for m in reversed(messages):
            if m["role"] == "user" and not m.get("system"):
                break
            if m["role"] == "assistant" and m.get("toolCalls"):
                if any(t.get("name") == "plan_update" for t in m["toolCalls"]):
                    break
                steps += 1
        if steps >= STALE_PLAN:
            out.append(f"План не обновлялся {steps} шагов: отметь сделанное и текущий шаг через plan_update.")
    q = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user" and messages[i].get("midRun")), None)
    if q is not None and any(m["role"] == "assistant" for m in messages[q + 1:]):  # right after it, its own prefix in the history says the same
        answered = any((m["role"] == "assistant" and (m.get("content") or "").strip() and not message_tool)
                       or (m["role"] == "assistant" and any(t.get("name") in ("message_user", "ask_user") for t in m.get("toolCalls") or []))
                       for m in messages[q + 1:])
        if not answered:
            text = re.sub(r"\s+", " ", messages[q].get("content") or "")[:200]
            out.append(f"Пользователь написал по ходу работы: «{text}». Если это вопрос или просьба — сначала ответь ему" + (" (message_user)." if message_tool else "."))
    return out


SPILL_KEEP = 200


def spill(text: str, limit: int, folder: Path | None = None, name: str = "", rel: str = "") -> str:
    """Like clip(), but a long result is also saved whole to folder/name.txt, so nothing is lost for good:
    the model reads the cut middle there with grep / fs_read. Keeps the newest SPILL_KEEP files."""
    if len(text) <= limit or folder is None or not name:
        return clip(text, limit)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.txt").write_text(text, "utf-8")
        for old in sorted(folder.glob("*.txt"), key=lambda f: f.stat().st_mtime)[:-SPILL_KEEP]:
            old.unlink(missing_ok=True)
    except OSError:
        log.warning("tool output spill failed", exc_info=True)
        return clip(text, limit)
    return clip(text, limit) + f"\n[Полный вывод ({len(text)} символов) сохранён в {rel}/{name}.txt — ищи в нём через grep, читай fs_read со start_line]"


PROJECT_RULES = ("AGENTS.md", "CLAUDE.md", ".cursorrules")


def project_of(task: dict | None, name: str, args: dict) -> str:
    """The workspace project a tool call works in ("proj" for workspace/proj/… or cwd=proj), or ""."""
    if (args or {}).get("machine"):
        return ""
    for k in ("path", "root", "repo", "file"):
        v = str((args or {}).get(k) or "")
        m = re.match(r"workspace/([^/\s]+)/", v + "/")
        if m and "." not in m.group(1)[:1]:
            return m.group(1)
    cwd = str((args or {}).get("cwd") or "") if name in ("shell_exec", "shell_start", "run_checks", "git") else ""
    m = re.match(r"(?:workspace/)?([^/\s.][^/\s]*)", cwd)
    return m.group(1) if m else ""


def project_rules(root: Path | None, limit: int = 8000) -> str:
    """The project's own agent rules (AGENTS.md / CLAUDE.md / .cursorrules), for the system prompt."""
    if not root or not root.is_dir():
        return ""
    for n in PROJECT_RULES:
        f = root / n
        if f.is_file():
            t = f.read_text("utf-8", errors="replace").strip()
            return (t[:limit] + ("\n[…обрезано, полностью — fs_read]" if len(t) > limit else "")) if t else ""
    return ""


def task_machine(goal: str, names) -> str:
    """The user's computer the request names ("на машине ai-agent-server"), or "": its commands go there by default."""
    found = [n for n in names or [] if len(n) >= 3 and re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w-])", goal or "", re.I)]
    return max(found, key=len) if found else ""


def pc_cwd(cwd: str, folder) -> str | None:
    """A server workspace folder as the PC sees it, None when that PC does not have it.
    folder: the workspace subfolder synced with the PC ("" the whole workspace, None no sync)."""
    cwd = (cwd or "").strip()
    if not cwd or cwd.startswith(("/", "~", "\\")) or re.match(r"[A-Za-z]:[\\/]", cwd) or folder is None:
        return cwd  # the PC's own default folder, or a path on the PC
    cwd = re.sub(r"^(\./)?(workspace/)?", "", cwd).rstrip("/")
    f = folder.strip("/")
    if not f:
        return cwd
    if cwd == f or cwd.startswith(f + "/"):
        return cwd[len(f) + 1:]
    return None


def _raw_only(arguments) -> str | None:
    """The text of {"raw": "..."}: what a model server returns when it could not parse the model's tool-call arguments."""
    try:
        a = json.loads(arguments or "{}")
    except (ValueError, TypeError):
        return None
    return a["raw"] if isinstance(a, dict) and list(a) == ["raw"] and isinstance(a["raw"], str) else None


def unwrap_raw_calls(r: dict) -> dict:
    """{"raw": "{\"name\": \"shell_exec\", \"args\": {...}}"}: the model wrapped the call in another call; take its arguments."""
    if r.get("finish") == "length":
        return r  # the answer was cut: a wrapped call stays raw, so cut_calls sees it
    out = []
    for c in r.get("tool_calls") or []:
        raw = _raw_only(c.get("arguments"))
        try:
            inner = json.loads(raw) if raw is not None else None
        except ValueError:
            inner = None
        if isinstance(inner, dict):
            key = next((k for k in ("args", "arguments", "parameters")
                        if isinstance(inner.get(k), dict) or isinstance(inner.get(k), str) and inner[k].lstrip().startswith("{")), None)
            args = inner if key is None else inner[key]
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None  # the envelope's arguments are cut off: stays raw, so cut_calls sees it
            if isinstance(args, dict) and (key is None or inner.get("name") in (None, c.get("name"))):
                c = {**c, "arguments": json.dumps(args, ensure_ascii=False)}
        out.append(c)
    return {**r, "tool_calls": out} if out else r


def cut_calls(r: dict) -> list:
    """Names of tool calls whose arguments stop mid-way because the answer hit the generation limit."""
    if r.get("finish") != "length":
        return []
    bad = []
    for c in r.get("tool_calls") or []:
        try:
            json.loads(c.get("arguments") or "{}")
            if _raw_only(c.get("arguments")) is None:
                continue
        except (ValueError, TypeError):
            pass
        bad.append(c.get("name") or "?")
    return bad


def validate(tool, raw: str) -> tuple[dict | None, str]:
    """Parses and checks tool arguments against the schema; on failure returns a message that tells the model how to fix the call."""
    try:
        args = json.loads(raw or "{}")
    except ValueError as e:
        return None, f"Аргументы — не корректный JSON ({e}). Повтори вызов {tool.name} с правильным JSON-объектом."
    if not isinstance(args, dict):
        return None, f"Аргументы {tool.name} должны быть JSON-объектом."
    props = tool.params or {}
    if "raw" not in props and _raw_only(raw) is not None:
        return None, (f"Аргументы {tool.name} не разобраны: JSON вызова сломан или оборван. Повтори вызов {tool.name} с корректным JSON; "
                      "большой текст пиши частями.")
    args = {k: v for k, v in args.items() if not str(k).startswith("_") or k in props}  # undeclared "_..." flags (approvals) come from Mevin, never from the model
    missing = [k for k in tool.required or [] if args.get(k) in (None, "")]
    extra = [k for k in args if k not in props]
    v = args[extra[0]] if len(extra) == 1 else None
    if len(missing) == 1 and (props.get(missing[0]) or {}).get("type", "string") in ("string", "integer", "number") \
            and isinstance(v, (str, int, float)) and not isinstance(v, bool) and v != "":
        args[missing[0]] = args.pop(extra[0])  # {"command": "x"} for shell_kill(id): the only value it gave is the one it lacks
        missing = []
    if missing:
        sch = ", ".join(f"{k} ({v.get('type', '?')}{', обязательно' if k in (tool.required or []) else ''})" for k, v in props.items())
        return None, f"Не хватает обязательных полей: {', '.join(missing)}. Поля {tool.name}: {sch}. Повтори вызов со всеми полями."
    for k, v in list(args.items()):
        t = (props.get(k) or {}).get("type")
        if t == "integer" and isinstance(v, str) and v.strip().lstrip("-").isdigit():
            args[k] = int(v)
        elif t == "number" and isinstance(v, str):
            try:
                args[k] = float(v)
            except ValueError:
                pass
        elif t == "boolean" and isinstance(v, str):
            args[k] = v.strip().lower() in ("true", "1", "да", "yes")
        elif t == "string" and isinstance(v, (int, float)) and not isinstance(v, bool):
            args[k] = str(v)
    return args, ""


class LoopGuard:
    """Notices the model going in circles: identical failures, the same call over and over, an edit undone by the
    next edit, tests failing after edit after edit. Each warning counts as an alarm; two alarms ask for escalation."""
    def __init__(self):
        self.seen: dict = {}
        self.edits: list = []
        self.red = 0
        self.alarms = 0
        self.escalated_at = -10
        self.step = 0
        self.halt = None

    def blocked(self, name: str, raw: str):
        """Runtime enforcement: after 3 stagnant identical calls the repeat is not executed; after 5 attempts the task is halted.
        Stagnant means same arguments AND same output — a poll that keeps returning fresh output is progress and never blocks.
        Returns None when the call may run, ("block", text) to refuse execution, or ("halt", text) to stop the task."""
        key = (name, (raw or "").strip())
        ent = self.seen.get(key)
        if ent is None:
            return None
        n = ent[0]
        if len(ent) >= 4 and ent[3] >= 3:
            ent[3] += 1
            if ent[3] >= 5:
                self.halt = (f"Задача остановлена стражем циклов: {name} с одними и теми же аргументами вызван {ent[3]} раз без прогресса (результат не меняется). "
                             f"Диагностика: модель не использует результат вызова и не меняет подход. Аргументы: {(raw or '')[:300]}")
                return ("halt", self.halt)
            return ("block", f"Повтор заблокирован стражем циклов: этот вызов {name} с теми же аргументами уже выполнялся {ent[3]} раз с одним и тем же результатом. Он НЕ выполнен. Используй уже полученный результат и переходи к следующему шагу или измени подход.")
        return None

    def note(self, name: str, raw: str, status: str, text: str) -> str:
        w = self._note(name, raw, status, text)
        if w:
            self.alarms += 1
        return w

    def _note(self, name, raw, status, text) -> str:
        key = (name, (raw or "").strip())
        ent = self.seen.get(key)
        n, fails = (ent[0], ent[1]) if ent else (0, 0)
        n, fails = n + 1, fails + (status == "ERROR" or text.startswith(("Ошибка", "Не найдено", "Нет папки")) or "\nexit 1" in text[:12] or text.startswith("exit ") and not text.startswith("exit 0"))
        sig = hash((text or "")[:400])
        if (text or "").startswith(("Повтор заблокирован стражем циклов", "Задача остановлена стражем циклов", "Не выполнено: задача остановлена стражем циклов")):
            stagnant = ent[3] if ent and len(ent) >= 4 else 1  # refusal is not fresh output: keep the monotonic count
        else:
            stagnant = (ent[3] + 1) if ent and len(ent) >= 4 and ent[2] == sig else 1
        self.seen[key] = [n, fails, sig, stagnant]
        if fails >= 2:
            return (f"\n\n⚠ Этот же вызов {name} с теми же аргументами уже {fails} раз завершился ошибкой. Не повторяй его: "
                    "прочитай ошибку, проверь пути (fs_list), состояние файлов (fs_read/grep) и попробуй другой подход или спроси пользователя.")
        if n >= 3:
            return f"\n\n⚠ Ты вызываешь {name} с теми же аргументами уже {n}-й раз и получаешь то же самое. Используй полученный результат и переходи к следующему шагу."
        if name in ("fs_edit", "fs_write") and "Автотесты" in text:
            self.red = 0 if "всё зелёное" in text else self.red + 1
        if name == "fs_edit":
            try:
                a = json.loads(raw or "{}")
            except ValueError:
                a = {}
            e = (a.get("path"), (a.get("old") or "").strip(), (a.get("new") or "").strip())
            undo = (e[0], e[2], e[1]) in self.edits
            self.edits.append(e)
            if undo:
                return ("\n\n⚠ Эта правка отменяет одну из твоих прошлых правок: ты ходишь по кругу. Остановись, прочитай целиком вывод упавшего теста "
                        "и найди настоящую причину — возможно, ошибка в другом месте файла (grep по ключевым словам).")
        if self.red >= 3:
            self.red = 0
            return ("\n\n⚠ Тесты падают уже после трёх правок подряд. Не подгоняй код наугад: прочитай тест и полный вывод ошибки, "
                    "сравни ожидаемое и фактическое значение, найди место в коде, которое его даёт (grep), и только потом правь.")
        return ""

    def escalate(self) -> bool:
        """True when the model looks stuck (two warnings since the last escalation): one step should go to the bigger model."""
        self.step += 1
        if self.alarms >= 2 and self.step - self.escalated_at > 3:
            self.alarms, self.escalated_at = 0, self.step
            return True
        return False


def fold(out: list, keep: int = 6, chunk: int = 6, limit: int = 600, after: int = 0) -> list:
    """Observation masking: results of older tool calls shrink to a one-line stub (the newest `keep` stay whole).
    Folding happens in chunks so the prompt prefix stays the same for several steps and the model server can reuse its cache.
    after: fold only once the history is longer than this many characters (each fold re-reads everything after it)."""
    if after and sum(len(m.get("content") or "") if isinstance(m.get("content"), str) else 0 for m in out) <= after:
        return out
    idx = [i for i, m in enumerate(out) if m["role"] == "tool"]
    n = max(0, (len(idx) - keep) // chunk * chunk)
    for i in idx[:n]:
        c = out[i].get("content") or ""
        c, sep, note = c.partition("\n\n[Состояние — служебная заметка")  # a saved state note (project rules too) stays whole
        if len(c) > limit:
            head = c[:limit // 2].rstrip()
            out[i] = {**out[i], "content": f"{head}\n[…свёрнуто, было {len(c)} символов; если нужно — вызови инструмент снова]" + sep + note}
    return out


def clip(text: str, limit: int) -> str:
    """Caps a tool result: keeps the head and the tail (errors and summaries are usually at the end)."""
    if len(text) <= limit:
        return text
    h = limit * 2 // 3
    return text[:h] + f"\n[…пропущено {len(text) - limit} символов из середины…]\n" + text[-(limit - h):]


TEXT_CALL = re.compile(r'"(?:name|tool|tool_name|function)"\s*:\s*"([\w.-]+)"')
STALL = re.compile(r"(?i)\b(продолжу|запускаю|выполняю|проверяю|сейчас (запущу|проверю|выполню|сделаю|создам|исправлю|обновлю))\b"
                   r"|\b(после (этого|проверки)|далее|затем)\b[^.\n]{0,60}\b(запущу|проверю|выполню|сделаю|создам|исправлю|продолжу|обновлю)")


def stalled(content: str) -> bool:
    """The model announced its next action ("сейчас запущу…", "после проверки продолжу") and ended the turn without calling a tool."""
    return bool(STALL.search((content or "")[-500:]))


def text_call(content: str, names: set) -> str:
    """Name of a tool the model tried to call by writing JSON text (when recovery could not parse it)."""
    m = TEXT_CALL.search(content or "")
    return m.group(1) if m and m.group(1) in names else ""


def state_note(plan: list | None, tips: str, used: int, budget: int, extra: str = "", task: dict | None = None, brief: bool = False) -> str:
    """Per-step state that changes often. It goes at the end of the last message, not into the system prompt,
    so the long prefix stays byte-identical between steps. Empty while there is nothing worth saying.
    brief: a "prefix" model keeps every note in its history, so after the first one the goal, the whole plan,
    the tips and the facts (all already in the history) are left out and the history does not fill up with them."""
    task = task or {}
    asks = report_asks(task.get("request") or task.get("goal") or "")
    if (not plan and not extra and not any(task.get(k) for k in ("facts", "failed", "where", "machine", "env", "checks", "dirty", "tests_touched"))
            and used < budget * 0.5 and not (asks and not brief)):
        return ""
    out = ["[Состояние — служебная заметка, не от пользователя]", f"Сейчас {datetime.now().strftime('%H:%M')}. Контекст занят на {min(99, used * 100 // max(1, budget))}%"
           + (" — скоро будет сжатие: держи важное в плане (plan_update)." if used > budget * 0.7 else ".")]
    if task.get("goal") and (plan or task.get("facts")) and not brief:
        out.append(f"Цель: {task['goal']}")
        if task.get("updates"):
            out.append("Ответы пользователя по ходу задачи: " + " | ".join(task["updates"]))
    if plan:
        if plan_step(plan):
            out.append(plan_step(plan))
        nxt = next((i for i, x in enumerate(plan) if x.get("status") != "done"), None)
        if not brief:
            out += ["План:", "\n".join(f"- [{x.get('status')}] {x.get('title')}" for x in plan)]
        elif not plan_step(plan) and nxt is not None:
            out.append(f"Следующий шаг {nxt + 1} из {len(plan)}: {plan[nxt].get('title', '')} (отметь его in_progress через plan_update)")
        if tips and not brief:
            out.append(f"Советы планировщика: {tips}")
    if task.get("machine"):
        out.append(f"Машина задачи: «{task['machine']}». shell_exec выполняется на ней (через pc_exec), пока она в сети; "
                   "на сервере — shell_exec с server=true.")
    if task.get("where"):
        w = task["where"]
        out.append(f"Работа идёт на компьютере пользователя «{w['machine']}»" + (f", папка {w['path']}" if w.get("path") else "")
                   + f": продолжай там (machine={w['machine']} в pc_exec, code_*, apply_patch), не начинай заново на сервере.")
    if (task.get("env") or {}).get("cwd") or (task.get("env") or {}).get("python") or (task.get("env") or {}).get("ports"):
        e = task["env"]
        out.append("Окружение (из успешных команд): " + "; ".join(x for x in (
            f"машина {e['host']}", f"папка {e['cwd']}" + ("" if brief else " (каждая команда стартует заново: передавай cwd, а не делай cd)") if e.get("cwd") else "",
            f"Python проекта {e['python']}" + ("" if brief else " (не системный python3/pytest)") if e.get("python") else "",
            f"сервис на порту {', '.join(e['ports'])}" if e.get("ports") else "") if x) + ".")
    if task.get("checks"):
        out.append(f"Последняя проверка: {task['checks']['summary']}")
    if task.get("dirty"):
        out.append("Код менялся после последней полной проверки: перед итогом запусти run_checks (без scope) и исправь новые падения.")
    if task.get("tests_touched"):
        out.append("Ты менял существующие тесты: " + ", ".join(task["tests_touched"]) + ". Не ослабляй и не удаляй проверки, чтобы тесты прошли; объясни каждое изменение в итоге.")
    if task.get("facts") and not brief:
        out += ["Уже сделано и подтверждено инструментами (не повторяй без причины):", "\n".join(f"- {f}" for f in task["facts"])]
    if task.get("failed"):
        out += ["Ещё не исправленные ошибки:", "\n".join(f"- {f}" for f in task["failed"])]
    left = [x for x in plan or [] if x.get("status") != "done"]
    if asks and (not brief or plan and len(left) <= 1):
        out.append("Итоговый ответ должен содержать то, что просит задача: " + " ".join(asks)
                   + (" Приводи только то, что видно в выводе инструментов этой задачи." if plan else ""))
    if extra:
        out.append(extra)
    return "\n".join(out)


LESSONS_SYSTEM = ("Ты разбираешь журнал работы агента над задачей и выписываешь 0–3 урока на будущее: что помешало или помогло "
                  "(пути, команды, окружение, ловушки инструментов). Только обобщаемое и проверенное в журнале, не пересказ задачи, без секретов. "
                  'Ответь только JSON: {"lessons": ["короткий урок", ...]}.')


async def lessons(s: dict, messages: list) -> list:
    q = f"## Задача\n{task_of(messages)}\n\n## Журнал\n{journal(messages, 60)}\n\n## Итог\n{next((m.get('content') or '' for m in reversed(messages) if m['role'] == 'assistant' and m.get('content')), '')[:1500]}"
    try:
        r = {"content": await judge(s, LESSONS_SYSTEM, q, 0.1)}
    except Exception:
        log.warning("lessons call failed", exc_info=True)
        return []
    log.info("lessons: %s", (r.get("content") or "")[:300])
    return [str(x).strip()[:300] for x in (parse_json(r.get("content") or "") or {}).get("lessons") or [] if str(x).strip()][:3]


def add_lessons(cur: str, new: list, limit: int = 12000) -> str:
    have = set(cur.split("\n"))
    lines = [f"- {datetime.now().strftime('%d.%m')} {x}" for x in new if f"- {x}" not in have and not any(x in h for h in have)]
    out = (cur.rstrip() or "# Уроки прошлых задач") + ("\n" + "\n".join(lines) if lines else "")
    while len(out) > limit:
        parts = out.split("\n")
        out = "\n".join(parts[:1] + parts[2:])
    return out + "\n"


CRITIC_SYSTEM = ("Ты строгий проверяющий. Тебе дают задачу пользователя, план, журнал действий агента и его итоговый ответ. "
                 "Реши, выполнена ли задача полностью по каждому требованию: файлы реально созданы, команды реально запускались и прошли, "
                 "ничего не придумано. Отметки в плане не доказательство: шаг, сделанный по журналу, засчитывай, даже если он не отмечен. Если в задаче есть нумерованные пункты, проверь каждый по журналу: невыполненный или не подтверждённый "
                 "журналом пункт добавь в missing с номером («п. 6: …»). Сверь итоговый ответ с журналом и списком изменённых файлов: "
                 "если ответ утверждает то, чего в журнале нет (файл, эндпоинт, проверку, скриншот, запуск), добавь в missing «отчёт: …». "
                 "Ответь только JSON: {\"done\": true|false, \"missing\": [\"что конкретно не сделано или не проверено\", ...]}.")
PLANNER_SYSTEM = ("Ты планировщик для агента-исполнителя (маленькой модели). Разбей задачу пользователя на 3–10 конкретных проверяемых шагов "
                  "в порядке выполнения; в каждом шаге — что сделать и как проверить. Учитывай инструменты: fs_write/fs_edit/fs_read, shell_exec, git, plan_update. "
                  "Ответь только JSON: {\"steps\": [\"шаг\", ...], \"tips\": \"1–3 коротких совета исполнителю\"}.")


def task_of(messages: list) -> str:
    us = [m for m in messages if m["role"] == "user" and not m.get("system") and not m.get("poll")]
    pick = us[:1] + [m for m in us[-2:] if m is not us[0]] if us else []  # the original request plus the latest follow-ups
    return "\n\n".join((m.get("content") or "")[:3000] for m in pick)[-6000:]


def journal(messages: list, limit: int = 40) -> str:
    out = []
    for m in messages[-200:]:
        if m["role"] == "tool":
            c = m.get("content") or ""
            c = c if len(c) <= 500 else c[:150] + " … " + c[-350:]
            out.append(f"- {m.get('toolName')}({(m.get('toolArgs') or '')[:160]}) → {m.get('toolStatus')}: {c}")
    return "\n".join(out[-limit:]) or "(инструменты не вызывались)"


_REPORT = re.compile(r"отчита|отч[её]т|итогов\w*\s+ответ|в\s+ответе|в\s+итоге|в\s+конце", re.I)


def report_asks(text: str) -> list:
    """The sentences of a request that say what the final answer must contain ("В конце коротко отчитайся: …")."""
    text = text or ""
    if text.lstrip().startswith("[Задача от главного агента"):
        text = text.split("]", 1)[-1]  # the subagent's service prefix is not the user's request
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    asks = [re.sub(r"\s+", " ", x).strip()[:400] for x in parts if _REPORT.search(x) and len(x.strip()) > 15]
    keep = sorted(range(len(asks)), key=lambda i: bool(re.fullmatch(r"\[[^\]]*\]", asks[i])))[:3]  # a bracketed line ("[Еженедельный отчёт]") only fills a free slot
    return [asks[i] for i in sorted(keep)]


def task_items(text: str) -> list:
    """The numbered items of a request ("1. …", "2) …"): the critic checks each of them, not only the plan."""
    return [re.sub(r"\s+", " ", m.group(1)).strip()[:300] for m in re.finditer(r"(?m)^\s*\d{1,2}[.)]\s+(\S.*)$", text or "")][:15]


_WRITE_FAILED = ("Ошибка", "Не найдено", "Фрагмент old", "Укажи ", "Патч не применён")
_SHELL_WRITE = re.compile(r"(?:>>?|\btee(?:\s+-a)?)\s*['\"]?((?:/|~|\.|\w)[\w./~-]*\.\w{1,8})\b")


def changed_files(messages: list) -> list:
    """Files the journal shows as written, with the machine: the critic matches the report's claims against them."""
    out = {}
    for m in messages:
        if m.get("role") != "tool" or m.get("toolStatus") != "DONE" or (m.get("content") or "").startswith(_WRITE_FAILED):
            continue
        try:
            a = json.loads(m.get("toolArgs") or "{}")
        except ValueError:
            continue
        if not isinstance(a, dict):
            continue
        n = m.get("toolName") or ""
        if n in ("fs_write", "fs_edit"):
            paths = [a.get("path")]
        elif n == "apply_patch":
            paths = re.findall(r"(?m)^\+\+\+ (?:b/)?(\S+)", a.get("patch") or "")
        elif n in ("shell_exec", "pc_exec"):
            paths = _SHELL_WRITE.findall(a.get("command") or "")
        else:
            continue
        for f in paths:
            if f and not str(f).startswith(("/dev/", "/tmp/", "/proc/")):
                out.pop(f, None)
                out[f] = a.get("machine") or "сервер"
    return [f"{f} ({w})" for f, w in list(out.items())[-40:]]


def required_views(text: str) -> list:
    """Window widths the request asks to look at in a screenshot ("390 px", "1440×900")."""
    if not re.search(r"скриншот|screenshot|окн|viewport|ширин", text or "", re.I):
        return []
    ws = {int(m.group(1)) for m in re.finditer(r"(?<!\d)(\d{3,4})\s*(?:[×xх]\s*\d{3,4}|px\b|пикс)", text, re.I)
          if not re.search(r"(?:высот|height)\D{0,12}$", text[max(0, m.start() - 20):m.start()], re.I)}
    return sorted(w for w in ws if 240 <= w <= 3840)


def views_missing(text: str, messages: list) -> list:
    """Widths the request names but no screenshot of this task was taken at: checked without the critic."""
    seen = set()
    for m in messages:
        if m.get("role") == "tool" and m.get("toolName") == "browser_screenshot" and m.get("toolStatus") == "DONE":
            w = re.search(r"\((\d+)×\d+\)", m.get("content") or "")
            seen.add(int(w.group(1)) if w else 1280)
    return [f"Нет скриншота при ширине окна {w} px, а задача его просит: сделай browser_screenshot(width={w}), посмотри на него и исправь вёрстку."
            for w in required_views(text) if w not in seen]


_AFTER_CLICK = re.compile(r"(?:скриншот|снимок|screenshot)[^.\n]{0,80}(?:после|after)[^.\n]{0,40}(?:клик|нажат|click|переход)"
                          r"|(?:после|after)[^.\n]{0,40}(?:клик|нажат|click|переход)[^.\n]{0,80}(?:скриншот|снимок|screenshot)", re.I)


def claims_unbacked(final: str, messages: list) -> list:
    """Claims of the final report the journal does not back, checked without the critic: a screenshot "after the click"
    needs a click before a screenshot, "N passed" a tool output with it, ruff's "All checks passed" a ruff run that said so."""
    done = [m for m in messages if m.get("role") == "tool" and m.get("toolStatus") == "DONE"]
    out, final = [], final or ""
    if _AFTER_CLICK.search(final):
        clicks = [i for i, m in enumerate(done) if m.get("toolName") in ("browser_click", "browser_press")
                  or (m.get("toolName") == "browser_eval" and ".click(" in (m.get("toolArgs") or ""))]
        if not (clicks and any(m.get("toolName") == "browser_screenshot" for m in done[clicks[0] + 1:])):
            out.append("В итоге сказано, что скриншот снят после клика, но в журнале нет browser_screenshot после browser_click: "
                       "нажми нужный элемент, сними скриншот и посмотри на него, или исправь итог.")
    for n in dict.fromkeys(re.findall(r"\b(\d+) passed\b", final)):
        if not any(re.search(rf"\b{n} passed\b", m.get("content") or "") for m in done):
            out.append(f"В итоге «{n} passed», а ни один запуск тестов в журнале этого не вывел: запусти тесты и приведи их настоящий итог.")
    if re.search(r"ruff[^.\n]{0,60}(?:all checks passed|без ошибок|чист)", final, re.I) and not any(
            "ruff" in (m.get("toolArgs") or "") and "All checks passed" in (m.get("content") or "") for m in done):
        out.append("В итоге сказано, что ruff проходит, но в журнале нет запуска ruff с «All checks passed»: запусти его и исправь замечания.")
    return out


def parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


def judge_settings(s: dict, json_mode: bool = True) -> dict:
    """Settings for planner/critic/lessons calls: the bigger model if set, JSON output mode requested."""
    pm = (s.get("plannerModel") or "").strip()
    return {**s, **({"model": pm} if pm else {}), **({"_json": True} if json_mode else {})}


async def judge(s: dict, system: str, user: str, temperature: float) -> str:
    """A planner/critic/lessons call in JSON mode; when that yields no JSON (some thinking models answer empty), retried once without it."""
    for jm in (True, False):
        r = await llm.chat(judge_settings(s, jm), [{"role": "system", "content": system}, {"role": "user", "content": user}], [], None, None, temperature)
        if parse_json(r.get("content") or "") is not None:
            break
    return r.get("content") or ""


PASSED, FAILED, UNVERIFIED = "PASSED", "FAILED", "UNVERIFIED"


async def verify(s: dict, messages: list, plan: list | None, final: str, task: str = "") -> dict:
    """Checks the final answer against the task: {"status": PASSED|FAILED|UNVERIFIED, "missing": [...]}.
    A critic that fails or answers without a clear verdict is UNVERIFIED, never PASSED.
    messages should be the current run only: in a scheduled chat earlier runs made the same calls, and judging them as
    part of this run made the critic demand "exactly one ssh_exec" after dozens of past runs."""
    plan_s = "\n".join(f"- [{x.get('status')}] {x.get('title')}" for x in plan or []) or "(нет)"
    task = task or task_of(messages)
    items = "\n".join(f"{i}. {x}" for i, x in enumerate(task_items(task), 1))
    files = "\n".join(changed_files(messages))
    q = (f"## Задача\n{task}" + (f"\n\n## Пункты задания (проверь каждый)\n{items}" if items else "")
         + f"\n\n## План\n{plan_s}\n\n## Журнал действий\n{journal(messages, 60)}"
         + (f"\n\n## Файлы, изменённые по журналу\n{files}" if files else "") + f"\n\n## Итоговый ответ агента\n{final[:3000]}")
    try:
        content = await judge(s, CRITIC_SYSTEM, q, 0.1)
    except Exception as e:
        log.warning("critic call failed", exc_info=True)
        return {"status": UNVERIFIED, "missing": [], "reason": f"проверяющая модель не ответила ({type(e).__name__})"}
    log.info("critic: %s", (content or "")[:300])
    d = parse_json(content or "")
    missing = [str(x)[:300] for x in (d or {}).get("missing") or [] if str(x).strip()][:6] if isinstance(d, dict) else []
    if not isinstance(d, dict) or not isinstance(d.get("done"), bool):
        return {"status": FAILED if missing else UNVERIFIED, "missing": missing, "reason": "" if missing else "проверяющая модель не дала вердикт"}
    if d["done"] and not missing:
        return {"status": PASSED, "missing": []}
    return {"status": FAILED, "missing": missing or ["Проверяющий считает задачу невыполненной, но не уточнил, что именно: перепроверь результат."]}


def checks_verdict(task: dict | None) -> dict | None:
    """A failed run_checks decides the verdict without asking the critic: the build or tests are red."""
    c = (task or {}).get("checks") or {}
    if c.get("status") == FAILED:
        return {"status": FAILED, "missing": [f"Проверки не проходят: {c.get('summary', '')}. Исправь ошибки и запусти run_checks снова."]}
    if (task or {}).get("dirty"):
        if c.get("status") == UNVERIFIED and c.get("scope") == "none":
            return {"status": UNVERIFIED, "missing": [], "reason": c.get("summary", "")}  # could not check: not a pass either
        return {"status": FAILED, "missing": ["Код менялся после последней полной проверки: запусти run_checks (без scope=related) и исправь, что упадёт."]}
    return None


def task_with_checks(task: str, state: dict | None) -> str:
    """The task for the critic plus what the Code Engine knows: check status, unchecked edits, changed tests."""
    st, extra = state or {}, []
    if st.get("checks"):
        extra.append(f"Последний run_checks: {st['checks']['summary']}")
    if st.get("dirty"):
        extra.append("После последних правок кода полная проверка (run_checks) не запускалась.")
    if st.get("tests_touched"):
        extra.append("Агент изменил существующие тесты: " + ", ".join(st["tests_touched"]) + " — проверь, что проверки не ослаблены.")
    return task + ("\n\n[Данные Code Engine]\n" + "\n".join(extra) if extra else "")


async def critic(s: dict, messages: list, plan: list | None, final: str, task: str = "") -> list:
    """What is still missing; empty when PASSED or UNVERIFIED (use verify() to tell those apart)."""
    return (await verify(s, messages, plan, final, task))["missing"]


def task_state(task: dict | None, name: str, args: str, status: str, text: str) -> dict:
    """Task state kept outside the history, so compression cannot lose it: the goal plus the latest confirmed tool
    results and the failures not fixed yet. It is shown in the state note on every step."""
    t = dict(task or {})
    head = re.sub(r"\s+", " ", (text or "").strip())[:160]
    try:
        args = json.dumps(json.loads(args), ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        pass
    a = re.sub(r"\s+", " ", args or "")[:100]
    try:
        d = json.loads(args) if args else {}
    except (TypeError, ValueError):
        d = {}
    if isinstance(d, dict) and d.get("machine") and status == "DONE":
        path = str(d.get("cwd") or d.get("path") or "")
        if path and not d.get("cwd") and re.search(r"\.\w{1,5}$", path):
            path = path.rsplit("/", 1)[0] if "/" in path else ""  # a file: its folder is where the work goes on
        t["where"] = {"machine": str(d["machine"])[:60], "path": (path or (t.get("where") or {}).get("path") or "")[:200]}
    if isinstance(d, dict) and status == "DONE":
        _code_state(t, name, d, text or "")
        if project_of(t, name, d):
            t["project"] = project_of(t, name, d)
    if name == "run_checks" and status == "DONE" and re.match(r"run_checks: FAILED", text or ""):
        status = "ERROR"
    if status == "DONE" and re.match(r"exit (?!0\b)-?\d+", text or ""):
        status = "ERROR"  # shell_exec reports a failed command as a normal result starting with its exit code
    if status == "DONE" and isinstance(d, dict):
        _env_state(t, name, d)
    if status == "DONE" and name not in ("plan_update", "message_user", "wait", "ask_user"):
        t["facts"] = ([f for f in t.get("facts") or [] if not f.startswith(f"{name}({a})")] + [f"{name}({a}) → {head}"])
        if len(t["facts"]) > 13:
            t["facts"] = t["facts"][:3] + t["facts"][-10:]  # the first results (setup, paths) matter for the whole task
        t["failed"] = [f for f in t.get("failed") or [] if not f.startswith(f"{name}({a})")]
        t["ok_run"] = t.get("ok_run", 0) + 1
        if t["ok_run"] >= 3:
            t["failed"] = []  # three good steps in a row: the model has moved past those errors
    elif status == "ERROR":
        t["ok_run"] = 0
        t["facts"] = [f for f in t.get("facts") or [] if not f.startswith(f"{name}({a})")]
        t["failed"] = ([f for f in t.get("failed") or [] if not f.startswith(f"{name}({a})")] + [f"{name}({a}) → {head}"])[-4:]
    return t


_VENV_PY = re.compile(r"(?:^|[\s;&|(\"'])((?:[\w.~/-]*/)?\.?venv/bin/python[\d.]*)\b")
_VENV_ACT = re.compile(r"(?:source|\.)\s+((?:[\w.~/-]*/)?\.?venv)/bin/activate\b")
_VENV_NEW = re.compile(r"\bpython[\d.]*\s+-m\s+venv\s+([\w.~/-]+)")
_SERVE = re.compile(r"\b(uvicorn|gunicorn|hypercorn|daphne|flask\s+run|http\.server|runserver|vite|next\s+(?:dev|start)|npm\s+(?:run\s+)?(?:dev|start|preview))\b")
_PORT = re.compile(r"(?:--port[= ]|\s-p\s+|--bind[= ]\S*:|\s-b\s+\S*:|http\.server\s+|runserver\s+\S*:)(\d{2,5})\b")


def _env_state(t: dict, name: str, d: dict):
    """Execution environment taken from commands that succeeded: the machine, the folder, the project's Python and the
    service ports. Commands run in a fresh shell each time, so a `cd` lasts one command; the note says where to go back."""
    if name not in ("shell_exec", "shell_start", "pc_exec"):
        return
    cmd = str(d.get("command") or d.get("cmd") or "")
    host = str(d.get("machine") or "")[:60] or ("VM Mevin" if d.get("vm") else "сервер Mevin")
    e = dict(t.get("env") or {}) if (t.get("env") or {}).get("host") == host else {"host": host}
    base = str(d.get("cwd") or "").strip()
    m = re.match(r"\s*cd\s+([^\s;&|]+)\s*(?:&&|;)", cmd)
    if m:
        base = m[1] if m[1].startswith(("/", "~")) or not base else posixpath.join(base, m[1])
    base = posixpath.normpath(base) if base else ""
    if base and base != ".":
        e["cwd"] = base[:200]
    py = (_VENV_PY.search(cmd) or [None, None])[1] or ((_VENV_ACT.search(cmd) or _VENV_NEW.search(cmd) or [None, None])[1] or "")
    if py:
        py = py if py.endswith(("python",)) or re.search(r"python[\d.]*$", py) else py.rstrip("/") + "/bin/python"
        e["python"] = (py if py.startswith(("/", "~")) or not base or base == "." else posixpath.normpath(posixpath.join(base, py)))[:200]
    if _SERVE.search(cmd):
        e["ports"] = list(dict.fromkeys([*(e.get("ports") or []), *_PORT.findall(cmd)]))[-3:]
    t["env"] = e


def _code_state(t: dict, name: str, d: dict, text: str):
    """Code Engine part of the task state: the last check result, edits not checked yet, existing tests the agent changed."""
    from .checks import is_test
    from .code import lang_of
    if name == "workspace_merge":  # the integration check inside the merge counts like a run_checks
        m = re.search(r"(?m)^run_checks: (\w+) \((\w+)", text or "")
        if text.startswith("Слито"):
            t["dirty"] = True
        if m:
            t["checks"] = {"status": m[1], "scope": m[2], "summary": "workspace_merge → " + m[0][:280]}
            if m[1] == "PASSED" and m[2] == "full":
                t["dirty"] = False
        return
    paths = []
    if name == "apply_patch" and text.startswith("Патч применён"):
        for old, new in re.findall(r"(?m)^--- (\S+)[^\n]*\n\+\+\+ (\S+)", d.get("patch") or ""):
            if old != "/dev/null":
                paths.append(re.sub(r"^[ab]/", "", new if new != "/dev/null" else old))
    elif name in ("fs_edit", "fs_delete") or (name == "fs_write" and d.get("append")):
        paths.append(str(d.get("path") or ""))
    elif name == "fs_write":
        if lang_of(Path(str(d.get("path") or ""))):
            t["dirty"] = True
        return
    if any(lang_of(Path(x)) for x in paths):
        t["dirty"] = True
    touched = [x for x in paths if is_test(x)]
    if touched:
        t["tests_touched"] = list(dict.fromkeys((t.get("tests_touched") or []) + touched))[-10:]
    if name == "run_checks":
        m = re.match(r"run_checks: (\w+) \((\w+)", text)
        if not m and text.startswith("run_checks: UNVERIFIED"):
            t["checks"] = {"status": UNVERIFIED, "scope": "none", "summary": text.split("\n")[0][:300]}
            if "не нашёл, как собирать" in text:
                t["dirty"] = False  # nothing to run: the critic judges the result
        if m:
            t["checks"] = {"status": m[1], "scope": m[2], "summary": text.split("\n")[0][:300]}
            if m[1] == "PASSED" and m[2] == "full" and not d.get("steps") and not d.get("command"):
                t["dirty"] = False


async def plan_with(s: dict, task: str) -> dict | None:
    try:
        r = {"content": await judge(s, PLANNER_SYSTEM, task[:6000], 0.2)}
    except Exception:
        log.warning("planner call failed", exc_info=True)
        return None
    d = parse_json(r.get("content") or "")
    steps = [str(x)[:200] for x in (d or {}).get("steps") or [] if str(x).strip()]
    return {"steps": steps[:10], "tips": str((d or {}).get("tips") or "")[:600]} if steps else None


def relevant(text: str, focus: str, budget: int) -> str:
    """Keeps a long memory/knowledge file within budget: the head plus the lines that share words with the current task."""
    if len(text) <= budget:
        return text
    if not words(focus):
        return text[:budget] + f"\n[…обрезано до {budget} символов; полностью — kb_read]"
    lines = text.split("\n")
    fw = words(focus)
    head, out, size = [], [], 0
    for ln in lines[:8]:
        head.append(ln)
        size += len(ln) + 1
    scored = sorted(((len(words(ln) & fw), i) for i, ln in enumerate(lines[8:], 8) if ln.strip()), key=lambda x: -x[0])
    pick = set()
    for sc, i in scored:
        if sc == 0 or size + len(lines[i]) > budget:
            continue
        pick.add(i)
        size += len(lines[i]) + 1
    body = [lines[i] for i in sorted(pick)]
    return "\n".join(head + body) + f"\n[…показаны строки, относящиеся к задаче: {len(head) + len(body)} из {len(lines)}; полностью — kb_read]"


def apply_mode(s: dict, chat: dict) -> dict:
    """Token modes on top of the settings: lite = economy, normal = optimal, ultra = maximum quality; plus the chat's reasoning override."""
    mode, steps, ctx = chat.get("mode") or s.get("defaultMode") or "normal", int(s.get("maxSteps", 30)), int(s.get("contextChars", 60000))
    if mode == "lite":
        s = {**s, "reasoningEffort": "low", "maxSteps": max(8, steps // 2), "critic": False, "plannerModel": "", "lessons": False,
             "skillHints": False, "diffReview": False, "autoCompress": True, "contextChars": max(20000, ctx // 2)}
    elif mode == "ultra":
        s = {**s, "reasoningEffort": "high", "maxSteps": steps * 2, "critic": True, "contextChars": ctx * 3 // 2}
        if (s.get("ultraModel") or "").strip() and not (chat.get("model") or "").strip():
            s["model"] = s["ultraModel"].strip()
    if chat.get("effort") and chat["effort"] != "auto":
        s = {**s, "reasoningEffort": chat["effort"]}
    return s


def expand_macro(s: dict, text: str) -> str:
    """"/name rest" -> macro text; {args} in the macro is replaced by rest, otherwise rest is appended."""
    t = (text or "").strip()
    if not t.startswith("/"):
        return text
    name, _, rest = t[1:].partition(" ")
    m = next((x for x in s.get("macros") or [] if (x.get("name") or "").strip().lstrip("/").lower() == name.lower()), None)
    if not m or not (m.get("text") or "").strip():
        return text
    body, rest = m["text"].strip(), rest.strip()
    return body.replace("{args}", rest) if "{args}" in body else body + (f"\n\n{rest}" if rest else "")


def skill_hints(skills: list, messages: list, k: int = 3) -> str:
    """Names of installed skills that look relevant to the latest request; the model still loads them via skill_load."""
    q = next((m.get("content") or "" for m in reversed(messages) if m["role"] == "user" and not m.get("system")), "")
    words = {w[:6] for w in re.findall(r"\w{4,}", q.lower())}
    if not words:
        return ""
    def score(x):
        hay = f"{x.get('name', '')} {x.get('description', '')}".lower()
        return sum(w in hay for w in words)
    top = [x for x in sorted((x for x in skills if x.get("enabled")), key=score, reverse=True)[:k] if score(x) >= 2]
    if not top:
        return ""
    return "Возможно, пригодятся навыки (если подходят — загрузи skill_load): " + ", ".join(x.get("dir") or x.get("name") for x in top)


REVIEW_SYSTEM = ("Ты ревьюер кода. Тебе дают дифф перед коммитом и задачу. Ищи только серьёзное: явные баги, сломанный синтаксис, "
                 "удалённый нужный код, секреты в коде, мусор (кэш, временные файлы), правку тестов вместо кода. Мелочи стиля не считаются. "
                 'Ответь только JSON: {"ok": true|false, "issues": ["коротко, с файлом", ...]}.')


async def review_diff(s: dict, diff: str, task: str) -> list:
    raw = await judge(s, REVIEW_SYSTEM, f"## Задача\n{task[:3000]}\n\n## Дифф\n{clip(diff, 30000)}", 0.1)
    d = parse_json(raw) or {}
    return [] if d.get("ok", True) else [str(x) for x in d.get("issues") or []][:8]

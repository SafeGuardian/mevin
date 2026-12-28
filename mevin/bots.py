"""Mevin Bots: long-lived agents that own an outcome. A bot is an agent profile (settings.agents, bot=True) with its own chat,
instructions, memory, allowed secrets and MCP servers; its work runs in child chats; what it can't decide alone goes to the inbox."""
import json

from . import socials
from .scheduler import delivery
from .store import Store, new_id, now_ms
from .tools import P, make_tool

KINDS = ("decision", "review_pr", "merge_pr", "permission", "report", "fyi")

TEMPLATES = [
    {"id": "pr-reviewer", "name": "Ревьюер PR", "icon": "rate_review", "description": "Проверяет PR в ваших репозиториях и ставит замечания к строкам.",
     "instructions": "Ты отвечаешь за качество кода в репозиториях пользователя. Когда тебя просят или по расписанию: найди открытые PR (gh pr list в терминале), "
                     "прочитай дифф (github_pr_diff), найди реальные ошибки, уязвимости и пропущенные крайние случаи, поставь замечания к строкам через "
                     "github_pr_review. Не придирайся к стилю. Итог по каждому PR положи в «Нужно вам» (needs_you kind=review_pr или merge_pr, если PR готов)."},
    {"id": "qa", "name": "QA-инженер", "icon": "bug_report", "description": "Проверяет изменения в браузере и присылает скриншоты.",
     "instructions": "Ты тестируешь веб-приложения пользователя как живой пользователь: открываешь страницы браузером (browser_*), проходишь сценарии, "
                     "делаешь скриншоты. Найденные проблемы описывай шагами воспроизведения. Итог — needs_you kind=report."},
    {"id": "migration", "name": "Ведущий миграции", "icon": "move_down", "description": "Ведёт одну большую миграцию маленькими PR.",
     "instructions": "Ты владеешь одной большой миграцией. Разбей её на маленькие независимые шаги, веди список в своей памяти, каждый шаг делай отдельным PR "
                     "в дочерней задаче (delegate_task). Решения, которые меняют архитектуру, выноси в needs_you kind=decision с рекомендацией."},
    {"id": "analyst", "name": "Аналитик данных", "icon": "query_stats", "description": "Отвечает на вопросы по данным графиком и запросом.",
     "instructions": "Ты отвечаешь на вопросы по данным: пишешь запросы и скрипты в своей машине, строишь графики (matplotlib), показываешь запрос, "
                     "по которому получен ответ. Регулярные сводки — по расписанию."},
    {"id": "ops", "name": "Дежурный по серверам", "icon": "dns", "description": "Следит за серверами: место, сервисы, журналы.",
     "instructions": "Ты дежуришь по серверам пользователя (ssh_exec, remote_exec). Проверяй диск, память, упавшие сервисы и ошибки в журналах. "
                     "Ничего не удаляй и не перезапускай без подтверждения: проси разрешение через needs_you kind=permission. Сводка — kind=report."},
]


def init_db(store: Store):
    store.db.execute("CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY, bot TEXT, chat_id TEXT, kind TEXT, title TEXT, text TEXT, options TEXT, "
                     "recommended TEXT, url TEXT, action TEXT, status TEXT, answer TEXT, snooze_until INTEGER, created_at INTEGER, updated_at INTEGER)")


def bots(s: dict) -> list:
    return [a for a in s.get("agents") or [] if a.get("bot")]


def item(r) -> dict:
    d = dict(r)
    d["options"] = json.loads(d.get("options") or "[]")
    d["action"] = json.loads(d.get("action") or "null")
    return d


def inbox(store: Store, include_closed: bool = False) -> list:
    rows = store.db.execute("SELECT * FROM inbox ORDER BY created_at DESC LIMIT 300")
    t = now_ms()
    out = [item(r) for r in rows]
    for d in out:
        if d["status"] == "snoozed" and (d.get("snooze_until") or 0) <= t:
            d["status"] = "open"
    return out if include_closed else [d for d in out if d["status"] == "open"]


def add(store: Store, bot: str | None, chat_id: str | None, kind: str, title: str, text: str = "", options=None, recommended: str = "",
        url: str = "", action: dict | None = None) -> dict:
    kind = kind if kind in KINDS else "fyi"
    iid, t = new_id(), now_ms()
    store.db.execute("INSERT INTO inbox VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (iid, bot, chat_id, kind, title[:200], text[:8000], json.dumps(options or [], ensure_ascii=False), recommended[:200], url[:500],
                      json.dumps(action) if action else None, "open", None, None, t, t))
    store.add_event("waiting", chat_id, "Нужно вам: " + title[:120], text[:500])
    return get(store, iid)


def get(store: Store, iid: str) -> dict | None:
    r = store.db.execute("SELECT * FROM inbox WHERE id=?", (iid,)).fetchone()
    return item(r) if r else None


def close(store: Store, iid: str, status: str, answer: str = "", snooze_until: int | None = None):
    store.db.execute("UPDATE inbox SET status=?, answer=?, snooze_until=?, updated_at=? WHERE id=?", (status, answer[:4000], snooze_until, now_ms(), iid))


def scoped_mcp(servers: list, prof: dict | None) -> list:
    allowed = (prof or {}).get("mcp") if (prof or {}).get("bot") else None
    return servers if allowed is None else [x for x in servers if x.get("name") in set(allowed)]


class ScopedVault:
    """The vault as a bot sees it: only the entries it was given (all of them when the list is not set)."""

    def __init__(self, vault, allowed, who: str = ""):
        self.v, self.allowed, self.who = vault, None if allowed is None else {str(a).casefold() for a in allowed}, who

    def ok(self, e) -> bool:
        return self.allowed is None or bool(e) and ((e.get("name") or "").casefold() in self.allowed or (e.get("id") or "").casefold() in self.allowed)

    def list(self):
        return [e for e in self.v.list() if self.ok(e)]

    def get(self, n):
        e = self.v.get(n)
        return e if e and self.ok(e) else None

    def secrets(self):
        return self.v.secrets()  # redaction hides every secret, not only this bot's

    def audit(self, entry, use, who=""):
        return self.v.audit(entry, use, who or self.who)

    def __getattr__(self, k):
        return getattr(self.v, k)


def bot_tools(store: Store, sched, prof: dict | None, chat_id: str) -> list:
    bot = (prof or {}).get("id") if (prof or {}).get("bot") else None
    to, extra, here = delivery(sched, chat_id) if bot and sched else (None, {}, "")

    async def needs(a):
        it = add(store, bot, chat_id, a.get("kind") or "fyi", a.get("title") or "Без названия", a.get("text") or "",
                 a.get("options") or [], a.get("recommended") or "", a.get("url") or "")
        return f"Добавлено в «Нужно вам» (id {it['id']}). Ответ пользователя придёт сообщением в этот чат; не жди его, продолжай другую работу или заверши ход."

    async def automation(a):
        if not sched:
            raise ValueError("Расписание недоступно")
        t = sched.save({"title": a.get("title") or "", "prompt": a.get("prompt") or "", "schedule": a.get("schedule") or "", "enabled": False, "agent": bot},
                       deliver=None if a.get("deliver") == "none" else to)
        sent = f"\nРезультат будет приходить в {socials.TITLE[to['platform']]}, в разговор, где попросили." if t["deliver"] else ""
        it = add(store, bot, chat_id, "permission", "Включить автоматизацию: " + t["title"], f"Расписание: {t['schedule']}{sent}\n\n{t['prompt']}",
                 ["Включить", "Отклонить"], "Включить", action={"type": "enable_task", "task": t["id"]})
        return f"Автоматизация {t['id']} создана выключенной; включится после подтверждения пользователя (запрос {it['id']} в «Нужно вам»)."

    out = [make_tool("needs_you", "Положить пункт в список «Нужно вам», когда без пользователя не обойтись: kind=decision (выбор из options, "
                     "recommended — твой вариант), review_pr/merge_pr (url PR), permission (новый доступ, удаление, перезапуск), report/fyi (итог работы).",
                     {"kind": {"type": "string", "enum": list(KINDS)}, "title": P("string", "Коротко, что нужно"), "text": P("string", "Подробности (Markdown)"),
                      "options": {"type": "array", "items": {"type": "string"}, "description": "Варианты для decision/permission"},
                      "recommended": P("string", "Рекомендуемый вариант"), "url": P("string", "Ссылка (PR и т. п.)")}, ["kind", "title"], needs)]
    if bot:
        out.append(make_tool("bot_automation", "Создать свою автоматизацию по расписанию (cron \"0 9 * * *\" или \"every 2h\"). Она включится только после "
                             "подтверждения пользователя." + here, {"title": P("string", "Название"), "prompt": P("string", "Что делать при каждом запуске"),
                                                            "schedule": P("string", "Расписание"), **extra}, ["prompt", "schedule"], automation))
    return out

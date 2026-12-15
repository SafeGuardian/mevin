"""Background tasks: `schedule` is a cron expression ("0 9 * * *"), "every 30m|2h|1d", or "once" (run at next_run)."""
import asyncio
import logging
import re
from datetime import datetime


from .store import Store, new_id, now_ms
from .tools import P, make_tool

log = logging.getLogger("mirage.scheduler")


def next_run(schedule: str, after_ms: int | None = None) -> int | None:
    base = (after_ms or now_ms()) / 1000
    sch = (schedule or "").strip().lower()
    if sch in ("", "once", "manual"):
        return None
    m = re.fullmatch(r"every\s+(\d+)\s*([mhd])", sch)
    if m:
        return int((base + int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]) * 1000)
    try:
        from croniter import croniter
    except ImportError:
        raise ValueError("Расписания cron требуют pip install 'mevin[cron]'") from None
    if not croniter.is_valid(schedule):
        raise ValueError("Расписание: cron (\"0 9 * * *\"), \"every 30m|2h|1d\" или \"once\"")
    return int(croniter(schedule, datetime.fromtimestamp(base).astimezone()).get_next(float) * 1000)


def task_dict(r) -> dict:
    d = dict(r)
    d["enabled"] = bool(d["enabled"])
    d["notify"] = bool(d["notify"])
    return d


class Scheduler:
    def __init__(self, store: Store, runner):
        self.store, self.runner = store, runner

    def list(self) -> list:
        return [task_dict(r) for r in self.store.db.execute("SELECT * FROM tasks ORDER BY created_at DESC")]

    def get(self, tid: str):
        r = self.store.db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return task_dict(r) if r else None

    def save(self, data: dict, tid: str | None = None) -> dict:
        cur = self.get(tid) if tid else None
        t = {**(cur or {}), **{k: v for k, v in data.items() if k in ("title", "prompt", "schedule", "enabled", "notify", "next_run", "agent")}}
        t["agent"] = t.get("agent") or None
        t.setdefault("schedule", "once"); t.setdefault("enabled", True); t.setdefault("notify", True)
        if not t.get("prompt"):
            raise ValueError("Нужен prompt")
        t["title"] = t.get("title") or t["prompt"].splitlines()[0][:60]
        if "next_run" not in data or not data.get("next_run"):
            t["next_run"] = next_run(t["schedule"]) if t["schedule"] not in ("once", "manual", "") else (cur or {}).get("next_run")
        if not cur:
            t["id"] = new_id()
            t["chat_id"] = self._chat(t)
            t["created_at"] = now_ms()
        elif self.store.chat(t["chat_id"]) is not None:
            self.runner.update(t["chat_id"], lambda c: c.update(agentId=t["agent"]))
        t["updated_at"] = now_ms()
        self.store.db.execute(
            "INSERT INTO tasks(id,title,prompt,schedule,chat_id,enabled,next_run,last_run,last_status,notify,created_at,updated_at,agent) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET agent=excluded.agent, title=excluded.title, prompt=excluded.prompt, schedule=excluded.schedule, enabled=excluded.enabled, next_run=excluded.next_run, notify=excluded.notify, updated_at=excluded.updated_at",
            (t["id"], t["title"], t["prompt"], t["schedule"], t["chat_id"], int(bool(t["enabled"])), t.get("next_run"), t.get("last_run"), t.get("last_status"), int(bool(t["notify"])), t["created_at"], t["updated_at"], t["agent"]))
        return self.get(t["id"])

    def _chat(self, t) -> str:
        c = self.store.create_chat(t["title"])
        if t.get("agent"):
            bot = next((a for a in self.store.settings().get("agents") or [] if a.get("id") == t["agent"] and a.get("bot")), None)
            self.runner.update(c["id"], lambda x: x.update(agentId=t["agent"], **({"parentId": bot["chatId"]} if bot and bot.get("chatId") else {})))
        return c["id"]

    def delete(self, tid: str):
        self.store.db.execute("DELETE FROM tasks WHERE id=?", (tid,))

    def run_now(self, tid: str) -> bool:
        t = self.get(tid)
        if not t:
            return False
        if self.store.chat(t["chat_id"]) is None:
            t["chat_id"] = self._chat(t)
            self.store.db.execute("UPDATE tasks SET chat_id=? WHERE id=?", (t["chat_id"], tid))
        if t["chat_id"] in self.runner.running():
            return False
        self.store.db.execute("UPDATE tasks SET last_run=?, last_status='running' WHERE id=?", (now_ms(), tid))

        def done(status, final):
            self.store.db.execute("UPDATE tasks SET last_status=? WHERE id=?", (status, tid))
            if hasattr(self.runner, "task_done"):
                self.runner.task_done(tid, status)
            if t.get("agent") and getattr(self.runner, "socials", None):
                self.runner.socials.report(t["agent"], t["title"], status, final)
        return self.runner.send(t["chat_id"], t["prompt"], task_title=t["title"], on_done=done)

    def dispatch_workflow(self, task: dict, workflow_run=None, workflow_node=None):
        """Start the reviewed schedule's prompt in a fresh chat; never reuse an old schedule chat."""
        if getattr(self.runner,"draining",False) or len(self.runner.running()) >= 8:
            return None
        aid = task.get("agent")
        if aid and not any(a.get("id") == aid for a in self.store.settings().get("agents") or []):
            return None
        c = self.store.create_chat(task["title"])
        if aid or workflow_run:
            self.runner.update(c["id"],lambda x:x.update(agentId=aid,workflowRun=workflow_run,workflowNode=workflow_node))
        # A normal user goal, but no macro expansion or external event interpolation.
        if not self.runner.send(c["id"], task["prompt"], task_title=task["title"], expand_macros=False):
            return None
        return c["id"]

    async def loop(self):
        while True:
            try:
                for t in self.list():
                    if t["enabled"] and t["next_run"] and t["next_run"] <= now_ms() and t["chat_id"] not in self.runner.running():
                        nr = None
                        try:
                            nr = next_run(t["schedule"])
                        except ValueError:
                            pass
                        self.store.db.execute("UPDATE tasks SET next_run=?, enabled=? WHERE id=?", (nr, int(nr is not None), t["id"]))
                        self.run_now(t["id"])
            except Exception:
                log.exception("scheduler tick failed")
            try:
                if hasattr(self.runner,"engines"):
                    self.runner.engines.workflow_tick(self)
                    from .task_registry import reminders
                    reminders(self.runner.engines)
            except Exception:
                log.exception("workflow tick failed")
            await asyncio.sleep(20)


def task_tools(sched: Scheduler, agents: list, me: dict | None) -> list:
    """Lets an agent set up its own background routines (Grok-style autonomy)."""
    def aid(name):
        if not name:
            return me["id"] if me else None
        if name.lower() in ("main", "главный"):
            return None
        a = next((x for x in agents if name.lower() in (x["id"].lower(), (x.get("name") or "").lower())), None)
        if not a:
            raise ValueError(f"Нет агента «{name}». Есть: " + ", ".join(x.get("name") or x["id"] for x in agents))
        return a["id"]

    def who(i):
        return next((x.get("name") for x in agents if x["id"] == i), None) or "главный"

    async def create(a):
        t = sched.save({"title": a.get("title") or "", "prompt": a.get("prompt") or "", "schedule": a.get("schedule") or "once",
                        "agent": aid(a.get("agent")), "enabled": True,
                        **({"next_run": now_ms()} if (a.get("schedule") or "once") == "once" else {})})
        return f"Задача {t['id']} «{t['title']}» для агента {who(t['agent'])}: {t['schedule']}, следующий запуск {datetime.fromtimestamp(t['next_run'] / 1000).astimezone():%Y-%m-%d %H:%M}" if t["next_run"] else f"Задача {t['id']} создана"

    async def lst(a):
        ts = sched.list()
        return "\n".join(f"- {t['id']} «{t['title']}» [{who(t.get('agent'))}] {t['schedule']}{'' if t['enabled'] else ' (выкл)'} последний: {t.get('last_status') or '—'}" for t in ts) or "Задач нет"

    async def stop(a):
        t = sched.get(a.get("id", ""))
        if not t:
            raise ValueError("Нет такой задачи, см. list_tasks")
        sched.save({"enabled": False}, t["id"])
        return f"Задача «{t['title']}» выключена (удалить её может пользователь)"

    return [
        make_tool("schedule_task", "Создать фоновую задачу на сервере: агент выполнит prompt по расписанию сам, даже без пользователя, и пришлёт уведомление. "
                  "Используй для регулярных проверок, отчётов, мониторинга. schedule: cron (\"0 9 * * *\"), \"every 30m|2h|1d\" или \"once\" (сразу, один раз).",
                  {"title": P("string", "Короткое название"), "prompt": P("string", "Полная инструкция, что сделать при каждом запуске"),
                   "schedule": P("string", "cron, every Nm|h|d или once"), "agent": P("string", "Имя агента-исполнителя (по умолчанию — ты сам)")},
                  ["prompt", "schedule"], create),
        make_tool("list_tasks", "Список фоновых задач сервера и их исполнителей", {}, [], lst),
        make_tool("disable_task", "Выключить фоновую задачу по id", {"id": P("string", "id задачи")}, ["id"], stop),
    ]

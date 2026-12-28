import asyncio

from mevin import main
from mevin.scheduler import task_tools
from test_api import client  # noqa: F401


def test_agent_schedules_own_routine(client):  # noqa: F811
    st, sched = main.store, main.sched
    agents = [{"id": "r1", "name": "Аналитик", "role": "крипта"}]
    t = {x.name: x for x in task_tools(sched, agents, agents[0])}
    out = asyncio.run(t["schedule_task"].run({"title": "BTC", "prompt": "проверь BTC", "schedule": "every 2h"}))
    assert "Аналитик" in out
    task = next(x for x in sched.list() if x["title"] == "BTC")
    assert task["agent"] == "r1" and st.chat(task["chat_id"])["agentId"] == "r1"
    out = asyncio.run(t["schedule_task"].run({"title": "Отчёт", "prompt": "x", "schedule": "0 9 * * *", "agent": "main"}))
    assert "главный" in out
    assert "[Аналитик] every 2h" in asyncio.run(t["list_tasks"].run({}))
    asyncio.run(t["disable_task"].run({"id": task["id"]}))
    assert sched.get(task["id"])["enabled"] is False


def test_with_workflows_on_a_new_schedule_waits_for_approval(client, tmp_path):  # noqa: F811
    from mevin import bots
    from mevin.ops import Engines, validate_config
    from mevin.store import Store
    st = Store(tmp_path)
    st.set_protected("optionalEngines", validate_config({"modules": {"events": True, "workflows": True}}))
    e = Engines(st)
    assert e.permission(None, "schedule_task") and e.permission(None, "bot_automation") and not e.permission(None, "disable_task")
    sched = main.sched
    t = {x.name: x for x in task_tools(sched, [], None, "c1", approve=True)}
    out = asyncio.run(t["schedule_task"].run({"title": "Утро", "prompt": "сводка", "schedule": "0 9 * * *"}))
    task = next(x for x in sched.list() if x["title"] == "Утро")
    assert task["enabled"] is False and "подтверждения" in out
    item = next(i for i in bots.inbox(main.store) if (i.get("action") or {}).get("task") == task["id"])
    assert item["action"]["type"] == "enable_task"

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

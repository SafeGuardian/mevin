import os
import asyncio
import json
import time
import pytest

from mevin import agent, llm, main
from test_api import client  # noqa: F401


def _fake(steps):
    calls = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        calls.append(messages)
        names = {t["function"]["name"] for t in tools}
        assert {"message_user", "wait", "plan_update", "shell_start", "git"} <= names
        return steps(messages)
    return fake, calls


def _setup():
    s = main.store.settings()
    main.store.save_settings({**s, "autoMemory": False, "toolSelect": False, "critic": False, "autoTest": False})


def call(name, **args):
    return {"content": "", "reasoning": "", "tool_calls": [{"id": "c" + str(time.time_ns()), "name": name, "arguments": json.dumps(args)}]}


def text(t):
    return {"content": t, "reasoning": "", "tool_calls": []}


def test_message_user_block_waits_and_resumes(client, monkeypatch):  # noqa: F811
    _setup()

    def steps(ms):
        last = ms[-1]
        if last["role"] == "user" and last["content"] == "сделай":
            return call("message_user", message="Какой цвет?", block=True)
        return text("Готово: " + last["content"])
    fake, calls = _fake(steps)
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай")
        await main.runner.tasks[c["id"]]
        st = main.store.chat(c["id"])
        assert st["waiting"] == "Какой цвет?" and main.runner.status(st) == "waiting"
        assert len(calls) == 1
        ev = [e for e in main.store.events(0) if e["chat_id"] == c["id"]]
        assert [e["kind"] for e in ev] == ["waiting"]
        main.runner.send(c["id"], "синий")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert "waiting" not in c and c["messages"][-1]["content"] == "Готово: синий"


def test_wait_sleeps_and_wakes_on_shell_exit(client, monkeypatch):  # noqa: F811
    _setup()

    def steps(ms):
        last = ms[-1]
        if last["role"] == "user" and last["content"] == "собери":
            return call("shell_start", id="build", command="sleep 2; echo BUILD-OK")
        if last["role"] == "tool" and "build" in last["content"] and "запущена" in last["content"]:
            return call("wait", shell_id="build", reason="сборка")
        if last["role"] == "tool":
            return text("сплю")
        return text("итог: " + ("BUILD-OK" if "BUILD-OK" in last["content"] else "нет"))
    fake, calls = _fake(steps)
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "собери")
        await main.runner.tasks[c["id"]]
        assert main.runner.status(main.store.chat(c["id"])) == "sleeping"
        for _ in range(50):
            await asyncio.sleep(0.1)
            t = main.runner.tasks.get(c["id"])
            if t and main.store.chat(c["id"]).get("sleep") is None:
                await t
                break
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    wake = [m for m in c["messages"] if m.get("system")]
    assert wake and "build" in wake[0]["content"] and c["messages"][-1]["content"] == "итог: BUILD-OK"
    assert main.runner._waits() == {}


def test_timer_wait_persists_and_webhook(client, monkeypatch):  # noqa: F811
    _setup()
    monkeypatch.setattr(llm, "chat", _fake(lambda ms: call("wait", webhook=True, minutes=30) if ms[-1]["content"] == "жди" else text("ок " + ms[-1]["content"][:40]))[0])

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "жди")
        await main.runner.tasks[c["id"]]
        return c["id"]
    cid = asyncio.run(go())
    w = main.runner._waits()[cid]
    assert w["until"] > time.time() * 1000 + 25 * 60_000 and w["hook"]
    listed = next(x for x in client.get("/api/chats").json() if x["id"] == cid) if client.post("/api/login", json={"password": "pw"}).status_code == 200 else None
    assert listed["status"] == "sleeping"
    assert client.post("/api/hooks/nope", content=b"x").status_code == 404
    assert client.post(f"/api/hooks/{w['hook']}", content=b"deploy done").status_code == 200
    for _ in range(50):
        if main.store.chat(cid)["messages"][-1]["role"] == "assistant" and not main.store.chat(cid)["messages"][-1].get("streaming"):
            break
        time.sleep(0.05)
    assert "пришёл вебхук" in main.store.chat(cid)["messages"][-1]["content"]


def test_plan_and_playbooks_api(client, monkeypatch):  # noqa: F811
    _setup()
    monkeypatch.setattr(llm, "chat", _fake(lambda ms: call("plan_update", items=[{"title": "A", "status": "done"}, {"title": "B", "status": "in_progress"}])
                                          if ms[-1]["role"] == "user" else text("ок"))[0])
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.put("/api/playbooks/p1", json={"title": "Деплой", "description": "как", "body": "1. собрать"}).json()
    assert r["title"] == "Деплой" and client.get("/api/playbooks").json()[0]["id"] == "p1"
    cid = client.post("/api/playbooks/p1/run", json={"input": "ветка main"}).json()["chatId"]
    for _ in range(50):
        c = main.store.chat(cid)
        if c.get("plan"):
            break
        time.sleep(0.05)
    assert c["title"] == "Деплой" and "ветка main" in c["messages"][0]["content"]
    assert [x["status"] for x in c["plan"]] == ["done", "in_progress"]


def test_shell_api(client):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    m = client.post("/api/shells", json={"id": "t1", "command": "read x; echo got:$x"}).json()
    assert m["id"] == "t1"
    assert client.post("/api/shells/t1/input", json={"text": "hi\n"}).json()["ok"]
    for _ in range(40):
        r = client.get("/api/shells/t1").json()
        if not r["running"]:
            break
        time.sleep(0.05)
    assert "got:hi" in r["text"] and r["exitCode"] == 0
    assert client.get("/api/workspace").json()["dir"] is True
    assert client.get("/api/workspace", params={"path": "../.."}).status_code in (400, 404)


def test_v2_proxy_keeps_no_cookies(monkeypatch):
    import httpx
    from mevin import v2

    def handler(req):
        if req.url.path == "/api/login":
            return httpx.Response(200, json={"ok": True}, headers={"set-cookie": "mirage_session=SECRET; Path=/; HttpOnly"})
        return httpx.Response(200, json={"cookie": req.headers.get("cookie")})
    monkeypatch.setattr(v2, "client", httpx.AsyncClient(base_url="http://up", transport=httpx.MockTransport(handler), cookies=v2._NoJar()))
    from fastapi.testclient import TestClient
    with TestClient(v2.app) as a:
        r = a.post("/api/login", json={"password": "x"})
        assert "mirage_session=SECRET" in r.headers["set-cookie"]
    with TestClient(v2.app) as b:
        assert b.get("/api/me").json()["cookie"] is None


def test_shell_switch_hides_shell_and_git(client):  # noqa: F811
    from mevin.devin_tools import session_tools
    names = {t.name for t in session_tools(main.runner, "x", 0, shell=False)}
    assert "plan_update" in names and "message_user" in names and not names & {"shell_start", "shell_output", "git"}


def test_paused_scheduled_run_completes_after_reply(client, monkeypatch):  # noqa: F811
    _setup()
    monkeypatch.setattr(llm, "chat", _fake(lambda ms: call("message_user", message="Подтверди", block=True) if ms[-1]["content"] == "отчёт" else text("сделано"))[0])
    done = []

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "отчёт", task_title="Утренний отчёт", on_done=lambda st, fin: done.append(st))
        assert await main.runner.tasks[c["id"]] == "paused"
        assert done == [] and main.runner.pending[c["id"]][0] == "Утренний отчёт"
        main.runner.send(c["id"], "да")
        assert await main.runner.tasks[c["id"]] == "ok"
    asyncio.run(go())
    assert done == ["ok"]


def test_shell_wake_retried_while_chat_busy(client, monkeypatch):  # noqa: F811
    c = main.store.create_chat()
    main.runner.sleep(c["id"], shell="gone")
    started = []
    monkeypatch.setattr(main.runner, "start", lambda cid, title=None, on_done=None: started.append(cid) or True)
    monkeypatch.setattr(main.runner, "running", lambda: [c["id"]])
    main.runner._shell_exit("gone", 0)
    assert started == [] and c["id"] in main.runner._waits()
    monkeypatch.setattr(main.runner, "running", lambda: [])
    assert main.runner._wake_due(c["id"], main.runner._waits()[c["id"]])
    assert started == [c["id"]] and "gone" in main.store.chat(c["id"])["messages"][-1]["content"]


def test_new_scheduled_run_supersedes_paused_one(client, monkeypatch):  # noqa: F811
    _setup()
    monkeypatch.setattr(llm, "chat", _fake(lambda ms: call("message_user", message="?", block=True) if ms[-1]["content"] == "отчёт" else text("ok"))[0])
    first, second = [], []

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "отчёт", on_done=lambda st, fin: first.append(st))
        assert await main.runner.tasks[c["id"]] == "paused"
        main.runner.send(c["id"], "привет", on_done=lambda st, fin: second.append(st))
        await main.runner.tasks[c["id"]]
        main.runner.send(c["id"], "ещё")
        await main.runner.tasks[c["id"]]
    asyncio.run(go())
    assert first == ["superseded"] and second == ["ok"]


def test_many_skills_are_searched_not_listed(client):  # noqa: F811
    from mevin.store import render_skill
    from mevin.tools import build_tools
    for i in range(300):
        main.store.put_skill(f"s{i}", {"SKILL.md": render_skill(f"s{i}", f"Описание навыка номер {i} " + "x" * 40, "тело")}, b64=False)
    main.store.put_skill("pdf-tools", {"SKILL.md": render_skill("pdf-tools", "Работа с PDF: извлечь текст, склеить", "тело")}, b64=False)
    sp = agent.system_prompt(main.store, {"skill_search"}, [], None)
    assert "Установлено навыков: 301" in sp and "Описание навыка номер 5 " not in sp
    t = next(t for t in build_tools(main.store) if t.name == "skill_search")
    assert asyncio.run(t.run({"query": "склеить pdf"})).startswith("- pdf-tools")


def test_message_sent_mid_run_is_queued_then_delivered(client, monkeypatch):  # noqa: F811
    _setup()
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append([m["role"] for m in messages[1:]])
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "долгая":
            return call("wait", minutes=0.02)
        if last["role"] == "tool":
            return text("готово")
        return text("ответ: " + last["content"][-20:])
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "долгая")
        await asyncio.sleep(0.3)
        assert main.runner.send(c["id"], "и ещё вот это") is True
        st = main.store.chat(c["id"])
        assert st["messages"][-1].get("queued") or st["messages"][-2].get("queued")
        await main.runner.tasks[c["id"]]
        for _ in range(30):
            await asyncio.sleep(0.05)
            t = main.runner.tasks[c["id"]]
            if t.done():
                break
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    ms = c["messages"]
    assert not any(m.get("queued") for m in ms)
    q = next(i for i, m in enumerate(ms) if m.get("content") == "и ещё вот это")
    assert ms[q].get("midRun") and ms[q - 1]["role"] == "tool"
    assert ms[-1]["content"].startswith("ответ:") and "и ещё вот это" in ms[-1]["content"]
    assert all(r.count("tool") <= r.count("assistant") for r in seen)


def test_history_alternates_roles():
    h = agent.alternate([{"role": "user", "content": "a"}, {"role": "assistant", "content": ""}, {"role": "assistant", "content": ""},
                         {"role": "user", "content": "b"}, {"role": "assistant", "content": "x"},
                         {"role": "assistant", "content": "y", "tool_calls": [{"id": "1"}]}, {"role": "tool", "content": "r"}])
    assert [m["role"] for m in h] == ["user", "assistant", "tool"]
    assert h[0]["content"] == "a\n\nb" and h[1]["content"] == "x\n\ny" and h[1]["tool_calls"]


def test_shell_cwd_accepts_workspace_prefix(client):  # noqa: F811
    from mevin.tools import build_tools
    (main.store.workspace / "proj").mkdir()
    t = next(t for t in build_tools(main.store) if t.name == "shell_exec")
    assert asyncio.run(t.run({"command": "pwd", "cwd": "workspace/proj"})).rstrip().endswith("/workspace/proj")
    assert "Нет папки" in asyncio.run(t.run({"command": "pwd", "cwd": "nope"}))


def test_shell_cwd_accepts_workspace_prefix(client):  # noqa: F811
    from mevin.tools import build_tools
    (main.store.workspace / "proj").mkdir()
    t = next(t for t in build_tools(main.store) if t.name == "shell_exec")
    assert asyncio.run(t.run({"command": "pwd", "cwd": "workspace/proj"})).rstrip().endswith("/workspace/proj")
    assert "Нет папки" in asyncio.run(t.run({"command": "pwd", "cwd": "nope"}))


def test_recover_tool_calls_from_text():
    names = {"fs_write", "shell_exec"}
    r = agent.recover_tool_calls({"content": 'Пишу файл.\n```json\n{"name": "fs_write", "arguments": {"path": "workspace/a.py", "content": "x = {1: 2}\\n"}}\n```', "tool_calls": []}, names)
    assert r["tool_calls"][0]["name"] == "fs_write" and json.loads(r["tool_calls"][0]["arguments"])["content"] == "x = {1: 2}\n"
    assert r["content"] == "Пишу файл."
    r = agent.recover_tool_calls({"content": '<tool_call>{"name": "shell_exec", "arguments": "{\\"command\\": \\"ls\\"}"}</tool_call>', "tool_calls": []}, names)
    assert r["tool_calls"][0]["arguments"] == '{"command": "ls"}' and r["content"] == ""
    plain = {"content": 'Пример JSON: {"a": 1} и {"name": "unknown", "arguments": {}}', "tool_calls": []}
    assert agent.recover_tool_calls(plain, names) == plain


def test_error_message_unwraps_task_group():
    import httpx
    e = BaseExceptionGroup("unhandled errors in a TaskGroup", [BaseExceptionGroup("x", [httpx.ReadError("oops")])])
    assert "Связь с моделью" in agent.root_error(e)


def test_fs_edit_grep_and_autocheck(client):  # noqa: F811
    from mevin.tools import build_tools
    t = {x.name: x for x in build_tools(main.store)}
    run = lambda n, **a: asyncio.run(t[n].run(a))  # noqa: E731
    r = run("fs_write", path="workspace/p/m.py", content="def f(x):\n    return x + 1\n")
    assert "Проверка синтаксиса: OK" in r
    assert "   2|     return x + 1" in run("fs_read", path="workspace/p/m.py")
    assert "строка 2" in run("fs_edit", path="workspace/p/m.py", old="   2|     return x + 1", new="    return x + 2")
    assert (main.store.workspace / "p/m.py").read_text() == "def f(x):\n    return x + 2\n"
    assert "SyntaxError в строке 2" in run("fs_edit", path="workspace/p/m.py", old="return x + 2", new="return (x + 2")
    assert "не найден" in run("fs_edit", path="workspace/p/m.py", old="nothing here", new="x")
    assert "workspace/p/m.py:1: def f(x):" in run("grep", pattern=r"def \w+", path="workspace/p")


def test_autotests_run_after_edit(client):  # noqa: F811
    from mevin.tools import build_tools
    main.store.save_settings({**main.store.settings(), "autoTest": True})
    t = {x.name: x for x in build_tools(main.store)}
    d = main.store.workspace / "q"
    d.mkdir()
    (d / ".git").mkdir()
    (d / "test_a.py").write_text("import unittest\nfrom a import f\nclass T(unittest.TestCase):\n    def test(self):\n        self.assertEqual(f(), 1)\n")
    r = asyncio.run(t["fs_write"].run({"path": "workspace/q/a.py", "content": "def f():\n    return 2\n"}))
    assert "Автотесты" in r and "код 1" in r
    r = asyncio.run(t["fs_edit"].run({"path": "workspace/q/a.py", "old": "return 2", "new": "return 1"}))
    assert "всё зелёное" in r


def test_validate_and_loop_guard():
    from mevin import smart
    from mevin.tools import P, make_tool
    tool = make_tool("fs_write", "", {"path": P("string", ""), "content": P("string", ""), "append": P("boolean", "")}, ["path", "content"], None)
    args, bad = smart.validate(tool, '{"content": "x"}')
    assert args is None and "path" in bad
    args, bad = smart.validate(tool, '{"path": "a", "content": 5, "append": "true"}')
    assert not bad and args == {"path": "a", "content": "5", "append": True}
    g = smart.LoopGuard()
    assert g.note("shell_exec", '{"command":"x"}', "DONE", "exit 1\nboom") == ""
    assert "уже 2 раз" in g.note("shell_exec", '{"command":"x"}', "DONE", "exit 1\nboom")


def test_select_tools_keeps_core_and_relevant(client):  # noqa: F811
    from mevin import smart
    from mevin.tools import make_tool
    tools = [make_tool(n, d, {}, [], None) for n, d in [("fs_read", ""), ("shell_exec", ""), ("browser_open", "Открыть страницу в браузере")] +
             [(f"mcp_x__t{i}", "Посчитать что-то") for i in range(40)] + [("mcp_Weather__now", "Погода сейчас в городе")]]
    sel, rest = smart.select_tools(tools, [{"role": "user", "content": "какая погода в Москве и открой сайт в браузере"}], None)
    names = {t.name for t in sel}
    assert {"fs_read", "shell_exec", "browser_open", "mcp_Weather__now"} <= names and len(sel) < 25 and rest
    tools += [make_tool(n, "", {}, [], None) for n in ("pc_list", "pc_exec", "pc_sync")]
    sel, _ = smart.select_tools(tools, [{"role": "user", "content": "подключись к пк, там дальше собирай"}], None)
    assert {"pc_list", "pc_exec", "pc_sync"} <= {t.name for t in sel}
    sel, _ = smart.select_tools(tools, [{"role": "user", "content": "нажми кнопку"}], None)
    assert "pc_exec" not in {t.name for t in sel}


def test_critic_sends_agent_back(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "critic": True})
    state = {"crit": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"].startswith("Ты строгий проверяющий"):
            state["crit"] += 1
            return text('{"done": false, "missing": ["README не создан"]}' if state["crit"] == 1 else '{"done": true}')
        last = messages[-1]
        if last["role"] == "user" and last["content"].startswith("[Проверка"):
            return call("fs_write", path="workspace/r/README.md", content="hi")
        n = sum(m["role"] == "tool" for m in messages)
        if n < 3:
            return call("fs_list", path="")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай проект")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert state["crit"] == 2 and (main.store.workspace / "r/README.md").exists()
    assert any(m.get("system") and "README не создан" in m["content"] for m in c["messages"])


def test_critic_pass_ticks_plan_without_a_nudge(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "critic": True})
    state = {"crit": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"].startswith("Ты строгий проверяющий"):
            state["crit"] += 1
            return text('{"done": true}')
        n = sum(m["role"] == "tool" for m in messages)
        if n == 0:
            return call("plan_update", items=[{"title": "A", "status": "in_progress"}, {"title": "B", "status": "pending"}])
        if n < 4:
            return call("fs_list", path="")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай проект")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert state["crit"] == 1
    assert not any(m.get("system") and "остались невыполненные шаги" in m["content"] for m in c["messages"])
    assert [x["status"] for x in c["plan"]] == ["done", "done"]


def test_relevant_memory_trim():
    from mevin import smart
    mem = "# Память\n" + "\n".join(f"- факт номер {i} про разное" for i in range(500)) + "\n- Пользователь любит Python и pytest"
    out = smart.relevant(mem, "напиши тесты pytest на Python", 2000)
    assert len(out) < 2300 and "любит Python и pytest" in out


def test_fold_clip_and_text_call():
    from mevin import smart
    out = [{"role": "tool", "content": "x" * 2000} for _ in range(13)]
    f = smart.fold([dict(m) for m in out])
    assert sum("свёрнуто" in m["content"] for m in f) == 6 and f[-1]["content"] == "x" * 2000
    c = smart.clip("a" * 100 + "END", 60)
    assert c.endswith("END") and "пропущено" in c
    assert smart.text_call('{"name": "fs_read", "arguments": {broken', {"fs_read"}) == "fs_read"
    assert smart.text_call('{"name": "nope"}', {"fs_read"}) == ""


def test_guard_flip_flop_and_escalate():
    from mevin import smart
    g = smart.LoopGuard()
    a = json.dumps({"path": "p.py", "old": "A", "new": "B"})
    b = json.dumps({"path": "p.py", "old": "B", "new": "A"})
    assert g.note("fs_edit", a, "DONE", "ok") == ""
    assert "по кругу" in g.note("fs_edit", b, "DONE", "ok")
    red = "Изменено\nАвтотесты (-m unittest, код 1):\nFAIL"
    for i in range(3):
        w = g.note("fs_edit", json.dumps({"path": "p.py", "old": f"x{i}", "new": f"y{i}"}), "DONE", red)
    assert "трёх правок" in w
    assert g.escalate() and not g.escalate()


def test_repo_map_and_regression_hint(client):  # noqa: F811
    import subprocess
    from mevin.tools import build_tools
    main.store.save_settings({**main.store.settings(), "autoTest": True})
    t = {x.name: x for x in build_tools(main.store)}
    d = main.store.workspace / "rg"
    d.mkdir()
    (d / "test_a.py").write_text("import unittest\nfrom a import f, g\nclass T(unittest.TestCase):\n    def test_f(self):\n        self.assertEqual(f(), 1)\n"
                                 "    def test_g(self):\n        self.assertEqual(g(), 2)\n")
    (d / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    subprocess.run("git init -q && git add -A && git -c user.email=a@b -c user.name=t commit -qm init", shell=True, cwd=d, check=True)
    r = asyncio.run(t["fs_edit"].run({"path": "workspace/rg/a.py", "old": "return 2", "new": "return 2  # same"}))
    assert "всё зелёное" in r
    r = asyncio.run(t["fs_edit"].run({"path": "workspace/rg/a.py", "old": "return 1", "new": "return 5"}))
    assert "Тесты стали хуже" in r and "refs/mirage/checkpoint -- a.py" in r
    subprocess.run("git checkout refs/mirage/checkpoint -- a.py", shell=True, cwd=d, check=True)
    assert "return 1" in (d / "a.py").read_text()
    m = asyncio.run(t["repo_map"].run({"path": "workspace/rg"}))
    assert "a.py" in m and "f():1" in m and "class T:3 [test_f, test_g]" in m and ".git" not in m


def test_stable_prefix_state_tail_and_escalation(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "toolSelect": True, "plannerModel": "big", "model": "small"})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append((settings["model"], messages[0]["content"], messages[-1]["content"]))
        n = len(seen)
        if n == 1:
            return call("plan_update", items=[{"title": "шаг", "status": "in_progress"}])
        if n <= 5:
            return call("shell_exec", command="false")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    models = [x[0] for x in seen]
    assert "big" in models and models[0] == "small"
    assert len({x[1] for x in seen[1:]}) == 1  # system prompt unchanged step to step
    assert "[Состояние" in seen[2][2] and "шаг" in seen[2][2]
    assert any(m.get("escalated") == "big" for m in c["messages"])


def test_lessons_written_after_task(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "autoMemory": True, "lessons": True})

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        sys_ = messages[0]["content"]
        if sys_.startswith("Ты разбираешь журнал"):
            return text('{"lessons": ["pytest запускать из .venv проекта"]}')
        if sys_.startswith("Ты ведёшь долговременную"):
            return text('{"add": [], "remove": []}')
        if sum(m["role"] == "tool" for m in messages) < 5:
            return call("fs_list", path="")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "проект")
        await main.runner.tasks[c["id"]]
        for _ in range(50):
            await asyncio.sleep(0.02)
            if "venv" in main.store.read_kb("lessons.md"):
                break
    asyncio.run(go())
    assert "pytest запускать из .venv проекта" in main.store.read_kb("lessons.md")
    sp = agent.system_prompt(main.store, set(), [], None, focus="запусти pytest в проекте")
    assert "Уроки прошлых задач" in sp and ".venv" in sp


def test_stall_nudge_and_judge_fallback(client, monkeypatch):  # noqa: F811
    from mevin import smart
    _setup()
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            return text("Сейчас запущу тесты.")
        return text("Готово.")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай")
        await main.runner.tasks[c["id"]]
    asyncio.run(go())
    assert len(seen) == 2 and "описал следующее действие" in seen[1]

    modes = []

    async def judge_fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        modes.append(bool(settings.get("_json")))
        return text("" if settings.get("_json") else '{"done": false, "missing": ["README"]}')
    monkeypatch.setattr(llm, "chat", judge_fake)
    assert asyncio.run(smart.critic(main.store.settings(), [{"role": "user", "content": "x"}], None, "ok")) == ["README"]
    assert modes == [True, False]


def test_python_shim(client):  # noqa: F811
    import shutil
    from mevin.shells import shell_env
    env = shell_env(main.store)
    assert shutil.which("python", path=env["PATH"]) and env["GIT_AUTHOR_NAME"]


def test_chat_get_tail_and_since(client):  # noqa: F811
    _setup()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    c = main.store.create_chat("big")
    c["messages"] = [{"id": f"m{i}", "role": "user", "content": f"msg {i}", "createdAt": i} for i in range(50)]
    main.store.save_chat(c)
    r = client.get(f"/api/chats/{c['id']}?tail=10").json()
    assert len(r["messages"]) == 10 and r["msgOffset"] == 40 and r["msgTotal"] == 50 and r["messages"][0]["content"] == "msg 40" and r["ctxChars"] > 0
    assert client.get(f"/api/chats/{c['id']}?tail=10&since={r['updatedAt']}").json()["unchanged"] is True
    assert len(client.get(f"/api/chats/{c['id']}").json()["messages"]) == 50


def test_critic_sees_only_current_run(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "critic": True})
    prompts = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"].startswith("Ты строгий проверяющий"):
            prompts.append(messages[-1]["content"])
            return text('{"done": true}')
        start = max(i for i, m in enumerate(messages) if m["role"] == "user")
        if sum(m["role"] == "tool" for m in messages[start:]) < 3:
            return call("fs_list", path="")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        for t in ("проверка один", "проверка два"):
            main.runner.send(c["id"], t)
            await main.runner.tasks[c["id"]]
    asyncio.run(go())
    assert len(prompts) == 2
    assert "проверка два" in prompts[1] and "проверка один" not in prompts[1]
    assert prompts[1].count("- fs_list(") == 3


def test_reasoning_only_step_is_nudged(client, monkeypatch):  # noqa: F811
    _setup()
    n = {"k": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        n["k"] += 1
        if n["k"] == 1:
            return {"content": "", "reasoning": "думаю, что делать дальше", "tool_calls": []}
        return text("итог")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert c["messages"][-1]["content"] == "итог" and not any(m["role"] == "error" for m in c["messages"])
    assert any(m.get("system") and "одними размышлениями" in m["content"] for m in c["messages"])


def test_verify_status_values(client, monkeypatch):  # noqa: F811
    import asyncio
    from mevin import smart
    for answer, status in [('{"done": true, "missing": []}', "PASSED"), ('{"done": false, "missing": ["тесты"]}', "FAILED"),
                           ("не JSON", "UNVERIFIED"), ('{"missing": []}', "UNVERIFIED"), (RuntimeError("down"), "UNVERIFIED")]:
        async def judge(*a, answer=answer):
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(smart, "judge", judge)
        v = asyncio.run(smart.verify({}, [{"role": "user", "content": "x"}], None, "ok"))
        assert v["status"] == status, (answer, v)


def test_task_state_survives_in_note():
    from mevin import smart
    t = {"goal": "собери проект"}
    t = smart.task_state(t, "shell_exec", '{"command": "go build"}', "ERROR", "exit 1: missing module")
    assert t["failed"]
    t = smart.task_state(t, "shell_exec", '{"command": "go build"}', "DONE", "ok")
    assert not t["failed"] and len(t["facts"]) == 1
    t = smart.task_state(t, "shell_exec", '{"command": "go test"}', "DONE", "exit 2\nFAIL")
    assert t["failed"] and len(t["facts"]) == 1
    t = smart.task_state(t, "shell_exec", '{"command": "ls"}', "DONE", "exit 0\nok")
    assert t["failed"] and len(t["facts"]) == 2
    for i in range(20):
        t = smart.task_state(t, "fs_read", f'{{"path": "f{i}"}}', "DONE", "x")
    assert len(t["facts"]) == 13 and "go build" in t["facts"][0] and "f19" in t["facts"][-1]
    note = smart.state_note(None, "", 0, 100000, "", t)
    assert "собери проект" in note and "go build" in note


def test_used_tools_keep_schema():
    from mevin import smart
    from mevin.tools import make_tool
    tools = [make_tool(f"mcp_x__t{i}", "Посчитать что-то", {}, [], None) for i in range(40)]
    msgs = [{"role": "user", "content": "привет"}, {"role": "tool", "toolName": "mcp_x__t33", "content": "ok"}] + [{"role": "user", "content": "ещё"}] * 40
    sel, _ = smart.select_tools(tools, msgs, None)
    assert "mcp_x__t33" in {t.name for t in sel}
    sel, _ = smart.select_tools(tools, [{"role": "user", "content": "x"}], None, earlier=["mcp_x__t7"])
    assert "mcp_x__t7" in {t.name for t in sel}


def test_cut_off_answer_continues_and_unverified_is_marked(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "critic": True})
    state = {"crit": 0, "cut": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"].startswith("Ты строгий проверяющий"):
            state["crit"] += 1
            return text("не знаю")
        n = sum(m["role"] == "tool" for m in messages)
        if n < 3:
            return call("fs_list", path="")
        if not state["cut"]:
            state["cut"] += 1
            return {**text("Сейчас напишу длинный"), "finish": "length"}
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "сделай проект")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert any(m.get("system") and "лимите длины" in m["content"] for m in c["messages"])
    final = [m for m in c["messages"] if m["role"] == "assistant"][-1]
    assert final["content"] == "готово" and final["verification"] == "UNVERIFIED" and state["crit"] >= 2
    assert c["task"]["goal"] == "сделай проект" and c["task"]["facts"]


def test_run_time_limit_stops(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "maxRunMinutes": 0.0001})

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        time.sleep(0.02)
        return {**text("…"), "finish": "length"}
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "пиши")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert any(m["role"] == "error" and "лимит времени" in m["content"] for m in c["messages"])
    assert main.store.events(0)[-1]["kind"] == "error"


def test_answer_keeps_goal(client, monkeypatch):  # noqa: F811
    _setup()

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if not any(m["role"] == "tool" for m in messages):
            return call("ask_user", question="Какой порт?")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "подними сервер")
        await main.runner.tasks[c["id"]]
        main.runner.send(c["id"], "8080")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert c["task"]["goal"] == "подними сервер" and c["task"]["updates"] == ["8080"]


def test_task_state_rerun_failure_and_json_retry():
    from mevin import smart
    t = smart.task_state({}, "shell_exec", '{"cmd": "make"}', "DONE", "exit 0\nok")
    t = smart.task_state(t, "shell_exec", '{"cmd":"make"}', "DONE", "exit 2\nfail")
    assert not t["facts"] and len(t["failed"]) == 1
    t = smart.task_state(t, "shell_exec", '{ "cmd" : "make" }', "DONE", "exit 0\nok")
    assert not t["failed"] and len(t["facts"]) == 1


def test_code_engine_index_and_tools(tmp_path):
    import asyncio
    from mevin import code
    from mevin.store import Store
    store = Store(tmp_path / "data")
    proj = store.workspace / "proj" / "pkg"
    proj.mkdir(parents=True)
    (proj / "__init__.py").write_text("")
    (proj / "util.py").write_text("def helper(x):\n    return x * 2\n")
    (proj / "core.py").write_text("from .util import helper\n\nclass Engine:\n    def run(self, x):\n        return helper(x)\n")
    tools = {t.name: t for t in code.code_tools(store)}
    run = lambda n, **a: asyncio.run(tools[n].run(a))
    assert "Engine.run" in run("code_symbols", path="workspace/proj")
    d = run("code_def", path="workspace/proj", name="Engine.run")
    assert "pkg/core.py:4" in d and "return helper(x)" in d
    r = run("code_refs", path="proj", name="helper")
    assert "pkg/core.py:1" in r and "pkg/core.py:5" in r and "util.py:1" not in r
    assert "pkg/util.py" in run("code_deps", path="proj", file="pkg/core.py")
    (proj / "util.py").write_text("def helper2(x):\n    return x\n")
    assert "не найдено" in run("code_def", path="proj", name="helper")
    (proj / "core.py").unlink()
    assert "Engine" not in run("code_symbols", path="proj")


def test_code_engine_machine_folder(tmp_path):
    import asyncio
    import pytest
    from mevin import code, remote
    from mevin.store import Store
    store = Store(tmp_path / "data")
    remote.init_db(store)
    store.db.execute("INSERT INTO pcs(id, name, token_hash, folder) VALUES('1', 'ai-agent-server', 'h', 'pc')")
    (store.workspace / "pc" / "app").mkdir(parents=True)
    (store.workspace / "pc" / "app" / "m.go").write_text("package main\nfunc Add(a, b int) int { return a + b }\n")
    t = {x.name: x for x in code.code_tools(store)}
    assert "m.go" in asyncio.run(t["code_symbols"].run({"path": "app", "machine": "ai-agent-server"}))
    with pytest.raises(ValueError):
        asyncio.run(t["code_symbols"].run({"path": "app", "machine": "other"}))


def test_apply_patch_atomic_conflict_rollback(tmp_path):
    import asyncio
    from mevin import code
    from mevin.store import Store
    store = Store(tmp_path / "data")
    p = store.workspace / "proj"
    p.mkdir()
    (p / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    (p / "b.py").write_text("X = 1\n")
    t = {x.name: x for x in code.code_tools(store)}
    run = lambda d: asyncio.run(t["apply_patch"].run({"path": "workspace/proj", "patch": d}))
    ok = """--- a/a.py
+++ b/a.py
@@ -5,2 +5,2 @@
 def g():
-    return 2
+    return 3
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-X = 1
+X = 2
--- /dev/null
+++ b/c.py
@@ -0,0 +1,1 @@
+Y = 3
"""
    r = run(ok)
    assert "применён" in r, r
    assert "return 3" in (p / "a.py").read_text() and (p / "b.py").read_text() == "X = 2\n" and (p / "c.py").read_text() == "Y = 3\n"
    before = {f: (p / f).read_text() for f in ("a.py", "b.py")}
    conflict = "--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-X = 2\n+X = 5\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 9\n+    return 0\n"
    assert "не применён" in run(conflict)
    broken = "--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-X = 2\n+X = 5\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return (\n"
    assert "откатан" in run(broken)
    assert {f: (p / f).read_text() for f in ("a.py", "b.py")} == before


def test_task_state_keeps_pc_target():
    from mevin import smart
    t = smart.task_state({}, "pc_exec", '{"machine": "ai-agent-server", "command": "go build", "cwd": "app"}', "DONE", "exit 0")
    assert t["where"] == {"machine": "ai-agent-server", "path": "app"}
    t = smart.task_state(t, "code_def", '{"machine": "ai-agent-server", "name": "main"}', "DONE", "ok")
    assert t["where"]["path"] == "app"
    assert "ai-agent-server" in smart.state_note(None, "", 0, 1000, task=t)


def test_code_index_and_patch_skip_symlinks_outside(tmp_path):
    import asyncio
    from mevin import code
    from mevin.store import Store
    store = Store(tmp_path / "data")
    (tmp_path / "secret.py").write_text("TOKEN = 'x'\n")
    p = store.workspace / "proj"
    p.mkdir()
    (p / "link.py").symlink_to(tmp_path / "secret.py")
    (p / "ok.py").write_text("A = 1\n")
    t = {x.name: x for x in code.code_tools(store)}
    assert "TOKEN" not in asyncio.run(t["code_symbols"].run({"path": "proj"}))
    r = asyncio.run(t["apply_patch"].run({"path": "proj", "patch": "--- a/link.py\n+++ b/link.py\n@@ -1 +1 @@\n-TOKEN = 'x'\n+TOKEN = 'y'\n"}))
    assert "не применён" in r and (tmp_path / "secret.py").read_text() == "TOKEN = 'x'\n"


def test_code_deps_python_submodule_import(tmp_path):
    import asyncio
    from mevin import code
    from mevin.store import Store
    store = Store(tmp_path / "data")
    p = store.workspace / "proj" / "pkg"
    p.mkdir(parents=True)
    (p / "__init__.py").write_text("")
    (p / "helper.py").write_text("def h():\n    pass\n")
    (p / "main.py").write_text("from . import helper\nfrom .helper import h\n")
    t = {x.name: x for x in code.code_tools(store)}
    r = asyncio.run(t["code_deps"].run({"path": "proj", "file": "pkg/main.py"}))
    assert "pkg/helper.py" in r and "Библиотеки: нет" in r, r


def test_code_refs_qualified_and_pc_offline_note(tmp_path):
    import asyncio
    from mevin import code, remote
    from mevin.store import Store
    store = Store(tmp_path / "data")
    p = store.workspace / "proj"
    p.mkdir()
    (p / "a.py").write_text("class Engine:\n    def run(self):\n        pass\n")
    (p / "b.py").write_text("from a import Engine\nEngine().run()\n")
    (p / "c.py").write_text("def run():\n    pass\nrun()\n")
    t = {x.name: x for x in code.code_tools(store)}
    r = asyncio.run(t["code_refs"].run({"path": "proj", "name": "Engine.run"}))
    assert "b.py:2" in r and "c.py" not in r, r
    assert "c.py:3" in asyncio.run(t["code_refs"].run({"path": "proj", "name": "run"}))
    remote.init_db(store)
    store.db.execute("INSERT INTO pcs(id, name, token_hash, folder) VALUES('1', 'ai-agent-server', 'h', 'pc')")
    (store.workspace / "pc").mkdir()
    (store.workspace / "pc" / "m.py").write_text("X = 1\n")

    class Off:
        def online(self):
            return []
    t = {x.name: x for x in code.code_tools(store, Off())}
    out = asyncio.run(t["code_symbols"].run({"path": "", "machine": "ai-agent-server"}))
    assert out.startswith("⚠ ПК") and "X" in out, out


def test_apply_patch_review_cases(tmp_path):
    import pytest
    from mevin import patch
    b = tmp_path
    (b / "a.py").write_text("x = 1\n" + "\n".join(f"y{i} = {i}" for i in range(60)) + "\nx = 1\n")
    with pytest.raises(patch.PatchError):  # identical block 60 lines away is not silently used
        patch.apply(b, "--- a/a.py\n+++ b/a.py\n@@ -62,1 +62,1 @@\n-x = 2\n+x = 3\n")
    with pytest.raises(patch.PatchError):
        patch.apply(b, "--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,1 @@\n-x = 9\n+x = 3\n")
    r = patch.apply(b, "--- a/a.py\n+++ b/a.py\n@@ -3,1 +3,1 @@\n-x = 1\n+x = 3\n")  # wrong line, but within the fuzz window
    assert not r["errors"] and (b / "a.py").read_text().startswith("x = 3\n")
    (b / "d.py").write_text("A = 1\nB = 2\n")
    with pytest.raises(patch.PatchError):  # stale deletion
        patch.apply(b, "--- a/d.py\n+++ /dev/null\n@@ -1,1 +0,0 @@\n-A = 1\n")
    assert (b / "d.py").exists()
    with pytest.raises(patch.PatchError):  # truncated hunk
        patch.apply(b, "--- a/d.py\n+++ b/d.py\n@@ -1,2 +1,2 @@\n-A = 1\n-B = 2\n+A = 5\n")
    assert (b / "d.py").read_text() == "A = 1\nB = 2\n"
    outside = tmp_path.parent / f"{tmp_path.name}-victim"
    outside.write_text("keep")
    (b / ".d.py.mevin-tmp").symlink_to(outside)
    patch.apply(b, "--- a/d.py\n+++ b/d.py\n@@ -1,2 +1,2 @@\n-A = 1\n+A = 5\n B = 2\n")
    assert outside.read_text() == "keep" and (b / "d.py").read_text() == "A = 5\nB = 2\n"


def test_checks_detect_and_parse(tmp_path):
    from mevin import checks
    (tmp_path / "go.mod").write_text("module x\n")
    info = checks.detect(tmp_path)
    assert info["steps"]["test"] == "go test ./..." and "go" in info["languages"]
    a = tmp_path / "app"
    a.mkdir()
    (a / "build.gradle").write_text("plugins { id 'com.android.application' }\n")
    (a / "gradlew").write_text("")
    assert checks.detect(a)["steps"]["test"] == "./gradlew -q testDebugUnitTest"
    out = "./main.go:5:2: undefined: foo\n--- FAIL: TestAdd (0.00s)\nFAIL\tx\t0.1s\n"
    r = checks.summarize("test", "go test ./...", 1, out, 0.2)
    assert r["status"] == "FAILED" and r["failed_tests"] == ["x.TestAdd"] and r["diagnostics"][0]["file"] == "./main.go"
    rust = "error[E0425]: cannot find value `y`\n --> src/main.rs:3:5\n"
    assert checks.diagnostics(rust)[0] == {"file": "src/main.rs", "line": 3, "col": 5, "severity": "error", "message": "cannot find value `y`"}
    ts = "src/a.ts(3,5): error TS2304: Cannot find name 'x'.\n"
    assert checks.diagnostics(ts)[0]["line"] == 3
    py = "FAILED tests/test_a.py::test_x - assert 1 == 2\n1 failed, 3 passed in 0.1s\n"
    c = checks.test_counts(py)
    assert c["passed"] == 3 and c["failed"] == 1 and c["failed_tests"] == ["tests/test_a.py::test_x"]
    assert checks.overall([]) == "UNVERIFIED" and checks.is_test("pkg/foo_test.go") and not checks.is_test("pkg/foo.go")


def test_run_checks_baseline_related_and_state(tmp_path):
    import asyncio
    from mevin import code, smart
    from mevin.store import Store
    store = Store(tmp_path / "data")
    p = store.workspace / "proj"
    (p / "tests").mkdir(parents=True)
    (p / "pyproject.toml").write_text("[project]\nname='p'\n")
    (p / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (p / "other.py").write_text("def z():\n    return 0\n")
    (p / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n\ndef test_old():\n    assert False\n")
    (p / "tests" / "test_other.py").write_text("from other import z\n\ndef test_z():\n    assert z() == 0\n")
    t = {x.name: x for x in code.code_tools(store)}
    run = lambda **a: asyncio.run(t["run_checks"].run({"path": "proj", "steps": ["test"], **a}))
    first = run()
    assert first.startswith("run_checks: FAILED") and "первый прогон" in first  # baseline: test_old was already red
    r = asyncio.run(t["apply_patch"].run({"path": "proj", "patch": "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a + b\n+    return b + a\n"}))
    assert "применён" in r
    rel = run(scope="related")
    assert "(related" in rel and "test_other" not in rel.split("\n", 1)[1].split('"command"')[1].split("\n")[0]
    assert rel.startswith("run_checks: PASSED"), rel  # only the pre-existing failure
    st = smart.task_state({}, "apply_patch", '{"path": "proj", "patch": "--- a/tests/test_calc.py\\n+++ b/tests/test_calc.py\\n"}', "DONE", "Патч применён")
    assert st["dirty"] and st["tests_touched"] == ["tests/test_calc.py"]
    st = smart.task_state(st, "run_checks", '{"path": "proj"}', "DONE", "run_checks: FAILED (full) — test FAILED 1 ok/1 упало")
    assert st["failed"] and smart.checks_verdict(st)["status"] == smart.FAILED
    st = smart.task_state(st, "run_checks", '{"path": "proj"}', "DONE", "run_checks: PASSED (full) — test PASSED")
    assert not st["dirty"] and smart.checks_verdict(st) is None and not st["failed"]
    assert "тесты" in smart.state_note(None, "", 0, 1000, task=st)



def test_run_checks_review_cases(tmp_path):
    import asyncio
    from mevin import checks, code
    from mevin.store import Store
    go = "--- FAIL: TestA (0s)\nFAIL\tpkg/one\t0.1s\n--- FAIL: TestA (0s)\nFAIL\tpkg/two\t0.2s\n"
    assert checks.test_counts(go)["failed_tests"] == ["pkg/one.TestA", "pkg/two.TestA"]
    p = tmp_path / "p"
    p.mkdir()
    (p / "pyproject.toml").write_text("[project]\nname='p'\n")
    (p / "test_$(touch pwned).py").write_text("def test_x():\n    pass\n")
    cmd = checks.related_tests(p, checks.detect(p), ["test_$(touch pwned).py"])
    assert "'test_$(touch pwned).py'" in cmd
    store = Store(tmp_path / "data")
    (store.workspace / "q").mkdir(parents=True)
    (store.workspace / "q" / "pyproject.toml").write_text("[project]\nname='q'\n")
    off = {x.name: x for x in code.code_tools(store, shell=False)}
    assert "терминал" in asyncio.run(off["run_checks"].run({"path": "q", "command": "echo hi"}))
    q = store.workspace / "q"
    (q / "test_q.py").write_text("import os\n\ndef test_flaky():\n    assert os.path.exists('ok')\n")
    t = {x.name: x for x in code.code_tools(store)}
    run = lambda: asyncio.run(t["run_checks"].run({"path": "q", "steps": ["test"]}))
    assert run().startswith("run_checks: FAILED")  # baseline: test_flaky red
    assert asyncio.run(t["run_checks"].run({"path": "q", "command": "true"})).startswith("run_checks: PASSED (custom")
    assert run().startswith("run_checks: PASSED")  # a targeted command keeps the baseline
    (q / "ok").write_text("")
    assert run().startswith("run_checks: PASSED")  # fixed: leaves the baseline
    (q / "ok").unlink()
    assert run().startswith("run_checks: FAILED")  # regression is reported again


def test_lsp_refs_def_and_diagnostics(tmp_path):
    import asyncio
    import pytest
    from mevin import code, lsp
    from mevin.store import Store
    os.environ["MEVIN_LSP"] = "1"
    if not lsp.server_for("python"):
        pytest.skip("no Python language server")
    store = Store(tmp_path / "data")
    p = store.workspace / "proj"
    p.mkdir(parents=True)
    (p / "pyproject.toml").write_text("[project]\nname='p'\n")
    (p / "a.py").write_text("class A:\n    def run(self):\n        return 1\n\n\nclass B:\n    def run(self):\n        return 2\n")
    (p / "use.py").write_text("from a import A, B\n\n\ndef go():\n    A().run()\n    B().run()\n    return B().run()\n")
    (p / "use2.py").write_text("from a import B\n\nB().run()\n")
    t = {x.name: x for x in code.code_tools(store)}

    async def main():
        try:
            refs = await t["code_refs"].run({"path": "proj", "name": "B.run"})
            assert "точно" in refs and "use.py:6" in refs and "use.py:7" in refs and "use.py:5" not in refs, refs
            (p / "use2.py").write_text("from a import B\n")  # the last reference in this file is gone
            refs = await t["code_refs"].run({"path": "proj", "name": "B.run"})
            assert "use.py:6" in refs and "use2.py" not in refs, refs
            d = await t["code_def"].run({"path": "proj", "file": "use.py", "line": 5, "name": "run"})
            assert d.startswith("a.py:2"), d
            r = await t["apply_patch"].run({"path": "proj", "patch": "--- a/use.py\n+++ b/use.py\n@@ -6,2 +6,2 @@\n     B().run()\n-    return B().run()\n+    return B().walk()\n"})
            assert "ошибки типов" in r and "use.py:7" in r, r
            diag = await t["code_diagnostics"].run({"path": "proj", "files": ["use.py"]})
            assert "walk" in diag and "error" in diag, diag
        finally:
            for c in list(lsp._clients.values()):
                await c.close()
            lsp._clients.clear()
    try:
        asyncio.run(asyncio.wait_for(main(), 150))
    finally:
        os.environ["MEVIN_LSP"] = "0"


def test_code_engine_gpt_findings(tmp_path, monkeypatch):
    import os
    from mevin import checks, code, smart
    from mevin.store import Store
    # several languages: each one's tests run; within one language the first command wins
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    (tmp_path / "go.mod").write_text("module x\n")
    st = checks.detect(tmp_path)["steps"]
    assert st["test"] == "python3 -m pytest -q -p no:cacheprovider" and st["test:go"] == "go test ./..."
    assert not any("&&" in c for c in st.values())  # PowerShell 5.1 on a Windows PC has no &&
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"scripts": {"test": "vitest run"}}')
    (tmp_path / "web" / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "web" / "node_modules" / "x" / "package.json").write_text("{}")
    info = checks.detect(tmp_path)
    assert info["steps"]["test:web"] == "npm run test --silent" and info["cwd"]["test:web"] == "web"
    assert not any("node_modules" in k for k in info["steps"])
    # cargo's summary is not counted twice by the pytest rule
    assert checks.test_counts("test result: ok. 3 passed; 0 failed; 0 ignored\n")["passed"] == 3
    # edits after the last full check: never PASSED; nothing to check with: UNVERIFIED
    st = smart.task_state({}, "fs_edit", '{"path": "a.py"}', "DONE", "ok")
    assert smart.checks_verdict(st)["status"] == smart.FAILED
    st2 = smart.task_state(dict(st), "run_checks", "{}", "DONE", "run_checks: UNVERIFIED — ПК «pc» не в сети, проверить на нём нельзя.")
    assert st2["dirty"] and smart.checks_verdict(st2)["status"] == smart.UNVERIFIED
    st3 = smart.task_state(dict(st), "run_checks", "{}", "DONE", "run_checks: UNVERIFIED — не нашёл, как собирать и тестировать проект")
    assert not st3["dirty"]
    # a project folder that is a link out of the workspace
    store = Store(tmp_path / "data")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, store.workspace / "evil")
    with pytest.raises(ValueError, match="за пределы"):
        asyncio.run(code.project_dir(store, "evil"))

    # a sync that timed out is text, not an exception: it must not count as synced
    class R:
        def online(self):
            return ["pc"]

        async def run(self, *a, **k):
            return "Компьютер «pc» не ответил за 630 с"
    code._synced.clear()
    monkeypatch.setattr(code, "machine_folder", lambda store, m: "")
    d, note = asyncio.run(code.project_dir(store, "", "pc", R()))
    assert "не прошла" in note and "pc" not in code._synced
    # baseline survives a restart (new tools instance) and belongs to the commit
    p = store.workspace / "proj"
    (p / ".git" / "refs" / "heads").mkdir(parents=True)
    (p / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (p / ".git" / "refs" / "heads" / "main").write_text("aaa\n")
    b = code.Baselines(store.root / "code_baselines.json")
    b.put(p, {"t::old"})
    assert code.Baselines(store.root / "code_baselines.json").get(p) == {"t::old"}
    (p / ".git" / "refs" / "heads" / "main").write_text("bbb\n")
    assert b.get(p) is None


def test_run_checks_nested_suites_sync_and_worktree(tmp_path, monkeypatch):
    from mevin import code, smart
    from mevin.store import Store
    store = Store(tmp_path / "data")
    p = store.workspace / "mono"
    (p / "api" / "tests").mkdir(parents=True)
    (p / "api" / "pyproject.toml").write_text("[project]\nname='a'\n")
    (p / "api" / "tests" / "test_a.py").write_text("def test_old():\n    assert False\n")
    (p / "svc" / "tests").mkdir(parents=True)
    (p / "svc" / "pyproject.toml").write_text("[project]\nname='b'\n")
    (p / "svc" / "tests" / "test_b.py").write_text("def test_b():\n    assert True\n")
    t = {x.name: x for x in code.code_tools(store)}
    run = lambda **a: asyncio.run(t["run_checks"].run({"path": "mono", "steps": ["test"], **a}))
    first = run()
    assert '"test:api"' in first and '"test:svc"' in first and "первый прогон" in first, first
    (p / "svc" / "tests" / "test_b.py").write_text("def test_b():\n    assert False\n")
    again = run()
    assert again.startswith("run_checks: FAILED") and "svc/tests/test_b.py::test_b" in again, again  # the later suite still ran
    # only lint was asked for, a project with tests: not "nothing to check"
    only = asyncio.run(t["run_checks"].run({"path": "mono", "steps": ["build"]}))
    assert "команд нет" in only and "не нашёл" not in only
    assert smart.task_state({"dirty": True}, "run_checks", "{}", "DONE", only)["dirty"]

    # a failed sync with the PC: no check of the old copy
    class R:
        def online(self):
            return ["pc"]

        async def run(self, *a, **k):
            return "Компьютер «pc» не ответил за 630 с"
    monkeypatch.setattr(code, "machine_folder", lambda store, m: "")
    t2 = {x.name: x for x in code.code_tools(store, R())}
    r = asyncio.run(t2["run_checks"].run({"path": "mono", "machine": "pc"}))
    assert r.startswith("run_checks: UNVERIFIED") and "старой копии" in r, r
    # linked worktree: the branch lives in the main .git
    main_git = tmp_path / "repo" / ".git"
    (main_git / "worktrees" / "w").mkdir(parents=True)
    (main_git / "refs" / "heads").mkdir(parents=True)
    (main_git / "refs" / "heads" / "feat").write_text("c0ffee\n")
    (main_git / "worktrees" / "w" / "HEAD").write_text("ref: refs/heads/feat\n")
    (main_git / "worktrees" / "w" / "commondir").write_text("../..\n")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main_git / 'worktrees' / 'w'}\n")
    assert code.git_rev(wt) == "c0ffee"


def test_checks_order_nested_keys_and_nested_edits(tmp_path):
    from mevin import checks, code
    from mevin.store import Store
    r = tmp_path / "r"
    (r / "go").mkdir(parents=True)
    (r / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    (r / "go.mod").write_text("module x\n")
    (r / "go" / "go.mod").write_text("module y\n")
    st = checks.detect(r)["steps"]
    assert st["test:go"] == "go test ./..." and checks.detect(r)["cwd"]["test:go/"] == "go"  # the root Go suite is not replaced
    w = tmp_path / "w"
    (w / "a").mkdir(parents=True)
    (w / "go.work").write_text("go 1.22\nuse ./a\n")
    (w / "a" / "go.mod").write_text("module a\n")
    assert checks.detect(w)["steps"].get("test:a") == "go test ./..."
    (w / "examples" / "demo").mkdir(parents=True)
    (w / "examples" / "demo" / "go.mod").write_text("module demo\n")  # not in go.work: not checked
    (w / "libs" / "x" / "deep").mkdir(parents=True)
    (w / "libs" / "x" / "deep" / "go.mod").write_text("module deep\n")
    (w / "go.work").write_text("go 1.22\n\nuse (\n\t./a\n\t./libs/x/deep // core\n)\n")
    gw = checks.detect(w)["steps"]
    assert "test:a" in gw and "test:libs/x/deep" in gw and not any("demo" in k for k in gw), gw
    store = Store(tmp_path / "data")
    p = store.workspace / "proj"
    (p / "tests").mkdir(parents=True)
    (p / "Makefile").write_text("all:\n\ttouch built\n")
    (p / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    (p / "tests" / "test_b.py").write_text("import os\ndef test_built():\n    assert os.path.exists('built')\n")
    t = {x.name: x for x in code.code_tools(store)}
    out = asyncio.run(t["run_checks"].run({"path": "proj", "steps": ["build", "test"]}))
    assert out.startswith("run_checks: PASSED") and out.index("build") < out.index("test"), out
    m = store.workspace / "mono"
    (m / "svc" / "tests").mkdir(parents=True)
    (m / "svc" / "pyproject.toml").write_text("[project]\nname='b'\n")
    (m / "svc" / "tests" / "test_b.py").write_text("def test_b():\n    assert False\n")
    code.note_change(m / "svc" / "tests" / "test_b.py")  # an edit filed under the nested project
    first = asyncio.run(t["run_checks"].run({"path": "mono", "steps": ["test"]}))
    assert first.startswith("run_checks: FAILED") and "первый прогон" not in first, first


def test_history_keeps_state_note_for_prefix_models():
    from mevin import agent, llm
    ms = [{"id": "u1", "role": "user", "content": "сделай"},
          {"id": "a1", "role": "assistant", "content": "", "toolCalls": [{"id": "t1", "name": "shell", "arguments": "{}"}]},
          {"id": "r1", "role": "tool", "toolCallId": "t1", "toolName": "shell", "content": "ok", "stateNote": "[Состояние] 1"}]
    h = agent.history(ms, 100000, notes=True)
    assert h[-1]["content"].endswith("ok\n\n[Состояние] 1")
    assert agent.history(ms, 100000)[-1]["content"] == "ok"
    assert llm.has_cap({"model": "p|m", "modelCaps": {"p|m": ["tools", "prefix"]}}, "prefix")
    assert not llm.has_cap({"model": "p|m"}, "prefix")


def test_task_items_files_and_views():
    from mevin import smart
    req = "Сделай страницу.\n1. Посмотри макет\n2) Сверстай index.html\n6. Сравни скриншот на 1440×900 и узкое окно 390 px."
    assert smart.task_items(req) == ["Посмотри макет", "Сверстай index.html", "Сравни скриншот на 1440×900 и узкое окно 390 px."]
    assert smart.required_views(req) == [390, 1440] and smart.required_views("порт 8077, 390 px") == []
    tool = lambda n, a, c="ok": {"role": "tool", "toolName": n, "toolArgs": json.dumps(a), "toolStatus": "DONE", "content": c}  # noqa: E731
    ms = [tool("shell_exec", {"command": "cat > app/static/app.js << 'EOF'\nx\nEOF; echo hi > /tmp/log.txt"}),
          tool("pc_exec", {"machine": "pc1", "command": "tee -a notes/a.md"}), tool("fs_write", {"path": "README.md"}),
          tool("browser_screenshot", {}, "Скриншот http://x (1280×900)"), tool("browser_screenshot", {"width": 390}, "Скриншот http://x (390×900)")]
    assert smart.changed_files(ms) == ["app/static/app.js (сервер)", "notes/a.md (pc1)", "README.md (сервер)"]
    miss = smart.views_missing(req, ms)
    assert len(miss) == 1 and "1440" in miss[0]
    assert smart.required_views("Скриншот: ширина 390 px, высота 844 px") == [390]
    assert smart.changed_files([tool("fs_edit", {"path": "a.py"}, "Фрагмент old не найден в файле"),
                                tool("apply_patch", {"patch": "+++ b/b.py\n"}, "Патч не применён, ни один файл не изменён. x")]) == []


def test_critic_judges_resumed_run_by_whole_task(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "critic": True})
    prompts, n = [], {"k": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        if messages[0]["content"].startswith("Ты строгий проверяющий"):
            prompts.append(messages[-1]["content"])
            return text('{"done": true}')
        n["k"] += 1
        return text("готово") if n["k"] % 4 == 0 else call("fs_list", path="")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "Задача:\n1. собери проект\n2. проверь тесты")
        await main.runner.tasks[c["id"]]
        main.runner.start(c["id"])  # as after a restart: no new message
        await main.runner.tasks[c["id"]]
        n["k"] = 2  # an answer to the agent's question, then one more call: still judged with the earlier work
        main.runner.update(c["id"], lambda x: x.update(waiting={"question": "Проверить линтер?"}))
        main.runner.send(c["id"], "да, и ещё проверь линтер")
        await main.runner.tasks[c["id"]]
    asyncio.run(go())
    assert len(prompts) == 3
    assert "## Пункты задания (проверь каждый)\n1. собери проект\n2. проверь тесты" in prompts[1]
    assert prompts[1].count("- fs_list(") == 6


def test_cut_tool_call_is_not_run_and_raw_wrapper_unwrapped(client, monkeypatch):  # noqa: F811
    from mevin import smart
    from mevin.tools import make_tool
    raw = lambda t: json.dumps({"raw": t})
    nested = raw(json.dumps({"name": "fs_write", "args": {"path": "a.txt", "content": "x"}}))
    r = smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "fs_write", "arguments": nested}]})
    assert json.loads(r["tool_calls"][0]["arguments"]) == {"path": "a.txt", "content": "x"}
    r = smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "kb_read", "arguments": raw(json.dumps({"name": "a.md"}))}]})
    assert json.loads(r["tool_calls"][0]["arguments"]) == {"name": "a.md"}
    other = raw(json.dumps({"name": "shell_exec", "args": {"command": "ls"}}))
    assert smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "fs_write", "arguments": other}]})["tool_calls"][0]["arguments"] == other
    ask = raw(json.dumps({"name": "ask_user", "args": '{"question": "Как наз'}))
    assert smart.cut_calls(smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "ask_user", "arguments": ask}], "finish": "length"})) == ["ask_user"]
    ask = raw(json.dumps({"name": "ask_user", "args": '{"question": "Как назвать?"}'}))
    assert json.loads(smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "ask_user", "arguments": ask}]})["tool_calls"][0]["arguments"]) == {"question": "Как назвать?"}
    r = smart.unwrap_raw_calls({"tool_calls": [{"id": "1", "name": "git", "arguments": raw(json.dumps({"args": "status"}))}]})
    assert json.loads(r["tool_calls"][0]["arguments"]) == {"args": "status"}
    frag = {"tool_calls": [{"id": "1", "name": "fs_write", "arguments": raw(json.dumps({"path": "a.txt", "args": "начало"}))}], "finish": "length"}
    assert smart.cut_calls(smart.unwrap_raw_calls(frag)) == ["fs_write"]
    half = {"tool_calls": [{"id": "1", "name": "fs_write", "arguments": raw('{"name":"fs_write","args":{"path":"a.txt","content":"x')}], "finish": "length"}
    assert smart.cut_calls(smart.unwrap_raw_calls(half)) == ["fs_write"]
    assert smart.cut_calls({**half, "finish": "stop"}) == []
    assert smart.cut_calls({"tool_calls": [{"name": "fs_write", "arguments": '{"path": "a'}], "finish": "length"}) == ["fs_write"]
    t = make_tool("shell_exec", "x", {"command": {"type": "string"}}, ["command"], None)
    args, bad = smart.validate(t, raw("cat > a <<EOF"))
    assert args is None and "не разобраны" in bad

    _setup()
    state = {"n": 0}

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        state["n"] += 1
        if state["n"] == 1:
            return {**half, "content": "", "reasoning": ""}
        if not any(m["role"] == "tool" for m in messages):
            return call("fs_write", path="b.txt", content="ok")
        return text("готово")
    monkeypatch.setattr(llm, "chat", fake)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "запиши файл")
        await main.runner.tasks[c["id"]]
        return main.store.chat(c["id"])
    c = asyncio.run(go())
    assert any(m.get("system") and "оборвался на лимите длины ответа" in m["content"] for m in c["messages"])
    assert [m["toolArgs"] for m in c["messages"] if m["role"] == "tool"] == [json.dumps({"path": "b.txt", "content": "ok"})]
    assert not (main.store.workspace / "a.txt").exists()


def test_small_window_compresses_before_answer_room_runs_out(client, monkeypatch):  # noqa: F811
    _setup()
    main.store.save_settings({**main.store.settings(), "contextAuto": False, "contextChars": 16000})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        n = sum(m["role"] == "tool" for m in messages)
        if n < 2:
            return {**call("fs_list", path=""), "usage": {"in": 30000, "out": 10}}
        return text("готово")

    async def comp(chat_id, chars=None, reason="", force=False):
        seen.append(chars)
        return False
    monkeypatch.setattr(llm, "chat", fake)
    monkeypatch.setattr(llm, "known_ctx", lambda s: 32768)
    monkeypatch.setattr(main.runner, "compress", comp)

    async def go():
        c = main.store.create_chat()
        main.runner.send(c["id"], "посмотри файлы " + "x" * 7000)
        await main.runner.tasks[c["id"]]
    asyncio.run(go())
    assert len(seen) >= 1

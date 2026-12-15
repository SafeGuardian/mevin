import json

from mevin import agent
from mevin import smart
from mevin.tools import P, make_tool


async def _noop(a):
    return "ok"


def _t(name, desc, params=None, req=()):
    return make_tool(name, desc, params or {}, list(req), _noop)


def test_find_tools_by_name_and_query():
    tools = [_t("weather_now", "Погода в городе", {"city": P("string", "Город")}, ["city"]), _t("crypto_price", "Курс криптовалюты")]
    hit, text = smart.find_tools(tools, names=["weather_now"])
    assert [t.name for t in hit] == ["weather_now"] and "city (string, обязательно): Город" in text
    hit, _ = smart.find_tools(tools, query="курс криптовалюты")
    assert hit and hit[0].name == "crypto_price"
    assert smart.find_tools(tools, names="crypto_price,weather_now")[0]
    assert smart.find_tools(tools, query="zzzz")[0] == []


def test_normalize_plan_one_in_progress():
    items, fix = smart.normalize_plan([{"title": "a", "status": "in_progress"}, {"title": "b", "status": "in_progress"}])
    assert [x["status"] for x in items] == ["in_progress", "pending"] and fix
    items, fix = smart.normalize_plan([{"title": "a", "status": "done"}, {"title": "b", "status": "pending"}])
    assert items[1]["status"] == "in_progress" and "Шаг 2" in fix
    assert smart.normalize_plan([{"title": "a", "status": "done"}])[1] == ""
    assert smart.plan_step(items) == "Шаг 2 из 2: b"
    note = smart.state_note(items, "", 0, 100)
    assert "Шаг 2 из 2: b" in note


def test_situation_hints():
    ms = [{"role": "user", "content": "сделай"},
          {"role": "assistant", "toolCalls": [{"id": "1", "name": "shell_exec", "arguments": "{}"}]},
          {"role": "tool", "toolName": "shell_exec", "toolStatus": "ERROR", "content": "exit 1\nboom"}]
    assert any("Прошлый шаг завершился ошибкой" in x for x in smart.situation(ms, None))
    plan = [{"title": "a", "status": "in_progress"}]
    many = [{"role": "user", "content": "x"}] + [{"role": "assistant", "toolCalls": [{"id": str(i), "name": "fs_read"}]} for i in range(smart.STALE_PLAN)]
    assert any("План не обновлялся" in x for x in smart.situation(many, plan))
    mid = [{"role": "user", "content": "задача"}, {"role": "user", "content": "а сколько ещё?", "midRun": True},
           {"role": "assistant", "toolCalls": [{"id": "9", "name": "fs_read"}]}]
    assert any("сколько ещё" in x for x in smart.situation(mid, None))
    mid.append({"role": "assistant", "toolCalls": [{"id": "10", "name": "message_user"}]})
    assert not any("сколько ещё" in x for x in smart.situation(mid, None))


def test_spill_keeps_full_output(tmp_path):
    text = "a" * 5000 + "MIDDLE" + "b" * 5000
    out = smart.spill(text, 1000, tmp_path, "m1", "workspace/.mevin-out")
    assert "MIDDLE" not in out and "workspace/.mevin-out/m1.txt" in out
    assert (tmp_path / "m1.txt").read_text() == text
    assert smart.spill("short", 1000, tmp_path, "m2", "x") == "short" and not (tmp_path / "m2.txt").exists()


def test_project_and_rules(tmp_path):
    assert smart.project_of(None, "fs_read", {"path": "workspace/proj/a.py"}) == "proj"
    assert smart.project_of(None, "shell_exec", {"cwd": "proj/sub"}) == "proj"
    assert smart.project_of(None, "pc_exec", {"machine": "pc", "cwd": "proj"}) == ""
    assert smart.project_of(None, "fs_read", {"path": "notes/a.md"}) == ""
    t = smart.task_state({}, "fs_read", '{"path": "workspace/proj/a.py"}', "DONE", "ok")
    assert t["project"] == "proj"
    (tmp_path / "AGENTS.md").write_text("Run make test")
    assert smart.project_rules(tmp_path) == "Run make test"
    assert smart.project_rules(tmp_path / "none") == ""


def test_brief_state_note_for_prefix_models():
    plan = [{"title": "a" * 300, "status": "in_progress"}, {"title": "b", "status": "pending"}]
    t = {"goal": "g" * 1000, "facts": ["f" * 200] * 5, "failed": ["boom"], "dirty": True}
    full = smart.state_note(plan, "tips", 0, 100000, "hint", t)
    short = smart.state_note(plan, "tips", 0, 100000, "hint", t, brief=True)
    assert "Цель:" in full and "План:" in full and "Уже сделано" in full
    assert "Цель:" not in short and "План:" not in short and "Уже сделано" not in short and "tips" not in short
    assert "Шаг 1 из 2" in short and "boom" in short and "hint" in short and "run_checks" in short
    assert len(short) < len(full) // 3
    pending = [{"title": "x", "status": "pending"}, {"title": "y", "status": "pending"}]
    assert "Следующий шаг 1 из 2: x" in smart.state_note(pending, "", 0, 100000, "", {}, brief=True)


def test_brief_note_without_step_shows_only_next_step():
    plan = [{"title": "a", "status": "done"}, {"title": "b" * 200, "status": "pending"}, {"title": "c", "status": "pending"}]
    short = smart.state_note(plan, "", 0, 100000, "", {"goal": "g"}, brief=True)
    assert "План:" not in short and "Следующий шаг 2 из 3" in short and "- [pending] c" not in short


def test_stale_failures_expire_and_file_path_is_not_a_folder():
    t = smart.task_state({}, "shell_exec", '{"command": "cat x"}', "DONE", "exit 1 no such file")
    assert t["failed"]
    for i in range(3):
        t = smart.task_state(t, "pc_exec", json.dumps({"machine": "m", "command": f"ls {i}"}), "DONE", "exit 0")
    assert t["failed"] == []
    t = smart.task_state(t, "view_image", json.dumps({"machine": "m", "path": "proj/design/ref.jpg"}), "DONE", "ok")
    assert t["where"]["path"] == "proj/design"


def test_compress_cut_counts_state_notes():
    msgs = [{"role": "user", "content": "u"}] + [m for i in range(6) for m in (
        {"role": "assistant", "content": ""}, {"role": "tool", "content": "x" * 100, "stateNote": "n" * 2000})]
    assert agent.compress_cut(msgs, 0, 4000) >= 9


def test_fold_keeps_state_note():
    note = "\n\n[Состояние — служебная заметка, не от пользователя]\nПравила проекта"
    out = [{"role": "tool", "content": "x" * 2000 + note} for _ in range(12)]
    folded = smart.fold(out)
    assert folded[0]["content"].endswith(note) and "свёрнуто" in folded[0]["content"]


def test_fold_waits_for_long_history_with_prompt_cache():
    out = [{"role": "tool", "content": "x" * 1000} for _ in range(20)]
    assert all("свёрнуто" not in m["content"] for m in smart.fold([dict(m) for m in out], after=50_000))
    assert "свёрнуто" in smart.fold([dict(m) for m in out], after=10_000)[0]["content"]
    assert "свёрнуто" in smart.fold([dict(m) for m in out])[0]["content"]


def test_validate_moves_the_only_extra_value_into_the_missing_field():
    from mevin.tools import P, make_tool
    tool = make_tool("shell_kill", "", {"id": P("string", "")}, ["id"], None)
    assert smart.validate(tool, '{"command": "notes-check"}') == ({"id": "notes-check"}, "")
    args, bad = smart.validate(tool, '{"command": "a", "name": "b"}')
    assert args is None and "id" in bad
    w = make_tool("fs_write", "", {"path": P("string", ""), "content": P("string", "")}, ["path", "content"], None)
    assert smart.validate(w, '{"path": "a", "text": ""}')[0] is None
    plan = make_tool("plan_update", "", {"items": P("array", "")}, ["items"], None)
    assert smart.validate(plan, '{"steps": "x"}')[0] is None


def test_task_machine_from_the_request():
    names = ["ai-agent-server", "ai", "laptop"]
    assert smart.task_machine("Запуск на машине ai-agent-server, порт 8077", names) == "ai-agent-server"
    assert smart.task_machine("Сделай на LAPTOP", names) == "laptop"
    assert smart.task_machine("ai-agent-server-2 и laptops", names) == ""
    note = smart.state_note(None, "", 0, 1000, task={"machine": "ai-agent-server"})
    assert "ai-agent-server" in note and "server=true" in note


def test_pc_cwd():
    assert smart.pc_cwd("notes-api/app", None) == "notes-api/app"
    assert smart.pc_cwd("workspace/notes-api", "") == "notes-api"
    assert smart.pc_cwd("notes-api/app", "notes-api") == "app"
    assert smart.pc_cwd("notes-api", "notes-api") == ""
    assert smart.pc_cwd("other", "notes-api") is None
    assert smart.pc_cwd("/srv/x", "notes-api") == "/srv/x"
    assert smart.pc_cwd("", "notes-api") == ""
    assert smart.pc_cwd("C:\\work\\x", "notes-api") == "C:\\work\\x"


def test_shell_exec_goes_to_the_task_machine(monkeypatch):
    import types
    from mevin import remote
    monkeypatch.setattr(remote, "pcs", lambda store: {"ai-agent-server": {"folder": None}})
    task = {"machine": "ai-agent-server"}
    me = types.SimpleNamespace(store=types.SimpleNamespace(chat=lambda cid: {"task": task}),
                               remote=types.SimpleNamespace(online=lambda: ["ai-agent-server"]))
    by = {"shell_exec": 1, "pc_exec": 1}
    go = lambda a: agent.Runner._on_task_machine(me, "c", {"id": "1", "name": "shell_exec", "arguments": json.dumps(a)}, by)
    c = go({"command": "pytest", "cwd": "notes-api"})
    assert c["name"] == "pc_exec" and json.loads(c["arguments"]) == {"machine": "ai-agent-server", "command": "pytest", "cwd": "notes-api"}
    assert go({"command": "ls", "server": True})["name"] == "shell_exec"
    me.remote.online = lambda: []
    assert go({"command": "ls"})["name"] == "shell_exec"


def test_env_state_from_commands():
    t = smart.task_state({}, "pc_exec", json.dumps({"machine": "box", "command": "cd notes-api && .venv/bin/python -m pytest -q"}), "DONE", "exit 0\n15 passed")
    t = smart.task_state(t, "pc_exec", json.dumps({"machine": "box", "cwd": "notes-api", "command": "nohup .venv/bin/uvicorn app:app --port 8077 &"}), "DONE", "exit 0")
    t = smart.task_state(t, "pc_exec", json.dumps({"machine": "box", "cwd": "other", "command": "ls"}), "DONE", "exit 1")  # failed: not where the work is
    assert t["env"] == {"host": "box", "cwd": "notes-api", "python": "notes-api/.venv/bin/python", "ports": ["8077"]}
    note = smart.state_note(None, "", 0, 1000, "", t)
    assert "notes-api/.venv/bin/python" in note and "8077" in note
    t = smart.task_state(t, "shell_exec", json.dumps({"command": "python3 -m venv /srv/app/venv"}), "DONE", "exit 0")
    assert t["env"] == {"host": "сервер Mevin", "python": "/srv/app/venv/bin/python"}


def test_prompt_change_names_what_is_reread():
    m = [{"role": "system", "content": "s"}, {"role": "user", "content": "a"}]
    fp, c = agent.prompt_change(None, [], m)
    assert c == {"why": "first"}
    fp, c = agent.prompt_change(fp, [], m + [{"role": "assistant", "content": "b"}])
    assert c == {"why": "append"}
    fp2, c = agent.prompt_change(fp, [{"name": "t"}], m)
    assert c == {"why": "tools"}
    _, c = agent.prompt_change(fp, [], [m[0], {"role": "user", "content": "A"}])
    assert c == {"why": "history", "at": 1, "of": 2}
    _, c = agent.prompt_change(fp, [], [{"role": "system", "content": "S"}, m[1]], compressed=True)
    assert c["why"] == "system"


def test_chat_usage_keeps_cache_and_prefill():
    c = {}
    agent.add_chat_usage(c, {"in": 1000, "out": 10}, {"cached": 900, "prefill_n": 100, "prefill_ms": 2500.0, "decode_ms": 800.0}, {"why": "append"})
    agent.add_chat_usage(c, {"in": 1200, "out": 10}, {"cached": 0, "prefill_n": 1200, "prefill_ms": 30000.0}, {"why": "tools"})
    u = c["usage"]
    assert (u["in"], u["cached"], u["prefill_n"], u["prefill_ms"], u["decode_ms"]) == (2200, 900, 1300, 32500.0, 800.0)
    assert u["prompt"] == {"append": 1, "tools": 1}


def test_claims_unbacked_by_journal():
    shot = {"role": "tool", "toolStatus": "DONE", "toolName": "browser_screenshot", "content": "ok"}
    click = {"role": "tool", "toolStatus": "DONE", "toolName": "browser_click", "content": "ok"}
    tests = {"role": "tool", "toolStatus": "DONE", "toolName": "shell_exec", "toolArgs": "{}", "content": "15 passed in 1s"}
    rep = "Скриншот 1440 снят после клика «Все →». 15 passed."
    assert len(smart.claims_unbacked(rep, [shot, click, tests])) == 1
    assert smart.claims_unbacked(rep, [click, shot, tests]) == []
    assert len(smart.claims_unbacked("Итог: 16 passed, ruff без ошибок", [tests])) == 2
    assert len(smart.claims_unbacked(rep, [shot, tests])) == 1


def test_stable_tools_are_the_same_for_every_task():
    class T:
        def __init__(self, n):
            self.name = n
    small = [T("shell_exec"), T("browser_open")]
    assert smart.stable_tools(small) == (small, [])          # no tool_search in a catalog this small: every schema stays
    tools = [T(n) for n in ("shell_exec", "apply_patch", "weather_now", "browser_open", "fs_read")] + [T(f"x{i}") for i in range(40)]
    sel, rest = smart.stable_tools(tools)
    assert [t.name for t in sel] == ["shell_exec", "apply_patch", "fs_read"]
    assert [t.name for t in rest][:2] == ["weather_now", "browser_open"]
    sel, _ = smart.stable_tools(tools, ["weather_now"])
    assert [t.name for t in sel] == ["shell_exec", "weather_now", "fs_read"]


def test_state_note_reminds_what_the_report_must_contain():
    req = "Сделай проект.\n\n1. parser\n2. tests\n\nЗапусти тесты. В конце коротко отчитайся: структура проекта, вывод pytest и rt_p95."
    assert smart.report_asks(req) == ["В конце коротко отчитайся: структура проекта, вывод pytest и rt_p95."]
    t = {"goal": req, "request": req}
    plan = [{"title": "a", "status": "done"}, {"title": "b", "status": "in_progress"}]
    assert "rt_p95" in smart.state_note(plan, "", 0, 100000, "", t, brief=True)
    early = [{"title": "a", "status": "in_progress"}, {"title": "b", "status": "pending"}]
    assert "rt_p95" not in smart.state_note(early, "", 0, 100000, "", t, brief=True)
    assert "rt_p95" in smart.state_note(early, "", 0, 100000, "", t)
    assert smart.report_asks("Привет, как дела?") == []
    short = "Поправь опечатку в README. В ответе перечисли изменённые файлы."
    assert "изменённые файлы" in smart.state_note(None, "", 0, 100000, "", {"request": short})
    tr = smart.state_note(None, "", 0, 100000, "", {"request": "Переведи на английский: «Добрый день». В ответе только перевод."})
    assert "только перевод" in tr and "инструментов" not in tr
    assert smart.report_asks("[Еженедельный отчёт]\nВ конце дай итог по A.\nВ ответе укажи B.\nВ итоге приведи C.") == [
        "В конце дай итог по A.", "В ответе укажи B.", "В итоге приведи C."]
    assert smart.report_asks("Сделай.\n[В конце перечисли изменённые файлы]") == ["[В конце перечисли изменённые файлы]"]
    assert smart.report_asks("[Важно] В конце перечисли изменённые файлы и вывод тестов.") == ["[Важно] В конце перечисли изменённые файлы и вывод тестов."]

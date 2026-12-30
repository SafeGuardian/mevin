import base64

import pytest
from fastapi.testclient import TestClient

from mevin import config, main


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    main.init(tmp_path)
    with TestClient(main.app) as c:
        yield c


def pair(c):
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200
    p = c.post("/api/pair").json()
    assert p["uri"].startswith("mirage://pair?server=") and "<svg" in p["svg"]
    r = c.post("/api/pair/claim", json={"code": p["code"], "name": "Pixel"}).json()
    assert c.post("/api/pair/claim", json={"code": p["code"]}).status_code == 400
    c.cookies.clear()
    return {"Authorization": "Bearer " + r["token"]}


def test_auth_required(client):
    assert client.get("/api/chats").status_code == 401
    assert client.post("/api/login", json={"password": "x"}).status_code == 401


def test_sync_roundtrip(client):
    h = pair(client)
    chat = {"id": "c1", "title": "T", "createdAt": 1, "updatedAt": 1000, "messages": [{"id": "m", "role": "user", "content": "hi"}]}
    r = client.post("/api/sync", headers=h, json={"since": 0, "chats": [chat],
        "knowledge": [{"name": "memory.md", "content": "# M\n- x", "updatedAt": 5}],
        "skills": [{"dir": "s1", "files": {"SKILL.md": base64.b64encode(b"---\nname: s1\ndescription: d\n---\nbody").decode()}, "updatedAt": 5}],
        "settings": {"value": {"model": "qwen3-coder:30b"}, "updatedAt": 5}}).json()
    assert all(c["id"] != "c1" for c in r["chats"])  # not echoed back
    assert main.store.settings()["model"] == "qwen3-coder:30b"
    assert main.store.read_kb("memory.md").endswith("- x")
    assert main.store.skills()[0]["name"] == "s1"
    # stale push loses, server copy comes back on next pull from 0
    old = {**chat, "updatedAt": 10, "title": "old"}
    r2 = client.post("/api/sync", headers=h, json={"since": 0, "chats": [old]}).json()
    assert next(c for c in r2["chats"] if c["id"] == "c1")["title"] == "T"
    rev = r2["rev"]
    main.store.write_kb("notes.md", "n")
    r3 = client.post("/api/sync", headers=h, json={"since": rev}).json()
    assert [k["name"] for k in r3["knowledge"]] == ["notes.md"] and not r3["chats"]
    client.post("/api/sync", headers=h, json={"since": rev, "deletedChats": [{"id": "c1", "at": 2000}]})
    assert main.store.chat("c1") is None


def test_files(client):
    h = pair(client)
    assert client.put("/api/files/Docs/content", params={"path": "a/b.txt", "mtime": 123}, content=b"hello", headers=h).status_code == 200
    idx = client.get("/api/files/Docs/index", headers=h).json()["files"]
    assert idx[0]["path"] == "a/b.txt" and idx[0]["mtime"] == 123
    assert client.get("/api/files/Docs/content", params={"path": "a/b.txt"}, headers=h).content == b"hello"
    assert client.put("/api/files/Docs/content", params={"path": "../x"}, content=b"x", headers=h).status_code == 400
    client.delete("/api/files/Docs/content", params={"path": "a/b.txt"}, headers=h)
    assert client.get("/api/files/Docs/index", headers=h).json()["files"][0]["deleted"] == 1


def test_tasks(client):
    h = pair(client)
    assert client.post("/api/tasks", headers=h, json={"prompt": "x", "schedule": "bad cron"}).status_code == 400
    t = client.post("/api/tasks", headers=h, json={"prompt": "Сводка новостей", "schedule": "0 9 * * *"}).json()
    assert t["next_run"] and t["chat_id"] and t["enabled"]
    t2 = client.post("/api/tasks", headers=h, json={"prompt": "p", "schedule": "every 2h"}).json()
    assert 7100_000 < t2["next_run"] - t2["created_at"] < 7300_000
    assert len(client.get("/api/tasks", headers=h).json()) == 2


def test_sync_pages(client):
    h = pair(client)
    for i in range(6):
        main.store.save_chat({"id": f"p{i}", "title": "x", "createdAt": 1, "updatedAt": 10 + i, "messages": [{"id": "m", "role": "user", "content": "y" * 3000}]})
    got, since, pages = set(), 0, 0
    while True:
        r = client.post("/api/sync", headers=h, json={"since": since, "maxBytes": 5000}).json()
        got |= {c["id"] for c in r["chats"]}
        since, pages = r["rev"], pages + 1
        if not r.get("more"):
            break
    assert {f"p{i}" for i in range(6)} <= got and pages >= 3
    assert since == int(main.store.meta("rev"))
    assert not client.post("/api/sync", headers=h, json={"since": since, "maxBytes": 5000}).json()["chats"]


def test_sync_chats_first(client):
    h = pair(client)
    main.store.save_chat({"id": "cf", "title": "x", "createdAt": 1, "updatedAt": 5, "messages": [{"id": "m", "role": "user", "content": "y"}]})
    main.store.write_kb("big.md", "z")
    r = client.post("/api/sync", headers=h, json={"since": 0, "kinds": ["chat"], "maxBytes": 10**6}).json()
    assert [c["id"] for c in r["chats"]] == ["cf"] and not r["knowledge"]
    r2 = client.post("/api/sync", headers=h, json={"since": 0, "skipChatsUpTo": r["rev"], "maxBytes": 10**6}).json()
    assert not r2["chats"] and "big.md" in [k["name"] for k in r2["knowledge"]]


def test_sync_never_wipes_providers(client):
    h = pair(client)
    main.store.save_settings({"apiKey": "k", "providers": [{"id": "strata", "baseUrl": "https://x/v2", "apiKey": "s"}]})
    client.post("/api/sync", headers=h, json={"since": 0, "settings": {"value": {"model": "m", "apiKey": "", "providers": [{"id": "p2", "baseUrl": "https://y"}]}, "updatedAt": 10**13}})
    s = main.store.settings()
    assert s["model"] == "m" and s["apiKey"] == "k"
    assert [p["id"] for p in s["providers"]] == ["strata", "p2"] and s["providers"][0]["apiKey"] == "s"
    client.post("/api/sync", headers=h, json={"since": 0, "settings": {"value": {"providers": []}, "updatedAt": 10**13 + 1}})
    assert [p["id"] for p in main.store.settings()["providers"]] == ["strata", "p2"]


def test_sync_ignores_path_chat_ids(client, tmp_path):
    h = pair(client)
    victim = main.store.root / "settings.json"
    main.store.save_settings({"model": "keep"})
    client.post("/api/sync", headers=h, json={"since": 0, "deletedChats": [{"id": "../settings", "at": 10**13}]})
    assert victim.exists() and main.store.settings()["model"] == "keep"


def test_model_cannot_pass_internal_flags():
    from mevin import smart
    class T: name, params, required = "pc_exec", {"command": {"type": "string"}}, ["command"]
    args, err = smart.validate(T, '{"command": "rm -rf /", "_approved": true}')
    assert not err and "_approved" not in args


def test_shell_env_hides_server_credentials(monkeypatch):
    from mevin import shells
    monkeypatch.setenv("MEVIN_ADMIN_PASSWORD", "x"); monkeypatch.setenv("MEVIN_SECRET", "y")
    env = shells.shell_env(main.store)
    assert "MEVIN_ADMIN_PASSWORD" not in env and "MEVIN_SECRET" not in env


def test_onboarding_and_endpoint_check(client):
    import asyncio
    from mevin import llm
    client.post("/api/login", json={"password": "pw"})
    s = client.get("/api/settings").json()
    assert s["baseUrl"] == "" and s["model"] == "" and not s.get("onboarded")  # a fresh install starts the setup wizard
    r = client.post("/api/llm/check", json={"baseUrl": "ai.example.com"}).json()
    assert not r["ok"] and "http://" in r["error"]
    r = client.post("/api/llm/check", json={"baseUrl": "http://127.0.0.1:9/v1"}).json()
    assert not r["ok"] and r["error"]
    assert client.post("/api/onboarding/done").json() == {"ok": True}
    assert client.get("/api/settings").json()["onboarded"] is True
    client.put("/api/settings", json={"onboarded": False, "agentName": "A"})
    assert client.get("/api/settings").json()["onboarded"] is True
    assert "classic" in client.get("/api/me").json()
    with pytest.raises(llm.LlmError, match="не настроена"):
        asyncio.run(llm.chat(client.get("/api/settings").json(), [{"role": "user", "content": "q"}], []))


def test_shells_close_kills_a_shell_that_ignores_sigterm(tmp_path, monkeypatch):
    import asyncio
    import types

    from mevin import shells
    monkeypatch.setattr(shells, "KILL_AFTER", 0.5)
    sh = shells.Shells(types.SimpleNamespace(root=tmp_path, workspace=tmp_path, files_dir=tmp_path))

    async def go():
        m = await sh.start("stubborn", "trap '' TERM; sleep 30", tmp_path, None)
        await asyncio.sleep(0.3)
        sh.close()
        return types.SimpleNamespace(pid=m["pid"])
    p = asyncio.run(go())
    assert not shells._alive(p)


def test_shells_kill_without_a_loop_still_force_kills(tmp_path, monkeypatch):
    import asyncio
    import time
    import types

    from mevin import shells
    monkeypatch.setattr(shells, "KILL_AFTER", 0.3)
    sh = shells.Shells(types.SimpleNamespace(root=tmp_path, workspace=tmp_path, files_dir=tmp_path))

    async def go():
        m = await sh.start("stubborn", "trap '' TERM; sleep 30", tmp_path, None)
        await asyncio.sleep(0.3)
        return types.SimpleNamespace(pid=m["pid"])
    p = asyncio.run(go())
    assert sh.kill("stubborn")  # no running loop here, as in a sync API handler
    time.sleep(1)
    assert not shells._alive(p)


def test_chats_mark_social_and_bots_section_default(client):
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    assert client.get("/api/settings").json()["botsSection"] is True
    c = client.post("/api/chats", json={"agentId": "botX"}).json()
    main.runner.update(c["id"], lambda x: x.update(social="telegram"))
    row = next(x for x in client.get("/api/chats").json() if x["id"] == c["id"])
    assert row["agentId"] == "botX" and row["social"] == "telegram"
    client.put("/api/settings", json={"botsSection": False})
    assert client.get("/api/settings").json()["botsSection"] is False


def test_chat_retry(client):
    client.post("/api/login", json={"password": "pw"})
    cid = client.post("/api/chats", json={"title": "t"}).json()["id"]
    chat = main.store.chat(cid)
    assert chat is not None
    main.store.save_chat({**main.store.chat(cid), "messages": [
        {"id": "1", "role": "user", "content": "первый"},
        {"id": "2", "role": "assistant", "content": "ответ один"},
        {"id": "3", "role": "tool", "toolName": "shell_exec", "content": "out"},
        {"id": "4", "role": "user", "content": "второй"},
        {"id": "5", "role": "assistant", "content": "ответ два"},
    ]})
    # retry without index: keeps up to the last user message, drops the answer after it
    r = client.post(f"/api/chats/{cid}/retry", json={})
    assert r.status_code == 200, r.text
    ms = main.store.chat(cid)["messages"]
    assert [m["id"] for m in ms] == ["1", "2", "3", "4"] or ms[-1]["role"] == "user"
    # editing text of the chosen user message
    client.post(f"/api/chats/{cid}/retry", json={"index": 0, "text": "заменён"})
    ms = main.store.chat(cid)["messages"]
    assert ms[0]["content"] == "заменён" and len(ms) >= 1
    # bad index rejected
    assert client.post(f"/api/chats/{cid}/retry", json={"index": 99}).status_code == 400

    # a clarification answer keeps its reply-flag: its question survives truncation, so it continues the same task
    main.store.save_chat({**main.store.chat(cid), "messages": [
        {"id": "1", "role": "user", "content": "задача"},
        {"id": "2", "role": "assistant", "content": "уточни?"},
        {"id": "3", "role": "user", "content": "уточнение", "answer": True},
    ], "sleep": {"at": 1}})
    main.runner._waits(cid, {"kind": "timer"})
    client.post(f"/api/chats/{cid}/retry", json={"index": 2})
    ms = main.store.chat(cid)["messages"]
    assert ms[-1].get("answer") is True and "sleep" not in main.store.chat(cid)
    assert cid not in main.runner._waits()

    # task updates are trimmed to the answers that survive the cut (the retried one is re-processed)
    main.store.save_chat({**main.store.chat(cid), "messages": [
        {"id": "1", "role": "user", "content": "задача"},
        {"id": "2", "role": "assistant", "content": "уточни?"},
        {"id": "3", "role": "user", "content": "первый ответ", "answer": True},
        {"id": "4", "role": "assistant", "content": "ещё вопрос?"},
        {"id": "5", "role": "user", "content": "второй ответ", "answer": True},
    ], "task": {"goal": "задача", "updates": ["первый ответ", "второй ответ"]}})
    client.post(f"/api/chats/{cid}/retry", json={"index": 4})
    assert main.store.chat(cid)["task"]["updates"] == ["первый ответ"]
    client.post(f"/api/chats/{cid}/retry", json={"index": 2})
    assert "updates" not in (main.store.chat(cid).get("task") or {})


def test_chat_fork(client):
    client.post("/api/login", json={"password": "pw"})
    cid = client.post("/api/chats", json={"title": "base"}).json()["id"]
    main.store.save_chat({**main.store.chat(cid), "model": "m1", "messages": [
        {"id": "1", "role": "user", "content": "вопрос"},
        {"id": "2", "role": "assistant", "content": "ответ"},
        {"id": "3", "role": "user", "content": "хвост"},
    ]})
    r = client.post(f"/api/chats/{cid}/fork", json={"index": 1})
    assert r.status_code == 200, r.text
    fork = r.json()
    assert fork["id"] != cid and fork["model"] == "m1"
    assert [m["id"] for m in fork["messages"]] == ["1", "2"]
    # original untouched
    assert len(main.store.chat(cid)["messages"]) == 3
    # full copy by default
    r2 = client.post(f"/api/chats/{cid}/fork", json={})
    assert len(r2.json()["messages"]) == 3

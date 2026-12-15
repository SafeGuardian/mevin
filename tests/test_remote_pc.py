import time
import asyncio
import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

from mevin import main
from mevin.remote import Remote, remote_tools


def test_pc_endpoints_need_token(tmp_path):
    main.init(tmp_path)
    c = TestClient(main.app)
    assert c.get("/api/pc/poll?name=x").status_code == 401
    main.store.save_settings({"pcTokenHash": main._hash("pc_test")})
    assert c.post("/api/pc/result", json={"id": "nope"}, headers={"X-PC-Token": "pc_test"}).json() == {"ok": False}
    assert b"mevin_pc" in c.get("/api/pc/agent.py").content or c.get("/api/pc/agent.py").status_code == 200


def test_pc_exec_roundtrip():
    spec = importlib.util.spec_from_file_location("mevin_pc", Path(main.__file__).parent / "pc_agent" / "mevin_pc.py")
    pc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pc)

    async def go():
        r = Remote()
        by = {t.name: t for t in remote_tools(r)}
        assert "Нет подключённых" in await by["pc_list"].run({})

        async def laptop():
            job = await r.poll("laptop", "Linux test")
            while job is None:
                job = await r.poll("laptop")
            out, code = pc.run(job)
            r.result(job["id"], out, code)
        await asyncio.wait_for(r.poll("laptop", "Linux test", wait=0.01), 1)
        t = asyncio.create_task(laptop())
        assert "laptop: Linux test" in await by["pc_list"].run({})
        out = await by["pc_exec"].run({"machine": "laptop", "command": "echo hello-pc"})
        await t
        assert "hello-pc" in out and "[код выхода 0]" in out
    asyncio.run(go())


def test_pc_strict_machine_name():
    async def go():
        r = Remote()
        await r.poll("ai-agent-server", "Linux", wait=0.01)
        for wrong in ("DESKTOP-123", "laptop", "", "AI-Agent-Server"):
            try:
                await r.run(wrong, "echo hi", timeout=1)
                raise AssertionError("ran on another PC")
            except ValueError as e:
                assert "не подставляется" in str(e)
        t = asyncio.create_task(r.run("ai-agent-server", "echo hi", timeout=1))
        job = await r.poll("ai-agent-server", wait=1)
        assert not r.result(job["id"], "spoof", 0, machine="other-pc")
        assert r.result(job["id"], "hi", 0, machine="ai-agent-server")
        assert "hi" in await t
    asyncio.run(go())


def test_shared_token_cannot_poll_as_registered_pc(tmp_path):
    main.init(tmp_path)
    c = TestClient(main.app)
    main.store.save_settings({"pcTokenHash": main._hash("pc_shared")})
    main.store.db.execute("INSERT INTO pcs(id, name, token_hash) VALUES('1', 'ai-agent-server', ?)", (main._hash("pc_own"),))
    h = {"X-PC-Token": "pc_shared"}
    assert c.get("/api/pc/poll?name=ai-agent-server", headers=h).status_code == 403


def test_pc_run_returns_when_the_shell_exits_with_a_background_child():
    spec = importlib.util.spec_from_file_location("mevin_pc", Path(main.__file__).parent / "pc_agent" / "mevin_pc.py")
    pc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pc)
    t0 = time.monotonic()
    out, code = pc.run({"command": "true && sleep 30 & echo started; echo oops >&2", "timeout": 20})
    assert time.monotonic() - t0 < 10
    assert code == 0 and "started" in out and "oops" in out and "время вышло" not in out
    out, code = pc.run({"command": "(for i in $(seq 300); do echo log; sleep 0.01; done) & echo started", "timeout": 20})
    assert code == 0 and out.startswith("started")
    out, code = pc.run({"command": "echo before; sleep 30", "timeout": 1})
    assert code == -1 and "before" in out and "[время вышло]" in out

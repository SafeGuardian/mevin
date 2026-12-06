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

import asyncio
import time

from mevin import checks, code
from mevin.store import Store
from mevin.tools import PROGRESS


def _project(tmp_path, monkeypatch, steps):
    store = Store(tmp_path / "data")
    (store.workspace / "proj").mkdir(parents=True)
    (store.workspace / "proj" / "a.txt").write_text("x")
    monkeypatch.setattr(checks, "detect", lambda root, nested=True: {"languages": ["x"], "steps": dict(steps), "cwd": {}, "why": {}})
    return store, {t.name: t for t in code.code_tools(store)}["run_checks"]


def test_timeout_is_for_the_whole_call_and_kills_the_tree(tmp_path, monkeypatch):
    marker = tmp_path / "late"
    store, rc = _project(tmp_path, monkeypatch, {"build": "sleep 2", "lint": f"(sleep 9; touch {marker}) & sleep 30", "test": "echo never"})
    seen = []
    PROGRESS.set(seen.append)
    t0 = time.time()
    out = asyncio.run(rc.run({"path": "proj", "timeout": 10}))
    assert time.time() - t0 < 14, out
    assert out.startswith("run_checks: UNVERIFIED") and "Не успели" in out and "lint" in out and "test" in out
    final = seen[-1]
    assert final["final"] and [s["status"] for s in final["steps"]] == ["PASSED", "TIMEOUT", "NOT_RUN"]
    assert any(s["status"] == "running" for p in seen for s in p["steps"])
    time.sleep(2.5)
    assert not marker.exists()  # the background child died with the step


def test_resume_skips_finished_steps_until_files_change(tmp_path, monkeypatch):
    count = tmp_path / "builds"
    store, rc = _project(tmp_path, monkeypatch, {"build": f"echo b >> {count}", "test": "sleep 30"})
    first = asyncio.run(rc.run({"path": "proj", "timeout": 10}))
    assert "Не успели" in first and count.read_text().count("b") == 1
    monkeypatch.setattr(checks, "detect", lambda root, nested=True: {"languages": ["x"], "steps": {"build": f"echo b >> {count}", "test": "true"}, "cwd": {}, "why": {}})
    second = asyncio.run(rc.run({"path": "proj"}))
    assert second.startswith("run_checks: PASSED") and "Продолжено" in second and count.read_text().count("b") == 1
    (store.workspace / "proj" / "a.txt").write_text("changed")
    asyncio.run(rc.run({"path": "proj"}))
    assert count.read_text().count("b") == 2  # the earlier run finished: nothing to continue


def test_checks_run_non_interactive(tmp_path, monkeypatch):
    store, rc = _project(tmp_path, monkeypatch, {"test": 'echo "ci=$CI"'})
    out = asyncio.run(rc.run({"path": "proj", "command": 'test "$CI" = 1'}))
    assert out.startswith("run_checks: PASSED"), out

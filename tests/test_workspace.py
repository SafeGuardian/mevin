import asyncio
import subprocess

from mevin import workspace
from mevin.store import Store


def sh(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class FakeChecks:
    name = "run_checks"

    def __init__(self):
        self.calls = []

    async def run(self, a):
        self.calls.append(a)
        return "run_checks: PASSED (full)"


def test_parallel_worktrees_merge_and_conflict(tmp_path):
    st = Store(tmp_path)
    repo = st.workspace / "app"
    repo.mkdir(parents=True)
    sh(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n")
    (repo / "b.txt").write_text("b\n")
    sh(repo, "add", ".")
    sh(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    chk = FakeChecks()
    by = {t.name: t for t in workspace.workspace_tools(st, chk)}

    async def go():
        w1, w2, w3 = await asyncio.gather(*(workspace.create(st, "workspace/app", t) for t in ("Edit A", "Edit B", "Clash A")))
        assert len({w1["path"], w2["path"], w3["path"]}) == 3 and w1["branch"].startswith("mevin/edit-a-")
        assert (w1["path"] / ".git").read_text().startswith("gitdir: ../")  # relative: opens from the VM too
        (w1["path"] / "a.txt").write_text("a1\n")
        (w2["path"] / "b.txt").write_text("b2\n")
        (w2["path"] / "new.txt").write_text("n\n")
        (w3["path"] / "a.txt").write_text("a3\n")
        s1 = await workspace.finish(st, w1, "Edit A")
        assert "1 file changed" in s1 and "workspace_merge" in s1
        await workspace.finish(st, w2, "Edit B")
        await workspace.finish(st, w3, "Clash A")
        assert (repo / "a.txt").read_text() == "a\n"  # the repo itself is untouched
        ls = await by["workspace_list"].run({"repo": "workspace/app"})
        assert w1["branch"] in ls and w3["branch"] in ls
        out = await by["workspace_merge"].run({"repo": "workspace/app", "branches": [w1["branch"], w2["branch"]]})
        assert "Слито" in out and "PASSED" in out, out
        assert chk.calls == [{"path": "workspace/app", "scope": "full"}]
        assert (repo / "a.txt").read_text() == "a1\n" and (repo / "new.txt").exists()
        head = sh(repo, "rev-parse", "HEAD")
        w4 = await workspace.create(st, "workspace/app", "Fine")
        (w4["path"] / "c.txt").write_text("c\n")
        await workspace.finish(st, w4, "Fine")
        bad = await by["workspace_merge"].run({"repo": "workspace/app", "branches": [w4["branch"], w3["branch"]]})
        assert bad.startswith("Ошибка: конфликт") and "a.txt" in bad and "откачены" in bad, bad
        assert sh(repo, "rev-parse", "HEAD") == head and not (repo / "c.txt").exists()  # w4's merge was undone too
        assert sh(repo, "status", "--porcelain") == "" and (repo / "a.txt").read_text() == "a1\n"
        chk.run = lambda a: asyncio.sleep(0, "run_checks: FAILED (full)\n{}")
        red = await by["workspace_merge"].run({"repo": "workspace/app", "branches": [w4["branch"]]})
        assert red.startswith("Ошибка: интеграционные проверки") and sh(repo, "rev-parse", "HEAD") == head, red
        assert "Удалено" in await by["workspace_drop"].run({"repo": "workspace/app", "branch": w3["branch"]})
        assert not w3["path"].exists() and w3["branch"] not in sh(repo, "branch")
        (repo / "a.txt").write_text("dirty\n")
        assert "незакоммиченные" in await by["workspace_merge"].run({"repo": "workspace/app", "branches": [w1["branch"]]})
    asyncio.run(go())


def test_repo_must_be_a_git_root_in_workspace(tmp_path):
    st = Store(tmp_path)
    (st.workspace / "plain").mkdir(parents=True)
    for bad in ("workspace/plain", "workspace/../.."):
        try:
            workspace.repo_dir(st, bad)
            raise AssertionError(bad)
        except ValueError:
            pass


def test_finish_reports_git_errors(tmp_path):
    st = Store(tmp_path)
    repo = st.workspace / "app"
    repo.mkdir(parents=True)
    sh(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n")
    sh(repo, "add", ".")
    sh(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")

    async def go():
        w = await workspace.create(st, "workspace/app", "x")
        (w["path"] / "a.txt").write_text("b\n")
        (repo / ".git" / "worktrees" / w["path"].name / "index.lock").write_text("")  # another git holds the index
        out = await workspace.finish(st, w, "x")
        assert "Ошибка: git add" in out and "не закоммичены" in out, out
    asyncio.run(go())


def test_jail_sees_only_its_worktree(tmp_path):
    from mevin.devin_tools import ws_path
    from mevin.store import Jail
    from mevin.tools import build_tools
    st = Store(tmp_path)
    (st.workspace / "secret.txt").write_text("s")
    wt = st.workspace / ".mevin-wt" / "app-x"
    wt.mkdir(parents=True)
    j = Jail(st, wt)
    assert ws_path(j, "workspace/a.py") == wt / "a.py" and ws_path(j, "a.py") == wt / "a.py"
    by = {t.name: t for t in build_tools(j)}
    assert "secret.txt" not in asyncio.run(by["fs_list"].run({"path": "workspace"}))
    try:
        r = asyncio.run(by["fs_read"].run({"path": "workspace/../secret.txt"}))
        assert "s" != r.strip()
    except Exception:
        pass
    out = asyncio.run(by["shell_exec"].run({"command": "cat ../../secret.txt", "vm": False}))
    assert out.startswith("Ошибка: команды субагента"), out  # no VM here: the host shell is not offered


def test_merge_result_feeds_verification():
    from mevin import smart
    t = smart.task_state({"dirty": True}, "workspace_merge", "{}", "DONE", "Слито: mevin/a (1 file changed).\n\nИнтеграционная проверка (run_checks на результате слияния):\nrun_checks: PASSED (full)\n{}")
    assert t["checks"]["status"] == "PASSED" and not t["dirty"] and smart.checks_verdict(t) is None
    t = smart.task_state({}, "workspace_merge", "{}", "DONE", "Ошибка: интеграционные проверки после слияния mevin/a не прошли\n\nrun_checks: FAILED (full)\n{}")
    assert smart.checks_verdict(t)["status"] == smart.FAILED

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
        bad = await by["workspace_merge"].run({"repo": "workspace/app", "branches": [w3["branch"]]})
        assert bad.startswith("Ошибка: конфликт") and "a.txt" in bad, bad
        assert sh(repo, "status", "--porcelain") == "" and (repo / "a.txt").read_text() == "a1\n"  # merge aborted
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

import asyncio
from types import SimpleNamespace

from mevin import devin_tools
from mevin.store import Store
from mevin.tools import build_tools
from mevin.vault import Vault, redact


def test_shell_exec_secret_by_reference(tmp_path):
    st = Store(tmp_path)
    Vault(tmp_path).put({"name": "deploy-token", "kind": "token", "secret": "s3cr3t-value-123"}, 1)
    sh = {t.name: t for t in build_tools(st)}["shell_exec"]
    out = asyncio.run(sh.run({"command": 'echo "len=${#TOK} val=$TOK"', "secrets": {"TOK": "deploy-token"}}))
    assert "len=16" in out and "s3cr3t" not in out and "•••" in out
    assert "нет записи" in asyncio.run(_err(sh, {"command": "true", "secrets": '{"X": "nope"}'}))


async def _err(tool, args):
    try:
        return await tool.run(args)
    except ValueError as e:
        return str(e)


def test_pr_checks_comments_reply(tmp_path, monkeypatch):
    v = Vault(tmp_path)
    v.put({"name": "github", "kind": "token", "secret": "ghp_test_token"}, 1)
    runner = SimpleNamespace(store=Store(tmp_path), vault=v, redact=lambda t: redact(t, v), shells=None, update=lambda *a, **k: None)
    sent = []

    async def fake(tok, method, path, body=None, text=False):
        sent.append((method, path, body))
        if path.endswith("/pulls/7"):
            return {"head": {"sha": "abcdef1234"}}
        if "/check-runs" in path:
            return {"check_runs": [{"id": 11, "name": "tests", "status": "completed", "conclusion": "failure", "details_url": "https://github.com/o/r/actions/runs/1/job/11"},
                                   {"id": 12, "name": "lint", "status": "completed", "conclusion": "success", "details_url": ""}]}
        if path.endswith("/status"):
            return {"statuses": []}
        if path.endswith("/jobs/11/logs"):
            return "...\nAssertionError: boom\n"
        if path.endswith("/reviews?per_page=100"):
            return [{"id": 1, "user": {"login": "bot"}, "state": "CHANGES_REQUESTED", "body": "fix it"}]
        if "/pulls/7/comments?" in path:
            return [{"id": 5, "user": {"login": "bot"}, "path": "a.py", "line": 3, "body": "typo"}]
        if "/issues/7/comments?" in path:
            return []
        return {"html_url": "https://github.com/o/r/pull/7#c"}
    monkeypatch.setattr(devin_tools, "gh_call", fake)
    by = {t.name: t for t in devin_tools.session_tools(runner, "c1")}
    out = asyncio.run(by["github_pr_checks"].run({"repo": "o/r", "pr": 7}))
    assert "упало 1" in out and "AssertionError: boom" in out
    out = asyncio.run(by["github_pr_comments"].run({"repo": "o/r", "pr": 7}))
    assert "CHANGES_REQUESTED fix it" in out and "a.py:3" in out
    asyncio.run(by["github_pr_reply"].run({"repo": "o/r", "pr": 7, "body": "done", "comment_id": 5}))
    assert sent[-1] == ("POST", "/repos/o/r/pulls/7/comments/5/replies", {"body": "done"})

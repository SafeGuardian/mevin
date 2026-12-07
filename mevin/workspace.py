"""Workspace Engine: each sub-agent can get its own git worktree (branch mevin/<name>) of a workspace repo, so parallel
sub-tasks never touch the same files; workspace_merge then merges the branches into the repo and runs the project's
checks on the result. Git runs inside this server's machine (VM) when there is one: hooks and filters of a repo the agent
edits never run on the host."""
import asyncio
import os
import re
import secrets
import shlex
from pathlib import Path

from .tools import P, make_tool

WT_DIR = ".mevin-wt"
GIT = "git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c commit.gpgsign=false"
_locks: dict = {}


def _lock(root: Path) -> asyncio.Lock:
    return _locks.setdefault(str(root), asyncio.Lock())


def repo_dir(store, rel: str) -> Path:
    from .devin_tools import ws_path
    ws = store.workspace.resolve()
    root = ws_path(store, rel or "").resolve()
    if not root.is_relative_to(ws):
        raise ValueError("Репозиторий должен быть в workspace")
    if not (root / ".git").is_dir():
        raise ValueError(f"{rel or 'workspace'} — не корень git-репозитория (нет папки .git)")
    return root


def rel_of(store, p: Path) -> str:
    return "workspace/" + p.relative_to(store.workspace.resolve()).as_posix()


async def git(store, root: Path, args: str, timeout: int = 120) -> tuple:
    """(exit code, output) of `git <args>` in root."""
    from .shells import shell_env
    from .vm import vm_command, vm_guard, vm_ready
    env, command = shell_env(store), f"{GIT} {args}"
    ws = store.workspace.resolve()
    if vm_ready(store):
        await vm_guard(store)
        command, extra = vm_command(store, command, root.relative_to(ws).as_posix())
        env.update(extra)
    p = await asyncio.create_subprocess_shell(command, cwd=root, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        return -1, f"git {args.split()[0]}: не уложилось в {timeout} с"
    return p.returncode, out.decode(errors="replace").strip()


def _relink(store, root: Path, wt: Path):
    """git writes absolute paths, and the VM sees the workspace under another one: the worktree's .git points to the repo
    by a relative path, so it opens from the VM and the host; the back link is the path where git runs (prune keeps it)."""
    from .vm import vm_ready
    name = (wt / ".git").read_text().split("gitdir:", 1)[1].strip().rstrip("/").rsplit("/", 1)[-1]
    admin = root / ".git" / "worktrees" / name
    (wt / ".git").write_text(f"gitdir: {os.path.relpath(admin, wt)}\n")
    seen = Path("/workspace") / wt.relative_to(store.workspace.resolve()) if vm_ready(store) else wt
    (admin / "gitdir").write_text(f"{seen / '.git'}\n")


async def create(store, repo: str, title: str) -> dict:
    root = repo_dir(store, repo)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24] or "task"
    name = f"{slug}-{secrets.token_hex(3)}"
    wt = store.workspace.resolve() / WT_DIR / f"{root.name}-{name}"
    wt.parent.mkdir(parents=True, exist_ok=True)
    async with _lock(root):
        code, base = await git(store, root, "rev-parse HEAD")
        if code:
            raise ValueError(f"В репозитории нет коммитов: {base[:300]}")
        code, out = await git(store, root, f"worktree add -q -b mevin/{name} {shlex.quote(os.path.relpath(wt, root))} HEAD")
        if code:
            raise ValueError(f"git worktree add: {out[:500]}")
        _relink(store, root, wt)
    return {"root": root, "path": wt, "branch": f"mevin/{name}", "base": base}


async def finish(store, w: dict, title: str) -> str:
    """Commits what the sub-agent left in its worktree; returns a one-line summary for the main agent."""
    wt, root, repo, wrel = w["path"], w["root"], rel_of(store, w["root"]), rel_of(store, w["path"])
    async with _lock(root):
        code, out = await git(store, wt, "add -A")
        if code:
            return f"[Workspace] Ошибка: git add в {wrel}: {out[:400]}. Изменения не закоммичены."
        code, out = await git(store, wt, "diff --cached --quiet")
        if code == 1:
            code, out = await git(store, wt, f"commit -q --no-verify -m {shlex.quote('mevin: ' + (title or 'subtask'))}")
        if code:
            return f"[Workspace] Ошибка: git commit в {wrel}: {out[:400]}. Изменения не закоммичены."
        _, stat = await git(store, wt, f"diff --shortstat {w['base']} HEAD")
    if not stat:
        return f"[Workspace] ветка {w['branch']}: изменений нет. Удалить: workspace_drop(repo=\"{repo}\", branch=\"{w['branch']}\")"
    return (f"[Workspace] ветка {w['branch']} ({wrel}): {stat}. "
            f"Слить с проверками: workspace_merge(repo=\"{repo}\", branches=[\"{w['branch']}\"])")


def _branches(out: str) -> list:
    """[(branch, path)] of the mevin/ worktrees from `git worktree list --porcelain`."""
    res, path = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[9:]
        elif line.startswith("branch refs/heads/mevin/"):
            res.append((line[len("branch refs/heads/"):], path))
    return res


def workspace_tools(store, run_checks=None) -> list:
    async def wlist(a):
        root = repo_dir(store, a.get("repo") or "")
        _, out = await git(store, root, "worktree list --porcelain")
        _, cur = await git(store, root, "branch --show-current")
        rows = []
        for b, _p in _branches(out):
            _, n = await git(store, root, f"rev-list --count {shlex.quote(cur or 'HEAD')}..{shlex.quote(b)}")
            _, st = await git(store, root, f"diff --shortstat {shlex.quote(cur or 'HEAD')}...{shlex.quote(b)}")
            rows.append(f"- {b}: коммитов не в {cur or 'HEAD'}: {n}; {st or 'изменений нет'}")
        return f"Текущая ветка: {cur or 'HEAD'}\n" + ("\n".join(rows) if rows else "Веток субагентов (mevin/…) нет")

    async def merge(a):
        root = repo_dir(store, a.get("repo") or "")
        branches = [b for b in (a.get("branches") or []) if isinstance(b, str) and b.strip()]
        if not branches:
            return "Укажи branches=[…]: ветки mevin/… из workspace_list"
        async with _lock(root):  # held through the checks: nothing else moves the branch until it is kept or rolled back
            _, dirty = await git(store, root, "status --porcelain --untracked-files=no")
            if dirty:
                return "Ошибка: в репозитории есть незакоммиченные изменения, слияние не начато:\n" + dirty[:1500]
            _, before = await git(store, root, "rev-parse HEAD")
            done = []

            async def rollback() -> str:
                code, out = await git(store, root, f"reset -q --hard {before}")
                _, now = await git(store, root, "rev-parse HEAD")
                if code or now != before:
                    return (f" ВНИМАНИЕ: откат не удался ({out[:300]}), ветка на {now[:12]}. "
                            f"Верни её вручную: git reset --hard {before[:12]} в {rel_of(store, root)}.")
                return ""
            for b in branches:
                code, out = await git(store, root, f"merge --no-ff --no-edit -m {shlex.quote('Merge ' + b)} {shlex.quote(b)}")
                if code:
                    _, conf = await git(store, root, "diff --name-only --diff-filter=U")
                    await git(store, root, "merge --abort")
                    bad = await rollback()
                    undone = f" Уже слитые в этом вызове ({', '.join(done)}) тоже откачены: ветка как до вызова." if done and not bad else ""
                    return (f"Ошибка: конфликт при слиянии {b}, слияние отменено.{undone}{bad}\n"
                            + (f"Файлы с конфликтом:\n{conf}\n" if conf else out[-1500:] + "\n")
                            + "Разреши конфликт в worktree этой ветки (влей в неё текущую ветку и поправь файлы) и повтори workspace_merge.")
                done.append(b)
            _, stat = await git(store, root, f"diff --shortstat {before} HEAD")
            rep = f"Слито: {', '.join(done)} ({stat or 'без изменений'}). Откатить всё слияние: git reset --hard {before[:12]} в {rel_of(store, root)}."
            if a.get("check", True) is not False and run_checks is not None:
                try:
                    res = await run_checks.run({"path": rel_of(store, root), "scope": "full"})
                except asyncio.CancelledError:
                    await rollback()
                    raise
                except Exception as e:
                    return f"Ошибка: интеграционная проверка упала ({e}), слияние откачено.{await rollback() or ' Ветка как до вызова.'}"
                st = re.match(r"\s*run_checks: (\w+)", res)
                if not st or st[1] != "PASSED":
                    why = {"FAILED": "не прошли", "UNVERIFIED": "ничего не подтвердили (UNVERIFIED)"}.get(st[1] if st else "", "не дали итога")
                    hint = ("Исправь ошибки в ветках субагентов и повтори workspace_merge." if st and st[1] == "FAILED" else
                            "Если проверять в проекте нечем, слей с check=false и проверь результат сам.")
                    return (f"Ошибка: интеграционные проверки после слияния {', '.join(done)} {why}, слияние откачено."
                            f"{await rollback() or ' Ветка как до вызова.'} {hint}\n\n" + res)
                rep += "\n\nИнтеграционная проверка (run_checks на результате слияния):\n" + res
        return rep

    async def drop(a):
        root = repo_dir(store, a.get("repo") or "")
        b = (a.get("branch") or "").strip()
        if not b.startswith("mevin/"):
            return "Удалять можно только ветки субагентов mevin/…"
        async with _lock(root):
            _, out = await git(store, root, "worktree list --porcelain")
            path = dict(_branches(out)).get(b)
            if path:
                wt = store.workspace.resolve() / WT_DIR / Path(path).name
                await git(store, root, f"worktree remove --force {shlex.quote(os.path.relpath(wt, root))}")
            await git(store, root, "worktree prune")
            code, out = await git(store, root, f"branch -D {shlex.quote(b)}")
        return f"Удалено: {b}" if not code else f"Ошибка: {out[:500]}"

    repo = P("string", "Путь к git-репозиторию в workspace, например workspace/app")
    return [
        make_tool("workspace_list", "Ветки субагентов (mevin/…) в репозитории: что в них изменено и не слито.", {"repo": repo}, ["repo"], wlist),
        make_tool("workspace_merge", "Слить ветки субагентов в текущую ветку репозитория (--no-ff, по очереди) и запустить полные проверки проекта на результате. "
                  "При конфликте слияние этой ветки отменяется и выводятся файлы с конфликтом.",
                  {"repo": repo, "branches": {"type": "array", "items": {"type": "string"}, "description": "Ветки mevin/… в порядке слияния"},
                   "check": P("boolean", "Запустить run_checks после слияния (по умолчанию да)")}, ["repo", "branches"], merge),
        make_tool("workspace_drop", "Удалить worktree и ветку субагента (mevin/…), например после слияния.", {"repo": repo, "branch": P("string", "Ветка mevin/…")}, ["repo", "branch"], drop),
    ]

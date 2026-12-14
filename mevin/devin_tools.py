"""v2 agent tools: talking to the user and pausing, waiting for events, plan, persistent shells, git/GitHub and playbooks."""
import asyncio
import base64
import json
import os
import re
import shlex
import shutil
import time

import httpx

from . import config
from .shells import shell_env
from .store import new_id, now_ms, safe_rel
from .tools import P, make_tool

MESSAGE = "message_user"
WAIT = "wait"
INLINE_WAIT = 60


def plan_text(items: list) -> str:
    mark = {"done": "[x]", "in_progress": "[~]"}
    return "\n".join(f"{i + 1}. {mark.get(x.get('status'), '[ ]')} {x.get('title', '')}" for i, x in enumerate(items)) or "(план пуст)"


def ws_path(store, rel: str):
    rel = safe_rel(rel or "")
    if rel == "workspace" or rel.startswith("workspace/"):
        # fs_* paths start with workspace/, the terminal cwd is relative to it: accept both forms.
        rel = rel[len("workspace"):].lstrip("/")
        base = store.workspace
    elif rel and rel.split("/")[0] in store.folders():
        base = store.files_dir / rel.split("/")[0]
        rel = rel.partition("/")[2]
    else:
        base = store.workspace
    p = base / rel if rel else base
    if not p.resolve().is_relative_to(base.resolve()):
        raise ValueError(f"Путь {rel} — ссылка за пределы папки ({p.resolve()}): так нельзя")
    return p


def github_token(vault) -> str:
    e = vault.get("github")
    if not e:
        e = next((vault.get(x["id"]) for x in vault.list() if "github" in (x.get("name") or "").casefold()), None)
    if e and e.get("secret") and hasattr(vault, "audit"):
        vault.audit(e.get("name") or "github", "GitHub API / git")
    return (e or {}).get("secret") or ""


from .vm import VM_HINT, vm_ready  # noqa: E402

FAILED = ("failure", "timed_out", "cancelled", "action_required", "error", "startup_failure")


async def gh_call(tok: str, method: str, path: str, body=None, text: bool = False):
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as cl:
        r = await cl.request(method, "https://api.github.com" + path, json=body,
                             headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    if r.status_code >= 400:
        raise ValueError(f"GitHub HTTP {r.status_code} {path}: {r.text[:300]}")
    return r.text if text else r.json()


def clip_text(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + f"\n…(обрезано, ещё {len(s) - n} символов)"


def annotate_patch(patch: str) -> tuple[str, set]:
    """Prefix each diff line with its new-file line number; returns the text and the lines GitHub accepts comments on (RIGHT side)."""
    out, ok, n = [], set(), 0
    for ln in (patch or "").splitlines():
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", ln)
        if m:
            n = int(m.group(1)); out.append(ln)
        elif ln.startswith("-"):
            out.append("     " + ln)
        elif ln.startswith("\\"):
            continue
        else:
            ok.add(n); out.append(f"{n:>4} {ln}"); n += 1
    return "\n".join(out), ok


def fit_comments(comments: list, lines: dict) -> tuple[list, list]:
    """Comments on lines outside the diff move to the nearest diff line of that file; unknown files go to the review body."""
    inline, rest = [], []
    for c in comments or []:
        path, body = str(c.get("path") or "").strip("/"), str(c.get("body") or "").strip()
        try:
            line = int(c.get("line") or 0)
        except (TypeError, ValueError):
            line = 0
        if not body:
            continue
        ok = lines.get(path)
        if not ok:
            rest.append(f"- `{path}:{line}` {body}" if path else f"- {body}")
            continue
        near = min(ok, key=lambda x: abs(x - line))
        inline.append({"path": path, "line": near, "side": "RIGHT", "body": body if near == line else f"(строка {line}) {body}"})
    return inline, rest


PR_REVIEW_SYSTEM = ("Ты ревьюер pull request. Тебе дают дифф, где у строк слева номер в новой версии файла. Ищи баги, уязвимости, "
                    "сломанную логику, утечки секретов, отсутствие обработки ошибок, явные проблемы производительности. Мелочи стиля пропускай. "
                    'Ответь только JSON: {"summary": "общий вывод", "approve": true|false, '
                    '"comments": [{"path": "файл", "line": номер_строки_из_диффа, "body": "что не так и как исправить"}]}.')


def session_tools(runner, chat_id: str, depth: int = 0, shell: bool = True, vault=None, confirm=None) -> list:
    store, T = runner.store, make_tool
    vault = vault if vault is not None else runner.vault

    async def message_user(a):
        text = (a.get("message") or "").strip()
        if not text:
            return "Пустое сообщение не отправлено"
        if a.get("block"):
            runner.block(chat_id, text)
            return "Сообщение показано, пользователь получил пуш. Заверши ход: ответ придёт следующим сообщением пользователя."
        return "Сообщение показано пользователю, продолжай работу."

    async def wait(a):
        minutes = float(a.get("minutes") or 0)
        shell, hook, task = (a.get("shell_id") or "").strip(), bool(a.get("webhook")), (a.get("task_id") or "").strip()
        reason = (a.get("reason") or "").strip()
        if shell and not runner.shells.running(shell):
            return f"Сессия {shell} уже не работает — читай вывод через shell_output"
        if not (shell or hook or task) and minutes * 60 <= INLINE_WAIT:
            await asyncio.sleep(max(1, minutes * 60))
            return f"Прошло {round(minutes * 60)} с"
        if not (shell or hook or task or minutes):
            return "Укажи minutes, shell_id, task_id или webhook=true"
        w = runner.sleep(chat_id, minutes=minutes or None, shell=shell or None, hook=hook, task=task or None, reason=reason)
        parts = [f"Сплю до {w['untilText']}" if w.get("until") else "Сплю без таймера"]
        if shell:
            parts.append(f"проснусь, когда завершится {shell}")
        if task:
            parts.append(f"проснусь, когда выполнится задача {task}")
        if w.get("hookUrl"):
            parts.append(f"вебхук для пробуждения: POST {w['hookUrl']} (тело запроса придёт мне)")
        return "; ".join(parts) + ". Заверши ход сейчас, тебя разбудят сообщением [Пробуждение]."

    async def plan_update(a):
        items = [{"title": str(x.get("title", ""))[:200], "status": x.get("status") if x.get("status") in ("pending", "in_progress", "done") else "pending"}
                 for x in (a.get("items") or []) if isinstance(x, dict) and x.get("title")]
        from .smart import normalize_plan
        items, fix = normalize_plan(items)
        runner.update(chat_id, lambda c: c.update(plan=items))
        return "План обновлён:\n" + plan_text(items) + (f"\n{fix}" if fix else "")

    async def shell_start(a):
        from .tools import HOST_DENIED, STRICT_DENIED, host_shell_ok, strict
        from .vault import secret_env
        in_vm = a.get("vm", vm_ready(store))
        if not in_vm and strict(store):
            return STRICT_DENIED
        if not in_vm and not host_shell_ok(store):
            if a.get("secrets") or confirm is None:
                return HOST_DENIED
            return await confirm("host", "", a["command"], a.get("cwd", ""), session=a.get("id") or "new")
        command, env = a["command"], secret_env(vault, a.get("secrets"), "shell_start")
        if in_vm:
            from .vm import vm_command, vm_guard
            await vm_guard(store)
            command, extra = vm_command(store, command, a.get("cwd", ""))
            env.update(extra)
        m = await runner.shells.start(a.get("id") or "", command, ws_path(store, a.get("cwd", "")), chat_id, env)
        await asyncio.sleep(1.5)
        r = runner.shells.read(m["id"], tail=3000)
        return f"Сессия {m['id']} запущена (pid {m['pid']}, {'работает' if r['running'] else 'уже завершилась, код ' + str(r['exitCode'])}).\n{runner.redact(r['text'])}"

    async def shell_output(a):
        r = runner.shells.read(a["id"], tail=int(a.get("tail") or 8000))
        state = "работает" if r["running"] else f"завершена, код {r['exitCode']}"
        return f"[{r['id']}: {state}, всего {r['size']} байт]\n{runner.redact(r['text'])}"

    async def shell_input(a):
        await runner.shells.write(a["id"], a.get("text", "") + ("" if a.get("no_newline") else "\n"))
        await asyncio.sleep(1)
        return runner.redact(runner.shells.read(a["id"], tail=3000)["text"])

    async def shell_kill(a):
        return "Остановлена" if runner.shells.kill(a["id"]) else "Сессия не запущена"

    async def shell_list(a):
        ls = runner.shells.list()
        return "\n".join(f"- {m['id']}: {'работает' if m['running'] else 'код ' + str(m['exitCode'])} — {m['command'][:120]}" for m in ls[:40]) or "Сессий нет"

    async def site_publish(a):
        name = re.sub(r"[^a-z0-9-]+", "-", (a.get("name") or "").lower()).strip("-")[:40]
        if not name:
            return "Укажи name: латиница, цифры, дефис"
        src = ws_path(store, a.get("path") or "")
        if not (src / "index.html").is_file():
            return f"В {a.get('path')} нет index.html"
        dst = store.root / "sites" / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".env*", "*.key", "*.pem"))
        base = (store.settings().get("publicUrl") or config.PUBLIC_URL).rstrip("/")
        return f"Опубликовано: {base}/sites/{name}/"

    async def git(a):
        args = shlex.split(a.get("args") or "")
        if not args:
            return "Укажи args, например: clone https://github.com/owner/repo"
        pre = []
        tok = github_token(vault)
        if tok:
            basic = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
            pre = ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]
        env = {**shell_env(store), "GIT_AUTHOR_NAME": store.settings().get("agentName") or "Mirage", "GIT_AUTHOR_EMAIL": "mirage@localhost"}
        env.setdefault("GIT_COMMITTER_NAME", env["GIT_AUTHOR_NAME"])
        env.setdefault("GIT_COMMITTER_EMAIL", env["GIT_AUTHOR_EMAIL"])
        cwd = ws_path(store, a.get("cwd", ""))
        cwd.mkdir(parents=True, exist_ok=True)
        s = store.settings()
        if args[0] == "commit" and s.get("diffReview", True) and (s.get("plannerModel") or "").strip() and not a.get("skipReview"):
            d = await asyncio.create_subprocess_exec("git", "diff", "HEAD" if ({"-a", "--all"} & set(args)) else "--cached", cwd=cwd, env=env,
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            diff = (await d.communicate())[0].decode(errors="replace")
            if diff.strip():
                from . import smart
                try:
                    issues = await smart.review_diff(s, diff, smart.task_of((store.chat(chat_id) or {}).get("messages", [])))
                except Exception:
                    issues = []
                if issues:
                    return (f"Ревью диффа ({s['plannerModel']}) нашло проблемы, коммит НЕ сделан:\n" + "\n".join(f"- {x}" for x in issues)
                            + "\nИсправь их. Если замечание неверно — повтори commit с skipReview=true.")
        p = await asyncio.create_subprocess_exec("git", *pre, *args, cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), timeout=600)
        except asyncio.TimeoutError:
            p.kill()
            return "Таймаут git"
        t = runner.redact(out.decode(errors="replace"))
        return f"exit {p.returncode}\n{t[-30000:]}"

    async def github_api(a):
        tok = github_token(vault)
        if not tok:
            return "Нет GitHub-токена: добавь в сейф запись с именем github (тип token)."
        path = "/" + (a.get("path") or "").lstrip("/")
        body = a.get("body")
        if isinstance(body, str) and body.strip():
            try:
                body = json.loads(body)
            except ValueError:
                return "body должен быть JSON"
        async with httpx.AsyncClient(timeout=60) as cl:
            r = await cl.request((a.get("method") or "GET").upper(), "https://api.github.com" + path, json=body or None,
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return runner.redact(f"HTTP {r.status_code}\n{r.text[:30000]}")

    async def github_pr(a):
        body = {"title": a["title"], "head": a["head"], "base": a.get("base") or "main", "body": a.get("body") or "", "draft": bool(a.get("draft"))}
        return await github_api({"method": "POST", "path": f"/repos/{a['repo']}/pulls", "body": body})

    def tok():
        k = github_token(vault)
        if not k:
            raise ValueError("Нет GitHub-токена: добавь в сейф запись с именем github (тип token).")
        return k

    async def pr_checks(a):
        k, repo, pr = tok(), a["repo"], int(a["pr"])
        deadline = time.monotonic() + min(int(a.get("wait_minutes") or 0), 30) * 60
        while True:
            sha = (await gh_call(k, "GET", f"/repos/{repo}/pulls/{pr}"))["head"]["sha"]
            runs = (await gh_call(k, "GET", f"/repos/{repo}/commits/{sha}/check-runs?per_page=100")).get("check_runs", [])
            sts = (await gh_call(k, "GET", f"/repos/{repo}/commits/{sha}/status")).get("statuses", [])
            items = [{"name": r["name"], "done": r["status"] == "completed", "result": r.get("conclusion") or r["status"], "url": r.get("details_url") or "",
                      "job": r["id"] if "/actions/" in (r.get("details_url") or "") else None} for r in runs]
            items += [{"name": s["context"], "done": s["state"] != "pending", "result": s["state"], "url": s.get("target_url") or "", "job": None} for s in sts]
            if all(i["done"] for i in items) or time.monotonic() >= deadline:
                break
            await asyncio.sleep(30)
        if not items:
            return f"У PR #{pr} ({sha[:7]}) нет проверок CI."
        pend = [i for i in items if not i["done"]]
        bad = [i for i in items if i["done"] and i["result"] in FAILED]
        out = [f"PR #{pr} ({sha[:7]}): проверок {len(items)}, упало {len(bad)}, ещё идут {len(pend)}"]
        out += [f"- {i['name']}: {'идёт' if not i['done'] else i['result']} {i['url']}".rstrip() for i in items]
        for i in [x for x in bad if x["job"]][:2]:
            try:
                log = await gh_call(k, "GET", f"/repos/{repo}/actions/jobs/{i['job']}/logs", text=True)
                out += [f"\n## Конец лога «{i['name']}»", log[-4000:]]
            except ValueError as e:
                out.append(f"(лог «{i['name']}» не получен: {e})")
        return runner.redact("\n".join(out))

    async def pr_comments(a):
        k, repo, pr = tok(), a["repo"], int(a["pr"])
        issue = await gh_call(k, "GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100")
        review = await gh_call(k, "GET", f"/repos/{repo}/pulls/{pr}/comments?per_page=100")
        reviews = await gh_call(k, "GET", f"/repos/{repo}/pulls/{pr}/reviews?per_page=100")
        out = [f"[ревью {r['id']}] {r['user']['login']}: {r['state']} {(r.get('body') or '').strip()}" for r in reviews if (r.get("body") or "").strip() or r["state"] != "COMMENTED"]
        out += [f"[в коде id={c['id']} {c.get('path')}:{c.get('line') or c.get('original_line')}{' ответ на ' + str(c['in_reply_to_id']) if c.get('in_reply_to_id') else ''}] {c['user']['login']}: {c['body']}" for c in review]
        out += [f"[комментарий id={c['id']}] {c['user']['login']}: {c['body']}" for c in issue]
        return runner.redact("\n".join(out) or "Комментариев нет")

    async def pr_reply(a):
        k, repo, pr = tok(), a["repo"], int(a["pr"])
        if a.get("comment_id"):
            r = await gh_call(k, "POST", f"/repos/{repo}/pulls/{pr}/comments/{int(a['comment_id'])}/replies", {"body": a["body"]})
        else:
            r = await gh_call(k, "POST", f"/repos/{repo}/issues/{pr}/comments", {"body": a["body"]})
        return f"Ответ опубликован: {r.get('html_url', '')}"

    async def pr_files(k, repo, pr):
        files = await gh_call(k, "GET", f"/repos/{repo}/pulls/{pr}/files?per_page=100")
        ann = {f["filename"]: annotate_patch(f.get("patch") or "") for f in files}
        return files, ann

    async def pr_diff(a):
        k, repo, pr = tok(), a["repo"], int(a["pr"])
        files, ann = await pr_files(k, repo, pr)
        want = (a.get("path") or "").strip("/")
        parts = [f"### {f['filename']} ({f['status']}, +{f['additions']} -{f['deletions']})\n{ann[f['filename']][0] or '(без текстового диффа)'}"
                 for f in files if not want or f["filename"] == want]
        return runner.redact(clip_text("\n\n".join(parts) or "Файлов нет", 60000))

    async def pr_review(a):
        k, repo, pr = tok(), a["repo"], int(a["pr"])
        meta = await gh_call(k, "GET", f"/repos/{repo}/pulls/{pr}")
        files, ann = await pr_files(k, repo, pr)
        comments, body = a.get("comments"), (a.get("body") or "").strip()
        if isinstance(comments, str):
            try:
                comments = json.loads(comments) if comments.strip() else []
            except ValueError:
                return "comments должен быть JSON-списком"
        event = (a.get("event") or "COMMENT").upper()
        if not comments and not body:
            from . import smart
            diff = "\n\n".join(f"### {f}\n{x[0]}" for f, x in ann.items() if x[0])
            d = smart.parse_json(await smart.judge(store.settings(), PR_REVIEW_SYSTEM,
                                                   f"## PR: {meta.get('title')}\n{(meta.get('body') or '')[:2000]}\n\n## Дифф\n{clip_text(diff, 60000)}", 0.1)) or {}
            comments, body = d.get("comments") or [], str(d.get("summary") or "").strip()
            if not a.get("event") and d.get("approve") and not comments:
                event = "APPROVE"
        if event not in ("COMMENT", "APPROVE", "REQUEST_CHANGES"):
            return "event: COMMENT, APPROVE или REQUEST_CHANGES"
        inline, rest = fit_comments(comments, {f: x[1] for f, x in ann.items()})
        text = "\n\n".join(x for x in (body, "\n".join(rest)) if x) or ("Замечаний нет" if not inline else "")
        if a.get("dry_run"):
            return json.dumps({"event": event, "body": text, "comments": inline}, ensure_ascii=False, indent=1)
        r = await gh_call(k, "POST", f"/repos/{repo}/pulls/{pr}/reviews",
                          {"commit_id": meta["head"]["sha"], "event": event, "body": text, "comments": inline})
        return f"Ревью опубликовано ({event}, замечаний в строках: {len(inline)}): {r.get('html_url', '')}"

    async def vm_status_t(a):
        from .vm import vm_status
        return await vm_status(store) if vm_ready(store) else "Своей машины на этом сервере нет."

    async def vm_clean(a):
        from .vm import CLEAN, vm_command, vm_status
        if not vm_ready(store):
            return "Своей машины на этом сервере нет."
        before = await vm_status(store)
        if not a.get("confirm"):
            return before + "\nОчистка удалит: " + CLEAN.split("; command")[0] + ", кэши go и npm. Вызови с confirm=true."
        cmd, env = vm_command(store, CLEAN)
        p = await asyncio.create_subprocess_shell(cmd, env={**shell_env(store), **env}, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out = (await asyncio.wait_for(p.communicate(), 600))[0].decode(errors="replace")[-1500:]
        return f"{out}\nБыло: {before.splitlines()[0]}\nСтало: {(await vm_status(store)).splitlines()[0]}"

    async def playbook_list(a):
        return "\n".join(f"- {p['title']}: {p.get('description', '')}" for p in store_playbooks(store)) or "Плейбуков нет"

    async def playbook_read(a):
        p = find_playbook(store, a.get("name", ""))
        return f"# {p['title']}\n{p['body']}" if p else "Плейбук не найден"

    async def playbook_save(a):
        p = find_playbook(store, a["title"]) or {"id": new_id()}
        p.update(title=a["title"].strip(), description=(a.get("description") or "").strip(), body=a["body"], updatedAt=now_ms())
        save_playbook(store, p)
        return f"Плейбук «{p['title']}» сохранён"

    tools = []
    if depth == 0:
        tools += [
            T(MESSAGE, "Написать пользователю короткое сообщение посреди работы: прогресс, находка, вопрос. block=true — нужен ответ или решение пользователя: "
                       "сообщение придёт пушем на телефон, после вызова сразу заверши ход (токены не тратятся), работа продолжится, когда пользователь ответит.",
              {"message": P("string", "Текст сообщения (Markdown)"), "block": P("boolean", "Ждать ответа пользователя")}, ["message"], message_user),
            T(WAIT, f"Подождать. До {INLINE_WAIT} секунд — просто пауза. Дольше, или до события — сессия засыпает (токены не тратятся) и будет разбужена сообщением "
                    "[Пробуждение]: по таймеру minutes, когда завершится фоновая сессия shell_id, когда выполнится задача расписания task_id, "
                    "или когда придёт POST на вебхук (webhook=true вернёт URL). Сообщение пользователя будит сразу.",
              {"minutes": P("number", "Сколько минут ждать (можно дробное)"), "shell_id": P("string", "Проснуться, когда завершится эта сессия терминала"),
               "task_id": P("string", "Проснуться, когда выполнится эта задача расписания"), "webhook": P("boolean", "Выдать URL вебхука для пробуждения"),
               "reason": P("string", "Зачем жду (видно пользователю)")}, [], wait),
        ]
    tools.append(
        T("plan_update", "Записать план работы списком шагов со статусами (pending, in_progress, done). Пользователь видит его во вкладке «План». "
                         "Для многошаговых задач создай план в начале и обновляй статусы по ходу; всегда передавай весь список. В работе (in_progress) ровно один шаг.",
          {"items": {"type": "array", "description": "Все шаги плана", "items": {"type": "object", "properties": {"title": P("string", "Шаг"), "status": P("string", "pending|in_progress|done")}, "required": ["title"]}}},
          ["items"], plan_update))
    if shell:
        tools += [
        T("vm_status", "Размер твоей машины, свободное место на сервере и лимиты (память, процессы, диск).", {}, [], vm_status_t),
        T("vm_clean", "Очистить машину: кэш apt, /tmp, ~/.cache, кэши go и npm. Без confirm только показывает размер.",
          {"confirm": P("boolean", "Да, очистить")}, [], vm_clean),
        T("shell_start", "Запустить команду в постоянной фоновой сессии терминала (сервер, сборка, долгий скрипт). Вывод копится, читай его через shell_output. "
                         "cwd — путь в рабочей папке или синхронизированной папке телефона.",
          {"id": P("string", "Имя сессии, например build или dev-server"), "command": P("string", "Команда sh"), "cwd": P("string", "Рабочая папка"), "vm": P("boolean", VM_HINT), "secrets": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Секреты в переменные окружения: {\"ИМЯ_ПЕРЕМЕННОЙ\": \"запись vault\"}. Значение ты не видишь, в выводе оно скрыто"}}, ["command"], shell_start),
        T("shell_output", "Прочитать вывод фоновой сессии терминала (последние tail байт).", {"id": P("string", "Имя сессии"), "tail": P("integer", "Сколько байт с конца (по умолчанию 8000)")}, ["id"], shell_output),
        T("shell_input", "Отправить текст на вход фоновой сессии (ответ на запрос программы).", {"id": P("string", "Имя сессии"), "text": P("string", "Текст"), "no_newline": P("boolean", "Не добавлять перевод строки")}, ["id", "text"], shell_input),
        T("shell_kill", "Остановить фоновую сессию терминала.", {"id": P("string", "Имя сессии")}, ["id"], shell_kill),
        T("shell_list", "Список фоновых сессий терминала.", {}, [], shell_list),
        T("git", "Выполнить git (clone, status, add, commit, push, checkout -b, log, diff…) в рабочей папке. Авторизация на github.com — токеном из сейфа (запись github). "
                 "args — аргументы после git, cwd — папка репозитория (например repo-name после clone).",
          {"args": P("string", "Аргументы git"), "cwd": P("string", "Папка"),
           "skipReview": P("boolean", "Пропустить ревью диффа перед commit (только если замечания ревьюера неверны)")}, ["args"], git),
        T("site_publish", "Опубликовать статический сайт (папка с index.html) по публичной ссылке на сервере. Повторная публикация с тем же name обновляет сайт.",
          {"name": P("string", "Имя сайта: латиница, цифры, дефис"), "path": P("string", "Папка сайта в рабочей папке, например workspace/site")},
          ["name", "path"], site_publish),
    ]
    tools += [
        T("github_pr", "Создать pull request на GitHub. Сначала запушь ветку через git.", {"repo": P("string", "owner/name"), "head": P("string", "Ветка с изменениями"),
          "base": P("string", "Целевая ветка (main)"), "title": P("string", "Заголовок"), "body": P("string", "Описание"), "draft": P("boolean", "Черновик")}, ["repo", "head", "title"], github_pr),
        T("github_api", "Вызов GitHub REST API с токеном из сейфа: комментарии, issues, проверки, ревью. path — например /repos/owner/name/issues.",
          {"method": P("string", "GET|POST|PATCH|PUT|DELETE"), "path": P("string", "Путь API"), "body": P("string", "JSON-тело")}, ["path"], github_api),
        T("github_pr_checks", "Статус CI у PR: какие проверки прошли и упали, с концом лога упавших GitHub Actions. wait_minutes — ждать до конца проверок (до 30 мин).",
          {"repo": P("string", "owner/name"), "pr": P("integer", "Номер PR"), "wait_minutes": P("integer", "Сколько минут ждать завершения")}, ["repo", "pr"], pr_checks),
        T("github_pr_comments", "Все комментарии PR: ревью, замечания в коде (с id, файлом и строкой) и обычные комментарии.",
          {"repo": P("string", "owner/name"), "pr": P("integer", "Номер PR")}, ["repo", "pr"], pr_comments),
        T("github_pr_reply", "Ответить в PR: comment_id — ответ в ветке замечания в коде, без него — общий комментарий.",
          {"repo": P("string", "owner/name"), "pr": P("integer", "Номер PR"), "body": P("string", "Текст"), "comment_id": P("integer", "id замечания в коде")}, ["repo", "pr", "body"], pr_reply),
        T("github_pr_diff", "Дифф PR по файлам с номерами строк новой версии — по ним ставь замечания в github_pr_review. path — только один файл.",
          {"repo": P("string", "owner/name"), "pr": P("integer", "Номер PR"), "path": P("string", "Файл")}, ["repo", "pr"], pr_diff),
        T("github_pr_review", "Ревью PR с замечаниями в строках кода. comments — [{path, line, body}] с номерами из github_pr_diff; "
          "строки вне диффа сдвигаются к ближайшей строке диффа. Без comments и body ревью пишет модель-планировщик сама. dry_run — показать, не публикуя.",
          {"repo": P("string", "owner/name"), "pr": P("integer", "Номер PR"), "comments": P("string", "JSON-список замечаний"), "body": P("string", "Общий вывод"),
           "event": P("string", "COMMENT|APPROVE|REQUEST_CHANGES"), "dry_run": P("boolean", "Не публиковать")}, ["repo", "pr"], pr_review),
        T("playbook_list", "Список плейбуков — сохранённых сценариев «как делать X».", {}, [], playbook_list),
        T("playbook_read", "Прочитать плейбук по названию.", {"name": P("string", "Название")}, ["name"], playbook_read),
        T("playbook_save", "Сохранить или обновить плейбук: пошаговый сценарий, который можно будет запускать одной кнопкой.",
          {"title": P("string", "Название"), "description": P("string", "Кратко, когда применять"), "body": P("string", "Шаги сценария (Markdown)")}, ["title", "body"], playbook_save),
    ]
    return tools


def store_playbooks(store) -> list:
    try:
        return json.loads((store.root / "playbooks.json").read_text("utf-8"))
    except Exception:
        return []


def find_playbook(store, key: str):
    k = (key or "").strip().casefold()
    return next((p for p in store_playbooks(store) if k and k in (p["id"].casefold(), p["title"].casefold())), None)


def save_playbook(store, p: dict):
    with store.lock:
        items = [x for x in store_playbooks(store) if x["id"] != p["id"]] + [p]
        store._write(store.root / "playbooks.json", json.dumps(items, ensure_ascii=False))


def delete_playbook(store, pid: str):
    with store.lock:
        store._write(store.root / "playbooks.json", json.dumps([x for x in store_playbooks(store) if x["id"] != pid], ensure_ascii=False))

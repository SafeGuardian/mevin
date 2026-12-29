"""Server-side agent tools; names match the Android app so skills and prompts work on both."""
import asyncio
import difflib
import fnmatch
import json
import os
import re
import time
from pathlib import Path
from html.parser import HTMLParser

import httpx

from . import config
from .store import Store, now_ms, render_skill, safe_kb_name, safe_rel, slug

WS = "workspace"


class Tool:
    name = ""
    description = ""
    params: dict = {}
    required: list = []

    def spec(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": {"type": "object", "properties": self.params, "required": self.required}}}

    async def run(self, args: dict) -> str:
        raise NotImplementedError


def P(t, d, **kw):
    return {"type": t, "description": d, **kw}


def make_tool(name, description, params, required, fn):
    t = Tool()
    t.name, t.description, t.params, t.required = name, description, params, required
    t.run = fn
    return t


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, a):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "tr"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def html_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(p.out)).strip()


FAILED = re.compile(r"(\d+) (?:failed|error)|failures=(\d+)|errors=(\d+)")
_red: dict = {}  # project root -> failing tests in the last automatic run (0 = green)


def project_root(f):
    return next((d for d in [f.parent, *f.parents] if (d / ".git").exists() or (d / "pyproject.toml").exists()), None)


async def _git(root, *args) -> str:
    p = await asyncio.create_subprocess_exec("git", *args, cwd=root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await p.communicate()
    return out.decode().strip() if p.returncode == 0 else ""


async def checkpoint(f):
    """Before an edit while the project's tests are green: remember the current tree as refs/mirage/checkpoint (working copy untouched)."""
    root = project_root(f)
    if root is None or not (root / ".git").exists() or _red.get(str(root), 0) != 0:
        return
    sha = await _git(root, "stash", "create") or await _git(root, "rev-parse", "HEAD")
    if sha:
        await _git(root, "update-ref", "refs/mirage/checkpoint", sha)


def failed_count(code: int, out: str) -> int:
    if code == 0:
        return 0
    return max(1, sum(int(x) for m in FAILED.finditer(out) for x in m.groups() if x))


async def check_file(f, tests: bool = True) -> str:
    """Auto-check after an edit: syntax of .py/.json, then the project's tests if there are any (setting autoTest)."""
    suf = f.suffix.lower()
    try:
        src = f.read_text("utf-8", errors="replace")
    except Exception:
        return ""
    if suf == ".json":
        try:
            json.loads(src)
            return "\nПроверка: JSON корректен."
        except ValueError as e:
            return f"\n⚠ Проверка: JSON с ошибкой: {e}. Исправь."
    if suf != ".py":
        return ""
    try:
        compile(src, str(f), "exec")
    except SyntaxError as e:
        line = (e.text or "").rstrip()
        return f"\n⚠ Проверка синтаксиса: SyntaxError в строке {e.lineno}: {e.msg}\n    {line}\nИсправь через fs_edit, прежде чем идти дальше."
    out = "\nПроверка синтаксиса: OK."
    root = project_root(f)
    if not tests or root is None or not any(root.glob("test*.py")) and not (root / "tests").is_dir():
        return out
    py = root / ".venv" / "bin" / "python"
    py = str(py) if py.exists() else "python3"
    has_pytest = (await (await asyncio.create_subprocess_exec(py, "-c", "import pytest", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)).wait()) == 0
    cmd = [py, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider"] if has_pytest else [py, "-m", "unittest", "-q"]
    p = await asyncio.create_subprocess_exec(*cmd, cwd=root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        res, _ = await asyncio.wait_for(p.communicate(), timeout=60)
    except asyncio.TimeoutError:
        p.kill()
        return out + " Тесты не уложились в 60 с, запусти их сам."
    text = res.decode(errors="replace").strip()
    tail = "\n".join(text.split("\n")[-25:])
    was, now = _red.get(str(root)), failed_count(p.returncode, text)
    _red[str(root)] = now
    worse = ""
    if was is not None and now > was:
        rel = f.relative_to(root)
        back = (f"Последнее зелёное состояние сохранено: откатить файл — shell_exec `git checkout refs/mirage/checkpoint -- {rel}` (cwd проекта)."
                if was == 0 and (root / ".git").exists() else "Верни прежний фрагмент через fs_edit, если правка была ошибочной.")
        worse = f"\n⚠ Тесты стали хуже: было упавших {was}, стало {now}. {back}"
    return out + f"\nАвтотесты ({' '.join(cmd[1:3])}, код {p.returncode}{', всё зелёное' if p.returncode == 0 else ''}):\n{tail}{worse}"


SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", "build", "dist", ".idea", ".gradle"}
CODE_DEF = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|fun|interface|object)\s+(\w+)", re.M)


def repo_map(root, limit: int = 12000) -> str:
    """Project overview: files with sizes and their top-level classes/functions (line numbers), so the model knows where to look."""
    import ast
    out = []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if any(x in SKIP_DIRS or x.startswith(".") and x not in (".github",) for x in rel.parts) or not f.is_file():
            continue
        line = f"{rel} ({f.stat().st_size} б)"
        if f.suffix in (".py", ".js", ".ts", ".kt", ".java", ".go", ".rs") and f.stat().st_size < 400_000:
            src = f.read_text("utf-8", errors="replace")
            names = []
            if f.suffix == ".py":
                try:
                    for n in ast.parse(src).body:
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            names.append(f"{n.name}():{n.lineno}")
                        elif isinstance(n, ast.ClassDef):
                            meth = [m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                            names.append(f"class {n.name}:{n.lineno}" + (f" [{', '.join(meth[:12])}]" if meth else ""))
                except SyntaxError as e:
                    names.append(f"SyntaxError в строке {e.lineno}")
            else:
                names = [f"{m.group(1)}:{src.count(chr(10), 0, m.start()) + 1}" for m in CODE_DEF.finditer(src)][:30]
            if names:
                line += " — " + ", ".join(names)
        out.append(line)
        if sum(map(len, out)) > limit:
            out.append("[…список обрезан; уточни path]")
            break
    return "\n".join(out) or "Папка пуста"


_markets: dict = {}


def market_of(store: Store):
    from .devin_tools import github_token
    from .market import Market
    from .vault import Vault
    k = str(store.root)
    if k not in _markets:
        v = Vault(store.root)
        _markets[k] = Market(store, lambda: github_token(v))
    return _markets[k]


CACHES = [".npm", ".cache", "go/pkg/mod", ".gradle/caches", ".cargo/registry", ".m2/repository", ".bun/install/cache", ".local/share/pnpm"]


def _size(path: Path) -> int:
    n = 0
    for dp, _, fs in os.walk(path):
        for f in fs:
            try:
                n += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return n


def _mb(n: int) -> str:
    return f"{n / 1e6:.0f} МБ" if n < 1e9 else f"{n / 1e9:.1f} ГБ"


def clean_candidates(store, days: int = 14) -> list:
    """Things in the workspace that rebuild themselves: package caches, stale node_modules, old screenshots."""
    ws, out, old = store.workspace, [], time.time() - days * 86400
    for c in CACHES:
        if (ws / c).is_dir():
            out.append((ws / c, "кэш пакетов"))
    for nm in ws.glob("**/node_modules"):
        if any(x in out for x in nm.parents) or "node_modules" in nm.parent.parts or ".npm" in nm.parts:
            continue
        if nm.parent.stat().st_mtime < old:
            out.append((nm, f"node_modules проекта, не менялся {days}+ дн."))
    for f in (store.root / "images").glob("*"):
        if f.stat().st_mtime < old and not f.name.startswith("up-"):  # the user's chat attachments stay
            out.append((f, "старый скриншот"))
    return out


def _rm(path: Path):
    if path.is_file():
        return path.unlink(missing_ok=True)
    def fix(func, p, _):
        os.chmod(os.path.dirname(p), 0o755)
        os.chmod(p, 0o755)
        func(p)
    import shutil
    shutil.rmtree(path, onerror=fix)


from .vm import VM_HINT, vm_ready  # noqa: E402

LEVELS = ["low", "medium", "high"]


from .policy import maximum, strict  # noqa: E402,F401  levels: standard < strict < maximum, set only in the web panel


import contextvars  # noqa: E402

PROGRESS = contextvars.ContextVar("tool_progress", default=None)  # set by the agent around a tool call: fn(dict) shows live progress


def host_shell_ok(store) -> bool:
    """Commands outside the VM, on this server as the Mevin user (who can read the vault): only when the owner allowed it in the panel."""
    return not strict(store) and (bool(store.settings().get("hostShell")) or os.environ.get("MEVIN_HOST_SHELL") == "1")


STRICT_DENIED = "Ошибка: усиленный уровень безопасности, команды на сервере вне VM запрещены. Выполни в VM (vm=true)."


HOST_DENIED = ("Ошибка: команды на сервере вне VM без подтверждения выключены (Настройки → «Команды на сервере вне VM»). "
               "Выполни в VM (vm=true) или попроси пользователя включить.")


def skill_tools(store: Store, shell_exec) -> list:
    """Инструменты из навыков: tools.json в папке навыка — {"tools": [{name, description, parameters, run, timeout}]}.
    Команда run выполняется в машине (VM) в папке навыка, аргументы — в переменных ARG_<параметр>."""
    import json as _json
    import shlex as _shlex
    out = []
    for sk in store.skills():
        if not sk.get("enabled", True):
            continue
        d = store.skills_dir / sk["dir"]
        mf = d / "tools.json"
        if not mf.is_file():
            continue
        try:
            spec = _json.loads(mf.read_text("utf-8", errors="replace"))
        except Exception:
            continue
        items = spec.get("tools") if isinstance(spec, dict) else None
        if not isinstance(items, list):
            continue
        for it in items[:20]:
            try:
                if not isinstance(it, dict) or not re.fullmatch(r"[a-z0-9_]{2,40}", str(it.get("name") or "")):
                    continue
                tname = f"skt_{sk['dir']}_{it['name']}"[:64]
                desc = str(it.get("description") or "")[:400] or f"Инструмент навыка {sk['name']}"
                run_cmd_tpl = str(it.get("run") or "").strip()
                if not run_cmd_tpl:
                    continue
                params = it.get("parameters") if isinstance(it.get("parameters"), dict) else {}
                props = params.get("properties") if isinstance(params.get("properties"), dict) else {}
                required = [str(x) for x in params.get("required") or [] if isinstance(x, str) and x in props]
                tmo = min(max(int(it.get("timeout") or 120), 1), 600)
            except Exception:
                continue
            pj = {k: {kk: vv for kk, vv in (v.items() if isinstance(v, dict) else []) if kk in ("type", "description", "enum")} for k, v in props.items()}

            async def _run(a, _tpl=run_cmd_tpl, _d=d, _dir=sk["dir"], _props=props, _tmo=tmo, _req=required):
                missing = [k for k in _req if a.get(k) in (None, "")]
                if missing:
                    return "Не хватает обязательных параметров: " + ", ".join(missing)
                ws_skill = Path(".mevin-skills") / _dir
                root_ws = store.workspace.resolve()
                dst = root_ws / ws_skill
                if dst.parent.resolve() != (root_ws / ".mevin-skills").resolve() or (root_ws / ".mevin-skills").is_symlink() or dst.is_symlink():
                    return "Ошибка: площадка инструментов навыка вне workspace — отклонено"
                stamp = dst / ".stamp"
                cur = str(max((x.stat().st_mtime_ns for x in _d.rglob("*") if x.is_file()), default=0))
                if not stamp.is_file() or stamp.read_text() != cur:
                    import shutil
                    if dst.exists() and not dst.is_dir():
                        return "Ошибка: площадка инструментов навыка занята не каталогом — отклонено"
                    shutil.rmtree(dst, ignore_errors=True)
                    dst.mkdir(parents=True, exist_ok=True)
                    for x in _d.rglob("*"):
                        if x.is_file() and not x.is_symlink() and x.stat().st_size <= 2_000_000:
                            o = dst / x.relative_to(_d)
                            o.parent.mkdir(parents=True, exist_ok=True)
                            o.write_bytes(x.read_bytes())
                    stamp.write_text(cur)
                    gi = root_ws / ".git"
                    gd = gi if gi.is_dir() else None
                    if gi.is_file() and not gi.is_symlink():
                        try:
                            line = gi.read_text("utf-8", errors="replace").strip()
                            if line.startswith("gitdir:"):
                                gd = Path(line[7:].strip())  # worktree: exclude живёт в общем gitdir коммитов
                                gd = gd.parent.parent if gd.name == "worktrees" or gd.parent.name == "worktrees" else gd
                        except OSError:
                            gd = None
                    ex = (gd / "info" / "exclude") if gd and gd.is_dir() else None
                    if ex is not None and not ex.is_symlink():
                        try:
                            body = ex.read_text("utf-8", errors="replace") if ex.exists() else ""
                            if ".mevin-skills" not in body:
                                with ex.open("a") as fh:
                                    fh.write(("\n" if body and not body.endswith("\n") else "") + ".mevin-skills/\n")
                        except OSError:
                            pass
                exports = " ".join(f"export ARG_{k}={_shlex.quote(str(a[k]))}" for k in _props if k in a and re.fullmatch(r"[A-Za-z_]\w*", k))
                cmd = (exports + "; " if exports else "") + _tpl
                return await shell_exec({"command": cmd, "cwd": str(ws_skill), "timeout": _tmo})

            out.append(make_tool(tname, desc + f" (навык {sk['name']})", pj, required, _run))
    return out


def build_tools(store: Store, vault=None, confirm=None) -> list:
    """vault: what this agent may use (a bot's ScopedVault); confirm(kind, target, command, cwd): ask the user before a command outside the VM."""
    s = store.settings()

    def fpath(path: str):
        rel = safe_rel(path)
        if not rel:
            return None, None, ""
        folder, _, rest = rel.partition("/")
        if folder != WS and folder not in store.folders():
            raise ValueError(unknown(folder))
        base = store.workspace if folder == WS else store.folder_dir(folder)
        if rest and not (base / rest).resolve().is_relative_to(Path(base).resolve()):
            raise ValueError(f"{path} — ссылка за пределы папки {folder}: так нельзя")
        return folder, base, rest

    def inside(p, base) -> bool:
        return p.resolve().is_relative_to(Path(base).resolve())

    def unknown(folder):
        return (f"Нет папки телефона «{folder}». Папки телефона: {', '.join(store.folders()) or 'нет'}. "
                f"Проекты, код и git держи в рабочей папке сервера: пути вида {WS}/{folder}/… (там же работает терминал).")

    async def memory_update(a):
        mode = a.get("mode", "append")
        text = a.get("text", "")
        cur = store.read_kb("memory.md")
        if a.get("old") and mode in ("edit", "replace"):
            if a["old"] not in cur:
                return "Фрагмент old не найден в memory.md"
            nxt = cur.replace(a["old"], text)
        elif mode in ("replace", "rewrite"):
            nxt = text
        elif mode in ("confirm", "doubt"):
            frag = (a.get("old") or text).strip()
            lines = cur.splitlines()
            i = next((i for i, ln in enumerate(lines) if frag and frag in ln), None)
            if i is None:
                return "Пункт не найден в memory.md"
            m = re.search(r"confidence: (low|medium|high)", lines[i])
            lv = LEVELS.index(m.group(1)) if m else 0
            lv += 1 if mode == "confirm" else -1
            if lv < 0:
                del lines[i]
                store.write_kb("memory.md", "\n".join(lines) + "\n")
                return "Пункт с низкой уверенностью оказался неверным и удалён"
            lv = min(lv, 2)
            ln = re.sub(r"; used: [\d-]+", "", lines[i])
            tag = f"confidence: {LEVELS[lv]}; used: {time.strftime('%Y-%m-%d')}"
            lines[i] = re.sub(r"confidence: (low|medium|high)", tag, ln) if m else ln.rstrip() + f" [{tag}]"
            store.write_kb("memory.md", "\n".join(lines) + "\n")
            return f"Уверенность: {LEVELS[lv]}"
        else:
            item = text.strip()
            if "confidence:" not in item:
                conf = a.get("confidence") if a.get("confidence") in LEVELS else "low"
                item = (item if item.startswith(("-", "*", "#")) else "- " + item) + f" [added: {time.strftime('%Y-%m-%d')}; confidence: {conf}]"
            nxt = cur.rstrip() + "\n" + item + "\n"
        store.write_kb("memory.md", nxt)
        return "Память обновлена"

    async def chat_search(a):
        q = (a.get("query") or "").strip().lower()
        words = [w for w in re.findall(r"\w+", q) if len(w) > 2] or ([q] if q else [])
        if not words:
            return "Пустой запрос"
        res = []
        for c in store.chats():
            score, snips = (5 if q in (c.get("title") or "").lower() else 0), []
            for m in c.get("messages", []):
                if m["role"] not in ("user", "assistant", "summary"):
                    continue
                t = m.get("content") or ""
                low = t.lower()
                hit = sum(low.count(w) for w in words)
                if hit:
                    score += hit
                    if len(snips) < 3:
                        i = min(low.find(w) for w in words if w in low)
                        snips.append(t[max(0, i - 120): i + 200].replace("\n", " "))
            if score:
                res.append((score, c, snips))
        if not res:
            return f"Ничего не найдено по «{q}»"
        res.sort(key=lambda x: -x[0])
        return "\n\n".join(f"### {c.get('title')} (chat_id={c['id']}, {time.strftime('%Y-%m-%d', time.localtime(c.get('updatedAt', 0) / 1000))})\n"
                           + "\n".join(f"- …{s}…" for s in sn) for _, c, sn in res[:int(a.get("limit") or 8)])

    async def chat_read(a):
        c = store.chat(a.get("chat_id") or "")
        if not c:
            return "Чат не найден"
        t = "\n\n".join(f"[{m['role']}] {m['content']}" for m in c["messages"] if m["role"] in ("user", "assistant", "summary") and (m.get("content") or "").strip())
        return f"# {c.get('title')}\n\n" + (t if len(t) <= 30000 else "[…начало пропущено…]\n" + t[-30000:])

    async def kb_read(a):
        return store.read_kb(a["name"]) or f"Файл {a['name']} пуст или не найден. Есть: " + ", ".join(k["name"] for k in store.kb_index())

    async def kb_write(a):
        store.write_kb(a["name"], a["content"], a.get("description"))
        return f"Сохранено: {safe_kb_name(a['name'])}"

    async def skill_load(a):
        for sk in store.skills():
            if (sk["name"] == a["name"] or sk["dir"] == a["name"]) and not sk.get("enabled", True):
                return f"Навык «{a['name']}» отключён пользователем"
            if sk["name"] == a["name"] or sk["dir"] == a["name"]:
                d = store.skills_dir / sk["dir"]
                extra = [str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() and p.name != "SKILL.md"]
                has_t = (d / "tools.json").is_file()
                note = "\n\nУ навыка есть инструменты (tools.json): они уже доступны как инструменты skt_" + sk["dir"] + "_*." if has_t else ""
                return sk["body"] + note + (("\n\nФайлы навыка (читай через skill_load с file): " + ", ".join(extra)) if extra else "") if not a.get("file") else (d / safe_rel(a["file"])).read_text("utf-8", errors="replace")[:60000]
        return "Навык не найден"

    async def skill_search(a):
        words = [w for w in re.findall(r"\w+", (a.get("query") or "").casefold()) if len(w) > 1]
        scored = []
        for sk in store.skills():
            if not sk["enabled"]:
                continue
            name, desc = sk["name"].casefold(), (sk.get("description") or "").casefold()
            sc = sum(3 * (w in name) + (w in desc) for w in words)
            if sc:
                scored.append((sc, sk["name"], (sk.get("description") or "").strip()[:240]))
        scored.sort(key=lambda x: (-x[0], x[1]))
        top = scored[: int(a.get("limit") or 10)]
        return "\n".join(f"- {n}: {d}" for _, n, d in top) or "Подходящих навыков не найдено"

    async def skill_market_search(a):
        m = market_of(store)
        plugin = (a.get("plugin") or "").strip()
        found = await m.search(plugin or a.get("query") or "")
        if plugin:
            found = [p for p in found if p["name"].lower() == plugin.lower()] or found
        if not found:
            return "Ничего не найдено"
        out = []
        for i, p in enumerate(found[:8]):
            out.append(f"### {p['name']} ({p['marketplace']})\n{p['description'][:300]}")
            if p.get("repo") is None:
                out.append("(не на GitHub — установка недоступна)")
            elif i < 3:
                try:
                    sk = await m.skills(p)
                    out += [f"- skill `{x['name']}`: {x['description'][:200]}" for x in sk] or ["(навыков нет — только команды/агенты/MCP)"]
                except Exception as e:
                    out.append(f"(не удалось получить навыки: {e})")
        return "\n".join(out)

    async def skill_install(a):
        m = market_of(store)
        p = next((p for p in await m.search("") if p["name"].lower() == a["plugin"].strip().lower()), None)
        if p is None:
            return f"Ошибка: плагин «{a['plugin']}» не найден"
        allsk = await m.skills(p)
        sn = (a.get("skill") or "").strip()
        pick = [x for x in allsk if not sn or x["name"].lower() == sn.lower() or x["dir"].endswith("/" + sn)]
        if not pick:
            return "Ошибка: навыки не найдены. В плагине: " + (", ".join(x["name"] for x in allsk) or "нет навыков")
        names = [await m.install(x) for x in pick]
        return f"Установлено: {', '.join(names)}. Загружай через skill_load."

    async def skill_save(a):
        d = slug(a["name"])
        store.put_skill(d, {"SKILL.md": render_skill(d, a["description"], a["body"])}, b64=False)
        return f"Навык {d} сохранён"

    async def fs_list(a):
        path = a.get("path", "")
        if not safe_rel(path):
            return "Папки:\n" + "\n".join([f"- {WS}/ (рабочая папка сервера)"] + [f"- {f}/ (телефон)" for f in store.folders()])
        folder, base, rest = fpath(path)
        d = base / rest
        if not d.is_dir():
            return f"Не найдено: {path}"
        rows = [f"{'📁 ' + p.name + '/' if p.is_dir() else '📄 ' + p.name + f' ({p.stat().st_size} Б)'}" for p in sorted(d.iterdir()) if not p.name.endswith(".part")]
        return "\n".join(rows) or "(пусто)"

    async def fs_read(a):
        folder, base, rest = fpath(a["path"])
        f = base / rest if base else None
        if not f or not f.is_file():
            return f"Не найдено: {a['path']}"
        t = f.read_text("utf-8", errors="replace")
        if a.get("offset") is not None and a.get("start_line") is None:
            off, lim = int(a.get("offset", 0)), int(a.get("limit", 40000))
            return t[off:off + lim] + (f"\n[…ещё {len(t) - off - lim} символов, offset={off + lim}]" if len(t) > off + lim else "")
        lines = t.split("\n")
        start = max(1, int(a.get("start_line") or 1))
        end = min(len(lines), int(a.get("end_line") or start + 399))
        body = "\n".join(f"{i:>4}| {lines[i - 1]}" for i in range(start, end + 1))
        more = f"\n[…строки {end + 1}–{len(lines)}: fs_read со start_line={end + 1}]" if end < len(lines) else ""
        return f"{a['path']} (строки {start}–{end} из {len(lines)}; номера строк не часть файла)\n{body}{more}"

    async def fs_edit(a):
        folder, base, rest = fpath(a["path"])
        f = base / rest if base else None
        if not f or not f.is_file():
            return f"Не найдено: {a['path']} (новый файл создавай через fs_write)"
        t = f.read_text("utf-8", errors="replace")
        old, new = a.get("old", ""), a.get("new", "")
        if not old:
            return "Укажи old — точный фрагмент, который заменить"
        n = t.count(old)
        if n == 0:
            alt = re.sub(r"(?m)^\s*\d+\| ?", "", old)  # номера строк из fs_read
            if alt != old and t.count(alt) == 1:
                old, n = alt, 1
            else:
                near = difflib.get_close_matches(old.strip().split("\n")[0], t.split("\n"), n=3, cutoff=0.5)
                return ("Фрагмент old не найден в файле (нужно точное совпадение, с отступами). "
                        + ("Похожие строки: " + " | ".join(x.strip() for x in near) + ". " if near else "") + "Перечитай файл через fs_read.")
        if n > 1 and not a.get("replace_all"):
            return f"Фрагмент old встречается {n} раз — добавь в old соседние строки, чтобы он был уникальным, или replace_all=true"
        t2 = t.replace(old, new) if a.get("replace_all") else t.replace(old, new, 1)
        if folder == WS:
            await checkpoint(f)
            store._write(f, t2)
        else:
            store.file_put(folder, rest, t2.encode())
        line = t[:t.find(old)].count("\n") + 1
        from .code import note_change
        note_change(f)
        return f"Изменено: {a['path']}, строка {line} ({n if a.get('replace_all') else 1} замен)" + await check_file(f, s.get("autoTest", True) and not getattr(store, "jail", False))

    async def workspace_usage(a):
        rows = sorted(((_size(e) if e.is_dir() else e.stat().st_size, e.name) for e in store.workspace.iterdir()), reverse=True)
        total = sum(n for n, _ in rows)
        return f"Рабочая папка: {_mb(total)}\n" + "\n".join(f"{_mb(n):>8}  {name}" for n, name in rows[:30])

    async def workspace_clean(a):
        items = [(p, why, _size(p) if p.is_dir() else p.stat().st_size) for p, why in clean_candidates(store, int(a.get("days") or 14))]
        if not items:
            return "Чистить нечего"
        lst = "\n".join(f"{_mb(n):>8}  {p.relative_to(store.root)} — {why}" for p, why, n in items)
        total = _mb(sum(n for *_, n in items))
        if not a.get("confirm"):
            return f"Можно освободить {total} (всё это скачается или пересоберётся заново):\n{lst}\nУдалить: workspace_clean confirm=true"
        for p, *_ in items:
            await asyncio.to_thread(_rm, p)
        return f"Удалено {total}:\n{lst}\nПроекты, git-репозитории, чаты и база знаний не тронуты."

    async def blueprint_apply(a):
        if getattr(store, "jail", False):
            return "Ошибка: blueprint_apply недоступен субагенту в worktree"
        if strict(store):
            return "Ошибка: усиленный уровень безопасности, blueprint_apply выполняет команды на сервере вне VM и поэтому запрещён"
        bp = store.read_kb("blueprint.md") or ""
        blocks = re.findall(r"```(?:bash|sh)\n(.*?)```", bp, re.S)
        if not blocks:
            return "В базе знаний нет blueprint.md с блоками ```bash. Опиши окружение: какие инструменты и версии ставить, по блоку на шаг, и сохрани через kb_write."
        from .shells import shell_env
        out = []
        for b in blocks:
            p = await asyncio.create_subprocess_shell(b, cwd=store.workspace, env=shell_env(store), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                o, _ = await asyncio.wait_for(p.communicate(), 1800)
            except asyncio.TimeoutError:
                p.kill()
                o = b"[time out 30 min]"
            text = o.decode(errors="replace")
            out.append(f"$ {b.strip().splitlines()[0]}…\n{text[-1500:]}\n[код {p.returncode}]")
            if p.returncode:
                break
        return "\n\n".join(out)

    async def repo_map_tool(a):
        folder, base, rest = fpath(a.get("path") or WS)
        top = base / rest if base else None
        if not top or not top.is_dir():
            return f"Нет папки {a.get('path')}"
        m = repo_map(top)
        readme = next((top / n for n in ("README.md", "README.rst", "README.txt", "README") if (top / n).is_file()), None)
        head = readme.read_text(errors="replace")[:3000] if readme else ""
        name = re.sub(r"[^\w.-]+", "-", top.name) or "repo"
        store.write_kb(f"repo-{name}.md", f"# Индекс репозитория {top.name}\n\nПуть: {a.get('path')}\nОбновлён: {time.strftime('%Y-%m-%d %H:%M')}\n\n"
                       + (f"## README (начало)\n{head}\n\n" if head else "") + "## Карта\n" + m,
                       description=f"Индекс репозитория {top.name}: README и карта файлов/функций", in_prompt=False)
        return m + f"\n\n[Индекс сохранён в базе знаний: repo-{name}.md — в следующий раз читай его через kb_read]"

    async def grep(a):
        try:
            rx = re.compile(a["pattern"], 0 if a.get("case") else re.I)
        except re.error as e:
            return f"Неверное регулярное выражение: {e}"
        pat = a.get("glob") or "*"
        roots = [fpath(a["path"])] if a.get("path") else [(WS, store.workspace, "")] + [(f, store.folder_dir(f), "") for f in store.folders()]
        out = []
        for folder, base, rest in roots:
            if not base:
                continue
            top = base / rest
            files = [p for p in ([top] if top.is_file() else sorted(top.rglob("*")) if top.is_dir() else []) if inside(p, base)]
            for p in files:
                if not p.is_file() or not fnmatch.fnmatch(p.name, pat) or {".git", ".venv", "node_modules", "__pycache__"} & set(p.parts) or p.stat().st_size > 2_000_000:
                    continue
                try:
                    lines = p.read_text("utf-8").split("\n")
                except Exception:
                    continue
                for i, ln in enumerate(lines, 1):
                    if rx.search(ln):
                        out.append(f"{folder}/{p.relative_to(base)}:{i}: {ln.strip()[:200]}")
                        if len(out) >= 150:
                            return "\n".join(out) + "\n[…показаны первые 150 совпадений]"
        return "\n".join(out) or "Совпадений нет"

    async def fs_search(a):
        q = a.get("query", "").lower()
        pat = a.get("glob", "*")
        out = []
        roots = [fpath(a["path"])] if a.get("path") else [(WS, store.workspace, "")] + [(f, store.folder_dir(f), "") for f in store.folders()]
        for folder, base, rest in roots:
            for p in (base / rest).rglob("*"):
                if not p.is_file() or not fnmatch.fnmatch(p.name, pat) or ".git" in p.parts or ".venv" in p.parts or not inside(p, base):
                    continue
                rel = f"{folder}/{p.relative_to(base)}"
                if q and q not in p.name.lower():
                    try:
                        txt = p.read_text("utf-8")
                    except Exception:
                        continue
                    i = txt.lower().find(q)
                    if i < 0:
                        continue
                    out.append(f"{rel}: …{txt[max(0, i - 60):i + 60].strip()}…")
                else:
                    out.append(rel)
                if len(out) >= 100:
                    break
        return "\n".join(out) or "Ничего не найдено"

    async def fs_write(a):
        folder, base, rest = fpath(a["path"])
        if not rest:
            return "Укажи путь вида Папка/файл"
        if folder != WS and folder not in store.folders():
            return unknown(folder)
        f = base / rest
        data = a.get("content", "")
        if a.get("append") and f.exists():
            data = f.read_text("utf-8") + data
        if folder == WS:
            await checkpoint(f)
            store._write(f, data)
        else:
            store.file_put(folder, rest, data.encode())
        from .code import note_change
        note_change(f)
        return f"Записано: {a['path']} ({len(data)} символов)" + await check_file(f, s.get("autoTest", True) and not getattr(store, "jail", False))

    async def fs_mkdir(a):
        folder, base, rest = fpath(a["path"])
        if folder != WS and folder not in store.folders():
            return unknown(folder)
        (base / rest).mkdir(parents=True, exist_ok=True)
        return f"Создана папка {a['path']}"

    async def fs_rename(a):
        folder, base, rest = fpath(a["path"])
        f2, b2, r2 = fpath(a["to"])
        src, dst = base / rest, b2 / r2
        if not src.exists():
            return "Не найдено"
        if f2 != WS and f2 not in store.folders():
            return unknown(f2)
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        for x in {folder, f2} - {WS}:
            store.file_reindex(x)
        return f"Перемещено в {a['to']}"

    async def fs_delete(a):
        folder, base, rest = fpath(a["path"])
        if not rest:
            return "Нельзя удалить корень папки"
        if folder == WS:
            import shutil
            t = base / rest
            if not t.exists():
                return f"Не найдено: {a['path']}"
            shutil.rmtree(t) if t.is_dir() else t.unlink()
            return f"Удалено: {a['path']}"
        store.file_delete(folder, rest)
        return f"Удалено: {a['path']}"

    async def web_fetch(a):
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 MirageAgent"}) as c:
            r = await c.get(a["url"])
        ct = r.headers.get("content-type", "")
        text = html_text(r.text) if "html" in ct else r.text
        return f"HTTP {r.status_code} {r.url}\n\n" + text[: int(a.get("max_chars", 30000))]

    async def shell_exec(a):
        from .devin_tools import ws_path
        cwd = ws_path(store, a.get("cwd", ""))
        if not cwd.is_dir():
            return f"Нет папки {a.get('cwd')}. Терминал стартует в workspace/, cwd указывай относительно неё (например calc-lang)."
        from .shells import run_cmd, shell_env
        from .vault import Vault, redact, secret_env
        v = vault if vault is not None else Vault(store.root)
        command = a["command"]
        if getattr(store, "jail", False):  # a sub-agent in a worktree: only inside the VM, where nothing else is mounted
            if not vm_ready(store):
                return "Ошибка: команды субагента в worktree выполняются только в машине (VM), а её на этом сервере нет"
            a = {**a, "vm": True}
        in_vm = a.get("vm", vm_ready(store))
        if a.get("vm") is True and not vm_ready(store):
            return "Ошибка: машина VM на этом сервере не настроена: выполнить в VM нельзя. Передай vm=false или убери параметр — команда выполнится на сервере."
        if not in_vm and strict(store):
            return STRICT_DENIED
        if not in_vm and not host_shell_ok(store) and not a.get("_approved"):
            if a.get("secrets"):
                return "Ошибка: секреты передаются только командам в VM. " + HOST_DENIED
            if confirm is None:
                return HOST_DENIED
            return await confirm("host", "", command, a.get("cwd", ""))
        env = {**shell_env(store), **secret_env(v, a.get("secrets"), "shell_exec")}
        if in_vm:
            from .vm import vm_command, vm_guard
            await vm_guard(store)
            command, extra = vm_command(store, command, a.get("cwd", ""))
            env.update(extra)
        try:
            code, out = await run_cmd(command, cwd, env, min(int(a.get("timeout", 120)), config.SHELL_TIMEOUT))
        finally:
            for f in store.folders():
                store.file_reindex(f)
        if code is None:
            return "Таймаут команды: процесс и все его дочерние процессы остановлены\n" + redact(out.decode(errors="replace"), v)[-4000:]
        t = redact(out.decode(errors="replace"), v)
        if len(t) > 40000:
            t = t[:20000] + f"\n[…пропущено {len(t) - 40000} байт…]\n" + t[-20000:]
        if code == 0 and not t.strip():
            t = "(команда выполнена успешно, вывод пуст — это нормально для mkdir, touch и тихих команд; НЕ повторяй её, переходи к следующему шагу)"
        return f"exit {code}\n{t}"

    T = make_tool
    tools = [
        T("memory_update", "Изменить долговременную память memory.md. mode=append — добавить пункт (получит дату и уверенность: low по умолчанию, high — если пользователь сам попросил запомнить), "
                           "mode=confirm — пункт с фрагментом old подтвердился, уверенность +1; mode=doubt — пункт оказался неверным, уверенность −1 (low удаляется); "
                           "mode=edit — заменить фрагмент old на text; mode=rewrite — переписать целиком. Опирайся прежде всего на пункты high, low перепроверяй.",
          {"text": P("string", "Текст"), "mode": P("string", "append|confirm|doubt|edit|rewrite"), "old": P("string", "Фрагмент пункта (для edit/confirm/doubt)"),
           "confidence": P("string", "low|medium|high (для append)")}, ["text"], memory_update),
        T("chat_search", "Найти прошлые разговоры по словам: вернёт названия чатов, chat_id и отрывки. Используй, чтобы вспомнить, что обсуждали или делали раньше.",
          {"query": P("string", "Что искать"), "limit": P("integer", "Сколько чатов (по умолчанию 8)")}, ["query"], chat_search),
        T("chat_read", "Прочитать переписку прошлого чата по chat_id (из chat_search).", {"chat_id": P("string", "ID чата")}, ["chat_id"], chat_read),
        T("kb_read", "Прочитать файл базы знаний.", {"name": P("string", "Имя файла, например notes.md")}, ["name"], kb_read),
        T("kb_write", "Создать или перезаписать файл базы знаний.", {"name": P("string", "Имя"), "content": P("string", "Содержимое"), "description": P("string", "Описание")}, ["name", "content"], kb_write),
        T("skill_load", "Загрузить инструкции навыка (или файл навыка через file).", {"name": P("string", "Имя навыка"), "file": P("string", "Файл внутри навыка")}, ["name"], skill_load),
        T("skill_search", "Найти установленные навыки по ключевым словам (в названии и описании).", {"query": P("string", "Ключевые слова"), "limit": P("integer", "Сколько вернуть (10)")}, ["query"], skill_search),
T("skill_market_search", "Найти навыки (Claude skills) в магазине: anthropics/skills, anthropics/claude-plugins-official и источники из настроек. Возвращает плагины и их навыки; установить — skill_install.", {"query": P("string", "Ключевые слова (англ. лучше): pdf, excel, frontend"), "plugin": P("string", "Точное имя плагина, чтобы увидеть его навыки")}, ["query"], skill_market_search),
        T("skill_install", "Установить навык(и) из магазина Claude: plugin — имя плагина, skill — имя навыка (без него — все навыки плагина).", {"plugin": P("string", "Имя плагина из skill_market_search"), "skill": P("string", "Имя навыка")}, ["plugin"], skill_install),
                T("skill_save", "Создать или обновить навык.", {"name": P("string", "Имя"), "description": P("string", "Когда использовать"), "body": P("string", "Инструкции Markdown")}, ["name", "description", "body"], skill_save),
        T("fs_list", "Список файлов синхронизированной папки. Пустой path — список папок.", {"path": P("string", "Папка/подпапка")}, [], fs_list),
        T("fs_read", "Прочитать текстовый файл с номерами строк (по 400 строк; дальше — start_line).", {"path": P("string", "Папка/файл"), "start_line": P("integer", "С какой строки"), "end_line": P("integer", "По какую строку")}, ["path"], fs_read),
        T("fs_edit", "Точечно изменить файл: заменить точный фрагмент old на new (old копируй из fs_read без номеров строк, с отступами; он должен быть уникальным). "
                     "Для правок существующих файлов используй его, а не fs_write — так не сломаешь остальной код.",
          {"path": P("string", "Папка/файл"), "old": P("string", "Точный фрагмент, который заменить"), "new": P("string", "Чем заменить"), "replace_all": P("boolean", "Заменить все вхождения")}, ["path", "old", "new"], fs_edit),
        T("workspace_usage", "Сколько места занимает рабочая папка, по папкам.", {}, [], workspace_usage),
        T("workspace_clean", "Безопасная очистка: кэши пакетов (npm, go, pip, gradle…), node_modules давно не менявшихся проектов, старые скриншоты. Без confirm только показывает список; проекты и данные не трогает.",
          {"confirm": P("boolean", "Удалить по-настоящему"), "days": P("integer", "Старше скольких дней (по умолчанию 14)")}, [], workspace_clean),
        T("blueprint_apply", "Поднять окружение по blueprint.md из базы знаний: выполнить его ```bash-блоки по порядку (установка инструментов, версий, глобальных пакетов). Нужно после очистки или на новом сервере.",
          {}, [], blueprint_apply),
        T("repo_map", "Карта проекта: все файлы с размерами и их классы/функции с номерами строк. Вызывай в начале работы с проектом, вместо чтения всех файлов подряд.",
          {"path": P("string", "Папка проекта, например workspace/proj")}, ["path"], repo_map_tool),
        T("grep", "Поиск по содержимому файлов регулярным выражением: вернёт файл:строка: текст. Для поиска функций, классов, использований.",
          {"pattern": P("string", "Регулярное выражение"), "path": P("string", "Где искать (папка или файл), например workspace/proj"), "glob": P("string", "Маска имени, например *.py")}, ["pattern"], grep),
        T("fs_search", "Поиск файлов по имени/содержимому.", {"query": P("string", "Текст"), "path": P("string", "Где искать"), "glob": P("string", "Маска имени")}, [], fs_search),
        T("fs_write", "Создать или перезаписать файл (синхронизируется на телефон).", {"path": P("string", "Папка/файл"), "content": P("string", "Содержимое"), "append": P("boolean", "Дописать в конец")}, ["path", "content"], fs_write),
        T("fs_mkdir", "Создать папку.", {"path": P("string", "Папка/подпапка")}, ["path"], fs_mkdir),
        T("fs_rename", "Переименовать или переместить файл.", {"path": P("string", "Откуда"), "to": P("string", "Куда")}, ["path", "to"], fs_rename),
        T("fs_delete", "Удалить файл или папку.", {"path": P("string", "Путь")}, ["path"], fs_delete),
    ]
    if s.get("webTools", True):
        tools.append(T("web_fetch", "Загрузить веб-страницу и вернуть текст.", {"url": P("string", "URL"), "max_chars": P("integer", "Лимит символов")}, ["url"], web_fetch))
    if s.get("shellTool", True):
        vm_props = {"vm": P("boolean", VM_HINT)} if vm_ready(store) else {}
        tools.append(T("shell_exec", f"Выполнить команду bash на сервере. Команда стартует в рабочей папке ({store.workspace}, в машине /workspace): путь fs workspace/proj здесь — просто proj. синхронизированные папки — в $MIRAGE_FILES/<папка> (или cwd=<папка>).",
                       {"command": P("string", "Команда"), "cwd": P("string", "Папка"), "timeout": P("integer", "Секунд"), **vm_props, "secrets": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Секреты в переменные окружения: {\"ИМЯ_ПЕРЕМЕННОЙ\": \"запись vault\"}. Значение ты не видишь, в выводе оно скрыто"}}, ["command"], shell_exec))
    if s.get("skillTools", True) and s.get("shellTool", True):
        tools += skill_tools(store, shell_exec)
    return tools

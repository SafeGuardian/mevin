"""File-backed state mirroring the phone layout (chats/, knowledge/, knowledge/skills/, settings.json, mcp.json)
plus SQLite for revisions (sync cursor), devices, tasks, events and the synced-file index."""
import base64
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import config

PROTECTED = ("avatarPath", "onboarded", "hostShell", "securityLevel", "skillGitRepos", "optionalEngines")
DEFAULT_SETTINGS = {
    "baseUrl": "", "apiKey": "", "model": "", "temperature": None,
    "reasoningEffort": "auto", "maxSteps": 30, "maxRunMinutes": 120, "contextChars": 60000, "contextAuto": True, "autoCompress": True,
    "agentName": "Мой агент", "agentDescription": "Мой персональный AI-агент: проекты, знания, файлы и автоматизация.",
    "webTools": True, "shellTool": True,
    "llmConcurrency": 2, "autoMemory": True, "agents": [], "groupTurns": 6, "browserTool": True, "sshTool": True,
    "scheduleTool": True, "fallbackModel": "", "fallbackBaseUrl": "", "fallbackApiKey": "",
    "plannerModel": "", "reviewModel": "", "toolSelect": True, "critic": True, "autoTest": True, "memoryChars": 6000, "lessons": True, "toolOutputChars": 12000,
    "proxy": "", "providers": [], "inferenceController": False, "botsSection": True, "infraSection": True, "infraLocal": True, "infraInterval": 60, "infraHosts": [], "infraAlerts": {}, "infraMap": {}, "fastModel": "", "skillSources": ["anthropics/skills", "anthropics/claude-plugins-official"],
}
BUILTIN_KB = [
    {"name": "persona.md", "description": "Роль, стиль общения, тон", "inPrompt": True, "builtin": True},
    {"name": "rules.md", "description": "Правила и ограничения", "inPrompt": True, "builtin": True},
    {"name": "memory.md", "description": "Моя память и контекст", "inPrompt": True, "builtin": True},
]
DEFAULT_KB = {
    "persona.md": "# Персона\nТы — Mirage, персональный AI-агент владельца.\n- Отвечай по-русски, если пользователь не попросил иначе.\n- Пиши кратко и по делу, используй Markdown.\n",
    "rules.md": "# Правила\n- Не выдумывай факты: проверяй инструментами или честно скажи.\n- Сохраняй в memory.md только долговременно полезные факты.\n",
    "memory.md": "# Память\n",
}


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return str(uuid.uuid4())


def safe_kb_name(name: str) -> str:
    base = re.sub(r"[^\w.\- ]", "_", name.strip().split("/")[-1]) or "file"
    return base if base.endswith(".md") else base + ".md"


def slug(name: str) -> str:
    return (re.sub(r"[^\w-]+", "-", name.strip().lower()).strip("-") or "skill")[:64]


def safe_rel(path: str) -> str:
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("Путь не может содержать ..")
    return "/".join(parts)


def parse_skill(text: str, fallback: str) -> dict:
    name, desc, body = fallback, "", text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip() == "name" and v.strip():
                name = v.strip().strip("\"'")
            elif k.strip() == "description":
                desc = v.strip().strip("\"'")
    return {"name": name, "description": desc, "body": body.strip()}


def render_skill(name: str, description: str, body: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body.strip()}\n"


class Jail:
    """A sub-agent's view of the store: its workspace is one folder (its git worktree) and connected folders are hidden.
    Commands it runs see only that folder too: the VM mounts store.workspace as /workspace."""
    jail = True

    def __init__(self, store, root, layer=None):
        self._store, self.workspace, self.layer = store, Path(root), Path(layer) if layer else None  # layer: its own /tmp, /var/tmp, HOME in the VM

    def folders(self) -> list:
        return []

    def __getattr__(self, k):
        return getattr(self._store, k)


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or config.DATA)
        self.chats_dir = self.root / "chats"
        self.kb_dir = self.root / "knowledge"
        self.skills_dir = self.kb_dir / "skills"
        self.files_dir = self.root / "files"
        self.workspace = self.root / "workspace"
        for d in (self.chats_dir, self.kb_dir, self.skills_dir, self.files_dir, self.workspace, self.root / "images"):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "mirage.db", check_same_thread=False, isolation_level=None, cached_statements=0)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS items(kind TEXT, key TEXT, updated_at INTEGER, rev INTEGER, deleted INTEGER DEFAULT 0, PRIMARY KEY(kind, key));
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, name TEXT, token_hash TEXT UNIQUE, created_at INTEGER, last_seen INTEGER);
            CREATE TABLE IF NOT EXISTS pair_codes(code TEXT PRIMARY KEY, expires_at INTEGER);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT, prompt TEXT, schedule TEXT, chat_id TEXT, enabled INTEGER,
                next_run INTEGER, last_run INTEGER, last_status TEXT, notify INTEGER DEFAULT 1, created_at INTEGER, updated_at INTEGER);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, chat_id TEXT, title TEXT, text TEXT, created_at INTEGER);
            CREATE TABLE IF NOT EXISTS files(folder TEXT, path TEXT, size INTEGER, mtime INTEGER, deleted INTEGER DEFAULT 0, rev INTEGER, PRIMARY KEY(folder, path));
        """)
        for col in ("agent", "deliver"):
            try:
                self.db.execute(f"ALTER TABLE tasks ADD COLUMN {col} TEXT")
            except Exception:
                pass
        self._seed()

    # ---- revisions ----
    def next_rev(self) -> int:
        with self.lock:
            r = int(self.meta("rev") or 0) + 1
            self.set_meta("rev", str(r))
            return r

    def meta(self, k: str):
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def set_meta(self, k: str, v: str):
        self.db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    def item(self, kind: str, key: str):
        return self.db.execute("SELECT * FROM items WHERE kind=? AND key=?", (kind, key)).fetchone()

    def touch(self, kind: str, key: str, updated_at: int | None = None, deleted: bool = False) -> int:
        with self.lock:
            rev = self.next_rev()
            self.db.execute(
                "INSERT INTO items(kind,key,updated_at,rev,deleted) VALUES(?,?,?,?,?) ON CONFLICT(kind,key) DO UPDATE SET updated_at=excluded.updated_at, rev=excluded.rev, deleted=excluded.deleted",
                (kind, key, updated_at or now_ms(), rev, 1 if deleted else 0))
            return rev

    def newer(self, kind: str, key: str, updated_at: int) -> bool:
        row = self.item(kind, key)
        return row is None or updated_at > row["updated_at"]

    def changed(self, since: int):
        return self.db.execute("SELECT * FROM items WHERE rev>? ORDER BY rev", (since,)).fetchall()

    def _write(self, f: Path, text: str):
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + f".{threading.get_ident()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, f)

    def _seed(self):
        if not (self.root / "settings.json").exists():
            self._write(self.root / "settings.json", json.dumps(DEFAULT_SETTINGS, ensure_ascii=False))
        idx = self.kb_index()
        for b in BUILTIN_KB:
            if not any(k["name"] == b["name"] for k in idx):
                idx.insert(0, dict(b))
            f = self.kb_dir / b["name"]
            if not f.exists():
                f.write_text(DEFAULT_KB[b["name"]], encoding="utf-8")
        self._write(self.kb_dir / "index.json", json.dumps(idx, ensure_ascii=False))

    # ---- settings / mcp ----
    def settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        try:
            s.update(json.loads((self.root / "settings.json").read_text("utf-8")))
        except Exception:
            pass
        return s

    def save_settings(self, value: dict, updated_at: int | None = None):
        with self.lock:
            merged = {**self.settings(), **{k: v for k, v in value.items() if k not in PROTECTED}}
            self._write(self.root / "settings.json", json.dumps(merged, ensure_ascii=False))
            self.touch("settings", "settings", updated_at)

    def mark_onboarded(self):
        self.set_protected("onboarded", True)

    def set_protected(self, key: str, value):
        """Settings that a phone, a PC token or the agent must not change: only the web panel's admin endpoints call this."""
        with self.lock:
            self._write(self.root / "settings.json", json.dumps({**self.settings(), key: value}, ensure_ascii=False))
            self.touch("settings", "settings")

    def mcp(self) -> list:
        try:
            return json.loads((self.root / "mcp.json").read_text("utf-8"))
        except Exception:
            return []

    def save_mcp(self, value: list, updated_at: int | None = None):
        with self.lock:
            self._write(self.root / "mcp.json", json.dumps(value, ensure_ascii=False))
            self.touch("mcp", "mcp", updated_at)

    # ---- knowledge ----
    def kb_index(self) -> list:
        try:
            return json.loads((self.kb_dir / "index.json").read_text("utf-8"))
        except Exception:
            return []

    def read_kb(self, name: str) -> str:
        f = self.kb_dir / safe_kb_name(name)
        return f.read_text("utf-8") if f.exists() else ""

    def write_kb(self, name: str, content: str, description: str | None = None, in_prompt: bool | None = None, updated_at: int | None = None):
        n = safe_kb_name(name)
        with self.lock:
            (self.kb_dir / n).write_text(content, encoding="utf-8")
            idx = self.kb_index()
            entry = next((k for k in idx if k["name"] == n), None)
            if entry is None:
                entry = {"name": n, "description": "", "inPrompt": True, "builtin": False}
                idx.append(entry)
            if description is not None:
                entry["description"] = description
            if in_prompt is not None:
                entry["inPrompt"] = in_prompt
            self._write(self.kb_dir / "index.json", json.dumps(idx, ensure_ascii=False))
            self.touch("kb", n, updated_at)

    def delete_kb(self, name: str, updated_at: int | None = None):
        n = safe_kb_name(name)
        if any(b["name"] == n for b in BUILTIN_KB):
            return
        with self.lock:
            (self.kb_dir / n).unlink(missing_ok=True)
            self._write(self.kb_dir / "index.json", json.dumps([k for k in self.kb_index() if k["name"] != n], ensure_ascii=False))
            self.touch("kb", n, updated_at, deleted=True)

    def add_usage(self, model: str, u: dict | None, perf: dict | None = None, endpoint: str = ""):
        if not u:
            return
        p, day = self.root / "usage.json", time.strftime("%Y-%m-%d")
        with self.lock:
            try:
                d = json.loads(p.read_text("utf-8"))
            except Exception:
                d = {}
            r = d.setdefault(day, {}).setdefault(model or "?", {"in": 0, "out": 0, "calls": 0, "est": 0})
            r["in"] += u.get("in", 0); r["out"] += u.get("out", 0); r["calls"] += 1; r["est"] += 1 if u.get("est") else 0
            pf = perf or {}
            if pf.get("ttft_ms") is not None:
                r["perf_n"] = r.get("perf_n", 0) + 1
                r["ttft_ms"] = r.get("ttft_ms", 0) + pf["ttft_ms"]
            if pf.get("cached") is not None:
                r["cached"] = r.get("cached", 0) + pf["cached"]
            if pf.get("prefill_n", 0) >= 256:  # short prompts say little about prefill speed
                r["pf_tok"] = r.get("pf_tok", 0) + pf["prefill_n"]; r["pf_ms"] = r.get("pf_ms", 0) + pf["prefill_ms"]
                e = r.setdefault("pf", {}).setdefault(endpoint, [0, 0])
                e[0] += pf["prefill_n"]; e[1] += pf["prefill_ms"]
            if pf.get("decode_n"):
                r["dec_tok"] = r.get("dec_tok", 0) + pf["decode_n"]; r["dec_ms"] = r.get("dec_ms", 0) + pf["decode_ms"]
                if pf.get("decode_ms"):
                    e = r.setdefault("dc", {}).setdefault(endpoint, [0, 0])
                    e[0] += pf["decode_n"]; e[1] += pf["decode_ms"]
            for k in sorted(d)[:-90]:
                d.pop(k)
            p.write_text(json.dumps(d, ensure_ascii=False), "utf-8")

    def usage(self) -> dict:
        try:
            return json.loads((self.root / "usage.json").read_text("utf-8"))
        except Exception:
            return {}

    def kb_payload(self, name: str) -> dict:
        e = next((k for k in self.kb_index() if k["name"] == name), {"name": name})
        return {**e, "content": self.read_kb(name)}

    # ---- skills ----
    def _disabled(self) -> set:
        try:
            return set(json.loads((self.skills_dir / "disabled.json").read_text("utf-8")))
        except Exception:
            return set()

    def skills(self) -> list:
        dis = self._disabled()
        out, cache = [], self.__dict__.setdefault("_skill_cache", {})
        for d in sorted(self.skills_dir.iterdir()) if self.skills_dir.exists() else []:
            f = d / "SKILL.md"
            if d.is_dir() and not d.name.startswith(".") and f.exists():  # .x.new-/.x.old-: an install in progress
                sig = (d.stat().st_ino, d.stat().st_mtime_ns, f.stat().st_mtime_ns, f.stat().st_size)
                hit = cache.get(d.name)
                if hit and hit[0] == sig:
                    out.append({**hit[1], "enabled": d.name not in dis})
                    continue
                from .skill_pkg import has_scripts, manifest
                man = manifest({x.name: x.read_bytes() for x in (d / "manifest.yaml", d / "manifest.yml", d / "manifest.json") if x.is_file()})
                out.append({**parse_skill(f.read_text("utf-8"), d.name), "dir": d.name, "enabled": d.name not in dis, "version": man["version"],
                            "tools": man["tools"], "permissions": man["permissions"],
                            "scripts": has_scripts({str(x.relative_to(d)): 1 for x in d.rglob("*") if x.is_file()})})
                cache[d.name] = (sig, dict(out[-1]))
        for name in set(cache) - {s["dir"] for s in out}:
            cache.pop(name, None)
        return out

    def skill_files(self, dir_name: str) -> dict:
        d = self.skills_dir / dir_name
        return {str(p.relative_to(d)): base64.b64encode(p.read_bytes()).decode() for p in d.rglob("*") if p.is_file()} if d.is_dir() else {}

    def put_skill(self, dir_name: str, files: dict, enabled: bool = True, updated_at: int | None = None, b64: bool = True):
        dir_name = slug(dir_name)
        with self.lock:
            d = self.skills_dir / dir_name
            new = Path(tempfile.mkdtemp(prefix=f".{dir_name}.new-", dir=self.skills_dir))
            old = d.with_name(f".{dir_name}.old-{new.name.rsplit('-', 1)[1]}")
            try:
                for rel, data in files.items():
                    f = new / safe_rel(rel)
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(data if isinstance(data, bytes) else base64.b64decode(data) if b64 else data.encode())
                new.chmod(0o755)
                if d.exists():
                    d.rename(old)  # the old version stays whole until the new one is complete
                new.rename(d)
            except BaseException:
                shutil.rmtree(new, ignore_errors=True)
                if not d.exists() and old.exists():
                    old.rename(d)
                raise
            if old.exists():
                try:
                    self._archive_skill(dir_name, old)
                except OSError:
                    pass  # history is a convenience: a failed archive must not fail the install
            shutil.rmtree(old, ignore_errors=True)
            self.set_skill_enabled(dir_name, enabled, touch=False)
            self.touch("skill", dir_name, updated_at)
        return dir_name

    SKILL_HISTORY = 10

    def _history(self, dir_name: str) -> Path:
        return self.skills_dir / ".history" / slug(dir_name)

    def _archive_skill(self, dir_name: str, src: Path):
        """The replaced version as <ms>.zip; the newest SKILL_HISTORY are kept."""
        import zipfile
        h = self._history(dir_name)
        h.mkdir(parents=True, exist_ok=True)
        f = h / f"{int(time.time() * 1000)}.zip"
        while f.exists():
            f = f.with_name(f"{int(f.stem) + 1}.zip")
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(src.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    z.write(p, p.relative_to(src).as_posix())
        for old in sorted(h.glob("*.zip"), key=lambda x: int(x.stem))[:-self.SKILL_HISTORY]:
            old.unlink(missing_ok=True)

    def skill_versions(self, dir_name: str) -> list:
        import zipfile
        from .skill_pkg import manifest
        out = []
        for f in sorted(self._history(dir_name).glob("*.zip"), key=lambda x: -int(x.stem)) if self._history(dir_name).is_dir() else []:
            try:
                with zipfile.ZipFile(f) as z:
                    names = z.namelist()
                    man = manifest({n: z.read(n) for n in names if n in ("manifest.yaml", "manifest.yml", "manifest.json")})
                    desc = parse_skill(z.read("SKILL.md").decode("utf-8", "replace"), dir_name).get("description") or "" if "SKILL.md" in names else ""
            except (zipfile.BadZipFile, KeyError, OSError):
                continue
            out.append({"id": f.stem, "t": int(f.stem), "version": man["version"], "files": len(names), "description": desc})
        return out

    def skill_restore(self, dir_name: str, vid: str) -> str:
        """Put an archived version back; the current one goes to history, so a restore can itself be undone."""
        import zipfile
        if not re.fullmatch(r"\d{1,16}", vid or ""):
            raise KeyError(vid)
        f = self._history(dir_name) / f"{vid}.zip"
        if not f.is_file():
            raise KeyError(vid)
        with zipfile.ZipFile(f) as z:
            files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
        enabled = slug(dir_name) not in self._disabled()
        return self.put_skill(dir_name, files, enabled)

    def set_skill_enabled(self, dir_name: str, enabled: bool, touch: bool = True):
        dis = self._disabled()
        dis.discard(dir_name) if enabled else dis.add(dir_name)
        self._write(self.skills_dir / "disabled.json", json.dumps(sorted(dis)))
        if touch:
            self.touch("skill", dir_name)

    def delete_skill(self, dir_name: str, updated_at: int | None = None):
        with self.lock:
            shutil.rmtree(self.skills_dir / slug(dir_name), ignore_errors=True)
            shutil.rmtree(self._history(dir_name), ignore_errors=True)
            self.touch("skill", slug(dir_name), updated_at, deleted=True)
            self.__dict__.get("_skill_cache", {}).pop(slug(dir_name), None)

    # ---- chats ----
    def chats(self) -> list:
        out = []
        for f in self.chats_dir.glob("*.json"):
            try:
                out.append(json.loads(f.read_text("utf-8")))
            except Exception:
                pass
        return sorted(out, key=lambda c: c.get("updatedAt", 0), reverse=True)

    def chat_digests(self, digest) -> list:
        """digest(chat) for every chat, newest first; a chat file is parsed again only after it changes."""
        cache, fresh = self.__dict__.get("_chat_digests", {}), {}
        for f in self.chats_dir.glob("*.json"):
            try:
                st = f.stat()
                sig = (st.st_ino, st.st_mtime_ns, st.st_size)
                hit = cache.get(f.name)
                fresh[f.name] = hit if hit and hit[0] == sig else (sig, digest(json.loads(f.read_text("utf-8"))))
            except Exception:
                pass
        self._chat_digests = fresh
        return sorted((d for _, d in fresh.values()), key=lambda c: c.get("updatedAt") or 0, reverse=True)

    def chat(self, chat_id: str):
        f = self.chats_dir / f"{chat_id}.json"
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            return None

    def save_chat(self, chat: dict, touch: bool = True):
        if not re.fullmatch(r"[\w-]{1,64}", chat["id"]):
            raise ValueError("bad chat id")
        with self.lock:
            self._write(self.chats_dir / f"{chat['id']}.json", json.dumps(chat, ensure_ascii=False))
            if touch:
                self.touch("chat", chat["id"], chat.get("updatedAt"))

    def create_chat(self, title: str = "Новый чат") -> dict:
        t = now_ms()
        c = {"id": new_id(), "title": title, "createdAt": t, "updatedAt": t, "messages": []}
        self.save_chat(c)
        return c

    def delete_chat(self, chat_id: str, updated_at: int | None = None):
        if not re.fullmatch(r"[\w-]{1,64}", chat_id or ""):
            raise ValueError("bad chat id")
        with self.lock:
            (self.chats_dir / f"{chat_id}.json").unlink(missing_ok=True)
            self.touch("chat", chat_id, updated_at, deleted=True)

    # ---- events (notifications for phones) ----
    def add_event(self, kind: str, chat_id: str | None, title: str, text: str):
        self.db.execute("INSERT INTO events(kind,chat_id,title,text,created_at) VALUES(?,?,?,?,?)", (kind, chat_id, title, text[:2000], now_ms()))

    def events(self, after: int) -> list:
        return [dict(r) for r in self.db.execute("SELECT * FROM events WHERE id>? ORDER BY id LIMIT 200", (after,))]

    # ---- synced files ----
    def folder_dir(self, folder: str) -> Path:
        folder = safe_rel(folder)
        if not folder or "/" in folder:
            raise ValueError("Некорректное имя папки")
        return self.files_dir / folder

    def folders(self) -> list:
        names = {r[0] for r in self.db.execute("SELECT DISTINCT folder FROM files")}
        names |= {d.name for d in self.files_dir.iterdir() if d.is_dir()}
        return sorted(names)

    def file_index(self, folder: str, since: int = 0) -> list:
        return [dict(r) for r in self.db.execute("SELECT path,size,mtime,deleted,rev FROM files WHERE folder=? AND rev>? ORDER BY path", (folder, since))]

    def file_put(self, folder: str, path: str, data: bytes, mtime: int | None = None) -> dict:
        rel = safe_rel(path)
        f = self.folder_dir(folder) / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            tmp = f.with_name(f.name + ".part")
            tmp.write_bytes(data)
            m = mtime or now_ms()
            os.utime(tmp, (m / 1000, m / 1000))
            os.replace(tmp, f)
            rev = self.next_rev()
            self.db.execute("INSERT INTO files(folder,path,size,mtime,deleted,rev) VALUES(?,?,?,?,0,?) ON CONFLICT(folder,path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, deleted=0, rev=excluded.rev",
                            (folder, rel, len(data), m, rev))
        return {"path": rel, "size": len(data), "mtime": m, "rev": rev, "deleted": 0}

    def file_delete(self, folder: str, path: str, mtime: int | None = None):
        rel = safe_rel(path)
        f = self.folder_dir(folder) / rel
        with self.lock:
            if f.is_dir():
                for row in self.db.execute("SELECT path FROM files WHERE folder=? AND path LIKE ? AND deleted=0", (folder, rel + "/%")).fetchall():
                    self.file_delete(folder, row[0], mtime)
                shutil.rmtree(f, ignore_errors=True)
                return
            f.unlink(missing_ok=True)
            rev = self.next_rev()
            self.db.execute("INSERT INTO files(folder,path,size,mtime,deleted,rev) VALUES(?,?,0,?,1,?) ON CONFLICT(folder,path) DO UPDATE SET deleted=1, mtime=excluded.mtime, rev=excluded.rev",
                            (folder, rel, mtime or now_ms(), rev))

    def file_reindex(self, folder: str):
        """Picks up files changed on disk outside the API (e.g. by shell commands)."""
        base = self.folder_dir(folder)
        known = {r["path"]: r for r in self.db.execute("SELECT * FROM files WHERE folder=?", (folder,))}
        seen = set()
        for p in base.rglob("*") if base.exists() else []:
            if not p.is_file() or p.name.endswith(".part"):
                continue
            rel = str(p.relative_to(base))
            seen.add(rel)
            st = p.stat()
            k = known.get(rel)
            if k is None or k["deleted"] or k["size"] != st.st_size or abs(k["mtime"] - int(st.st_mtime * 1000)) > 2000:
                rev = self.next_rev()
                self.db.execute("INSERT INTO files(folder,path,size,mtime,deleted,rev) VALUES(?,?,?,?,0,?) ON CONFLICT(folder,path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, deleted=0, rev=excluded.rev",
                                (folder, rel, st.st_size, int(st.st_mtime * 1000), rev))
        for rel, k in known.items():
            if rel not in seen and not k["deleted"]:
                self.db.execute("UPDATE files SET deleted=1, rev=?, mtime=? WHERE folder=? AND path=?", (self.next_rev(), now_ms(), folder, rel))

"""User's own computers connected to Mevin: a small script on the PC long-polls the server for commands."""
import asyncio
import fnmatch
import hashlib
import os
import re
from pathlib import Path
import secrets
import time

from .tools import P, make_tool


class Remote:
    def __init__(self):
        self.machines: dict[str, dict] = {}
        self.waiters: dict[str, asyncio.Future] = {}

    def machine(self, name: str, info: str = "") -> dict:
        m = self.machines.setdefault(name, {"queue": asyncio.Queue(), "info": info, "seen": 0})
        m["seen"], m["info"] = time.time(), info or m["info"]
        return m

    def online(self) -> list:
        return [n for n, m in self.machines.items() if time.time() - m["seen"] < 60]

    async def poll(self, name: str, info: str = "", wait: float = 25):
        try:
            return await asyncio.wait_for(self.machine(name, info)["queue"].get(), wait)
        except asyncio.TimeoutError:
            return None

    def result(self, job_id: str, output: str, code, machine: str | None = None) -> bool:
        """machine: the PC that answers, when its token names it; a job only takes the answer of the PC it was sent to."""
        w = self.waiters.get(job_id)
        if not w or (machine is not None and w[1] != machine):
            return False
        f = self.waiters.pop(job_id)[0]
        if f.done():
            return False
        f.set_result((output, code))
        return True

    async def run(self, name: str, command: str, cwd: str = "", timeout: int = 120, kind: str = "exec", path: str = "") -> str:
        on = self.online()
        if name not in on:  # exact name only: "PC" and "pc" may be two registered computers
            raise ValueError(f"Компьютер «{name}» не на связи. В сети: {', '.join(on) or 'никого'}. "
                             "Укажи machine точно как в pc_list: другой компьютер вместо него не подставляется.")
        jid = secrets.token_hex(16)
        f = asyncio.get_running_loop().create_future()
        self.waiters[jid] = (f, name)
        await self.machines[name]["queue"].put({"id": jid, "type": kind, "command": command, "cwd": cwd, "timeout": timeout, **({"path": path} if path else {})})
        try:
            out, code = await asyncio.wait_for(f, timeout + 30)
        except asyncio.TimeoutError:
            self.waiters.pop(jid, None)
            return f"Компьютер «{name}» не ответил за {timeout + 30} с"
        if kind == "file":
            return out if code == 0 else f"{out}\n[код выхода {code}]"
        out = out if len(out) <= 12000 else out[:6000] + f"\n[…{len(out) - 12000} символов пропущено…]\n" + out[-6000:]
        return f"{out}\n[код выхода {code}]"


def init_db(store):
    store.db.execute("CREATE TABLE IF NOT EXISTS pcs(id TEXT PRIMARY KEY, name TEXT UNIQUE, token_hash TEXT UNIQUE, folder TEXT, created_at INTEGER, "
                     "last_seen INTEGER, last_sync INTEGER, sync_stats TEXT)")


def pcs(store) -> dict:
    return {r["name"]: dict(r) for r in store.db.execute("SELECT * FROM pcs")}


DANGER = re.compile(r"(?ix)(\brm\s+(-\w*[rf]\w*\s+)+|\brmdir\b|\bdel\s+/[sq]|Remove-Item\b.*-Recurse|\bformat\s+[a-z]:|\bmkfs|\bdd\s+if=|\bshutdown\b|\breboot\b|\bpoweroff\b|"
                    r"\bhalt\b|\bsystemctl\s+(stop|disable|mask|restart)\b|\bkill(all)?\s+-9|\bchmod\s+-R|\bchown\s+-R|\bgit\s+(push\s+.*(-f\b|--force)|reset\s+--hard|clean\s+-\w*f)|"
                    r"\bDROP\s+(TABLE|DATABASE)\b|\btruncate\b|>\s*/dev/sd|\bdocker\s+(rm|rmi|system\s+prune|volume\s+rm)\b|\bapt(-get)?\s+(remove|purge)\b)")


def dangerous(command: str) -> bool:
    return bool(DANGER.search(command or ""))


# ---- workspace sync (server side of mevin_pc.py --workspace) ----
EXCLUDE = [".mevin-out", "node_modules", ".venv", "venv", "__pycache__", ".mevin-trash", ".mevin-sync.json", ".gradle", ".cache", "*.pyc", ".DS_Store",
           ".npm", ".pnpm-store", ".yarn-cache", ".bun", ".cargo", ".rustup", ".m2", ".nuget", ".tools", "go/pkg", "*.mevin-tmp"]
MAX_FILE = 50 << 20
HASHES: dict = {}


def excluded(rel: str, patterns=None) -> bool:
    """A pattern without "/" matches any path part; one with "/" matches from the workspace root."""
    parts = rel.split("/")
    for pat in patterns or EXCLUDE:
        if "/" in pat:
            n = pat.count("/") + 1
            if len(parts) >= n and fnmatch.fnmatch("/".join(parts[:n]), pat):
                return True
        elif any(fnmatch.fnmatch(part, pat) for part in parts):
            return True
    return False


def file_hash(p: Path, st) -> str:
    k = (str(p), st.st_size, st.st_mtime_ns)
    if k not in HASHES:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        HASHES[k] = h.hexdigest()
    return HASHES[k]


def manifest(root: Path, patterns=None, big: list | None = None) -> dict:
    """{rel: [hash, size]}; files over MAX_FILE go to `big`, so the PC keeps them instead of treating them as deleted."""
    out = {}
    root.mkdir(parents=True, exist_ok=True)
    for d, dirs, files in os.walk(root):
        rd = os.path.relpath(d, root).replace(os.sep, "/")
        rd = "" if rd == "." else rd + "/"
        dirs[:] = [x for x in dirs if not excluded(rd + x, patterns) and not os.path.islink(os.path.join(d, x))]
        for n in files:
            rel, p = rd + n, Path(d) / n
            if excluded(rel, patterns) or p.is_symlink():
                continue
            st = p.stat()
            if st.st_size <= MAX_FILE:
                out[rel] = [file_hash(p, st), st.st_size]
            elif big is not None:
                big.append(rel)
    return out


def remote_tools(remote: Remote, redact=lambda t: t, machines=lambda: {}, confirm=None) -> list:
    """machines() -> {name: {"folder": workspace subfolder synced with that PC or None}}; confirm(machine, command, cwd) asks the user."""
    async def pc_list(a):
        on, ms = remote.online(), machines()
        if not on:
            return "Нет подключённых компьютеров. Подключить: Mevin → Настройки → «Подключить компьютер», там команда для запуска на ПК."
        def ws(n):
            f = (ms.get(n) or {}).get("folder")
            return f"; папка workspace на ПК синхронизируется с /workspace/{f} в твоей машине (fs: workspace/{f})" if f is not None and f != "" else \
                ("; папка workspace на ПК синхронизируется со всем /workspace" if f == "" else "")
        return "\n".join(f"- {n}: {remote.machines[n]['info']}{ws(n)}" for n in on)

    async def pc_exec(a):
        if confirm and dangerous(a["command"]) and not a.get("_approved"):
            return await confirm(a["machine"], a["command"], a.get("cwd") or "")
        return redact(await remote.run(a["machine"], a["command"], a.get("cwd") or "", min(int(a.get("timeout") or 120), 1800)))

    async def pc_sync(a):
        return await remote.run(a["machine"], "", "", 600, kind="sync")

    return [
        make_tool("pc_list", "Подключённые компьютеры пользователя (его ПК/ноутбуки), их ОС и какая папка синхронизируется с твоей машиной.", {}, [], pc_list),
        make_tool("pc_exec", "Выполнить команду на компьютере пользователя (bash на Linux/Mac, PowerShell на Windows); по умолчанию в его папке workspace. "
                  "Это его реальная машина: команды, которые удаляют, перезапускают или перезаписывают, уйдут ему на подтверждение. Команды в своей машине — shell_exec.",
                  {"machine": P("string", "Имя компьютера из pc_list"), "command": P("string", "Команда"), "cwd": P("string", "Папка (относительно workspace на ПК или абсолютная)"),
                   "timeout": P("integer", "Секунд, до 1800")}, ["machine", "command"], pc_exec),
        make_tool("pc_sync", "Сразу синхронизировать папку workspace между компьютером и твоей машиной (в обе стороны; иначе это происходит раз в ~30 с). "
                  "Вызывай после правки файлов перед командой на другой стороне.", {"machine": P("string", "Имя компьютера")}, ["machine"], pc_sync),
    ]

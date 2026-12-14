"""Persistent shell sessions: long-running background processes (servers, builds) whose output is kept on disk and read later."""
import asyncio
import json
import os
import shutil
import re
import signal
import threading
import time
from pathlib import Path

from .store import now_ms

MAX_LOG = 4_000_000
KILL_AFTER = 3
NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def _killpg(p):
    import signal
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _alive(p) -> bool:
    """A process of the group still runs; zombies (exited, not yet reaped) do not count."""
    if not os.path.isdir("/proc/self"):
        try:
            os.killpg(p.pid, 0)
            return True
        except (ProcessLookupError, PermissionError):
            return False
    for d in os.listdir("/proc"):
        try:
            f = Path(f"/proc/{d}/stat").read_text().rpartition(")")[2].split()
        except (OSError, ValueError):
            continue
        if f and f[0] != "Z" and f[2] == str(p.pid):
            return True
    return False


async def run_cmd(command: str, cwd, env: dict, timeout: float, on_out=None) -> tuple:
    """(exit code, or None on timeout, and the output bytes). Its own process group: a timeout or a stop kills every child, not only the shell."""
    p = await asyncio.create_subprocess_shell(command, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                              stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    buf = bytearray()

    async def pump():
        while chunk := await p.stdout.read(8192):
            buf.extend(chunk)
            if len(buf) > 8 << 20:
                buf[1 << 20:len(buf) - (3 << 20)] = "\n[…вывод обрезан…]\n".encode()
            if on_out:
                on_out(chunk)
        await p.wait()
    try:
        await asyncio.wait_for(pump(), timeout)
    except asyncio.TimeoutError:
        _killpg(p)
        return None, bytes(buf)
    except BaseException:
        _killpg(p)
        raise
    finally:
        if p.returncode is None:
            _killpg(p)
    return p.returncode, bytes(buf)


def shell_env(store) -> dict:
    env = {**os.environ, "HOME": str(store.workspace), "MIRAGE_FILES": str(store.files_dir), "TERM": "dumb", "GIT_TERMINAL_PROMPT": "0"}
    for k, v in (("GIT_AUTHOR_NAME", "Mirage"), ("GIT_AUTHOR_EMAIL", "mirage@localhost"), ("GIT_COMMITTER_NAME", "Mirage"), ("GIT_COMMITTER_EMAIL", "mirage@localhost")):
        env.setdefault(k, v)  # commits work without a configured user.name/user.email
    if not shutil.which("python") and shutil.which("python3"):  # models keep typing `python`; Debian ships only python3
        b = Path(store.root) / "bin"
        if not (b / "python").exists():
            b.mkdir(exist_ok=True)
            (b / "python").symlink_to(shutil.which("python3"))
        env["PATH"] = f"{b}:{env.get('PATH', '')}"
    for k in list(env):
        if (k.startswith("MIRAGE_") and k != "MIRAGE_FILES") or k.startswith("MEVIN_"):
            env.pop(k)
    return env


class Shells:
    def __init__(self, store):
        self.store = store
        self.dir = Path(store.root) / "shells"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.procs: dict = {}
        self.on_exit = None
        self.meta = self._load()
        changed = False
        for m in self.meta.values():
            if m.get("exitCode") is None:
                m.update(exitCode=-1, endedAt=now_ms(), note="прервано перезапуском сервера")
                changed = True
        if changed:
            self._save()

    def _load(self) -> dict:
        try:
            return json.loads((self.dir / "index.json").read_text("utf-8"))
        except Exception:
            return {}

    def _save(self):
        tmp = self.dir / "index.json.tmp"
        tmp.write_text(json.dumps(self.meta, ensure_ascii=False), "utf-8")
        tmp.replace(self.dir / "index.json")

    def log(self, sid: str) -> Path:
        return self.dir / f"{sid}.log"

    def list(self, chat_id: str | None = None) -> list:
        out = [dict(m, running=m["id"] in self.procs) for m in self.meta.values() if not chat_id or m.get("chatId") == chat_id]
        return sorted(out, key=lambda m: m.get("startedAt", 0), reverse=True)

    def running(self, sid: str) -> bool:
        return sid in self.procs

    redact = staticmethod(lambda t: t)

    async def start(self, sid: str, command: str, cwd: Path, chat_id: str | None, extra_env: dict | None = None) -> dict:
        sid = NAME.sub("-", sid or "").strip("-")[:40] or f"sh{len(self.meta) + 1}"
        if sid in self.procs:
            raise ValueError(f"Сессия {sid} уже работает; останови её через shell_kill или выбери другое имя")
        cwd.mkdir(parents=True, exist_ok=True)
        lp = self.log(sid)
        lp.write_bytes(self.redact(f"$ {command}\n").encode())
        p = await asyncio.create_subprocess_shell(command, cwd=cwd, env={**shell_env(self.store), **(extra_env or {})}, stdin=asyncio.subprocess.PIPE,
                                                  stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        self.procs[sid] = p
        self.meta[sid] = {"id": sid, "command": command, "cwd": str(cwd), "chatId": chat_id, "pid": p.pid, "startedAt": now_ms(), "exitCode": None, "endedAt": None}
        self._save()
        asyncio.get_running_loop().create_task(self._pump(sid, p))
        return self.meta[sid]

    async def _pump(self, sid, p):
        lp, rest = self.log(sid), b""

        def put(data: bytes):
            if data:
                with lp.open("ab") as f:
                    f.write(self.redact(data.decode(errors="replace")).encode())
        try:
            while True:
                chunk = await p.stdout.read(8192)
                if not chunk:
                    put(rest)
                    break
                rest += chunk
                cut = rest.rfind(b"\n") + 1  # whole lines: a secret split between chunks is still found
                if len(rest) >= 65536:  # an endless line: cut at a space well before the end, so a secret (no spaces) stays whole
                    sp = max(rest.rfind(b" ", 0, len(rest) - 8192), rest.rfind(b"\t", 0, len(rest) - 8192))
                    cut = max(cut, sp + 1 if sp >= 0 else len(rest) - 8192)
                put(rest[:cut])
                rest = rest[cut:]
                if lp.stat().st_size > MAX_LOG:
                    data = lp.read_bytes()[-MAX_LOG // 2:]
                    lp.write_bytes("[...начало лога обрезано...]\n".encode() + data)
            code = await p.wait()
        except Exception:
            code = p.returncode if p.returncode is not None else -1
        self.procs.pop(sid, None)
        with lp.open("ab") as f:
            f.write(f"\n[процесс завершён, код {code}]\n".encode())
        if sid in self.meta:
            self.meta[sid].update(exitCode=code, endedAt=now_ms())
            self._save()
        if self.on_exit:
            try:
                self.on_exit(sid, code)
            except Exception:
                pass

    def read(self, sid: str, offset: int = 0, tail: int | None = None) -> dict:
        if sid not in self.meta:
            raise KeyError(sid)
        lp = self.log(sid)
        data = lp.read_bytes() if lp.exists() else b""
        size = len(data)
        if tail is not None:
            data = data[-tail:]
        else:
            data = data[max(0, min(offset, size)):]
        return {"text": data.decode(errors="replace"), "size": size, "running": sid in self.procs, **self.meta[sid]}

    async def write(self, sid: str, text: str):
        p = self.procs.get(sid)
        if not p or not p.stdin:
            raise ValueError(f"Сессия {sid} не запущена")
        p.stdin.write(text.encode())
        await p.stdin.drain()
        with self.log(sid).open("ab") as f:
            f.write(text.encode())

    def kill(self, sid: str) -> bool:
        p = self.procs.get(sid)
        if not p:
            return False
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            return False
        try:  # the sandbox (unshare and its PID 1) ignores SIGTERM
            asyncio.get_running_loop().call_later(KILL_AFTER, _killpg, p)
        except RuntimeError:  # a sync API handler runs in a worker thread without a loop
            t = threading.Timer(KILL_AFTER, _killpg, (p,))
            t.daemon = True
            t.start()
        return True

    def delete(self, sid: str):
        self.kill(sid)
        self.meta.pop(sid, None)
        self._save()
        self.log(sid).unlink(missing_ok=True)

    def close(self):
        procs = [p for sid, p in list(self.procs.items()) if self.kill(sid)]
        end = time.monotonic() + KILL_AFTER
        while procs and time.monotonic() < end:
            procs = [p for p in procs if _alive(p)]
            time.sleep(0.1)
        for p in procs:
            _killpg(p)

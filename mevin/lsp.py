"""Code Engine, LSP part: language servers (basedpyright/pyright, typescript-language-server, gopls, rust-analyzer, clangd)
give references and definitions resolved by type, and type errors, where the Tree-sitter index only matches names.
A server runs on this machine over the project folder, a PC project included (its workspace is synced here);
without a server for the language every caller falls back to the index."""
import asyncio
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

log = logging.getLogger("mevin.lsp")
SERVERS = {
    "python": [["basedpyright-langserver", "--stdio"], ["pyright-langserver", "--stdio"], ["pylsp"]],
    "typescript": [["typescript-language-server", "--stdio"]], "tsx": [["typescript-language-server", "--stdio"]],
    "javascript": [["typescript-language-server", "--stdio"]],
    "go": [["gopls"]], "rust": [["rust-analyzer"]], "c": [["clangd"]], "cpp": [["clangd"]],
}
IDS = {"python": "python", "typescript": "typescript", "tsx": "typescriptreact", "javascript": "javascript",
       "go": "go", "rust": "rust", "c": "c", "cpp": "cpp"}
IDLE = 600
MAX_CLIENTS = 4


def enabled() -> bool:
    return os.environ.get("MEVIN_LSP", "1") not in ("0", "off", "false")


def _which(name: str) -> str | None:
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def server_for(lang: str) -> list | None:
    if not enabled():
        return None
    for cmd in SERVERS.get(lang or "", []):
        exe = _which(cmd[0])
        if exe:
            return [exe, *cmd[1:]]
    return None


def available() -> dict:
    """Language -> server name, for the languages that have one installed."""
    return {lang: Path(c[0]).name for lang in SERVERS if (c := server_for(lang))}


def uri(p: Path) -> str:
    return p.resolve().as_uri()


def path_of(u: str) -> Path:
    from urllib.parse import unquote, urlparse
    return Path(unquote(urlparse(u).path))


class Client:
    def __init__(self, root: Path, cmd: list):
        self.root, self.cmd = root, cmd
        self.proc = None
        self.seq = 0
        self.pending: dict = {}
        self.diags: dict = {}
        self.diag_ev: dict = {}
        self.opened: dict = {}  # uri -> (version, text)
        self.used = time.time()
        self.lock = asyncio.Lock()
        self.loop = asyncio.get_running_loop()

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(*self.cmd, cwd=self.root, stdin=asyncio.subprocess.PIPE,
                                                         stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                                         limit=1 << 24)
        self.reader = asyncio.create_task(self._read())
        r = uri(self.root)
        await self.request("initialize", {
            "processId": os.getpid(), "rootUri": r, "workspaceFolders": [{"uri": r, "name": self.root.name}],
            "capabilities": {"textDocument": {"definition": {}, "references": {}, "synchronization": {"didSave": True},
                                              "publishDiagnostics": {"relatedInformation": False}},
                             "workspace": {"workspaceFolders": True, "configuration": True}},
        }, 60)
        self.notify("initialized", {})

    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def _send(self, msg: dict):
        body = json.dumps(msg, ensure_ascii=False).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)

    def notify(self, method: str, params: dict):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def request(self, method: str, params: dict, timeout: float = 20):
        self.seq += 1
        n, fut = self.seq, asyncio.get_running_loop().create_future()
        self.pending[n] = fut
        self._send({"jsonrpc": "2.0", "id": n, "method": method, "params": params})
        await self.proc.stdin.drain()
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.pending.pop(n, None)

    async def _read(self):
        out = self.proc.stdout
        try:
            while True:
                n = 0
                while True:
                    line = await out.readline()
                    if not line:
                        return
                    line = line.strip()
                    if not line:
                        break
                    if line.lower().startswith(b"content-length:"):
                        n = int(line.split(b":")[1])
                msg = json.loads(await out.readexactly(n))
                if "id" in msg and "method" in msg:  # a request from the server
                    res = [None] * len(msg.get("params", {}).get("items", [])) if msg["method"] == "workspace/configuration" else None
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": res})
                elif "id" in msg:
                    fut = self.pending.get(msg["id"])
                    if fut and not fut.done():
                        if "error" in msg:
                            fut.set_exception(RuntimeError(msg["error"].get("message", "LSP error")))
                        else:
                            fut.set_result(msg.get("result"))
                elif msg.get("method") == "textDocument/publishDiagnostics":
                    u = msg["params"]["uri"]
                    self.diags[u] = msg["params"].get("diagnostics", [])
                    self.diag_ev.setdefault(u, asyncio.Event()).set()
        except Exception as e:  # the server died or spoke garbage: callers fall back to the index
            log.info("lsp %s: %s", self.cmd[0], e)
        finally:
            for f in self.pending.values():
                if not f.done():
                    f.set_exception(RuntimeError("сервер языка завершился"))

    async def refresh(self, root: Path):
        """Re-send the open files of this project that changed or were deleted on disk, so the server does not answer
        from an old buffer (a reference an edit removed)."""
        for u in list(self.opened):
            f = Path(unquote(urlparse(u).path))
            if f.is_relative_to(root):
                await self.sync(f)

    async def sync(self, f: Path) -> str:
        """Open the file, or send its new text when it changed on disk since; close it when it is gone."""
        u = uri(f)
        if not f.is_file():
            if self.opened.pop(u, None) is not None:
                self.notify("textDocument/didClose", {"textDocument": {"uri": u}})
                await self.proc.stdin.drain()
            return u
        text = f.read_text("utf-8", errors="replace")
        v, old = self.opened.get(u, (0, None))
        if old == text:
            return u
        self.diag_ev.setdefault(u, asyncio.Event()).clear()
        if old is None:
            from .code import lang_of
            self.notify("textDocument/didOpen", {"textDocument": {"uri": u, "languageId": IDS.get(lang_of(f) or "", "plaintext"),
                                                                  "version": 1, "text": text}})
            self.opened[u] = (1, text)
        else:
            self.notify("textDocument/didChange", {"textDocument": {"uri": u, "version": v + 1}, "contentChanges": [{"text": text}]})
            self.notify("textDocument/didSave", {"textDocument": {"uri": u}})
            self.opened[u] = (v + 1, text)
        await self.proc.stdin.drain()
        return u

    async def locations(self, method: str, f: Path, line: int, col: int, timeout: float = 30) -> list:
        u = await self.sync(f)
        params = {"textDocument": {"uri": u}, "position": {"line": line - 1, "character": col}}
        if method == "textDocument/references":
            params["context"] = {"includeDeclaration": False}
        res = await self.request(method, params, timeout) or []
        res = [res] if isinstance(res, dict) else res
        out = []
        for x in res:
            uu, rng = x.get("uri") or x.get("targetUri"), x.get("range") or x.get("targetSelectionRange") or {}
            if uu:
                out.append((path_of(uu), rng.get("start", {}).get("line", 0) + 1, rng.get("start", {}).get("character", 0)))
        return out

    async def diagnostics(self, f: Path, timeout: float = 15) -> list | None:
        u = await self.sync(f)
        ev = self.diag_ev.setdefault(u, asyncio.Event())
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            return self.diags.get(u)
        return self.diags.get(u, [])

    async def close(self):
        try:
            await self.request("shutdown", {}, 5)
            self.notify("exit", {})
        except Exception:
            pass
        if self.alive():
            self.proc.kill()
        if self.proc is not None:
            await self.proc.wait()
            self.reader.cancel() if hasattr(self, "reader") else None


_clients: dict = {}


async def client(root: Path, lang: str) -> Client | None:
    """A running server for this project and language, started on first use, or None."""
    cmd = server_for(lang)
    if not cmd:
        return None
    key = (str(root.resolve()), cmd[0])
    now = time.time()
    loop = asyncio.get_running_loop()
    for k, c in list(_clients.items()):
        if c.loop is not loop:  # started by an event loop that is gone
            _clients.pop(k, None)
            if c.proc is not None and c.proc.returncode is None:
                try:
                    c.proc.kill()
                except ProcessLookupError:
                    pass
        elif not c.alive() or (now - c.used > IDLE and k != key):
            _clients.pop(k, None)
            await c.close()
    c = _clients.get(key)
    if c is None:
        if len(_clients) >= MAX_CLIENTS:
            k = min(_clients, key=lambda k: _clients[k].used)
            await _clients.pop(k).close()
        c = Client(root.resolve(), cmd)
        try:
            await c.start()
        except Exception as e:
            log.info("lsp start %s: %s", cmd[0], e)
            await c.close()
            return None
        _clients[key] = c
    c.used = now
    return c


def name_col(text_line: str, name: str) -> int:
    import re
    m = re.search(rf"\b{re.escape(name)}\b", text_line)
    return m.start() if m else 0


SEV = {1: "error", 2: "warning", 3: "info", 4: "hint"}


async def file_diagnostics(root: Path, files: list, timeout: float = 15, errors_only: bool = False) -> dict | None:
    """rel path -> [(line, col, severity, message)] for the files a server covers; None when no server runs for any of them."""
    from .code import lang_of
    out, any_server = {}, False
    for rel in files:
        f = root / rel
        lang = lang_of(f)
        if not f.is_file() or not lang:
            continue
        c = await client(root, lang)
        if not c:
            continue
        any_server = True
        async with c.lock:
            try:
                ds = await c.diagnostics(f, timeout)
            except Exception as e:
                log.info("lsp diagnostics: %s", e)
                continue
        rows = [(d["range"]["start"]["line"] + 1, d["range"]["start"]["character"] + 1, SEV.get(d.get("severity", 1), "error"),
                 " ".join(str(d.get("message", "")).split())[:300]) for d in ds or []]
        out[rel] = [r for r in rows if not errors_only or r[2] == "error"]
    return out if any_server else None

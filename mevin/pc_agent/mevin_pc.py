#!/usr/bin/env python3
"""Mevin PC agent: lets your Mevin server run commands on this computer and keeps a workspace folder
in sync (both ways) with /workspace in Mevin's own machine.

  python3 mevin_pc.py --server https://devin.sf-family.ru --token pc_... [--workspace ~/mevin-workspace] [--install]

--install sets it up as a background service that starts with your session (systemd --user, launchd or a Windows
scheduled task) and stores the token in a private config file. --uninstall removes it. Only the standard library."""
import argparse
import base64
import fnmatch
import hashlib
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EXCLUDE = ["node_modules", ".venv", "venv", "__pycache__", ".mevin-trash", ".mevin-sync.json", ".gradle", ".cache", "*.pyc", ".DS_Store", "*.mevin-tmp",
           ".npm", ".pnpm-store", ".yarn-cache", ".bun", ".cargo", ".rustup", ".m2", ".nuget", ".tools", "go/pkg"]
BATCH_FILES, BATCH_BYTES, SMALL = 500, 16 << 20, 4 << 20
MAX_FILE = 50 << 20
CONFIG = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "mevin" / "pc.json"
SERVICE = "mevin-pc"


def request(server, token, path, body=None, method=None, raw=None, timeout=40):
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(server.rstrip("/") + path, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"X-PC-Token": token, "Content-Type": "application/octet-stream" if raw is not None else "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def call(server, token, path, body=None, timeout=40):
    return json.loads(request(server, token, path, body, timeout=timeout) or b"null")


def read_file(job, workspace=None):
    """A picture for the agent's view_image: base64 of the file, at most 10 MB."""
    base = Path(workspace) if workspace else Path.home()
    p = base / os.path.expanduser(job.get("path") or "")
    try:
        if not p.is_file():
            return f"Нет файла {p}", 1
        if p.stat().st_size > 10 << 20:
            return "Файл больше 10 МБ", 1
        return "MEVIN-B64:" + base64.b64encode(p.read_bytes()).decode(), 0
    except Exception as e:
        return f"Не удалось прочитать {p}: {e}", 1


def run(job, workspace=None):
    win = os.name == "nt"
    cmd = ["powershell", "-NoProfile", "-Command", job["command"]] if win else ["bash", "-lc", job["command"]]
    base = Path(workspace) if workspace else Path.home()
    cwd = base / os.path.expanduser(job.get("cwd") or "")
    # The result comes when the shell exits: a server left in the background keeps the pipes open, so they are drained by threads
    # that keep reading (and discarding) after the result, instead of waiting for EOF or leaving the server a closed pipe.
    try:
        p = subprocess.Popen(cmd, cwd=str(cwd if cwd.is_dir() else base), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        bufs, lock, keep = (bytearray(), bytearray()), threading.Lock(), [True]

        def drain(f, buf):
            with f:
                while chunk := f.read1(65536):
                    with lock:
                        if keep[0]:
                            buf.extend(chunk)
                            if len(buf) > 8 << 20:
                                buf[1 << 20:len(buf) - (3 << 20)] = "\n[…вывод обрезан…]\n".encode()
        readers = [threading.Thread(target=drain, args=(f, b), daemon=True) for f, b in zip((p.stdout, p.stderr), bufs)]
        for t in readers:
            t.start()
        try:
            code, tail = p.wait(timeout=job.get("timeout") or 120), ""
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            code, tail = -1, "\n[время вышло]"
        deadline = time.monotonic() + 1
        for t in readers:
            t.join(max(0, deadline - time.monotonic()))
        with lock:
            keep[0] = False
            out = bytes(bufs[0]) + bytes(bufs[1])
            for b in bufs:
                b.clear()
        return out.decode(errors="replace") + tail, code
    except Exception as e:
        return f"Ошибка запуска: {e}", -1


# ---- workspace sync ----
def excluded(rel, patterns):
    parts = rel.split("/")
    for pat in patterns:
        if "/" in pat:
            n = pat.count("/") + 1
            if len(parts) >= n and fnmatch.fnmatch("/".join(parts[:n]), pat):
                return True
        elif any(fnmatch.fnmatch(part, pat) for part in parts):
            return True
    return False


def batches(rels, size):
    """Small files in groups of up to BATCH_FILES / BATCH_BYTES; big ones alone (None marks a single-file transfer)."""
    cur, b = [], 0
    for rel in rels:
        n = size(rel)
        if n > SMALL:
            yield None, rel
            continue
        if cur and (len(cur) >= BATCH_FILES or b + n > BATCH_BYTES):
            yield cur, None
            cur, b = [], 0
        cur.append(rel)
        b += n
    if cur:
        yield cur, None


class Sync:
    """Three-way sync against the last synced state (.mevin-sync.json): a side that changed wins; a file changed on both
    sides keeps the PC version and saves the machine's one next to it as <name>.conflict-vm. Deletions go to .mevin-trash."""

    def __init__(self, server, token, root):
        self.server, self.token, self.root = server, token, Path(root).expanduser()
        self.state = self.root / ".mevin-sync.json"
        self.cache, self.big = {}, set()
        self.lock = threading.Lock()
        self.batch = True

    def q(self, path, rel, **kw):
        return path + "?" + urllib.parse.urlencode({"path": rel, **kw})

    def local(self, patterns):
        out = {}
        for d, dirs, files in os.walk(self.root):
            rd = os.path.relpath(d, self.root).replace(os.sep, "/")
            rd = "" if rd == "." else rd + "/"
            dirs[:] = [x for x in dirs if not excluded(rd + x, patterns) and not os.path.islink(os.path.join(d, x))]
            for n in files:
                rel, p = rd + n, Path(d) / n
                if excluded(rel, patterns) or p.is_symlink():
                    continue
                st = p.stat()
                if st.st_size > MAX_FILE:
                    self.big.add(rel)
                    continue
                k = (rel, st.st_size, st.st_mtime_ns)
                if k not in self.cache:
                    h = hashlib.sha256()
                    with open(p, "rb") as f:
                        for b in iter(lambda: f.read(1 << 20), b""):
                            h.update(b)
                    self.cache[k] = h.hexdigest()
                out[rel] = self.cache[k]
        return out

    def trash(self, rel):
        p = self.root / rel
        if p.is_file():
            dst = self.root / ".mevin-trash" / time.strftime("%Y%m%d") / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            p.replace(dst)

    def download(self, rel, target=None):
        data = request(self.server, self.token, self.q("/api/pc/sync/file", rel), timeout=300)
        p = self.root / (target or rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".mevin-tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return hashlib.sha256(data).hexdigest()

    def upload(self, rel):
        p = self.root / rel
        request(self.server, self.token, self.q("/api/pc/sync/file", rel, mtime=p.stat().st_mtime), raw=p.read_bytes(), method="PUT", timeout=300)

    def pull(self, rels):
        """Download many files as one tar.gz; returns {rel: sha256}."""
        if not self.batch:
            return {rel: self.download(rel) for rel in rels}
        try:
            data = request(self.server, self.token, "/api/pc/sync/pull", {"paths": rels}, timeout=600)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405):
                raise
            self.batch = False
            return self.pull(rels)
        out, want = {}, set(rels)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for ti in tar:
                if not ti.isfile() or ti.name not in want:
                    continue
                b = tar.extractfile(ti).read()
                p = self.root / ti.name
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_name(p.name + ".mevin-tmp")
                tmp.write_bytes(b)
                tmp.replace(p)
                if ti.mtime:
                    os.utime(p, (ti.mtime, ti.mtime))
                out[ti.name] = hashlib.sha256(b).hexdigest()
        return out

    def push(self, rels):
        if not self.batch:
            return [self.upload(rel) for rel in rels]
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=3) as tar:
            for rel in rels:
                tar.add(self.root / rel, arcname=rel, recursive=False)
        try:
            request(self.server, self.token, "/api/pc/sync/push", raw=buf.getvalue(), method="POST", timeout=600)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405):
                raise
            self.batch = False
            self.push(rels)

    def once(self):
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            m = call(self.server, self.token, "/api/pc/sync/manifest", timeout=300)
            patterns = sorted(set(EXCLUDE + (m.get("exclude") or [])))
            remote = {k: v[0] for k, v in m["files"].items()}
            rsize = {k: v[1] for k, v in m["files"].items()}
            self.big = set()
            local = self.local(patterns)
            big = self.big | set(m.get("big") or [])
            try:
                base = json.loads(self.state.read_text("utf-8"))
            except Exception:
                base = {}
            if base.pop("", m.get("folder")) != m.get("folder"):  # moved to another server folder: fresh baseline (old state files have no folder)
                base = {}
            base = {k: v for k, v in base.items() if not excluded(k, patterns)}
            st = {"up": 0, "down": 0, "deleted": 0, "conflicts": []}
            new, down, up = {}, [], []
            for rel in sorted(set(local) | set(remote) | set(base)):
                L, R, B = local.get(rel), remote.get(rel), base.get(rel)
                if rel in big:  # over 50 MiB on one side: not synced, and not a deletion either
                    if B:
                        new[rel] = B
                    continue
                if L == R:
                    if L:
                        new[rel] = L
                elif L == B:  # only the machine changed
                    if R:
                        down.append(rel)
                    else:
                        self.trash(rel); st["deleted"] += 1
                elif R == B:  # only this PC changed
                    if L:
                        up.append(rel); new[rel] = L
                    else:
                        request(self.server, self.token, self.q("/api/pc/sync/file", rel), method="DELETE"); st["deleted"] += 1
                else:  # both changed
                    if L and R:
                        self.download(rel, rel + ".conflict-vm"); st["conflicts"].append(rel)
                        up.append(rel); new[rel] = L
                    elif L:
                        up.append(rel); new[rel] = L
                    else:
                        down.append(rel)
            done = set()

            def checkpoint():  # a long first sync that gets interrupted resumes instead of starting over
                self.state.write_text(json.dumps({"": m.get("folder"), **{k: v for k, v in base.items() if k in remote or k in local}, **{k: new[k] for k in done if k in new}}), "utf-8")
            for group, one in batches(up, lambda r: (self.root / r).stat().st_size):
                self.push(group) if group else self.upload(one)
                done.update(group or [one])
                st["up"] += len(group or [one])
                checkpoint()
            for group, one in batches(down, lambda r: rsize.get(r, 0)):
                got = self.pull(group) if group else {one: self.download(one)}
                new.update(got)
                done.update(got)
                st["down"] += len(got)
                checkpoint()
            st["up"] -= len(st["conflicts"])
            self.state.write_text(json.dumps({"": m.get("folder"), **new}), "utf-8")
            call(self.server, self.token, "/api/pc/sync/done", st)
            return st

    def loop(self, every):
        while True:
            try:
                st = self.once()
                if st["up"] or st["down"] or st["deleted"] or st["conflicts"]:
                    print(f"синхронизация: ↑{st['up']} ↓{st['down']} удалено {st['deleted']} конфликтов {len(st['conflicts'])}")
            except urllib.error.HTTPError as e:
                if e.code == 409:
                    return print("Синхронизация workspace для этого компьютера выключена в Mevin.")
            except Exception as e:
                print(f"синхронизация не удалась: {e}")
            time.sleep(every)


# ---- service install ----
def _unit_path(root):
    return Path("/etc/systemd/system" if root else Path.home() / ".config/systemd/user") / f"{SERVICE}.service"


def install(a):
    here = Path(__file__).resolve()
    home = CONFIG.parent
    home.mkdir(parents=True, exist_ok=True)
    script = home / "mevin_pc.py"
    if here != script:
        shutil.copy(here, script)
    cfg = {"server": a.server, "token": a.token, "name": a.name, "workspace": a.workspace, "sync": not a.no_sync}
    CONFIG.write_text(json.dumps(cfg), "utf-8")
    try:
        CONFIG.chmod(0o600)
    except OSError:
        pass
    py, sysname = sys.executable, platform.system()
    if sysname == "Linux":
        root = os.geteuid() == 0
        unit = _unit_path(root)
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(f"[Unit]\nDescription=Mevin PC agent\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nExecStart={py} {script} --config {CONFIG}\n"
                        f"Restart=always\nRestartSec=5\n\n[Install]\nWantedBy={'multi-user' if root else 'default'}.target\n")
        ctl = ["systemctl"] if root else ["systemctl", "--user"]
        subprocess.run(ctl + ["daemon-reload"])
        subprocess.run(ctl + ["enable", "--now", SERVICE], check=True)
        print(f"Готово: служба {SERVICE} запущена." + ("" if root else " Чтобы работала без входа в систему: sudo loginctl enable-linger $USER"))
    elif sysname == "Darwin":
        pl = Path.home() / "Library/LaunchAgents/ru.sffamily.mevin-pc.plist"
        pl.write_text(f"""<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>ru.sffamily.mevin-pc</string><key>ProgramArguments</key><array><string>{py}</string><string>{script}</string>
<string>--config</string><string>{CONFIG}</string></array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>""")
        subprocess.run(["launchctl", "unload", str(pl)], capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(pl)], check=True)
        print("Готово: агент запущен и стартует при входе.")
    elif sysname == "Windows":
        pyw = Path(py).with_name("pythonw.exe")
        tr = f'"{pyw if pyw.exists() else py}" "{script}" --config "{CONFIG}"'
        subprocess.run(["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED", "/TN", "MevinPC", "/TR", tr], check=True)
        subprocess.run(["schtasks", "/Run", "/TN", "MevinPC"], check=True)
        print("Готово: задача MevinPC запущена и стартует при входе.")
    else:
        sys.exit(f"Автозапуск для {sysname} не поддерживается, запускайте вручную.")


def uninstall():
    sysname = platform.system()
    if sysname == "Linux":
        root = os.geteuid() == 0
        subprocess.run((["systemctl"] if root else ["systemctl", "--user"]) + ["disable", "--now", SERVICE])
        _unit_path(root).unlink(missing_ok=True)
    elif sysname == "Darwin":
        pl = Path.home() / "Library/LaunchAgents/ru.sffamily.mevin-pc.plist"
        subprocess.run(["launchctl", "unload", str(pl)])
        pl.unlink(missing_ok=True)
    elif sysname == "Windows":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", "MevinPC"])
    CONFIG.unlink(missing_ok=True)
    print("Агент удалён. Токен отзовите в Mevin → Настройки → Компьютеры.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server")
    ap.add_argument("--token")
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--workspace", default=str(Path.home() / "mevin-workspace"), help="папка, которая синхронизируется с машиной Mevin")
    ap.add_argument("--no-sync", action="store_true", help="не синхронизировать папку")
    ap.add_argument("--interval", type=int, default=30, help="секунд между синхронизациями")
    ap.add_argument("--config")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    if a.uninstall:
        return uninstall()
    if a.config:
        c = json.loads(Path(a.config).read_text("utf-8"))
        a.server, a.token, a.name, a.workspace, a.no_sync = c["server"], c["token"], c.get("name") or a.name, c.get("workspace") or a.workspace, not c.get("sync", True)
    if not a.server or not a.token:
        sys.exit("Нужны --server и --token (их даёт Mevin → Настройки → «Подключить компьютер»).")
    a.workspace = str(Path(a.workspace).expanduser().resolve())
    if a.install:
        return install(a)
    info = f"{platform.system()} {platform.release()}, {platform.machine()}, python {platform.python_version()}, workspace {a.workspace}"
    q = "/api/pc/poll?" + urllib.parse.urlencode({"name": a.name, "info": info})
    sync = None if a.no_sync else Sync(a.server, a.token, a.workspace)
    if sync:
        threading.Thread(target=sync.loop, args=(a.interval,), daemon=True).start()
    print(f"Mevin: компьютер «{a.name}» подключён к {a.server}" + (f", папка {a.workspace} синхронизируется" if sync else "") + ". Ctrl+C — отключить.")

    def job_thread(job):
        if job.get("type") == "sync":
            try:
                st = sync.once() if sync else None
                out, code = (json.dumps(st, ensure_ascii=False), 0) if st else ("Синхронизация выключена на этом компьютере (--no-sync)", 1)
            except Exception as e:
                out, code = f"Синхронизация не удалась: {e}", 1
        elif job.get("type") == "file":
            print(f"файл {job.get('path')}")
            out, code = read_file(job, a.workspace)
        else:
            print(f"$ {job['command']}")
            out, code = run(job, a.workspace)
        try:
            call(a.server, a.token, "/api/pc/result", {"id": job["id"], "output": out, "code": code})
        except Exception as e:
            print(f"не удалось отправить результат: {e}")

    while True:
        try:
            job = call(a.server, a.token, q)
            if job:
                threading.Thread(target=job_thread, args=(job,), daemon=True).start()
        except KeyboardInterrupt:
            sys.exit(0)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                sys.exit("Неверный или отозванный токен. Получите новый в Mevin → Настройки → «Подключить компьютер».")
            time.sleep(5)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    main()

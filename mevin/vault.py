"""Encrypted vault (Fernet, key derived from MIRAGE_SECRET) and SSH tools that use its entries without showing secrets to the model."""
import asyncio
import contextlib
import base64
import json
import os
import re
import threading
from pathlib import Path


from .tools import P, make_tool

PUBLIC = ("id", "name", "kind", "host", "port", "user", "description", "domains", "updatedAt")
KINDS = ("ssh", "password", "token", "note")


def _key_file(kf: Path, vault: Path | None = None) -> str:
    """Read the key; make a new one only while there is no vault yet: a new key would leave the existing vault unreadable."""
    if not kf.exists():
        if vault and vault.exists():
            raise RuntimeError(f"Нет ключа сейфа {kf}, а сейф {vault} уже есть. Верните ключ или задайте MEVIN_VAULT_KEY_FILE "
                               "(после mevin vault rekey перезапустите Mevin, чтобы он прочитал env-файл)")
        kf.parent.mkdir(parents=True, exist_ok=True)
        kf.write_bytes(os.urandom(32).hex().encode())
        kf.chmod(0o600)
    return kf.read_text().strip()


def _key(root: Path) -> bytes:
    """Own vault key first (MEVIN_VAULT_KEY, or the file MEVIN_VAULT_KEY_FILE kept outside the data folder);
    then, for vaults made before it, the session secret or vault.key next to the vault."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    sec = os.environ.get("MEVIN_VAULT_KEY") or (_key_file(Path(os.environ["MEVIN_VAULT_KEY_FILE"]).expanduser(), root / "vault.enc") if os.environ.get("MEVIN_VAULT_KEY_FILE") else "")
    sec = sec or os.environ.get("MEVIN_SECRET") or os.environ.get("MIRAGE_SECRET") or _key_file(root / "vault.key", root / "vault.enc")
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"mirage-vault", info=b"v1").derive(sec.encode())
    return base64.urlsafe_b64encode(raw)


class Vault:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "vault.enc"
        self.err = "Хранилище секретов требует pip install 'mevin[vault]'"
        try:
            from cryptography.fernet import Fernet
            self.f = Fernet(_key(self.root))
        except ImportError:
            self.f = None  # secrets need mevin[vault]; everything else works without it
        except RuntimeError as e:
            self.f, self.err = None, str(e)  # missing key: Mevin starts, the vault reports why it is closed
        self.lock = threading.Lock()

    def _load(self) -> list:
        if not self.path.exists():
            return []
        self._need()
        from cryptography.fernet import InvalidToken
        try:
            return json.loads(self.f.decrypt(self.path.read_bytes()))
        except InvalidToken:
            raise RuntimeError("Ключ не подходит к сейфу. Если выполняли mevin vault rekey, перезапустите Mevin, чтобы он взял новый ключ")

    def _need(self):
        if self.f is None and "pip install" not in self.err:
            try:  # the key may be back (file restored): no restart needed
                from cryptography.fernet import Fernet
                self.f = Fernet(_key(self.root))
            except RuntimeError as e:
                self.err = str(e)
        if self.f is None:
            raise RuntimeError(self.err)

    def _save(self, items: list):
        self._need()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(self.f.encrypt(json.dumps(items, ensure_ascii=False).encode()))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    def list(self) -> list:
        with self.lock:
            return [{k: e.get(k) for k in PUBLIC} | {"hasSecret": bool(e.get("secret"))} for e in self._load()]

    def get(self, name_or_id: str) -> dict | None:
        n = (name_or_id or "").strip().casefold()
        with self.lock:
            return next((e for e in self._load() if n and n in (e.get("id", "").casefold(), (e.get("name") or "").strip().casefold())), None)

    def put(self, e: dict, now: int) -> dict:
        with self.lock:
            items = self._load()
            old = next((x for x in items if x["id"] == e.get("id")), None)
            kind = e.get("kind") if e.get("kind") in KINDS else "password"
            new = {k: e.get(k) for k in PUBLIC if k in e} | {"kind": kind, "updatedAt": now}
            new["secret"] = e["secret"] if e.get("secret") else (old or {}).get("secret", "")
            if new.get("port") in ("", None):
                new.pop("port", None)
            items = [new if x["id"] == new["id"] else x for x in items] if old else items + [new]
            self._save(items)
            return {k: new.get(k) for k in PUBLIC} | {"hasSecret": bool(new.get("secret"))}

    def delete(self, eid: str):
        with self.lock:
            self._save([x for x in self._load() if x["id"] != eid])

    def secrets(self) -> list:
        with self.lock:
            return [e["secret"] for e in self._load() if len(e.get("secret") or "") >= 4]

    def audit(self, entry: str, use: str, who: str = ""):
        """Who used which entry for what; never the value."""
        import time
        p = self.root / "vault_audit.jsonl"
        with self.lock:
            with p.open("a") as f:
                f.write(json.dumps({"t": int(time.time() * 1000), "entry": entry, "use": use, "who": who or "agent"}, ensure_ascii=False) + "\n")
            if p.stat().st_size > 1 << 20:
                p.write_text("\n".join(p.read_text().splitlines()[-2000:]) + "\n")
            p.chmod(0o600)

    def audit_log(self, n: int = 200) -> list:
        p = self.root / "vault_audit.jsonl"
        lines = p.read_text().splitlines()[-n:] if p.exists() else []
        return [json.loads(x) for x in reversed(lines) if x.strip()]


def rekey(root: Path, key_file: Path) -> int:
    """Re-encrypts the vault with its own key in key_file (made when missing); returns the number of entries."""
    old = Vault(root)
    old._need()
    with old.lock:
        items = old._load()
    _key_file(key_file)
    os.environ["MEVIN_VAULT_KEY_FILE"] = str(key_file)
    os.environ.pop("MEVIN_VAULT_KEY", None)
    new = Vault(root)
    with new.lock:
        new._save(items)
    return len(items)


def domains(e: dict) -> list:
    raw = e.get("domains") or ""
    raw = raw if isinstance(raw, list) else re.split(r"[\s,;]+", str(raw))
    out = []
    for d in raw:
        d = re.sub(r"^[a-z]+://", "", str(d).strip().casefold()).split("/")[0].split(":")[0].lstrip(".")
        if d.startswith("*."):
            d = d[2:]
        if d:
            out.append(d)
    return out


def site_ok(e: dict, url: str) -> bool:
    """A password goes only to the sites its entry names (or the entry's host)."""
    from urllib.parse import urlparse
    u = urlparse(url or "")
    host = (u.hostname or "").casefold()
    allowed = domains(e) or domains({"domains": e.get("host") or ""})
    return bool(host) and u.scheme in ("https", "http") and any(host == d or host.endswith("." + d) for d in allowed)


def secret_env(vault: Vault, refs, use: str = "команда") -> dict:
    """{"ENV_NAME": "vault entry"} -> {"ENV_NAME": secret}: commands get the value, the agent only ever sees the name."""
    out = {}
    if isinstance(refs, str) and refs.strip():
        import json
        try:
            refs = json.loads(refs)
        except ValueError:
            raise ValueError('secrets должен быть объектом {"ИМЯ": "запись vault"}')
    for k, name in (refs or {}).items() if isinstance(refs, dict) else []:
        e = vault.get(str(name))
        if not e or not e.get("secret"):
            raise ValueError(f"В vault нет записи «{name}» с секретом. Список: vault_list")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)):
            raise ValueError(f"Плохое имя переменной {k}")
        out[str(k)] = e["secret"]
        vault.audit(e.get("name") or str(name), f"{use}: переменная {k}")
    return out


def redact(text: str, vault: Vault) -> str:
    for s in vault.secrets():
        for part in [s] + [ln for ln in s.splitlines() if len(ln) >= 8]:
            text = text.replace(part, "•••")
    return text


@contextlib.asynccontextmanager
async def ssh_connect(e: dict, known_hosts: Path, depth: int = 0):
    """An SSH connection to e, opened through e["via"] (a jump server entry) when the server is not reachable directly."""
    import asyncssh
    host, port, user = e.get("host"), int(e.get("port") or 22), e.get("user") or "root"
    if not host:
        raise ValueError(f"У записи «{e.get('name')}» не указан host")
    sec = e.get("secret") or ""
    kw = {"client_keys": [asyncssh.import_private_key(sec)]} if "PRIVATE KEY" in sec else {"password": sec, "client_keys": None}
    known = known_hosts.read_text().splitlines() if known_hosts.exists() else []
    label, v = f"[{host}]:{port}", e.get("via")
    while v:  # a private address behind a jump is a different machine than the same address elsewhere
        label, v = label + f">{v.get('host')}:{v.get('port') or 22}", v.get("via")
    pinned = [ln.split(" ", 1)[1] for ln in known if ln.split(" ", 1)[0] == label]
    # Trust on first use: the first host key is pinned, later connections must present it.
    trust = (lambda h, a, p: ([asyncssh.import_public_key(k) for k in pinned], [], [])) if pinned else None
    async with contextlib.AsyncExitStack() as st:
        tunnel = None
        if e.get("via") and depth < 3:
            try:
                tunnel = await st.enter_async_context(ssh_connect(e["via"], known_hosts, depth + 1))
            except (OSError, asyncssh.Error) as x:
                raise ConnectionError(f"не достучаться до промежуточного сервера «{e['via'].get('name')}»: {x}") from x
        conn = await st.enter_async_context(asyncssh.connect(host, port=port, username=user, known_hosts=trust, connect_timeout=20, tunnel=tunnel, **kw))
        if not pinned:
            with known_hosts.open("a") as f:
                f.write(f"{label} {conn.get_server_host_key().export_public_key().decode().strip()}\n")
        yield conn


async def ssh_run(e: dict, command: str, timeout: int, known_hosts: Path, upload: tuple | None = None) -> str:
    async with ssh_connect(e, known_hosts) as conn:
        if upload:
            async with conn.start_sftp_client() as sftp:
                async with sftp.open(upload[0], "wb") as f:
                    await f.write(upload[1])
            return f"Записано {len(upload[1])} байт в {upload[0]}"
        r = await asyncio.wait_for(conn.run(command, check=False), timeout)
        out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
        return f"[exit {r.exit_status}]\n{out}"


async def ssh_copy(e1: dict, src: str, e2: dict, dst: str, known_hosts: Path, timeout: int = 1800) -> str:
    """Stream a file or directory from one server to another through Mevin as a tar archive:
    permissions survive, binary data never enters the model context. Paths must be absolute.
    The archive is unpacked in a private staging directory (modern tar refuses ".." members),
    the single expected top entry is verified, and only then moved into place."""
    import posixpath
    import shlex
    import uuid as _uuid
    q = shlex.quote
    if not src.startswith("/") or not dst.startswith("/"):
        raise ValueError("Нужны полные пути от корня, например /opt/app")
    into = dst.endswith("/")
    src = src.rstrip("/")
    sp, sn = posixpath.split(src)
    sp = sp or "/"
    if not sn:
        raise ValueError("Нельзя копировать корень /")
    target = (dst + sn) if into else dst.rstrip("/")
    dp, dn = posixpath.split(target)
    dp = dp or "/"
    staging = f"{dp}/.ssh-copy-{_uuid.uuid4().hex[:12]}"
    async with ssh_connect(e1, known_hosts) as c1, ssh_connect(e2, known_hosts) as c2:
        chk = await c1.run(f"test -e {q(src)} || echo missing-copy-src", check=False)
        if "missing-copy-src" in (chk.stdout or ""):
            raise ValueError(f"На «{e1.get('name')}» нет «{src}»")
        mk = await c2.run(f"mkdir -p {q(staging)} && chmod 700 {q(staging)}", check=False)
        if mk.exit_status:
            raise ValueError(f"На «{e2.get('name')}» не создать каталог в {dp}: {(mk.stderr or '').strip()[:200]}")
        rp = await c1.create_process(f"tar -C {q(sp)} -cf - {q(sn)}", encoding=None)
        wp = await c2.create_process(f"tar -C {q(staging)} -xf -", encoding=None)

        async def pump():
            n = 0
            while True:
                chunk = await rp.stdout.read(1 << 16)
                if not chunk:
                    break
                wp.stdin.write(chunk)
                await wp.stdin.drain()  # backpressure: a slow receiver must not pile up Mevin's memory
                n += len(chunk)
            wp.stdin.write_eof()
            return n

        try:
            n = await asyncio.wait_for(pump(), timeout)
            r = await rp.wait(check=False)
            w = await wp.wait(check=False)
        except BaseException:
            try:
                await asyncio.wait_for(c2.run(f"rm -rf {q(staging)}", check=False), 30)
            except BaseException:
                pass
            raise
        if r.exit_status or w.exit_status:
            err = (r.stderr or w.stderr or "").strip()[:300]
            await c2.run(f"rm -rf {q(staging)}", check=False)
            raise ValueError(f"Копирование оборвалось (источник rc={r.exit_status}, приёмник rc={w.exit_status}): {err}")
        ver = await c2.run(f'[ "$(ls -A {q(staging)} | wc -l)" = 1 ] && [ -e {q(staging + "/" + sn)} -o -L {q(staging + "/" + sn)} ]', check=False)
        if ver.exit_status:
            await c2.run(f"rm -rf {q(staging)}", check=False)
            raise ValueError("В архиве с источника не то содержимое, копирование отменено")
        inner = q(staging + "/" + sn)
        place = await c2.run(
            f"mv -T {inner} {q(target)} 2>/dev/null || cp -aT {inner} {q(target)}", check=False)
        cl = await c2.run(f"rm -rf {q(staging)}", check=False)
        if place.exit_status:
            raise ValueError(f"Не положить копию в {target}: {(place.stderr or '').strip()[:200]}")
        return f"Скопировано {n} байт: {e1.get('name')}:{src} → {e2.get('name')}:{target}"


def vault_tools(vault: Vault, store, confirm=None, server=None) -> list:
    """confirm(kind, server, command, cwd) -> text: a dangerous SSH command goes to the user instead of running.
    server(name) -> connection of a server from the Infrastructure section, which names its key in the vault."""
    kh = vault.root / "ssh_known_hosts"

    async def vlist(a):
        items = vault.list()
        if not items:
            return "Vault пуст. Пользователь добавляет записи в веб-панели: Возможности → Vault."
        return "\n".join(f"- {e['name']} ({e['kind']})" + (f" {e.get('user') or 'root'}@{e['host']}:{e.get('port') or 22}" if e.get("host") else "") +
                         (f" — {e['description']}" if e.get("description") else "") for e in items)

    def entry(name):
        e = vault.get(name)
        if not (e and e.get("host")):  # a key without an address is not a server; the Infrastructure server of that name is
            e = (server(name) if server else None) or e
        if not e:
            raise ValueError(f"В vault нет записи «{name}», и это не сервер из «Инфраструктуры». Список: vault_list, infra_status")
        return e

    async def sexec(a):
        e = entry(a.get("server", ""))
        from .remote import dangerous
        from .tools import strict
        if (dangerous(a.get("command", "")) or strict(store)) and not a.get("_approved"):
            if confirm is None:
                return "Ошибка: опасная команда по SSH выполняется только после подтверждения пользователя, а спросить его здесь нельзя"
            return await confirm("ssh", e.get("id") or a["server"], a.get("command", ""), "", label=e.get("name") or "")
        vault.audit(e.get("name") or "", "ssh_exec")
        out = await ssh_run(e, a.get("command", ""), min(int(a.get("timeout") or 120), 1800), kh)
        out = redact(out, vault)
        return out if len(out) <= 12000 else out[:6000] + f"\n[…{len(out) - 12000} символов пропущено, сузь вывод: tail, grep, --since…]\n" + out[-6000:]

    async def scopy(a):
        e1, e2 = entry(a["src_server"]), entry(a["dst_server"])
        if e1 is e2 or (e1.get("host"), e1.get("port")) == (e2.get("host"), e2.get("port")):
            raise ValueError("Источник и приёмник совпадают: используй ssh_exec с cp")
        from .tools import strict
        if strict(store) and not a.get("_approved"):
            if confirm is None:
                return "Ошибка: копирование между серверами выполняется только после подтверждения пользователя, а спросить его здесь нельзя"
            return await confirm("ssh", e2.get("id") or a["dst_server"], f"scp {a['src_path']} → {a['dst_path']}", "", label=e2.get("name") or "")
        vault.audit(f"{e1.get('name')}→{e2.get('name')}", f"ssh_copy {a['src_path']}")
        return await ssh_copy(e1, a["src_path"], e2, a["dst_path"], kh, min(int(a.get("timeout") or 1800), 7200))

    async def supload(a):
        e = entry(a.get("server", ""))
        data = a["content"].encode() if a.get("content") is not None else None
        if data is None and a.get("from"):
            from .store import safe_rel
            rel = safe_rel(a["from"])
            folder, _, rest = (rel or "").partition("/")
            src = store.folder_dir(folder) / rest if rel else None
            if not src or not src.is_file():
                raise ValueError("Файл from не найден")
            data = src.read_bytes()
        if data is None:
            raise ValueError("Нужен content или from")
        vault.audit(e.get("name") or "", f"ssh_upload {a['path']}")
        return await ssh_run(e, "", 120, kh, upload=(a["path"], data))

    return [
        make_tool("vault_list", "Список записей зашифрованного vault (серверы, пароли, токены) без самих секретов.", {}, [], vlist),
        make_tool("ssh_exec", "Выполнить команду на удалённом сервере по SSH. server — имя записи из vault (там host, user, ключ или пароль). "
                  "Секреты не показываются. Опасные команды (удаление, перезагрузка, mkfs, dd…) уходят пользователю на подтверждение.",
                  {"server": P("string", "Имя записи vault или сервера из «Инфраструктуры»"), "command": P("string", "Команда shell"), "timeout": P("integer", "Секунд, по умолчанию 120")},
                  ["server", "command"], sexec),
        make_tool("ssh_copy", "Скопировать файл или каталог с одного сервера на другой напрямую (tar-поток через Mevin, права сохраняются). "
                  "Данные не проходят через модель. dst_path — полный путь; с / на конце имя сохраняется.",
                  {"src_server": P("string", "Сервер-источник: имя записи vault или сервера из «Инфраструктуры»"), "src_path": P("string", "Путь на источнике"),
                   "dst_server": P("string", "Сервер-приёмник"), "dst_path": P("string", "Путь на приёмнике; с / на конце — каталог"), "timeout": P("integer", "Секунд, по умолчанию 1800")},
                  ["src_server", "src_path", "dst_server", "dst_path"], scopy),
        make_tool("ssh_upload", "Записать файл на удалённый сервер по SFTP: текст content или файл from из синхронизированной папки.",
                  {"server": P("string", "Имя записи vault или сервера из «Инфраструктуры»"), "path": P("string", "Путь на удалённом сервере"), "content": P("string", "Текст файла"),
                   "from": P("string", "Файл в синхронизированной папке")}, ["server", "path"], supload),
    ]

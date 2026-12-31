"""The `mevin` command: serve the panel, first-run setup, tokens for external clients, GigaCode CLI and PC connection."""
import argparse
import getpass
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__

CONFIG_DIR = Path(os.environ.get("MEVIN_CONFIG_DIR") or Path.home() / ".config" / "mevin")
ENV_FILE = Path(os.environ.get("MEVIN_ENV_FILE") or CONFIG_DIR / "mevin.env")
EXTRAS = {"mcp": "mcp", "cron": "croniter", "vault": "cryptography", "ssh": "asyncssh", "browser": "playwright", "qr": "segno", "socks": "socksio", "socials": "slack_sdk"}


def load_env(path: Path | None = None) -> dict:
    """Reads KEY=VALUE lines into os.environ without overriding variables that are already set."""
    path = path or ENV_FILE
    out = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k and not k.startswith("#"):
                out[k] = v.strip().strip('"').strip("'")
                os.environ.setdefault(k, out[k])
    return out


def save_env(values: dict, path: Path = ENV_FILE):
    path.parent.mkdir(parents=True, exist_ok=True)
    cur = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() and not k.startswith("#"):
                cur[k.strip()] = v.strip()
    cur.update({k: v for k, v in values.items() if v is not None})
    path.write_text("# Mevin settings (mevin setup). Keep this file private.\n" + "".join(f"{k}={v}\n" for k, v in cur.items()))
    path.chmod(0o600)


def cmd_setup(a) -> int:
    old = load_env()
    print(f"Настройка Mevin → {ENV_FILE}")
    ask = (lambda q, d: d) if a.yes else (lambda q, d: input(f"{q} [{d}]: ").strip() or d)
    data = ask("Папка данных", old.get("MEVIN_DATA") or str(Path.home() / ".local" / "share" / "mevin"))
    url = ask("Публичный адрес панели (для телефона, ПК и GigaCode)", old.get("MEVIN_PUBLIC_URL") or f"http://127.0.0.1:{a.port}")
    pw = a.password or old.get("MEVIN_ADMIN_PASSWORD") or ""
    if not pw and not a.yes:
        pw = getpass.getpass("Пароль веб-панели (пусто — сгенерировать): ").strip()
    gen = not pw
    pw = pw or secrets.token_urlsafe(12)
    save_env({"MEVIN_DATA": data, "MEVIN_PUBLIC_URL": url.rstrip("/"), "MEVIN_ADMIN_PASSWORD": pw,
              "MEVIN_SECRET": old.get("MEVIN_SECRET") or secrets.token_hex(32)})
    Path(data).mkdir(parents=True, exist_ok=True)
    setup_model(a, Path(data), ask)
    print("Готово." + (f" Пароль панели: {pw}" if gen else "") + "\nЗапуск: mevin serve")
    return 0


def check_model(url: str, key: str) -> tuple:
    """(models, error) of an OpenAI-compatible endpoint."""
    import asyncio
    from . import llm
    if not url.startswith(("http://", "https://")):
        return [], "адрес должен начинаться с http:// или https://"
    g = asyncio.run(llm.list_models({"baseUrl": url, "apiKey": key, "providers": []}))[0]
    return g.get("models") or [], g.get("error")


def setup_model(a, data: Path, ask) -> None:
    """The model step of setup: endpoint, key, a connection check and the model. Empty: set it up later in the panel."""
    from .store import Store
    st = Store(data)
    cur = st.settings()
    url = (getattr(a, "model_url", "") or "").strip() or ("" if a.yes else ask("Адрес API модели, OpenAI-совместимый (пусто — настроить потом в панели)", cur.get("baseUrl") or "").strip())
    if not url:
        if not cur.get("baseUrl"):
            print("Модель не настроена: панель предложит это при первом входе.")
        return
    key = getattr(a, "model_key", "") or ""
    if not key and not a.yes:
        key = getpass.getpass("API-ключ (пусто — без ключа или оставить прежний): ").strip()
    key = key or (cur.get("apiKey") if url.rstrip("/") == (cur.get("baseUrl") or "").rstrip("/") else "") or ""
    models, err = check_model(url.rstrip("/"), key)
    print(f"Связь с моделью: {'есть, моделей ' + str(len(models)) if not err else 'нет — ' + err}")
    if models and not a.yes:
        print("  " + ", ".join(models[:12]) + (" …" if len(models) > 12 else ""))
    model = (getattr(a, "model", "") or "").strip() or (cur.get("model") if cur.get("model") in models else "") or (models[0] if models else "")
    if not a.yes:
        model = ask("Модель", model).strip()
    if not model:
        print("Модель не выбрана: укажите её в панели, раздел «Настройки».")
    st.save_settings({"baseUrl": url.rstrip("/"), "apiKey": key, **({"model": model} if model else {})})


def _ensure_config():
    load_env()
    if not (os.environ.get("MEVIN_ADMIN_PASSWORD") or os.environ.get("MIRAGE_ADMIN_PASSWORD")):
        if sys.stdin.isatty():
            cmd_setup(argparse.Namespace(yes=False, password="", port=8031))
        else:
            cmd_setup(argparse.Namespace(yes=True, password="", port=8031))
        load_env()


def cmd_serve(a) -> int:
    _ensure_config()
    a.role = a.role or os.environ.get("MEVIN_ROLE") or "all"
    if a.role not in ("all", "core", "ui"):
        raise ValueError("MEVIN_ROLE должен быть all, core или ui")
    a.upstream = a.upstream or os.environ.get("MEVIN_UPSTREAM") or os.environ.get("MIRAGE_V2_UPSTREAM", "")
    if a.data:
        os.environ["MEVIN_DATA"] = a.data
    os.environ.setdefault("MEVIN_DATA", os.environ.get("MIRAGE_DATA") or str(Path.home() / ".local" / "share" / "mevin"))
    Path(os.environ["MEVIN_DATA"]).mkdir(parents=True, exist_ok=True)
    if a.role == "all":
        os.environ["MEVIN_UPSTREAM"] = f"http://127.0.0.1:{a.api_port}"
    elif a.role == "ui":
        os.environ["MEVIN_UPSTREAM"] = (a.upstream or f"http://127.0.0.1:{a.api_port}").rstrip("/")
    import asyncio

    import uvicorn

    # Sockets handed over by systemd (deploy/deploy-ssh.sh writes mevin-web.socket and mevin-api.socket): they stay
    # open while the service restarts, so requests wait in the queue for the new version instead of failing.
    fds = {}
    if os.environ.get("LISTEN_PID") == str(os.getpid()):
        names = os.environ.get("LISTEN_FDNAMES", "").split(":")
        fds = {(names[i] if i < len(names) else str(i)): 3 + i for i in range(int(os.environ.get("LISTEN_FDS") or 0))}

    def bind(name, host, port):
        return {"fd": fds[name]} if name in fds else {"host": host, "port": port}

    async def main():
        servers = []
        if a.role in ("all", "core"):
            servers.append(uvicorn.Server(uvicorn.Config("mevin.main:app", **bind("api", "127.0.0.1" if not a.expose_api else a.host, a.api_port),
                                                        proxy_headers=True, log_level=a.log_level, timeout_graceful_shutdown=3)))
        if a.role in ("all", "ui"):
            servers.append(uvicorn.Server(uvicorn.Config("mevin.v2:app", **bind("web", a.host, a.port), proxy_headers=True, log_level=a.log_level,
                                                        timeout_graceful_shutdown=3)))
        what = {"all": f"панель http://{a.host}:{a.port}", "core": f"API ядра на порту {a.api_port}", "ui": f"UI на http://{a.host}:{a.port}, ядро {os.environ.get('MEVIN_UPSTREAM') or f'http://127.0.0.1:{a.api_port}'}"}[a.role]
        print(f"Mevin {__version__}: {what}  (данные: {os.environ['MEVIN_DATA']})", flush=True)
        await asyncio.gather(*(s.serve() for s in servers))

    asyncio.run(main())
    return 0


def _store():
    _ensure_config()
    from . import config
    from .store import Store
    return Store(config.DATA)


def new_token(name: str) -> str:
    import hashlib
    from .store import new_id, now_ms
    s = _store()
    tok = "mad_" + secrets.token_urlsafe(32)
    s.db.execute("INSERT INTO devices VALUES(?,?,?,?,?)", (new_id(), name[:60], hashlib.sha256(tok.encode()).hexdigest(), now_ms(), now_ms()))
    s.db.commit() if hasattr(s.db, "commit") else None
    return tok


def cmd_token(a) -> int:
    if a.action == "create":
        print(new_token(a.name))
    else:
        for r in _store().db.execute("SELECT id, name, last_seen FROM devices ORDER BY created_at"):
            print(r[0], r[1])
    return 0


def cmd_gigacode(a) -> int:
    """Registers Mevin's /mcp endpoint in GigaCode CLI (mcpServers in settings.json)."""
    _ensure_config()
    url = (a.url or os.environ.get("MEVIN_PUBLIC_URL") or "http://127.0.0.1:8031").rstrip("/") + "/mcp"
    tok = a.token or new_token(a.label)
    entry = {"httpUrl": url, "headers": {"Authorization": f"Bearer {tok}"}, "timeout": 900000}
    path = Path(a.settings) if a.settings else (Path.home() / ".gigacode" / "settings.json" if a.scope == "user" else Path(".gigacode") / "settings.json")
    if a.print:
        print(json.dumps({"mcpServers": {a.name: entry}}, ensure_ascii=False, indent=2))
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(path.read_text()) if path.is_file() and path.read_text().strip() else {}
    cfg.setdefault("mcpServers", {})[a.name] = entry
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    path.chmod(0o600)
    print(f"Mevin добавлен в GigaCode CLI ({path}) как MCP-сервер «{a.name}» → {url}\nПроверка: запустите gigacode и наберите /mcp")
    return 0


def cmd_pc(a) -> int:
    agent = Path(__file__).parent / "pc_agent" / "mevin_pc.py"
    return subprocess.call([sys.executable, str(agent), *a.rest])


def cmd_doctor(a) -> int:
    load_env()
    print(f"Mevin {__version__}, Python {sys.version.split()[0]}, настройки: {ENV_FILE if ENV_FILE.is_file() else 'нет (mevin setup)'}")
    for extra, mod in EXTRAS.items():
        ok = importlib.util.find_spec(mod) is not None
        hint = f'нет  (pip install "mevin[{extra}]")'
        print(f"  {'+' if ok else '-'} {extra:8} {'есть' if ok else hint}")
    for tool in ("git", "gigacode", "unshare"):
        print(f"  {'+' if shutil.which(tool) else '-'} {tool}")
    if ENV_FILE.is_file() and os.environ.get("MEVIN_DATA"):
        from .store import Store
        s = Store(Path(os.environ["MEVIN_DATA"])).settings()
        if not s.get("baseUrl"):
            print("  - модель: не настроена (mevin setup или мастер в панели)")
        else:
            models, err = check_model(s["baseUrl"], s.get("apiKey") or "")
            ok = not err and (not s.get("model") or "|" in s["model"] or s["model"] in models)
            print(f"  {'+' if ok else '-'} модель {s.get('model') or '(не выбрана)'} на {s['baseUrl']}: "
                  + (err or ("есть связь" if ok else "сервер не знает такой модели")))
    return 0


def cmd_vault(a) -> int:
    """Own vault key outside the data folder: a stolen data folder no longer opens the vault."""
    from .vault import rekey
    if not os.environ.get("MEVIN_DATA"):
        print("Нет MEVIN_DATA: сначала mevin setup")
        return 1
    kf = Path(a.key_file).expanduser().resolve()
    data = Path(os.environ["MEVIN_DATA"]).resolve()
    if kf.is_relative_to(data):
        print(f"Ключ должен лежать вне папки данных {data}")
        return 1
    def writable(f: Path) -> bool:
        if f == kf and f.exists():
            return os.access(f, os.R_OK)
        d = next((x for x in [f, *f.parents] if x.exists()), Path("/"))
        return os.access(d, os.W_OK)
    for f, what in ((kf, "ключ"), (ENV_FILE, "путь к ключу")):
        if not writable(f):
            print(f"Нет прав записи в {f} ({what}). Сейф не тронут. Выберите место с правами, например --key-file ~/.config/mevin/vault.key, "
                  "или задайте MEVIN_ENV_FILE")
            return 1
    n = rekey(data, kf)
    if os.geteuid() == 0:  # run as root for a service user: the key and the vault stay readable by the owner of the data folder
        st = data.stat()
        for p in (kf, data / "vault.enc"):
            os.chown(p, st.st_uid, st.st_gid)
    lines = [x for x in (ENV_FILE.read_text().splitlines() if ENV_FILE.is_file() else []) if not x.startswith(("MEVIN_VAULT_KEY_FILE=", "MEVIN_VAULT_KEY="))]
    ENV_FILE.write_text("\n".join(lines + [f"MEVIN_VAULT_KEY_FILE={kf}"]) + "\n")
    old = data / "vault.key"
    if old.exists():
        old.unlink()
    print(f"Сейф перешифрован своим ключом {kf} (записей: {n}), путь записан в {ENV_FILE}. Перезапустите Mevin.")
    return 0


def cmd_backup(a):
    import zipfile
    from . import backup
    try:
        if a.action == "create":
            from . import config
            n = backup.create(config.DATA, a.archive, a.workspace)
        else:
            if not a.target:
                raise ValueError("restore requires --target")
            n = backup.restore(a.archive, a.target)
        print(f"Backup: {n} files. Keep the archive private; restore the vault key separately.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as e:
        print(f"Backup failed: {e}")
        return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mevin", description="Mevin — свой ИИ-агент: веб-панель, телефон, ПК, MCP, навыки, боты.")
    ap.add_argument("--version", action="version", version=f"mevin {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve", help="запустить панель")
    p.add_argument("--host", default=os.environ.get("MEVIN_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("MEVIN_PORT", "8031")))
    p.add_argument("--api-port", type=int, default=int(os.environ.get("MEVIN_API_PORT", "8030")))
    p.add_argument("--role", choices=["all", "core", "ui"], default=None,
                   help="all — ядро и UI вместе (по умолчанию), core — только API/раннер, ui — только веб-UI")
    p.add_argument("--upstream", default="", help="адрес API ядра для --role ui, например http://core:8030")
    p.add_argument("--expose-api", action="store_true", help="слушать API тоже на --host (по умолчанию только 127.0.0.1)")
    p.add_argument("--data")
    p.add_argument("--log-level", default="info")
    p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("setup", help="первая настройка: пароль, адрес, папка данных")
    p.add_argument("--yes", action="store_true", help="без вопросов, значения по умолчанию")
    p.add_argument("--password", default="")
    p.add_argument("--port", type=int, default=8031)
    p.add_argument("--model-url", default=os.environ.get("MEVIN_MODEL_URL", ""), help="адрес API модели, например https://api.openai.com/v1")
    p.add_argument("--model-key", default=os.environ.get("MEVIN_MODEL_KEY", ""), help="API-ключ (или переменная MEVIN_MODEL_KEY)")
    p.add_argument("--model", default=os.environ.get("MEVIN_MODEL", ""), help="модель; пусто — первая из списка сервера")
    p.set_defaults(fn=cmd_setup)
    p = sub.add_parser("token", help="токены для внешних клиентов")
    p.add_argument("action", choices=["create", "list"])
    p.add_argument("--name", default="Клиент")
    p.set_defaults(fn=cmd_token)
    p = sub.add_parser("gigacode", help="подключить GigaCode CLI к Mevin по MCP")
    p.add_argument("action", choices=["connect"])
    p.add_argument("--url", help="адрес панели, по умолчанию MEVIN_PUBLIC_URL")
    p.add_argument("--token", help="готовый токен (иначе создаётся новый; на этой машине должны быть данные Mevin)")
    p.add_argument("--name", default="mevin", help="имя сервера в GigaCode")
    p.add_argument("--label", default="GigaCode CLI", help="имя токена в Mevin")
    p.add_argument("--scope", choices=["user", "project"], default="user")
    p.add_argument("--settings", help="путь к settings.json")
    p.add_argument("--print", action="store_true", help="только показать JSON")
    p.set_defaults(fn=cmd_gigacode)
    p = sub.add_parser("pc", help="агент ПК (то же, что mevin_pc.py)", add_help=False)
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_pc)
    p = sub.add_parser("vault", help="сейф: перешифровать своим ключом вне папки данных")
    p.add_argument("action", choices=["rekey"])
    p.add_argument("--key-file", required=True, help="файл ключа, например /etc/mevin/vault.key")
    p.set_defaults(fn=cmd_vault)
    p = sub.add_parser("backup", help="локальная резервная копия остановленного Mevin")
    p.add_argument("action", choices=["create", "restore"])
    p.add_argument("--archive", required=True)
    p.add_argument("--target", help="новая папка для restore")
    p.add_argument("--workspace", action="store_true", help="включить workspace (без symlinks)")
    p.add_argument("--offline", action="store_true", required=True, help="подтвердить остановку Mevin")
    p.set_defaults(fn=cmd_backup)
    p = sub.add_parser("doctor", help="что установлено")
    p.set_defaults(fn=cmd_doctor)
    a = ap.parse_args(argv)
    load_env()  # before anything imports mevin.config
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())

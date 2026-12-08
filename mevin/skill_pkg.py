"""Skill packages from a local ZIP or a git repository (a store), private ones with login and password from the vault.
Nothing from a package is executed: files are checked (paths, size, count, type) and stored as the skill's files."""
import asyncio
import hashlib
import io
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path

from .store import parse_skill, slug

MAX_ZIP = 20_000_000
MAX_UNPACKED = 50_000_000
MAX_ENTRIES = 3000
MAX_FILE = 2_000_000
MAX_SKILL = 10_000_000
MAX_SKILL_FILES = 300
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
ALLOWED = {"md", "txt", "json", "yaml", "yml", "toml", "ini", "cfg", "csv", "tsv", "xml", "html", "css", "py", "js", "mjs", "ts", "sh", "ps1",
           "rb", "go", "rs", "java", "kt", "sql", "r", "lua", "png", "jpg", "jpeg", "gif", "svg", "webp", "pdf", "docx", "xlsx", "pptx", "ttf", "otf", "woff2"}


class PackageError(Exception):
    pass


def _safe(name: str) -> str | None:
    """A relative path inside the package, or None for anything that could leave it."""
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    return None if any(p == ".." for p in parts) else "/".join(parts)


def unzip(data: bytes, dest: Path):
    if len(data) > MAX_ZIP:
        raise PackageError(f"ZIP больше {MAX_ZIP // 1_000_000} МБ")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PackageError("Это не ZIP-архив")
    infos = z.infolist()
    if len(infos) > MAX_ENTRIES:
        raise PackageError(f"В архиве больше {MAX_ENTRIES} файлов")
    total = 0
    for i in infos:
        rel = _safe(i.filename)
        if rel is None:
            raise PackageError(f"Недопустимый путь в архиве: {i.filename}")
        if stat.S_ISLNK(i.external_attr >> 16):
            raise PackageError(f"Символьные ссылки в архиве запрещены: {i.filename}")
        if i.is_dir() or not rel:
            continue
        total += i.file_size
        if total > MAX_UNPACKED:
            raise PackageError(f"Распакованный архив больше {MAX_UNPACKED // 1_000_000} МБ")
        if i.file_size > MAX_FILE:
            continue  # too big for a skill file: left out, reported by scan()
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src:
            body = src.read(MAX_FILE + 1)
        if len(body) > MAX_FILE:
            raise PackageError(f"Размер файла не совпадает с заявленным: {i.filename}")
        out.write_bytes(body)


def scan(root: Path) -> list:
    """Skills in a folder: every directory with SKILL.md, with its files. [{"dir", "name", "description", "version", "files", "skipped"}]."""
    found = []
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if x not in SKIP and not (Path(d) / x).is_symlink())
        if "SKILL.md" in files and not (Path(d) / "SKILL.md").is_symlink():
            found.append(Path(d))
    out = []
    for d in found:
        inner = [x for x in found if x != d and d in x.parents]
        files, skipped, size = {}, [], 0
        for f in sorted(d.rglob("*")):
            rel = f.relative_to(d).as_posix()
            if any(p in SKIP for p in rel.split("/")) or any(x == f.parent or x in f.parents for x in inner):
                continue
            if f.is_symlink():
                skipped.append(f"{rel}: ссылка")
                continue
            if not f.is_file():
                continue
            ext = rel.rsplit(".", 1)[-1].lower() if "." in rel.rsplit("/", 1)[-1] else ""
            sz = f.stat().st_size
            if rel != "SKILL.md" and ext not in ALLOWED:
                skipped.append(f"{rel}: тип .{ext or '—'} не разрешён")
            elif sz > MAX_FILE:
                skipped.append(f"{rel}: больше {MAX_FILE // 1_000_000} МБ")
            elif len(files) >= MAX_SKILL_FILES or size + sz > MAX_SKILL:
                skipped.append(f"{rel}: превышен размер навыка")
            else:
                files[rel], size = f.read_bytes(), size + sz
        try:
            md = files["SKILL.md"].decode("utf-8")
        except UnicodeDecodeError:
            continue  # the agent reads SKILL.md as UTF-8 text
        s = parse_skill(md, d.name if d != root else "skill")
        man = manifest(files)
        out.append({"dir": slug(s["name"]), "name": s["name"], "description": s.get("description") or "", "version": man["version"],
                    "tools": man["tools"], "permissions": man["permissions"], "scripts": has_scripts(files),
                    "path": d.relative_to(root).as_posix() if d != root else "", "files": files, "skipped": skipped})
    dup = {d for d in (x["dir"] for x in out) if sum(y["dir"] == d for y in out) > 1}
    gen = [s for s in out if s["dir"] in dup]
    for s in gen:  # same-named skills: id from the folder path, so it doesn't depend on what else the package holds
        s["dir"] = slug(s["name"])[:52] + "-" + hashlib.sha1(s["path"].encode()).hexdigest()[:8]
    for s in gen:
        if sum(x["dir"] == s["dir"] for x in out) > 1:  # a generated id equal to another skill's name
            s["dir"] = slug(s["name"])[:40] + "-" + hashlib.sha1(s["path"].encode()).hexdigest()[:20]
    if len({x["dir"] for x in out}) < len(out):
        raise PackageError("В пакете навыки с совпадающими id, переименуйте их")
    return out


def manifest(files: dict) -> dict:
    """manifest.yaml/.yml/.json of a skill: {"version", "tools", "permissions", "requires"}; unknown keys are kept."""
    for mf in ("manifest.yaml", "manifest.yml", "manifest.json"):
        raw = files.get(mf)
        if raw is None:
            continue
        text = (raw if isinstance(raw, bytes) else str(raw).encode()).decode("utf-8", "replace")
        m = None
        try:
            import json
            m = json.loads(text) if mf.endswith(".json") else None
            if m is None:
                import yaml
                m = yaml.safe_load(text)
        except Exception:
            m = None
        if not isinstance(m, dict):  # no PyYAML or a broken file: plain "key: value" and "key: [a, b]" lines
            m, key = {}, None
            for line in text.splitlines():
                if (kv := re.match(r"^([A-Za-z_][\w-]*)[ \t]*:[ \t]*(.*?)[ \t]*$", line)):
                    key, v = kv[1], kv[2].strip("\"'")
                    m[key] = [x.strip(" \"'") for x in v.strip("[]").split(",") if x.strip()] if v.startswith("[") or not v else v
                elif key and (it := re.match(r"^[ \t]+-[ \t]*(.+?)[ \t]*$", line)) and isinstance(m.get(key), list):
                    m[key].append(it[1].strip("\"'"))
        out = {k: v for k, v in m.items() if isinstance(k, str)}
        out["version"] = str(out.get("version") or "")
        for k in ("tools", "permissions", "requires"):
            v = out.get(k)
            out[k] = [str(x) for x in v] if isinstance(v, list) else [str(v)] if v else []
        return out
    return {"version": "", "tools": [], "permissions": [], "requires": []}


def has_scripts(files: dict) -> bool:
    return any(r.rsplit(".", 1)[-1].lower() in ("py", "sh", "js", "ts", "rb", "pl", "ps1", "bat") for r in files)


def pack(store, dirs: list) -> bytes:
    """ZIP of installed skills, one folder per skill: imports back through /api/skills/import/zip."""
    import base64
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in dirs:
            for rel, data in sorted(store.skill_files(d).items()):
                z.writestr(f"{d}/{rel}", base64.b64decode(data))
    return buf.getvalue()


def public(skills: list) -> list:
    return [{k: v for k, v in s.items() if k != "files"} | {"fileCount": len(s["files"])} for s in skills]


def check_url(url: str) -> str:
    u = (url or "").strip()
    if not re.match(r"^https://[^/\s@]+/\S+$", u):
        raise PackageError("Нужен адрес https://хост/путь к git-репозиторию (без логина и пароля в адресе: они берутся из сейфа)")
    return u


async def clone(url: str, ref: str, dest: Path, user: str = "", password: str = "", timeout: int = 180) -> str:
    """Shallow clone over HTTPS, returns the commit SHA. Credentials go through GIT_ASKPASS from the environment: not in the URL, argv or git config."""
    url = check_url(url)
    if ref and (not re.fullmatch(r"[\w./+-]{1,200}", ref) or ref.startswith("-")):
        raise PackageError("Недопустимое имя ветки или тега")
    with tempfile.TemporaryDirectory() as t:
        ask = Path(t) / "askpass.sh"
        ask.write_text('#!/bin/sh\ncase "$1" in\n  Username*) printf "%s" "$MEVIN_GIT_USER";;\n  *) printf "%s" "$MEVIN_GIT_PASS";;\nesac\n')
        ask.chmod(0o700)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": t, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": str(ask),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "MEVIN_GIT_USER": user, "MEVIN_GIT_PASS": password,
               "GIT_LFS_SKIP_SMUDGE": "1"}
        cmd = ["git", "-c", "credential.helper=", "-c", "core.symlinks=false", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
               "-c", "protocol.https.allow=always", "-c", "http.followRedirects=false", "clone", "--depth", "1", "--no-tags", "--single-branch",
               "--no-recurse-submodules", *(["--branch", ref] if ref else []), "--", url, str(dest)]
        p = await asyncio.create_subprocess_exec(*cmd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), timeout)
        except asyncio.TimeoutError:
            p.kill()
            raise PackageError(f"git clone не уложился в {timeout} с")
        sha = b""
        if p.returncode == 0:
            r = await asyncio.create_subprocess_exec("git", "-C", str(dest), "-c", "core.hooksPath=/dev/null", "rev-parse", "HEAD", env=env,
                                                     stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            sha = (await r.communicate())[0].strip()
    if p.returncode != 0:
        msg = out.decode(errors="replace")
        for s in (password, user):
            if s:
                msg = msg.replace(s, "•••")
        if re.search(r"Authentication failed|could not read Username|403|401", msg):
            raise PackageError("Репозиторий не пустил: проверьте логин и пароль (токен) в записи сейфа")
        raise PackageError("git clone: " + msg.strip()[-600:])
    total = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file() and ".git" not in f.relative_to(dest).parts)
    if total > MAX_UNPACKED:
        raise PackageError(f"Репозиторий больше {MAX_UNPACKED // 1_000_000} МБ")
    return sha.decode()


def install(store, skills: list, only=None, enabled: bool = True) -> list:
    """Selected skills (by dir); an update keeps an installed skill's on/off state. Returns (installed, selected names not in the package)."""
    have = {s["dir"]: s["enabled"] for s in store.skills()}
    out = []
    for s in skills:
        if only and s["dir"] not in only:
            continue
        d = store.put_skill(s["dir"], s["files"], have.get(s["dir"], enabled))
        out.append({"dir": d, "name": s["name"], "version": s["version"], "updated": d in have, "skipped": s["skipped"]})
    return out, [x for x in only or [] if x not in {s["dir"] for s in skills}]

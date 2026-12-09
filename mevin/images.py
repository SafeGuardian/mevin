"""Images for the agent: view_image reads a picture from the workspace, a phone folder, the VM, the server, a PC or a URL.
The picture goes to the model as image input when it sees images, otherwise the settings' visionModel describes it."""
import base64
import secrets
import time
from pathlib import Path

import httpx

from .store import safe_rel

MAX_BYTES = 10 << 20
KEEP_SHOWN = 2  # recent image messages sent as image input; older ones only by their description
MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))
MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
PC_PREFIX = "MEVIN-B64:"


def kind(data: bytes) -> str | None:
    for sig, ext in MAGIC:
        if data.startswith(sig):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def mime(name: str) -> str:
    return MIME.get(Path(name).suffix.lstrip(".").lower(), "image/jpeg")


def save(root, data: bytes, prefix: str = "img") -> str:
    """Stores a picture in <data>/images and returns its name; raises ValueError for a non-image or a too big file."""
    if len(data) > MAX_BYTES:
        raise ValueError(f"Изображение больше {MAX_BYTES >> 20} МБ")
    ext = kind(data)
    if not ext:
        raise ValueError("Это не изображение (поддерживаются PNG, JPEG, GIF, WebP)")
    d = Path(root) / "images"
    d.mkdir(parents=True, exist_ok=True)
    name = f"{prefix}-{int(time.time() * 1000)}-{secrets.token_hex(3)}.{ext}"
    (d / name).write_bytes(data)
    return name


def data_url(root, name: str) -> str | None:
    f = Path(root) / "images" / Path(name).name
    return f"data:{mime(f.name)};base64," + base64.b64encode(f.read_bytes()).decode() if f.is_file() else None


async def describe(s: dict, root, names: list, question: str = "") -> str:
    """Text description of pictures by the settings' visionModel, for a chat model that does not see images."""
    from . import llm
    vm = (s.get("visionModel") or "").strip()
    if not vm:
        return ""
    parts = [{"type": "text", "text": (question.strip() + "\n\n" if question.strip() else "") +
              "Опиши изображение подробно для ассистента, который его не видит: что на нём, весь видимый текст дословно, "
              "числа, интерфейс и ошибки, если есть."}]
    parts += [{"type": "image_url", "image_url": {"url": u}} for u in (data_url(root, n) for n in names) if u]
    if len(parts) == 1:
        return ""
    r = await llm.chat(llm.resolve(s, vm), [{"role": "user", "content": parts}], [])
    return (r.get("content") or "").strip()


def _within(p: Path, base: Path) -> Path:
    r = p.resolve()
    if not r.is_relative_to(base.resolve()):
        raise ValueError("Путь ведёт за пределы разрешённой папки")
    return r


def local_path(store, path: str, machine: str = "") -> Path:
    """Where a picture lies on this server: workspace/… or a phone folder (relative), /workspace/…, the VM's files or (if allowed) the server's."""
    from .policy import strict
    from .tools import WS, host_shell_ok
    from .vm import vm_ready, vm_root
    p = (path or "").strip()
    if not p:
        raise ValueError("Укажи path")
    if machine not in ("", "vm", "server"):
        raise ValueError(f"Неизвестная машина {machine}")
    jailed = getattr(store, "_store", None) is not None  # a sub-agent in a worktree sees only its folder
    if p == "/workspace" or p.startswith("/workspace/"):
        return _within(store.workspace / p[len("/workspace"):].lstrip("/"), store.workspace)
    if jailed and (p.startswith("/") or machine):
        raise ValueError("Субагенту в worktree доступны только файлы его папки workspace")
    if not p.startswith("/") and machine != "vm":
        rel = safe_rel(p)
        folder, _, rest = rel.partition("/")
        if folder != WS and folder in store.folders():
            base = store.folder_dir(folder)
        else:
            base, rest = store.workspace, (rest if folder == WS else rel)
        return _within(base / rest, base)
    if machine == "server" or not vm_ready(store):
        if strict(store) or not host_shell_ok(store):
            raise ValueError("Файлы сервера вне workspace на этом уровне безопасности недоступны. Скопируй картинку в workspace или смотри файлы в VM.")
        return Path(p).expanduser()
    root = vm_root(store)
    return _within(root / p.lstrip("/"), root)


async def fetch(store, a: dict, remote=None) -> tuple[bytes, str]:
    """(bytes, where) of the picture the view_image call points to."""
    url, path, machine = (a.get("url") or "").strip(), (a.get("path") or "").strip(), (a.get("machine") or "").strip()
    if url:
        if not url.startswith(("http://", "https://")):
            raise ValueError("url должен начинаться с http:// или https://")
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 Mevin"}) as c:
            async with c.stream("GET", url) as r:
                r.raise_for_status()
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        raise ValueError(f"Изображение больше {MAX_BYTES >> 20} МБ")
        return bytes(buf), url
    if machine and machine not in ("vm", "server"):
        if remote is None:
            raise ValueError("Компьютеры недоступны в этом чате")
        out = await remote.run(machine, "", "", 120, kind="file", path=path)
        if not out.startswith(PC_PREFIX):
            raise ValueError(out.rsplit("\n[код выхода", 1)[0].strip() or
                             "ПК-агент не умеет передавать файлы: обновите его (Настройки → «Подключить компьютер»)")
        return base64.b64decode(out[len(PC_PREFIX):].split("\n", 1)[0]), f"{machine}:{path}"
    f = local_path(store, path, machine)
    if not f.is_file():
        raise ValueError(f"Нет файла {path}")
    if f.stat().st_size > MAX_BYTES:
        raise ValueError(f"Изображение больше {MAX_BYTES >> 20} МБ")
    return f.read_bytes(), path


def image_tools(store, remote=None) -> list:
    from .tools import P, make_tool

    async def view_image(a):
        try:
            data, where = await fetch(store, a, remote)
            name = save(store.root, data, "view")
        except (ValueError, OSError, httpx.HTTPError) as e:
            return f"Ошибка: {e}"
        q = (a.get("question") or "").strip()
        return f"Изображение {where} ({len(data) // 1024} КБ)" + (f"\nВопрос: {q}" if q else "") + f"\n[[image:{name}]]"

    return [make_tool(
        "view_image",
        "Посмотреть картинку (PNG, JPEG, GIF, WebP до 10 МБ): скриншот, фото, схему. Источник: path в workspace/ или папке телефона; "
        "абсолютный путь в своей VM (/workspace/… — общая папка); machine=имя ПК из pc_list — файл на компьютере пользователя; "
        "machine=server — файл сервера (если разрешено); или url. Картинка будет показана тебе в следующем сообщении.",
        {"path": P("string", "Путь к файлу"), "machine": P("string", "Пусто/vm — своя машина, server — сервер, или имя ПК"),
         "url": P("string", "Адрес картинки вместо path"), "question": P("string", "Что нужно найти на картинке (необязательно)")},
        [], view_image)]

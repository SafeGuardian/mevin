"""Mevin itself as an MCP server (streamable HTTP, JSON responses) at /mcp, so external agents such as GigaCode CLI
can hand tasks to Mevin and read the results. Auth: a device token (Authorization: Bearer mad_...)."""
import asyncio

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import config
from .public_mcp import _int, _obj, _rpc

LAST = 4000


def _last_answer(c: dict) -> str:
    for m in reversed(c.get("messages") or []):
        if m.get("role") == "assistant" and isinstance(m.get("content"), str) and m["content"].strip() and not m.get("toolName"):
            return m["content"].strip()
    return ""


def make_tools(store, runner) -> dict:
    def link(cid):
        return f"{config.PUBLIC_URL}/#/chat/{cid}"

    async def wait(cid: str, secs: int) -> str:
        for _ in range(secs * 2):
            if cid not in runner.running():
                break
            await asyncio.sleep(0.5)
        c = store.chat(cid) or {}
        st = runner.status(c, runner.running())
        ans = _last_answer(c)
        head = f"chat_id: {cid}\nстатус: {st}\nссылка: {link(cid)}"
        if cid in runner.running():
            return head + "\nАгент ещё работает: проверьте позже через mevin_chat."
        return head + "\n\n" + (ans[-LAST:] or "(агент не дал текстового ответа)")

    async def run(a):
        task = (a.get("task") or "").strip()
        if not task:
            raise ValueError("Нужен task")
        c = store.create_chat()
        patch = {k: a[k] for k in ("title", "model", "agentId") if a.get(k)}
        if patch:
            runner.update(c["id"], lambda x: x.update(patch))
        if not runner.send(c["id"], task):
            raise ValueError("Не удалось запустить агента")
        return await wait(c["id"], _int(a.get("wait_seconds"), 120, 0, 900))

    async def send(a):
        cid = a.get("chat_id") or ""
        if not store.chat(cid):
            raise ValueError("Нет такого чата")
        if not runner.send(cid, (a.get("text") or "").strip() or "Продолжай"):
            raise ValueError("Агент уже работает в этом чате")
        return await wait(cid, _int(a.get("wait_seconds"), 120, 0, 900))

    async def chat(a):
        cid = a.get("chat_id") or ""
        c = store.chat(cid)
        if not c:
            raise ValueError("Нет такого чата")
        n = _int(a.get("last"), 10, 1, 50)
        lines = [f"{c.get('title') or ''} — {runner.status(c, runner.running())}"]
        for m in (c.get("messages") or [])[-n:]:
            t = m.get("content") if isinstance(m.get("content"), str) else ""
            who = m.get("toolName") or m.get("role")
            lines.append(f"[{who}] {(t or m.get('toolArgs') or '').strip()[:1500]}")
        return "\n\n".join(lines)

    async def chats(a):
        run_ = runner.running()
        out = [f"{c['id']}  {runner.status(c, run_)}  {c.get('title') or ''}" for c in store.chats()[:_int(a.get("limit"), 20, 1, 100)] if not c.get("parentId")]
        return "\n".join(out) or "Чатов нет"

    async def stop(a):
        runner.stop(a.get("chat_id") or "")
        return "Остановлен"

    wait_p = {"type": "integer", "description": "Сколько секунд ждать ответа (0 — не ждать, по умолчанию 120)"}
    return {
        "mevin_run": ("Поручить задачу агенту Mevin в новом чате. Mevin выполнит её своими инструментами (сервер, ПК, браузер, MCP, память, навыки) и вернёт итог.",
                      _obj({"task": {"type": "string", "description": "Что сделать"}, "title": {"type": "string"},
                            "model": {"type": "string", "description": "Модель Mevin, например provider|model"}, "wait_seconds": wait_p}, ["task"]), run),
        "mevin_send": ("Написать в существующий чат Mevin (продолжить задачу или ответить агенту).",
                       _obj({"chat_id": {"type": "string"}, "text": {"type": "string"}, "wait_seconds": wait_p}, ["chat_id", "text"]), send),
        "mevin_chat": ("Последние сообщения и статус чата Mevin.", _obj({"chat_id": {"type": "string"}, "last": {"type": "integer"}}, ["chat_id"]), chat),
        "mevin_chats": ("Список последних чатов Mevin со статусами.", _obj({"limit": {"type": "integer"}}), chats),
        "mevin_stop": ("Остановить агента в чате Mevin.", _obj({"chat_id": {"type": "string"}}, ["chat_id"]), stop),
    }


async def endpoint(request: Request, store, runner):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
    tools = make_tools(store, runner)
    if isinstance(body, list):
        res = [r for r in [await _rpc("mevin", tools, b) for b in body] if r]
        return JSONResponse(res) if res else Response(status_code=202)
    r = await _rpc("mevin", tools, body)
    return JSONResponse(r) if r else Response(status_code=202)

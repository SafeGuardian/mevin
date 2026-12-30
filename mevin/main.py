import asyncio
import hashlib
import hmac
import io
import json
import logging
import os
import re
import uuid
import secrets
import tarfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import config, llm
from . import smart
from .agent import Runner, context_budget
from .public_mcp import router as public_mcp
from .scheduler import Scheduler
from . import bots, socials
from . import remote as remote_mod
from . import images as images_mod
from .store import Store, new_id, now_ms, safe_rel
from .tools import maximum, strict

logging.basicConfig(level=logging.INFO)
store: Store = None  # type: ignore
runner: Runner = None  # type: ignore
sched: Scheduler = None  # type: ignore
STATIC = Path(__file__).parent / "static"


def init(root=None):
    global store, runner, sched
    store = Store(root)
    runner = Runner(store)
    sched = Scheduler(store, runner)
    runner.sched = sched
    bots.init_db(store)
    remote_mod.init_db(store)


@asynccontextmanager
async def lifespan(app):
    if store is None:
        init()
    t = asyncio.create_task(sched.loop())
    w = asyncio.create_task(runner.waker())
    from .telegram import Telegram
    tg = asyncio.create_task(Telegram(store, runner).loop())
    from .socials import Hub
    runner.socials = Hub(store, runner)
    so = asyncio.create_task(runner.socials.loop())
    runner.infra.notify = _infra_notify
    inf = asyncio.create_task(runner.infra.loop())
    import os
    import signal
    (store.root / "drained").unlink(missing_ok=True)
    if hasattr(signal, "SIGUSR1"):  # not on Windows
        try:
            asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, runner.drain)
            (store.root / "drain.pid").write_text(str(os.getpid()), "utf-8")  # the deploy script drains only a process that can
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    from .ops_workflow import recover as recover_workflows
    recover_workflows(runner.engines)
    resumed = runner.resume()
    if resumed:
        logging.info("resumed chats after restart: %s", resumed)
    yield
    runner.shutting_down = True
    try:
        await runner.browser.close()
    except Exception:
        pass
    t.cancel()
    w.cancel()
    tg.cancel()
    so.cancel()
    inf.cancel()
    runner.socials.stop()
    runner.shells.close()
    runner.engines.close()


app = FastAPI(title="Mirage Agent Server", lifespan=lifespan)
app.include_router(public_mcp)



# ---- auth: admin cookie (web) or device bearer token (phone) ----
def _sign(v: str) -> str:
    return v + "." + hmac.new(config.SECRET.encode(), v.encode(), hashlib.sha256).hexdigest()


def _hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def auth(request: Request) -> str:
    h = request.headers.get("authorization", "")
    if h.startswith("Bearer "):
        r = store.db.execute("SELECT id FROM devices WHERE token_hash=?", (_hash(h[7:].strip()),)).fetchone()
        if r:
            if runner.engines.on("permissions"):
                raise HTTPException(403, "Profile permissions require the web panel; device tokens are not scoped identities")
            store.db.execute("UPDATE devices SET last_seen=? WHERE id=?", (now_ms(), r[0]))
            return r[0]
    c = request.cookies.get("mirage_session", "")
    v, _, _ = c.rpartition(".")
    if v and hmac.compare_digest(_sign(v), c) and int(v.split(":")[1]) > time.time():
        return "admin"
    raise HTTPException(401, "Нужен вход")


def protected_control_plane():
    return maximum(store) or any(runner.engines.on(m) for m in ("permissions","data_policy","providers","workflows"))


def panel_only(who: str, what: str):
    """Sensitive configuration is panel-only when a security/automation engine relies on it."""
    if who != "admin" and protected_control_plane():
        raise HTTPException(403, f"Максимальный уровень безопасности: {what} — только в веб-панели")


SENSITIVE_SETTINGS = ("baseUrl", "apiKey", "fallbackBaseUrl", "fallbackApiKey", "providers", "agents", "proxy",
                      "model", "fallbackModel", "plannerModel", "fastModel", "escalateModel", "ultraModel", "visionModel",
                      "thinkBudgetParam", "infraHosts", "infraMap", "infraMaps", "infraLocal")


def admin(who: str = Depends(auth)) -> str:
    if who != "admin":
        raise HTTPException(403, "Только из веб-панели")
    return who


from .ops_api import router_for, ingress_for
app.include_router(router_for(lambda: (runner.engines, sched), admin))
app.include_router(ingress_for(lambda: (runner.engines, sched)))


@app.post("/mcp")
async def mevin_mcp(request: Request, _: str = Depends(auth)):
    from .agent_mcp import endpoint
    return await endpoint(request, store, runner)


@app.post("/api/tokens")
def token_create(body: dict = Body(...), _: str = Depends(admin)):
    """A device token for an external client (GigaCode CLI, scripts): shown once."""
    tok = "mad_" + secrets.token_urlsafe(32)
    did = new_id()
    store.db.execute("INSERT INTO devices VALUES(?,?,?,?,?)", (did, (body.get("name") or "Клиент")[:60], _hash(tok), now_ms(), now_ms()))
    return {"token": tok, "deviceId": did, "server": config.PUBLIC_URL}


@app.post("/api/login")
def login(response: Response, body: dict = Body(...)):
    if not config.ADMIN_PASSWORD or not hmac.compare_digest(body.get("password", ""), config.ADMIN_PASSWORD):
        time.sleep(1)
        raise HTTPException(401, "Неверный пароль")
    response.set_cookie("mirage_session", _sign(f"admin:{int(time.time()) + 30 * 86400}"), max_age=30 * 86400, httponly=True, samesite="lax", secure=config.PUBLIC_URL.startswith("https"))
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("mirage_session")
    return {"ok": True}


@app.get("/api/me")
def me(who: str = Depends(auth)):
    return {"who": who, "server": config.PUBLIC_URL, "running": runner.running(), "classic": config.CLASSIC_URL}


# ---- QR pairing ----
@app.post("/api/pair")
def pair_start(_: str = Depends(admin)):
    code = secrets.token_urlsafe(12)
    store.db.execute("DELETE FROM pair_codes WHERE expires_at<?", (now_ms(),))
    store.db.execute("INSERT INTO pair_codes VALUES(?,?)", (code, now_ms() + 10 * 60_000))
    uri = f"mirage://pair?server={config.PUBLIC_URL}&code={code}"
    svg = ""
    try:
        import segno
        buf = io.BytesIO()
        segno.make(uri, error="m").save(buf, kind="svg", scale=6, border=2, xmldecl=False, omitsize=True, dark="#1a1033", light="#ffffff")
        svg = buf.getvalue().decode()
    except ImportError:
        pass  # without mevin[qr] the panel shows the code and the link instead of a QR picture
    return {"code": code, "uri": uri, "svg": svg, "expiresAt": now_ms() + 10 * 60_000}


@app.post("/api/pair/claim")
def pair_claim(body: dict = Body(...)):
    code = body.get("code", "")
    r = store.db.execute("SELECT * FROM pair_codes WHERE code=? AND expires_at>?", (code, now_ms())).fetchone()
    if not r:
        raise HTTPException(400, "Код недействителен или истёк — покажите новый QR")
    store.db.execute("DELETE FROM pair_codes WHERE code=?", (code,))
    tok = "mad_" + secrets.token_urlsafe(32)
    did = new_id()
    store.db.execute("INSERT INTO devices VALUES(?,?,?,?,?)", (did, (body.get("name") or "Телефон")[:60], _hash(tok), now_ms(), now_ms()))
    return {"token": tok, "deviceId": did, "server": config.PUBLIC_URL}


@app.get("/api/devices")
def devices(_: str = Depends(admin)):
    return [dict(id=r["id"], name=r["name"], createdAt=r["created_at"], lastSeen=r["last_seen"]) for r in store.db.execute("SELECT * FROM devices ORDER BY created_at")]


@app.delete("/api/devices/{did}")
def device_delete(did: str, _: str = Depends(admin)):
    store.db.execute("DELETE FROM devices WHERE id=?", (did,))
    return {"ok": True}


# ---- sync (phone <-> server), last-writer-wins by client updatedAt, cursor = server rev ----

def _keep_server_settings(cur: dict, pushed: dict) -> dict:
    """A device must not wipe connections it never received: an empty value never replaces
    a filled one, and providers/bots are merged by id (the device's copy wins per id).
    Deleting a provider or a bot is done in the panel."""
    out = dict(pushed)
    for k, v in pushed.items():
        if v in ("", None, [], {}) and cur.get(k) not in ("", None, [], {}):
            out.pop(k)
    for k in ("providers", "agents"):
        if isinstance(pushed.get(k), list) and cur.get(k):
            mine = {x.get("id"): x for x in pushed[k] if isinstance(x, dict)}
            out[k] = [{**x, **mine.pop(x.get("id"), {})} for x in cur[k] if isinstance(x, dict)] + list(mine.values())
    return out


@app.post("/api/sync")
def sync(body: dict = Body(...), who: str = Depends(auth)):
    locked = who != "admin" and protected_control_plane()
    since = int(body.get("since", 0))
    pushed = set()
    for c in body.get("chats", []):
        if c["id"] in runner.running():
            continue
        if store.newer("chat", c["id"], c.get("updatedAt", 0)):
            store.save_chat(c)
            pushed.add(("chat", c["id"]))
    for d in body.get("deletedChats", []):
        if not re.fullmatch(r"[\w-]{1,64}", str(d.get("id", ""))):
            continue
        if store.newer("chat", d["id"], d.get("at", now_ms())):
            store.delete_chat(d["id"], d.get("at"))
            pushed.add(("chat", d["id"]))
    for k in body.get("knowledge", []):
        if store.newer("kb", k["name"], k.get("updatedAt", 0)):
            if k.get("deleted"):
                store.delete_kb(k["name"], k.get("updatedAt"))
            else:
                store.write_kb(k["name"], k.get("content", ""), k.get("description"), k.get("inPrompt"), k.get("updatedAt"))
            pushed.add(("kb", k["name"]))
    for s in body.get("skills", []):
        if store.newer("skill", s["dir"], s.get("updatedAt", 0)):
            if s.get("deleted"):
                store.delete_skill(s["dir"], s.get("updatedAt"))
            else:
                store.put_skill(s["dir"], s.get("files", {}), s.get("enabled", True), s.get("updatedAt"))
            pushed.add(("skill", s["dir"]))
    if body.get("settings") and store.newer("settings", "settings", body["settings"].get("updatedAt", 0)):
        with store.lock:  # a panel save between the read and the write must not be undone
            cur = store.settings()
            kept = _keep_server_settings(cur, body["settings"]["value"])
            if locked:
                kept = {**{k: v for k, v in kept.items() if k not in SENSITIVE_SETTINGS}, **{k: cur[k] for k in SENSITIVE_SETTINGS if k in cur}}
            store.save_settings(kept, body["settings"]["updatedAt"])
        if kept == body["settings"]["value"]:  # otherwise the device gets the merged copy back
            pushed.add(("settings", "settings"))
    if body.get("mcp") and not locked and store.newer("mcp", "mcp", body["mcp"].get("updatedAt", 0)):
        store.save_mcp(body["mcp"]["value"], body["mcp"]["updatedAt"]); pushed.add(("mcp", "mcp"))
    out = {"chats": [], "deletedChats": [], "knowledge": [], "skills": [], "settings": None, "mcp": None}
    skills_by = None
    # Phones ask for pages ("maxBytes"): the first sync of a big server would not fit in their memory in one reply.
    budget, size, page_rev = int(body.get("maxBytes") or 0), 0, None
    # A newly paired phone first takes only chats ("kinds"), then everything else without those chats again.
    kinds, skip_chats = set(body.get("kinds") or []), int(body.get("skipChatsUpTo") or 0)
    with store.lock:  # the cursor must not pass a revision that is not in this reply
        top, rows = int(store.meta("rev") or 0), store.changed(since)
    for row in rows:
        if row["rev"] > top:
            break
        key = (row["kind"], row["key"])
        if key in pushed or (kinds and row["kind"] not in kinds) or (row["kind"] == "chat" and row["rev"] <= skip_chats):
            continue
        if budget and size >= budget:
            out["more"] = True
            break
        page_rev = row["rev"]
        n = sum(len(out[k]) for k in ("chats", "deletedChats", "knowledge", "skills"))
        if row["kind"] == "chat":
            c = store.chat(row["key"])
            if row["deleted"] or c is None:
                out["deletedChats"].append({"id": row["key"], "at": row["updated_at"]})
            else:
                out["chats"].append(c)
        elif row["kind"] == "kb":
            out["knowledge"].append({"name": row["key"], "deleted": True, "updatedAt": row["updated_at"]} if row["deleted"] else {**store.kb_payload(row["key"]), "updatedAt": row["updated_at"]})
        elif row["kind"] == "skill":
            if skills_by is None:
                skills_by = {x["dir"]: x for x in store.skills()}
            sk = skills_by.get(row["key"])
            out["skills"].append({"dir": row["key"], "deleted": True, "updatedAt": row["updated_at"]} if row["deleted"] or not sk else
                                 {"dir": row["key"], "files": store.skill_files(row["key"]), "enabled": sk["enabled"], "updatedAt": row["updated_at"]})
        elif row["kind"] == "settings":
            out["settings"] = {"value": {k: v for k, v in store.settings().items() if k not in ("optionalEngines", "skillGitRepos") and not (locked and k in SENSITIVE_SETTINGS)}, "updatedAt": row["updated_at"]}
        elif row["kind"] == "mcp" and not locked:
            out["mcp"] = {"value": store.mcp(), "updatedAt": row["updated_at"]}
        if budget:
            added = [x for k in ("chats", "deletedChats", "knowledge", "skills") for x in out[k]][n:]
            size += sum(len(json.dumps(x, ensure_ascii=False)) for x in added) + (len(json.dumps(out[row["kind"]])) if row["kind"] in ("settings", "mcp") else 0)
    out["rev"] = page_rev if out.get("more") else top
    out["events"] = store.events(int(body.get("eventsAfter", 0)))
    out["running"] = runner.running()
    out["folders"] = store.folders()
    return out


# ---- chats (web UI, and phone "run on server") ----
@app.get("/api/chats")
def chats(_: str = Depends(auth)):
    run, waits = runner.running(), runner._waits()
    return [{"id": c["id"], "title": c.get("title"), "parentId": c.get("parentId"), "status": runner.status(c, run, waits), "agentId": c.get("agentId"), "social": c.get("social") or "", "members": c.get("members") or [], "avatar": c.get("avatar") or "",
             "updatedAt": c.get("updatedAt"), "count": len(c.get("messages", [])), **_last(c)} for c in store.chats()]


def _last(c: dict) -> dict:
    ms = c.get("messages") or []
    typing = next((m.get("author") for m in reversed(ms[-3:]) if m.get("role") == "assistant" and m.get("streaming")), None)
    for m in reversed(ms):
        if m.get("role") in ("user", "assistant") and ((m.get("content") or "").strip() or m.get("images")):
            return {"last": {"role": m["role"], "content": (m.get("content") or "")[:160], "author": m.get("author"), "createdAt": m.get("createdAt")}, "typing": typing}
    return {"last": None, "typing": typing}


@app.post("/api/chats")
async def chat_create(req: Request, _: str = Depends(auth)):
    try:
        body = await req.json()
    except Exception:
        body = {}
    c = store.create_chat()
    body = body if isinstance(body, dict) else {}
    patch = {k: body[k] for k in ("agentId", "members", "title", "avatar", "model") if body.get(k)}
    if patch:
        c = runner.update(c["id"], lambda x: x.update(patch)) or c
    return c


@app.get("/api/vault")
def vault_list(who: str = Depends(auth)):
    if who != "admin" and strict(store):
        raise HTTPException(403, "Усиленный уровень безопасности: сейф виден только в веб-панели")
    try:
        return runner.vault.list()
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/vault/audit")
def vault_audit(n: int = 200, _: str = Depends(admin)):
    return runner.vault.audit_log(min(max(n, 1), 2000))


@app.put("/api/settings/security")
def security(body: dict = Body(...), _: str = Depends(admin)):
    """Only from the web panel: a phone, a PC token or the agent itself cannot lower the security level."""
    level = body.get("level", store.settings().get("securityLevel") or "standard")
    if level not in ("standard", "strict", "maximum"):
        raise HTTPException(400, "level: standard, strict или maximum")
    store.set_protected("securityLevel", level)
    if "hostShell" in body or level != "standard":
        store.set_protected("hostShell", bool(body.get("hostShell")) and level == "standard")
    s = store.settings()
    return {"securityLevel": s.get("securityLevel"), "hostShell": bool(s.get("hostShell"))}


@app.put("/api/vault/{eid}")
def vault_put(eid: str, body: dict = Body(...), _: str = Depends(admin)):
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Нужно имя")
    return runner.vault.put({**body, "id": eid, "name": body["name"].strip()}, now_ms())


@app.delete("/api/vault/{eid}")
def vault_delete(eid: str, _: str = Depends(admin)):
    runner.vault.delete(eid)
    return {"ok": True}


@app.put("/api/chats/{cid}/members")
def chat_members(cid: str, body: dict = Body(...), _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    ms = [m for m in dict.fromkeys(body.get("members") or []) if isinstance(m, str) and m]
    title = (body.get("title") or "").strip()[:60]
    extra = ({"title": title} if title else {}) | ({"avatar": str(body["avatar"])[:200_000]} if "avatar" in body else {})
    return runner.update(cid, lambda x: x.update(members=ms, agentId=None if ms else x.get("agentId"), **extra))


@app.post("/api/chats/{cid}/clear")
def chat_clear(cid: str, _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    runner.stop(cid)
    return runner.update(cid, lambda x: x.update(messages=[], memoryAt=0))


@app.post("/api/chats/{cid}/poll")
async def chat_poll(cid: str, body: dict = Body(...), _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    q = str(body.get("question") or "").strip()[:300]
    opts = [str(o).strip()[:120] for o in body.get("options") or [] if str(o).strip()][:10]
    if not q or len(opts) < 2:
        raise HTTPException(400, "Нужен вопрос и хотя бы 2 варианта")
    m = runner.poll(cid, q, opts, bool(body.get("multi")))
    if m is None:
        raise HTTPException(409, "Агент уже работает в этом чате")
    return m


@app.get("/api/chats/{cid}")
def chat_get(cid: str, tail: int = 0, since: int = 0, _: str = Depends(auth)):
    """tail=N returns only the last N messages (msgOffset = how many were left out); since=updatedAt returns
    {"unchanged": true} when nothing changed, so an open web page does not re-download a big chat every second."""
    c = store.chat(cid)
    if not c:
        raise HTTPException(404, "Нет чата")
    run = runner.running()
    status = runner.status(c, run)
    if since and c.get("updatedAt") == since:
        return {"id": cid, "unchanged": True, "updatedAt": since, "running": cid in run, "status": status}
    ms = c.get("messages") or []
    at = max((i for i, m in enumerate(ms) if m.get("role") == "summary"), default=0)
    ctx = sum(len(m.get("content") or "") + len(m.get("toolArgs") or "") for m in ms[at:] if isinstance(m.get("content") or "", str))
    off = max(0, len(ms) - tail) if tail > 0 else 0
    s = smart.apply_mode(store.settings(), c)
    budget = context_budget(s, llm.known_ctx(s), c.get("mode") or s.get("defaultMode") or "")
    subs = {x["parentCallId"]: {**x, "messages": x["messages"][-60:], "running": x["id"] in run} for x in store.chats() if x.get("parentId") == cid and x.get("parentCallId")}
    return {**c, "messages": ms[off:], "msgOffset": off, "msgTotal": len(ms), "ctxChars": ctx, "ctxBudget": budget, "running": cid in run, "status": status, "subchats": subs}


@app.delete("/api/chats/{cid}")
def chat_delete(cid: str, _: str = Depends(auth)):
    runner.stop(cid)
    store.delete_chat(cid)
    return {"ok": True}


@app.post("/api/chats/{cid}/retry")
async def chat_retry(cid: str, body: dict = Body(default={}), _: str = Depends(auth)):
    """Regenerate or edit-and-resend: truncates the history right after the chosen user message
    (by index, default the last non-system user message), optionally replacing its text,
    then re-runs the agent. Everything the agent answered after that point is dropped."""
    c = store.chat(cid)
    if c is None:
        raise HTTPException(404, "Нет чата")
    idx = body.get("index")
    new_text = (body.get("text") or "").strip()
    ms = c.get("messages", [])
    if idx is None:
        for i in range(len(ms) - 1, -1, -1):
            m = ms[i]
            if m.get("role") == "user" and not m.get("system"):
                idx = i
                break
    else:
        idx = int(idx)
    if idx is None or idx < 0 or idx >= len(ms) or ms[idx].get("role") != "user":
        raise HTTPException(400, "Нет пользовательского сообщения для повтора")
    t = runner.tasks.get(cid)
    if t is not None and not t.done():
        runner.stop(cid)
        import contextlib
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(asyncio.shield(t), timeout=5)
    runner._waits(cid, None)  # wake conditions of the truncated run must not fire into the new one

    def f(cc):
        keep = cc["messages"][: idx + 1]
        if new_text:
            keep[idx] = {**keep[idx], "content": new_text}
        for m in keep:
            m.pop("queued", None)
            m.pop("streaming", None)
        cc["messages"] = keep
        cc.pop("waiting", None)
        cc.pop("sleep", None)
        # task.updates accumulates one entry per processed clarification answer, in order;
        # answers after the cut (and the retried one, which will be re-processed) must not stay in it
        t = cc.get("task")
        if t and t.get("updates"):
            n = sum(1 for m in keep[:-1] if m.get("role") == "user" and m.get("answer"))
            upd = t["updates"][:n]
            cc["task"] = {**t, "updates": upd} if upd else {k: v for k, v in t.items() if k != "updates"}

    if runner.update(cid, f) is None:
        raise HTTPException(409, "Чат занят")
    ok = runner.start(cid)
    if not ok:
        raise HTTPException(409, "Не удалось запустить")
    return {"ok": True, "index": idx}


@app.post("/api/chats/{cid}/fork")
def chat_fork(cid: str, body: dict = Body(default={}), _: str = Depends(auth)):
    """Branch: a new chat with the history up to the chosen message index (default all).
    The original conversation is untouched; the copy starts idle."""
    c = store.chat(cid)
    if c is None:
        raise HTTPException(404, "Нет чата")
    ms = c.get("messages", [])
    idx = body.get("index")
    idx = len(ms) - 1 if idx is None else int(idx)
    if idx < 0 or idx >= len(ms) and ms:
        raise HTTPException(400, "Нет сообщения с таким индексом")
    import copy as copy_mod
    keep = copy_mod.deepcopy(ms[: idx + 1])
    for m in keep:
        m.pop("queued", None)
        m.pop("streaming", None)
        if m.get("role") == "tool" and m.get("toolStatus") == "RUNNING":
            m.update(toolStatus="ERROR", content="Прервано ветвлением.")
    nc = store.create_chat((c.get("title") or "Чат")[:40] + " (ветка)")
    patch = {k: c[k] for k in ("agentId", "model") if c.get(k)}
    store.save_chat({**nc, **patch, "messages": keep})
    return store.chat(nc["id"])


@app.post("/api/chats/{cid}/send")
async def chat_send(cid: str, body: dict = Body(...), _: str = Depends(auth)):
    if store.chat(cid) is None:
        if body.get("chat"):
            store.save_chat(body["chat"])
        else:
            raise HTTPException(404, "Нет чата")
    text = body.get("text", "").strip()
    imgs = [Path(str(n)).name for n in body.get("images") or [] if (store.root / "images" / Path(str(n)).name).is_file()][:8]
    ok = runner.send(cid, text, images=imgs) if text or imgs else runner.start(cid)
    if not ok:
        raise HTTPException(409, "Агент уже работает в этом чате")
    return {"ok": True}


@app.post("/api/chats/{cid}/stop")
def chat_stop(cid: str, _: str = Depends(auth)):
    runner.stop(cid)
    return {"ok": True}


@app.post("/api/chats/{cid}/compress")
async def chat_compress(cid: str, _: str = Depends(auth)):
    return {"ok": await runner.compress(cid)}


@app.post("/api/chats/{cid}/sleep")
def chat_sleep(cid: str, body: dict = Body(default={}), _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    runner.stop(cid)
    m = body.get("minutes")
    return runner.sleep(cid, minutes=float(m) if m else None, reason=str(body.get("reason") or "усыплено пользователем"))


@app.post("/api/chats/{cid}/wake")
async def chat_wake(cid: str, _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    if cid not in runner._waits():
        return {"ok": runner.start(cid)}
    return {"ok": runner.wake(cid, "разбужено пользователем")}


@app.post("/api/hooks/{token}")
async def hook(token: str, req: Request):
    body = (await req.body())[:16_000].decode(errors="replace")
    if not runner.wake_hook(token, body):
        raise HTTPException(404, "Нет такого ожидания")
    return {"ok": True}


# ---- user's computers (mevin_pc.py) ----
def pc_auth(request: Request) -> dict:
    tok = request.headers.get("x-pc-token", "")
    if tok:
        r = store.db.execute("SELECT * FROM pcs WHERE token_hash=?", (_hash(tok),)).fetchone()
        if r:
            store.db.execute("UPDATE pcs SET last_seen=? WHERE id=?", (now_ms(), r["id"]))
            return dict(r)
        h = store.settings().get("pcTokenHash")
        if h and hmac.compare_digest(_hash(tok), h):
            return {"id": None, "name": None, "folder": None}
    raise HTTPException(401, "Неверный токен компьютера")


def _pc_folder(v):
    if v is None or v is False:
        return None
    try:
        return safe_rel(str(v))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/pc/token")
def pc_token(body: dict = Body(default={}), _: str = Depends(admin)):
    """One token per machine: issuing a token for an existing name rotates it, other machines stay connected."""
    name = (str(body.get("name") or "").strip() or f"pc-{len(remote_mod.pcs(store)) + 1}")[:64]
    folder = _pc_folder(body["folder"] if "folder" in body else name)
    tok = "pc_" + secrets.token_urlsafe(24)
    old = remote_mod.pcs(store).get(name)
    pid = old["id"] if old else new_id()
    store.db.execute("INSERT INTO pcs(id,name,token_hash,folder,created_at) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash, folder=excluded.folder",
                     (pid, name, _hash(tok), folder, now_ms()))
    return {"token": tok, "id": pid, "name": name, "folder": folder}


@app.put("/api/pc/{pid}")
def pc_update(pid: str, body: dict = Body(...), _: str = Depends(admin)):
    store.db.execute("UPDATE pcs SET folder=? WHERE id=?", (_pc_folder(body.get("folder")), pid))
    return {"ok": True}


@app.delete("/api/pc/{pid}")
def pc_revoke(pid: str, _: str = Depends(admin)):
    r = store.db.execute("SELECT name FROM pcs WHERE id=?", (pid,)).fetchone()
    store.db.execute("DELETE FROM pcs WHERE id=?", (pid,))
    if r:
        runner.remote.machines.pop(r["name"], None)
    return {"ok": True}


def _sync_root(m: dict) -> Path:
    if not m.get("id") or m.get("folder") is None:
        raise HTTPException(409, "Синхронизация workspace для этого компьютера выключена")
    return store.workspace / m["folder"] if m["folder"] else store.workspace


def _sync_path(m: dict, path: str) -> Path:
    try:
        rel = safe_rel(path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not rel or remote_mod.excluded(rel):
        raise HTTPException(400, "Этот путь не синхронизируется")
    root = _sync_root(m)
    if not (root / rel).resolve().is_relative_to(root.resolve()):
        raise HTTPException(400, "Путь ведёт за пределы папки")
    return root / rel


@app.get("/api/pc/sync/manifest")
def pc_sync_manifest(m: dict = Depends(pc_auth)):
    root = _sync_root(m)
    return {"folder": "workspace/" + m["folder"] if m["folder"] else "workspace", "exclude": remote_mod.EXCLUDE, "maxFile": remote_mod.MAX_FILE,
            "files": remote_mod.manifest(root, big=(big := [])), "big": big}


@app.get("/api/pc/sync/file")
def pc_sync_get(path: str, m: dict = Depends(pc_auth)):
    p = _sync_path(m, path)
    if not p.is_file():
        raise HTTPException(404, "Нет файла")
    return FileResponse(p)


@app.post("/api/pc/sync/pull")
def pc_sync_pull(body: dict = Body(...), m: dict = Depends(pc_auth)):
    """Many files in one tar.gz, so a first sync of thousands of small files is not one request per file."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=3) as tar:
        for rel in (body.get("paths") or [])[:5000]:
            p = _sync_path(m, rel)
            if p.is_file() and not p.is_symlink():
                tar.add(p, arcname=safe_rel(rel), recursive=False)
    return Response(buf.getvalue(), media_type="application/gzip")


@app.post("/api/pc/sync/push")
async def pc_sync_push(req: Request, m: dict = Depends(pc_auth)):
    data = await req.body()
    if len(data) > 4 * remote_mod.MAX_FILE:
        raise HTTPException(413, "Архив больше 200 МБ")
    n = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for ti in tar:
            if not ti.isfile() or ti.size > remote_mod.MAX_FILE:
                continue
            p = _sync_path(m, ti.name)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".mevin-tmp")
            tmp.write_bytes(tar.extractfile(ti).read())
            tmp.replace(p)
            if ti.mtime:
                os.utime(p, (ti.mtime, ti.mtime))
            n += 1
    return {"ok": True, "files": n}


@app.put("/api/pc/sync/file")
async def pc_sync_put(path: str, req: Request, mtime: float = 0, m: dict = Depends(pc_auth)):
    p = _sync_path(m, path)
    data = await req.body()
    if len(data) > remote_mod.MAX_FILE:
        raise HTTPException(413, "Файл больше 50 МБ")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".mevin-tmp")
    tmp.write_bytes(data)
    tmp.replace(p)
    if mtime:
        os.utime(p, (mtime, mtime))
    return {"ok": True}


@app.delete("/api/pc/sync/file")
def pc_sync_delete(path: str, m: dict = Depends(pc_auth)):
    """Deletions from the PC go to workspace/.mevin-trash, not straight away."""
    p = _sync_path(m, path)
    if p.is_file():
        dst = store.workspace / ".mevin-trash" / time.strftime("%Y%m%d") / (m["folder"] or "") / safe_rel(path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        p.replace(dst)
    return {"ok": True}


@app.post("/api/pc/sync/done")
def pc_sync_done(body: dict = Body(default={}), m: dict = Depends(pc_auth)):
    if m.get("id"):
        store.db.execute("UPDATE pcs SET last_sync=?, sync_stats=? WHERE id=?", (now_ms(), json.dumps(body, ensure_ascii=False)[:2000], m["id"]))
    for c in (body.get("conflicts") or [])[:20]:
        bots.add(store, None, None, "fyi", f"Конфликт синхронизации на «{m.get('name')}»: {c}",
                 f"Файл изменился и на компьютере, и в машине Mevin. Оставлена версия компьютера, версия машины сохранена рядом как `{c}.conflict-vm`.")
    return {"ok": True}


@app.get("/api/pc/agent.py")
def pc_agent_script():
    return Response((Path(__file__).parent / "pc_agent" / "mevin_pc.py").read_bytes(), media_type="text/x-python")


@app.get("/api/pc/poll")
async def pc_poll(name: str = "", info: str = "", m: dict = Depends(pc_auth)):
    if not m.get("name") and name[:64] in remote_mod.pcs(store):
        raise HTTPException(403, "Это имя занято компьютером со своим токеном: общий токен не может работать от его имени")
    return await runner.remote.poll((m.get("name") or name)[:64], info[:200])


@app.post("/api/pc/result")
def pc_result(body: dict = Body(...), m: dict = Depends(pc_auth)):
    return {"ok": runner.remote.result(str(body.get("id")), str(body.get("output") or "")[:15_000_000], body.get("code"), m.get("name"))}


@app.get("/api/pc")
def pc_list(_: str = Depends(auth)):
    on = runner.remote.online()
    ms = [{k: r.get(k) for k in ("id", "name", "folder", "last_seen", "last_sync")} | {"online": r["name"] in on, "info": (runner.remote.machines.get(r["name"]) or {}).get("info", ""),
           "stats": json.loads(r.get("sync_stats") or "null")} for r in remote_mod.pcs(store).values()]
    return {"online": [{"name": n, "info": runner.remote.machines[n]["info"]} for n in on], "machines": ms}


# ---- persistent shells (v2 terminal panel) ----
@app.get("/api/shells")
def shells(chat: str | None = None, _: str = Depends(admin)):
    return runner.shells.list(chat)


@app.get("/api/shells/{sid}")
def shell_read(sid: str, offset: int = 0, _: str = Depends(admin)):
    try:
        r = runner.shells.read(sid, offset=offset)
    except KeyError:
        raise HTTPException(404, "Нет сессии")
    return {**r, "text": runner.redact(r["text"])}


@app.post("/api/shells")
async def shell_new(body: dict = Body(...), _: str = Depends(admin)):
    from .devin_tools import ws_path
    try:
        return await runner.shells.start(str(body.get("id") or ""), str(body.get("command") or "sh -i 2>&1"), ws_path(store, body.get("cwd") or ""), body.get("chatId"))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/shells/{sid}/input")
async def shell_in(sid: str, body: dict = Body(...), _: str = Depends(admin)):
    try:
        await runner.shells.write(sid, str(body.get("text") or ""))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/shells/{sid}/kill")
def shell_kill(sid: str, _: str = Depends(admin)):
    return {"ok": runner.shells.kill(sid)}


@app.delete("/api/shells/{sid}")
def shell_del(sid: str, _: str = Depends(admin)):
    runner.shells.delete(sid)
    return {"ok": True}



@app.post("/api/images")
async def image_upload(request: Request, _: str = Depends(auth)):
    """Raw image bytes in the body (from the chat's attach button or paste); the returned name goes to /send as images."""
    if int(request.headers.get("content-length") or 0) > images_mod.MAX_BYTES:
        raise HTTPException(413, f"Изображение больше {images_mod.MAX_BYTES >> 20} МБ")
    data = await request.body()
    try:
        return {"name": images_mod.save(store.root, data, "up")}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/images/{name}")
def image_get(name: str, _: str = Depends(auth)):
    f = store.root / "images" / Path(name).name
    if not f.is_file():
        raise HTTPException(404, "Нет изображения")
    return Response(f.read_bytes(), media_type=images_mod.mime(f.name), headers={"Cache-Control": "private, max-age=86400"})

# ---- live browser view / takeover ----
def _page(cid: str):
    p = runner.browser.pages.get(cid)
    if p is None or p.is_closed():
        raise HTTPException(404, "Браузер в этой сессии не открыт")
    return p


@app.get("/api/browser/{cid}/shot")
async def browser_shot(cid: str, _: str = Depends(admin)):
    p = _page(cid)
    png = await p.screenshot(type="jpeg", quality=70)
    return Response(png, media_type="image/jpeg", headers={"X-Url": p.url[:500], "Cache-Control": "no-store"})


@app.post("/api/browser/{cid}/act")
async def browser_act(cid: str, body: dict = Body(...), _: str = Depends(admin)):
    p, a = _page(cid), body.get("action")
    if a == "click":
        await p.mouse.click(float(body["x"]), float(body["y"]))
    elif a == "type":
        await p.keyboard.type(str(body.get("text") or ""))
    elif a == "key":
        await p.keyboard.press(str(body.get("key") or "Enter"))
    elif a == "scroll":
        await p.mouse.wheel(0, float(body.get("dy") or 600))
    elif a == "goto":
        url = str(body.get("url") or "")
        await p.goto(url if "://" in url else "https://" + url, timeout=30000)
    elif a == "back":
        await p.go_back()
    else:
        raise HTTPException(400, "Неизвестное действие")
    return {"ok": True, "url": p.url}


# ---- workspace (v2 files panel) ----
@app.get("/api/workspace")
def workspace(path: str = "", _: str = Depends(admin)):
    root = store.workspace.resolve()
    try:
        f = (root / safe_rel(path)).resolve()
    except ValueError as e:
        raise HTTPException(400, str(e))
    if root != f and root not in f.parents:
        raise HTTPException(400, "Вне рабочей папки")
    if f.is_dir():
        items = sorted(f.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        return {"dir": True, "items": [{"name": x.name, "dir": x.is_dir(), "size": x.stat().st_size if x.is_file() else 0} for x in items if x.name != ".git"][:500]}
    if not f.exists():
        raise HTTPException(404, "Нет файла")
    data = f.read_bytes()[:400_000]
    return {"dir": False, "size": f.stat().st_size, "text": runner.redact(data.decode(errors="replace"))}


# ---- playbooks ----
@app.get("/api/playbooks")
def playbooks(_: str = Depends(auth)):
    from .devin_tools import store_playbooks
    return sorted(store_playbooks(store), key=lambda p: p.get("title", "").lower())


@app.put("/api/playbooks/{pid}")
def playbook_put(pid: str, body: dict = Body(...), _: str = Depends(auth)):
    from .devin_tools import save_playbook
    if not (body.get("title") or "").strip() or not (body.get("body") or "").strip():
        raise HTTPException(400, "Нужны название и текст")
    p = {"id": pid, "title": body["title"].strip()[:80], "description": (body.get("description") or "").strip()[:300], "body": body["body"], "updatedAt": now_ms()}
    save_playbook(store, p)
    return p


@app.delete("/api/playbooks/{pid}")
def playbook_del(pid: str, _: str = Depends(auth)):
    from .devin_tools import delete_playbook
    delete_playbook(store, pid)
    return {"ok": True}


@app.post("/api/playbooks/{pid}/run")
async def playbook_run(pid: str, body: dict = Body(default={}), _: str = Depends(auth)):
    from .devin_tools import find_playbook
    p = find_playbook(store, pid)
    if not p:
        raise HTTPException(404, "Нет плейбука")
    c = store.create_chat(p["title"][:48])
    extra = (body.get("input") or "").strip()
    runner.send(c["id"], f"Выполни плейбук «{p['title']}».\n\n{p['body']}" + (f"\n\n## Вводные\n{extra}" if extra else ""))
    runner.update(c["id"], lambda x: x.update(title=p["title"][:48], playbookId=p["id"]))
    return {"chatId": c["id"]}


# ---- bots ----
BOT_FIELDS = ("name", "role", "model", "avatar", "secrets", "mcp", "description", "socials", "infra")


def _bot(bid: str) -> dict:
    b = next((a for a in bots.bots(store.settings()) if a["id"] == bid), None)
    if not b:
        raise HTTPException(404, "Нет бота")
    return b


def _save_bot(bid: str, fn):
    agents = [dict(a) for a in store.settings().get("agents") or []]
    agents = [x for a in agents for x in ([fn(a)] if a.get("id") == bid else [a]) if x]
    store.save_settings({"agents": agents})


@app.get("/api/bots")
def bot_list(who: str = Depends(auth)):
    tasks_by = {}
    for t in sched.list():
        tasks_by.setdefault(t.get("agent"), []).append(t)
    open_by = {}
    for i in bots.inbox(store):
        open_by[i.get("bot")] = open_by.get(i.get("bot"), 0) + 1
    hide = ("secrets", "mcp", "socials") if who != "admin" and maximum(store) else ()
    return {"bots": [{**{k: v for k, v in b.items() if k not in hide}, "tasks": tasks_by.get(b["id"], []), "inbox": open_by.get(b["id"], 0)} for b in bots.bots(store.settings())],
            "templates": bots.TEMPLATES}


@app.post("/api/bots")
def bot_create(body: dict = Body(...), who: str = Depends(auth)):
    panel_only(who, "создание ботов (это профили агентов)")
    if body.get("secrets") or body.get("mcp"):
        panel_only(who, "доступ ботов к секретам и MCP")
    tpl = next((t for t in bots.TEMPLATES if t["id"] == body.get("template")), {})
    name = (body.get("name") or tpl.get("name") or "").strip()[:60]
    if not name:
        raise HTTPException(400, "Нужно имя")
    if any((a.get("name") or "").casefold() == name.casefold() for a in store.settings().get("agents") or []):
        raise HTTPException(400, "Агент с таким именем уже есть")
    b = {"id": "bot" + bots.new_id()[:10], "bot": True, "name": name, "role": body.get("role") or tpl.get("instructions") or "",
         "description": body.get("description") or tpl.get("description") or "", "model": body.get("model") or "", "avatar": tpl.get("icon") or "smart_toy",
         "secrets": body.get("secrets") if isinstance(body.get("secrets"), list) else [], "mcp": body.get("mcp") if isinstance(body.get("mcp"), list) else [],
         "createdAt": bots.now_ms()}
    c = store.create_chat(name)
    runner.update(c["id"], lambda x: x.update(agentId=b["id"], botChat=True))
    b["chatId"] = c["id"]
    store.save_settings({"agents": (store.settings().get("agents") or []) + [b]})
    return b


@app.get("/api/socials")
def socials_status(_: str = Depends(auth)):
    return {"slack": socials.slack_available(), "status": runner.socials.status() if getattr(runner, "socials", None) else {}}


@app.put("/api/bots/{bid}")
def bot_update(bid: str, body: dict = Body(...), who: str = Depends(auth)):
    b = _bot(bid)
    if "socials" in body:
        body, b = {**body, "socials": socials.clean(body["socials"])}, {**b, "socials": socials.clean(b.get("socials"))}
    if any(k in body and body[k] != b.get(k) for k in ("secrets", "mcp", "socials", "infra")):
        panel_only(who, "доступ ботов к секретам, серверам, MCP, Telegram и Slack")
    if any(k in body and body[k] != b.get(k) for k in BOT_FIELDS):
        panel_only(who, "изменение ботов (это профили агентов)")
    patch = {k: body[k] for k in BOT_FIELDS if k in body}
    _save_bot(bid, lambda a: {**a, **patch})
    if patch.get("name"):
        runner.update(_bot(bid)["chatId"], lambda x: x.update(title=patch["name"]))
    return _bot(bid)


@app.delete("/api/bots/{bid}")
def bot_delete(bid: str, who: str = Depends(auth)):
    panel_only(who, "удаление профилей агентов")
    _bot(bid)
    for t in sched.list():
        if t.get("agent") == bid:
            sched.save({"enabled": False}, t["id"])
    _save_bot(bid, lambda a: None)
    return {"ok": True}


@app.get("/api/bots/{bid}/memory")
def bot_memory(bid: str, _: str = Depends(auth)):
    _bot(bid)
    return {"content": store.read_kb(f"memory-{bid}.md")}


@app.put("/api/bots/{bid}/memory")
def bot_memory_put(bid: str, body: dict = Body(...), _: str = Depends(auth)):
    _bot(bid)
    store.write_kb(f"memory-{bid}.md", str(body.get("content") or ""), "Рабочая память агента", False)
    return {"ok": True}


@app.get("/api/bots/{bid}/template")
def bot_template(bid: str, _: str = Depends(auth)):
    """Sharing a bot as a template carries only its prompt: no memory, secrets, connections or conversation."""
    b = _bot(bid)
    return {"name": b["name"], "description": b.get("description", ""), "instructions": b.get("role", "")}


# ---- infrastructure ----
async def _infra_notify(h: dict, texts: list):
    """New alerts also go to the report channel of each bot that was given this server."""
    from . import infra
    for b in bots.bots(store.settings()):
        rep = ((b.get("socials") or {}).get("report") or "").strip()
        if rep and b.get("infra") and infra.allowed(b, h) and runner.socials:
            try:
                await runner.socials.post(b["id"], rep, f"Инфраструктура, {h['name']}:\n" + "\n".join("- " + t for t in texts))
            except Exception as ex:
                logging.warning("infra alert to %s/%s: %s", b.get("name"), rep, ex)


HOST_FIELDS = ("name", "host", "port", "user", "key", "via", "description")


def _infra_view(h: dict) -> dict:
    from . import infra
    m = runner.infra
    return {**h, "last": m.last.get(h["id"]), "alerts": list((m.active.get(h["id"]) or {}).values()), "knownFailed": sorted(m.unit0.get(h["id"]) or ()),
            "viaName": next((x["name"] for x in infra.hosts(store.settings()) if h.get("via") and x["id"] == h["via"]), "")}


@app.get("/api/infra")
def infra_get(who: str = Depends(auth)):
    from . import infra
    s = store.settings()
    hide = who != "admin" and protected_control_plane()
    return {"hosts": [_infra_view(h) for h in infra.all_hosts(s)], "thresholds": {**infra.ALERTS, **(s.get("infraAlerts") or {})},
            "interval": s.get("infraInterval") or 60, "local": s.get("infraLocal", True), "maps": {} if hide else infra.clean_maps(s.get("infraMaps") or s.get("infraMap") or {})}


@app.put("/api/infra/map")
def infra_map_put(body: dict = Body(...), who: str = Depends(auth)):
    import re as _re
    from . import infra
    panel_only(who, "карту инфраструктуры")
    s = store.settings()
    mm = infra.clean_maps(s.get("infraMaps") or s.get("infraMap") or {})
    mid = str(body.get("id") or "")[:40]
    if not mid:
        mid = "m" + uuid.uuid4().hex[:8]
    if not _re.fullmatch(r"m[\w-]{1,39}", mid):
        raise HTTPException(400, "Неверный id карты")
    with store.lock:  # check-and-increment must be atomic with concurrent bot/panel saves
        cur = (mm.get(mid) or {}).get("rev") or 0
        if mid not in mm:
            if body.get("rev"):
                raise HTTPException(409, "Карта удалена, перечитана")
            if len(mm) >= 20:
                raise HTTPException(400, "Не больше 20 карт")
        elif body.get("rev") is not None and body.get("rev") != cur:
            raise HTTPException(409, "Карту успели изменить, она перечитана")
        m = infra.clean_map(body) | {"rev": cur + 1}
        if not m["name"]:
            m["name"] = (mm.get(mid) or {}).get("name") or f"Карта {len(mm) + 1}"
        mm[mid] = m
        store.save_settings({"infraMaps": mm})
    return {"id": mid, **m}


@app.delete("/api/infra/map/{mid}")
def infra_map_delete(mid: str, who: str = Depends(auth)):
    from . import infra
    panel_only(who, "карту инфраструктуры")
    s = store.settings()
    mm = infra.clean_maps(s.get("infraMaps") or s.get("infraMap") or {})
    mm.pop(mid, None)
    store.save_settings({"infraMaps": mm})
    return {"ok": True}


@app.put("/api/infra/hosts/{hid}")
def infra_put(hid: str, body: dict = Body(...), who: str = Depends(auth)):
    from . import infra
    panel_only(who, "серверы инфраструктуры")
    if hid == infra.LOCAL:
        raise HTTPException(400, "Сервер Mevin не настраивается")
    h = {k: (str(body.get(k) or "").strip() if k != "port" else int(body.get("port") or 22)) for k in HOST_FIELDS}
    if not h["name"] or not h["host"]:
        raise HTTPException(400, "Нужны имя и адрес")
    if h["key"] and not runner.vault.get(h["key"]):
        raise HTTPException(400, f"В сейфе нет записи «{h['key']}»")
    hs = infra.hosts(store.settings())
    if any(x["id"] != hid and x["name"].casefold() == h["name"].casefold() for x in hs):
        raise HTTPException(400, "Сервер с таким именем уже есть")
    h["id"] = hid
    new = [h if x["id"] == hid else x for x in hs] if any(x["id"] == hid for x in hs) else hs + [h]
    if any(x.get("via") and infra.via_loop(new, x["id"], x["via"]) for x in new):
        raise HTTPException(400, "Через этот сервер нельзя: его нет, цепочка замыкается или длиннее трёх серверов")
    store.save_settings({"infraHosts": new})
    runner.infra.wake.set()
    return _infra_view(h)


@app.delete("/api/infra/hosts/{hid}")
def infra_delete(hid: str, who: str = Depends(auth)):
    from . import infra
    panel_only(who, "серверы инфраструктуры")
    hs = infra.hosts(store.settings())
    used = [x["name"] for x in hs if x.get("via") == hid]
    if used:
        raise HTTPException(400, "Через этот сервер подключаются: " + ", ".join(used) + ". Сначала смените им «Через сервер»")
    store.save_settings({"infraHosts": [x for x in hs if x["id"] != hid]})
    runner.infra.last.pop(hid, None)
    runner.infra.active.pop(hid, None)
    return {"ok": True}


@app.post("/api/infra/hosts/{hid}/check")
async def infra_check(hid: str, _: str = Depends(auth)):
    from . import infra
    h = next((x for x in infra.all_hosts(store.settings()) if x["id"] == hid), None)
    if not h:
        raise HTTPException(404, "Нет сервера")
    await runner.infra.check(h)
    return _infra_view(h)


@app.get("/api/infra/hosts/{hid}/history")
def infra_history(hid: str, hours: float = 24, _: str = Depends(auth)):
    return runner.infra.history(hid, min(max(hours, 0.1), 24 * 7))


# ---- "needs you" inbox ----
@app.get("/api/inbox")
def inbox_list(all: int = 0, _: str = Depends(auth)):
    return bots.inbox(store, bool(all))


def _inbox(iid: str) -> dict:
    it = bots.get(store, iid)
    if not it:
        raise HTTPException(404, "Нет такого пункта")
    return it


APPROVALS = ("pc_exec", "host_exec", "ssh_exec", "policy")


@app.get("/api/policy/audit")
def policy_audit(n: int = 200, _: str = Depends(admin)):
    return runner.policy.log(min(max(n, 1), 2000))


@app.get("/api/policy/audit/verify")
def policy_audit_verify(_: str = Depends(admin)):
    return runner.policy.verify()


@app.post("/api/inbox/{iid}/answer")
async def inbox_answer(iid: str, body: dict = Body(...), who: str = Depends(auth)):
    it, ans = _inbox(iid), str(body.get("answer") or "").strip()
    if not ans:
        raise HTTPException(400, "Пустой ответ")
    act, note = it.get("action") or {}, ""
    if act.get("type") in APPROVALS:
        panel_only(who, "подтверждение команд и действий агента")
    if it.get("status") not in ("open", "snoozed") and act.get("type") in APPROVALS:
        raise HTTPException(409, "Запрос уже закрыт")
    if act.get("type") == "enable_task" and sched.get(act.get("task") or ""):
        on = ans.casefold() == (it["options"] or ["Включить"])[0].casefold()
        sched.save({"enabled": on}, act["task"])
        note = " Автоматизация включена." if on else " Автоматизация осталась выключенной."
    bots.close(store, iid, "done", ans)
    if act.get("type") == "policy":
        if ans.casefold() == "разрешить" and act.get("key"):
            runner.policy.grant(act["key"], act.get("args") or {})
            note = f" Вызови {act.get('tool')} ещё раз: один раз выполнится ровно одобренный вызов."
        else:
            note = f" {act.get('tool')} не вызывай и не пытайся обойти запрет."
    if act.get("type") in ("pc_exec", "host_exec", "ssh_exec"):
        if ans.casefold() == "выполнить":
            asyncio.create_task(_approved_exec(it, act))
            return {"ok": True}
        note = " Команду не выполняй и не пытайся обойти подтверждение."
    if it.get("chat_id") and store.chat(it["chat_id"]) is not None:
        runner.send(it["chat_id"], f"Ответ из «Нужно вам» на «{it['title']}»: {ans}.{note}")
    return {"ok": True}


async def _approved_exec(it: dict, act: dict):
    kind, where = act["type"], act.get("machine") or ""
    try:
        c=store.chat(it.get("chat_id") or "") or {}
        profile=c.get("agentId") or it.get("bot")
        if not runner.engines.permission(profile,kind):
            raise PermissionError("Operation no longer allowed for this profile")
        if kind == "pc_exec":
            out = await runner.remote.run(where, act["command"], act.get("cwd") or "", 600)
        elif kind == "ssh_exec":
            from .vault import ssh_run
            v=runner.vault
            prof=next((a for a in store.settings().get("agents") or [] if a.get("id")==profile),None)
            if prof and prof.get("bot"):
                v=bots.ScopedVault(v,prof.get("secrets"),prof.get("name") or profile)
            elif profile and profile!="main" and not prof:
                raise PermissionError("Agent profile unavailable")
            e = v.get(where)
            if not e:
                from . import infra
                h = infra.find(store.settings(), where)
                e = infra.ssh_entry(runner.vault, h, store.settings()) if h and not h.get("local") and infra.allowed(prof, h) else None
            if not e:
                raise ValueError(f"в сейфе нет записи «{where}»")
            runner.vault.audit(e.get("name") or where, "ssh_exec (подтверждено)")
            out = await ssh_run(e, act["command"], 600, runner.vault.root / "ssh_known_hosts")
        else:
            from .devin_tools import ws_path
            from .shells import run_cmd, shell_env
            from .tools import STRICT_DENIED, strict
            if strict(store):
                raise ValueError(STRICT_DENIED)
            if act.get("session"):
                m = await runner.shells.start("" if act["session"] == "new" else act["session"], act["command"], ws_path(store, act.get("cwd") or ""),
                                              it.get("chat_id"), shell_env(store))
                out = f"Сессия {m['id']} запущена (pid {m['pid']}), читай её shell_output."
            else:
                code, b = await run_cmd(act["command"], ws_path(store, act.get("cwd") or ""), shell_env(store), config.SHELL_TIMEOUT)
                out = ("Таймаут" if code is None else f"exit {code}") + "\n" + b.decode(errors="replace")
        out = runner.redact(out)
    except Exception as e:
        out = f"Не выполнилась: {e}"
    place = {"pc_exec": f"на «{where}»", "ssh_exec": f"по SSH на «{(runner.vault.get(where) or {}).get('name') or where}»", "host_exec": "на сервере вне VM"}[kind]
    if it.get("chat_id") and store.chat(it["chat_id"]) is not None:
        runner.send(it["chat_id"], f"Пользователь подтвердил команду {place}: `{act['command']}`. Результат:\n```\n{out[-6000:]}\n```")


@app.post("/api/inbox/{iid}/snooze")
def inbox_snooze(iid: str, body: dict = Body(default={}), _: str = Depends(auth)):
    _inbox(iid)
    bots.close(store, iid, "snoozed", "", bots.now_ms() + int(float(body.get("hours") or 4) * 3600_000))
    return {"ok": True}


@app.post("/api/inbox/{iid}/dismiss")
def inbox_dismiss(iid: str, _: str = Depends(auth)):
    _inbox(iid)
    bots.close(store, iid, "dismissed")
    return {"ok": True}


# ---- tasks ----
@app.get("/api/tasks")
def tasks(_: str = Depends(auth)):
    return sched.list()


@app.post("/api/tasks")
def task_create(body: dict = Body(...), who: str = Depends(auth)):
    if who != "admin" and runner.engines.on("workflows"):
        raise HTTPException(403, "Workflow schedules are managed by the administrator")
    try:
        t = sched.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body.get("runNow"):
        sched.run_now(t["id"])
    return t


@app.put("/api/tasks/{tid}")
def task_update(tid: str, body: dict = Body(...), who: str = Depends(auth)):
    if who != "admin" and runner.engines.on("workflows"):
        raise HTTPException(403, "Workflow schedules are managed by the administrator")
    if not sched.get(tid):
        raise HTTPException(404, "Нет задачи")
    try:
        return sched.save(body, tid)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/tasks/{tid}")
def task_delete(tid: str, who: str = Depends(auth)):
    if who != "admin" and runner.engines.on("workflows"):
        raise HTTPException(403, "Workflow schedules are managed by the administrator")
    sched.delete(tid)
    return {"ok": True}


@app.post("/api/tasks/{tid}/run")
async def task_run(tid: str, _: str = Depends(auth)):
    if not sched.run_now(tid):
        raise HTTPException(409, "Задача не найдена или уже выполняется")
    return {"ok": True}


# ---- knowledge / skills / settings / mcp (web UI) ----
@app.get("/api/knowledge")
def kb_list(_: str = Depends(auth)):
    return [store.kb_payload(k["name"]) for k in store.kb_index()]


@app.put("/api/knowledge/{name}")
def kb_put(name: str, body: dict = Body(...), _: str = Depends(auth)):
    store.write_kb(name, body.get("content", ""), body.get("description"), body.get("inPrompt"))
    return {"ok": True}


@app.delete("/api/knowledge/{name}")
def kb_del(name: str, _: str = Depends(auth)):
    store.delete_kb(name)
    return {"ok": True}


@app.get("/api/skills")
def skills(_: str = Depends(auth)):
    return store.skills()


@app.put("/api/skills/{d}")
def skill_put(d: str, body: dict = Body(...), _: str = Depends(auth)):
    files = {k: v for k, v in store.skill_files(d).items() if k != "SKILL.md"}
    import base64
    files["SKILL.md"] = base64.b64encode(body["text"].encode()).decode()
    return {"dir": store.put_skill(d, files, body.get("enabled", True))}


@app.put("/api/skills/{d}/enabled")
def skill_enable(d: str, body: dict = Body(...), _: str = Depends(auth)):
    store.set_skill_enabled(d, bool(body.get("enabled")))
    return {"ok": True}


@app.get("/api/market/plugins")
async def market_plugins(q: str = "", source: str = "", refresh: bool = False, _: str = Depends(auth)):
    from .market import MarketError
    from .tools import market_of
    m = market_of(store)
    try:
        ps = await m.plugins(source, refresh) if source else await m.search(q)
    except MarketError as e:
        raise HTTPException(400, str(e))
    if source and q:
        ws = q.lower().split()
        ps = [p for p in ps if all(w in (p["name"] + " " + p["description"]).lower() for w in ws)]
    return {"sources": m.sources(), "plugins": ps}


@app.get("/api/market/skills")
async def market_skills(plugin: str, source: str = "", _: str = Depends(auth)):
    from .market import MarketError
    from .tools import market_of
    m = market_of(store)
    try:
        return {"skills": await m.skills(await m.find_plugin(plugin, source))}
    except MarketError as e:
        raise HTTPException(400, str(e))


@app.post("/api/market/install")
async def market_install(body: dict = Body(...), _: str = Depends(auth)):
    from .market import MarketError
    from .tools import market_of
    m = market_of(store)
    try:
        sk = await m.skills(await m.find_plugin(body["plugin"], body.get("source") or ""))
        pick = [x for x in sk if not body.get("skill") or x["name"] == body["skill"] or x["dir"] == body["skill"]]
        if not pick:
            raise MarketError("Навык не найден")
        return {"installed": [await m.install(x) for x in pick]}
    except MarketError as e:
        raise HTTPException(400, str(e))


async def _skill_package(src: str, body: dict, data: bytes = b"") -> dict:
    """Unpack or clone into a temporary folder, list the skills; install them unless dry. Admin only: a package brings files and scripts."""
    import tempfile
    from . import skill_pkg as sp
    from .vault import site_ok
    only = [x for x in (body.get("only") or []) if x] or None
    commit = ""
    with tempfile.TemporaryDirectory() as t:
        root = Path(t) / "pkg"
        root.mkdir()
        try:
            if src == "zip":
                await asyncio.to_thread(sp.unzip, data, root)
            else:
                url, ref, sec = sp.check_url(body.get("url") or ""), (body.get("ref") or "").strip(), (body.get("secret") or "").strip()
                user = pw = ""
                if sec:
                    e = runner.vault.get(sec)
                    if not e:
                        raise sp.PackageError(f"В сейфе нет записи «{sec}»")
                    if not site_ok(e, url):
                        raise sp.PackageError(f"Запись «{e.get('name')}» не разрешена для этого адреса: добавьте его хост в поле «Сайты» записи")
                    user, pw = e.get("user") or "git", e.get("secret") or ""
                    runner.vault.audit(e.get("name") or sec, f"skill git clone {url.split('//', 1)[1].split('/', 1)[0]}", "panel")
                root.rmdir()
                commit = await sp.clone(url, ref, root, user, pw) or ""
                want = (body.get("commit") or "").strip().lower()
                if want and commit and commit != want:
                    raise HTTPException(409, f"Репозиторий изменился после просмотра (был {want[:12]}, сейчас {commit[:12]}): откройте просмотр заново")
            found = await asyncio.to_thread(sp.scan, root)
        except sp.PackageError as e:
            raise HTTPException(400, str(e))
        if not found:
            raise HTTPException(400, "В пакете нет ни одного SKILL.md")
        if body.get("dry"):
            return {"skills": sp.public(found), "commit": commit}
        res, missing = sp.install(store, found, only, body.get("enabled", True) is not False)
    if src == "git" and body.get("save"):
        repos = [r for r in store.settings().get("skillGitRepos") or [] if r.get("url") != body["url"]]
        store.set_protected("skillGitRepos", repos + [{"url": body["url"], "ref": body.get("ref") or "", "secret": body.get("secret") or "", "only": only or [], "commit": commit}])
    return {"installed": res, "missing": missing, "commit": commit}


@app.post("/api/skills/import/zip")
async def skill_import_zip(request: Request, dry: bool = False, enabled: bool = True, only: str = "", _: str = Depends(admin)):
    from .skill_pkg import MAX_ZIP
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_ZIP:
            raise HTTPException(413, f"ZIP больше {MAX_ZIP // 1_000_000} МБ")
    return await _skill_package("zip", {"dry": dry, "enabled": enabled, "only": only.split(",") if only else None}, bytes(data))


@app.post("/api/skills/import/git")
async def skill_import_git(body: dict = Body(...), _: str = Depends(admin)):
    return await _skill_package("git", body)


@app.put("/api/skills/git-repos")
def skill_git_repos(body: dict = Body(...), _: str = Depends(admin)):
    keep = {r.get("url") for r in body.get("repos") or []}
    store.set_protected("skillGitRepos", [r for r in store.settings().get("skillGitRepos") or [] if r.get("url") in keep])
    return store.settings().get("skillGitRepos")


@app.get("/api/skills/export")
def skill_export(dirs: str = "", _: str = Depends(auth)):
    from .skill_pkg import pack
    have = {s["dir"] for s in store.skills()}
    pick = [d for d in dirs.split(",") if d in have] if dirs else sorted(have)
    if not pick:
        raise HTTPException(404, "Нет таких навыков")
    name = pick[0] if len(pick) == 1 else "mevin-skills"
    return Response(pack(store, pick), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


@app.get("/api/skills/{d}/versions")
def skill_versions(d: str, _: str = Depends(auth)):
    return store.skill_versions(d)


@app.post("/api/skills/{d}/versions/{vid}/restore")
def skill_restore(d: str, vid: str, _: str = Depends(admin)):
    try:
        return {"dir": store.skill_restore(d, vid)}
    except KeyError:
        raise HTTPException(404, "Нет такой версии")


@app.delete("/api/skills/{d}")
def skill_del(d: str, _: str = Depends(auth)):
    store.delete_skill(d)
    return {"ok": True}


@app.get("/api/usage")
def usage_get(_: str = Depends(auth)):
    return store.usage()


@app.get("/api/settings")
def settings_get(who: str = Depends(auth)):
    s = store.settings()
    hide = ("skillGitRepos", "optionalEngines", *(SENSITIVE_SETTINGS if protected_control_plane() else ()))
    return s if who == "admin" else {k: v for k, v in s.items() if k not in hide}  # vault entry names (and at maximum, model keys) stay in the panel


@app.put("/api/settings")
def settings_put(body: dict = Body(...), who: str = Depends(auth)):
    if who != "admin" and protected_control_plane():
        cur = store.settings()
        if any(k in body and body[k] != cur.get(k) for k in SENSITIVE_SETTINGS):
            panel_only(who, "модели, их ключи и профили агентов")
        body = {k: v for k, v in body.items() if k not in SENSITIVE_SETTINGS}
    store.save_settings(body)
    return settings_get(who)


@app.get("/api/llm/models")
async def llm_models(_: str = Depends(admin)):
    groups = await llm.list_models(store.settings())
    main = groups[0]
    return {"ok": "error" not in main, "error": main.get("error"), "models": main["models"], "groups": groups}


@app.post("/api/llm/check")
async def llm_check(body: dict = Body(...), _: str = Depends(admin)):
    """Tries an endpoint before it is saved: its model list, or why it cannot be reached."""
    url = str(body.get("baseUrl") or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "Адрес должен начинаться с http:// или https:// и обычно заканчивается на /v1", "models": []}
    s = {**store.settings(), "baseUrl": url, "apiKey": str(body.get("apiKey") or "").strip(), "proxy": str(body.get("proxy") or "").strip(), "providers": []}
    g = (await llm.list_models(s))[0]
    if g.get("error"):
        e = g["error"]
        hint = " — проверьте API-ключ" if "401" in e or "403" in e else " — сервер не отвечает, проверьте адрес" if "connect" in e.lower() or "timed out" in e.lower() else ""
        return {"ok": False, "error": e + hint, "models": []}
    return {"ok": True, "models": g["models"]}


@app.post("/api/onboarding/done")
def onboarding_done(_: str = Depends(admin)):
    store.mark_onboarded()
    return {"ok": True}


@app.put("/api/chats/{cid}/mode")
def chat_mode(cid: str, body: dict = Body(...), _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    upd = {}
    if body.get("mode") in ("normal", "lite", "ultra"):
        upd["mode"] = body["mode"]
    if body.get("effort") in ("auto", "off", "low", "medium", "high"):
        upd["effort"] = body["effort"]
    return runner.update(cid, lambda x: x.update(upd))


@app.get("/sites/{name}/{path:path}")
def site_file(name: str, path: str = ""):
    base = (store.root / "sites" / name).resolve()
    f = (base / path).resolve()
    if f.is_dir():
        f = f / "index.html"
    if not f.is_relative_to(base) or not f.is_file() or base.parent != (store.root / "sites").resolve():
        raise HTTPException(404, "Нет такой страницы")
    return FileResponse(f)


@app.put("/api/chats/{cid}/model")
def chat_model(cid: str, body: dict = Body(...), _: str = Depends(auth)):
    if store.chat(cid) is None:
        raise HTTPException(404, "Нет чата")
    m = str(body.get("model") or "").strip()[:200]
    return runner.update(cid, lambda x: x.update(model=m))


@app.get("/api/mcp")
def mcp_get(who: str = Depends(auth)):
    panel_only(who, "MCP-серверы")
    return store.mcp()


@app.put("/api/mcp")
def mcp_put(body: list = Body(...), who: str = Depends(auth)):
    panel_only(who, "MCP-серверы")
    store.save_mcp(body)
    return store.mcp()


# ---- synced files ----
@app.get("/api/files")
def folders(_: str = Depends(auth)):
    for f in store.folders():
        store.file_reindex(f)
    return [{"name": f, "files": len([x for x in store.file_index(f) if not x["deleted"]])} for f in store.folders()]


@app.get("/api/files/{folder}/index")
def file_index(folder: str, since: int = 0, _: str = Depends(auth)):
    store.folder_dir(folder)
    store.file_reindex(folder)
    return {"files": store.file_index(folder, since), "rev": int(store.meta("rev") or 0)}


@app.get("/api/files/{folder}/content")
def file_get(folder: str, path: str, _: str = Depends(auth)):
    f = store.folder_dir(folder) / safe_rel(path)
    if not f.is_file():
        raise HTTPException(404, "Нет файла")
    return FileResponse(f)


@app.put("/api/files/{folder}/content")
async def file_put(folder: str, path: str, request: Request, mtime: int | None = None, _: str = Depends(auth)):
    try:
        return store.file_put(folder, path, await request.body(), mtime)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/files/{folder}/content")
def file_del(folder: str, path: str, mtime: int | None = None, _: str = Depends(auth)):
    store.file_delete(folder, path, mtime)
    return {"ok": True}


@app.get("/api/events")
def events(after: int = 0, _: str = Depends(auth)):
    return store.events(after)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    import re
    # ?v= follows the installed file, so a browser that cached the old app.js takes the new one after every deploy.
    html = re.sub(r'/static/([\w.-]+)\?v=\w+', lambda m: f"/static/{m[1]}?v={int((STATIC / m[1]).stat().st_mtime)}" if (STATIC / m[1]).is_file() else m[0],
                  (STATIC / "index.html").read_text("utf-8"))
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

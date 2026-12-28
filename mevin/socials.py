"""Bots in Telegram and Slack. Each Mevin bot can have its own Telegram bot and Slack app: people talk to it in direct
messages and, in groups and channels, by mentioning it; every conversation is a chat of that bot. The bot posts to the
channels it was given (social_post) and sends the results of its scheduled runs to its report channel.
Telegram needs only the core packages; Slack (Socket Mode) needs the extra: pip install "mevin[socials]"."""
import asyncio
import collections
import hashlib
import hmac
import importlib.util
import json
import logging
import re
import time

import httpx

from . import config
from .tools import P, make_tool
from .vault import Vault

log = logging.getLogger(__name__)


class _HideBotToken(logging.Filter):
    """httpx logs request URLs, and a Telegram URL carries the bot's token."""

    def filter(self, record):
        if "api.telegram.org/bot" in str(record.msg) or any("api.telegram.org/bot" in str(a) for a in record.args or ()):
            record.msg, record.args = re.sub(r"/bot[^/\s]+/", "/bot***/", record.getMessage()), ()
        return True


logging.getLogger("httpx").addFilter(_HideBotToken())
TITLE = {"telegram": "Telegram", "slack": "Slack"}
TOKENS = {"telegram": ("token",), "slack": ("botToken", "appToken")}
CHUNK = {"telegram": 4000, "slack": 3900}


def slack_available() -> bool:
    return all(importlib.util.find_spec(m) is not None for m in ("slack_sdk", "aiohttp"))


def _ids(v) -> list:
    return [x for x in re.split(r"[\s,]+", str(v or "")) if x]


def clean(cfg) -> dict:
    """The socials part of a bot profile as it is stored: token fields name vault entries, never hold the tokens."""
    cfg = cfg if isinstance(cfg, dict) else {}
    out = {}
    for p, keys in TOKENS.items():
        c = cfg.get(p) if isinstance(cfg.get(p), dict) else {}
        if all(str(c.get(k) or "").strip() for k in keys):
            out[p] = {**{k: str(c[k]).strip()[:80] for k in keys}, "allowed": " ".join(_ids(c.get("allowed")))[:2000]}
    chans = []
    for c in cfg.get("channels") or []:
        if not isinstance(c, dict) or c.get("platform") not in TITLE:
            continue
        name, cid = re.sub(r"\s+", "-", str(c.get("name") or "").strip())[:40], str(c.get("id") or "").strip()[:64]
        if name and cid and all(x["name"] != name for x in chans):
            chans.append({"name": name, "platform": c["platform"], "id": cid})
    out["channels"] = chans[:30]
    rep = str(cfg.get("report") or "")
    out["report"] = rep if any(c["name"] == rep for c in chans) else ""
    return out


async def tg_call(token: str, method: str, tries: int = 4, **kw) -> dict:
    """A request that never got through (proxy or connection error) is safe to repeat: the proxy then tries other routes."""
    for i in range(tries):
        try:
            async with httpx.AsyncClient(timeout=70) as cl:
                r = await cl.post(f"https://api.telegram.org/bot{token}/{method}", json=kw)
            return r.json()
        except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout):
            if i == tries - 1:
                raise
            await asyncio.sleep(2 * (i + 1))


WEBHOOKS = {}  # url key -> (secret token, update handler, lock that keeps the updates in order) of the Telegram bots that receive by webhook
_UPDATES = set()
_SEEN = {}  # webhook secret (one per bot token) -> the latest update ids, so that a repeated delivery is dropped


def webhook_base(settings: dict) -> str:
    """The public https address Telegram can post to; empty: the bots poll."""
    for u in (config.PUBLIC_URL, str(settings.get("publicUrl") or "")):
        if u.startswith("https://"):
            return u.rstrip("/")
    return ""


async def _handle_update(handle, u: dict, lock):
    async with lock:
        await _handle(handle, u)


async def _handle(handle, u: dict):
    try:
        await handle(u)
    except Exception as e:
        log.warning("telegram: update %s from %s not handled: %s", u.get("update_id"), ((u.get("message") or {}).get("from") or {}).get("id"), e)


def webhook_hook(key: str, secret: str):
    """The bot behind a webhook address, only for the caller that knows its secret token."""
    hook = WEBHOOKS.get(key)
    return hook if hook and hmac.compare_digest(hook[0].encode(), secret.encode()) else None


async def drain_webhooks(timeout: float = 30):
    """Telegram does not send an acknowledged update again, so shutdown waits for the queued ones."""
    if _UPDATES:
        _, left = await asyncio.wait(set(_UPDATES), timeout=timeout)
        if left:
            log.warning("telegram: %d updates not handled before shutdown", len(left))


def webhook_update(hook, u: dict):
    seen, uid = _SEEN.setdefault(hook[0], collections.deque(maxlen=1000)), u.get("update_id")
    if uid is not None:
        if uid in seen:
            return
        seen.append(uid)
    task = asyncio.get_running_loop().create_task(_handle_update(hook[1], u, hook[2]))
    _UPDATES.add(task)
    task.add_done_callback(_UPDATES.discard)


async def tg_listen(key: str, token: str, base: str, call, handle, on_mode, alive=lambda: True, every: float = 60, state: dict | None = None):
    """Receives a bot's updates while alive(): by webhook when there is a public address, by long polling when there is
    none or Telegram cannot deliver to it. call(method, **kw) returns the result and raises RuntimeError on a refusal."""
    why = ""
    if base:
        secret = hmac.new(config.SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()
        WEBHOOKS[key] = (secret, handle, asyncio.Lock())
        try:
            since, failed = int(time.time()), 0
            await call("setWebhook", url=f"{base}/api/telegram/{key}", secret_token=secret, allowed_updates=["message"], max_connections=1)
            on_mode("webhook")
            while alive():
                await asyncio.sleep(every)
                info = await call("getWebhookInfo")
                stuck = info.get("pending_update_count") and info.get("last_error_date", 0) >= since
                failed = failed + 1 if stuck else 0
                if failed >= 2:
                    why = str(info.get("last_error_message") or "")
                    break
            else:
                await call("deleteWebhook")
                return
        except RuntimeError as e:
            why = str(e)
        finally:
            WEBHOOKS.pop(key, None)
        log.warning("telegram %s: webhook does not work, polling instead: %s", key, why)
    await call("deleteWebhook")
    on_mode("опрос")
    state = {} if state is None else state  # the offset outlives a reconnect, so handled updates do not come again
    while alive():
        for u in await call("getUpdates", offset=state.get("offset", 0), timeout=50, allowed_updates=["message"]):
            state["offset"] = u["update_id"] + 1
            await _handle(handle, u)


class Conn:
    """One bot on one platform."""
    platform = ""

    def __init__(self, hub, bot: dict):
        self.hub, self.bot = hub, bot
        self.cfg = (bot.get("socials") or {}).get(self.platform) or {}
        self.status, self.ready, self.task = "запускается", False, None

    def secret(self, key):
        return self.hub.secret(self.cfg.get(key))

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self._keep())

    def stop(self):
        if self.task:
            self.task.cancel()

    async def _keep(self):
        while True:
            try:
                return await self.run()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.ready, self.status = False, f"ошибка: {e}"[:300]
                log.warning("%s %s: %s", self.platform, self.bot.get("name"), e)
                await asyncio.sleep(30)

    async def run(self):
        raise NotImplementedError

    async def say(self, conv, text: str, reply=None):
        raise NotImplementedError

    def key(self, conv, thread=None) -> str:
        return f"{self.platform}:{self.bot['id']}:{conv}:{thread or ''}"

    async def deliver(self, conv, uid, who: str, text: str, group: bool, thread=None, reply=None):
        reply = reply or thread
        if all(b["id"] != self.bot["id"] for b in self.hub.bots()):
            return  # the bot was deleted; the next sync stops this connection
        if str(uid) not in set(_ids(self.cfg.get("allowed"))):
            return await self.say(conv, f"Нет доступа. Ваш id: {uid}. Добавьте его в Mevin → Боты → {self.bot.get('name')} → {TITLE[self.platform]}.", reply)
        key = self.key(conv, thread)
        if text in ("/new", "/start"):
            self.hub.forget(key)
            return await self.say(conv, "Новый разговор. Пишите задачу.", reply)
        cid = self.hub.chat_for(key, self.bot, f"{self.bot.get('name')} · {TITLE[self.platform]}")
        msg = f"[{TITLE[self.platform]} · {who}{' · в группе' if group else ''}] {text}"
        runner = self.hub.runner
        if cid in runner.running():
            runner.send(cid, msg)
            return await self.say(conv, "Добавил к текущей задаче, ответ придёт, когда агент закончит.", reply)
        loop = asyncio.get_running_loop()
        def done(status, final):
            if status != "superseded":  # the answer to the agent's question continues the task under a new callback
                loop.create_task(self.say(conv, final or status, reply))
        if not runner.send(cid, msg, on_done=done):
            return await self.say(conv, "Не получилось запустить агента.", reply)
        loop.create_task(self.hub.watch_question(self, conv, reply, cid))


class TelegramConn(Conn):
    platform = "telegram"

    def __init__(self, hub, bot):
        super().__init__(hub, bot)
        self.username, self.me, self.token, self.webhook = "", None, None, False
        self.poll = {}

    async def call(self, method, **kw):
        r = await tg_call(self.secret("token"), method, **kw)
        if not r.get("ok"):
            raise RuntimeError("Telegram: " + str(r.get("description") or "запрос не принят"))
        return r.get("result")

    async def run(self):
        self.token = self.secret("token")
        if not self.token:
            self.status = "нет токена в сейфе"
            return
        me = await self.call("getMe")
        self.username, self.me = me.get("username") or "", me.get("id")

        def on_mode(mode):
            self.ready, self.webhook, self.status = True, mode == "webhook", f"работает: @{self.username} · {mode}"
        await tg_listen(self.bot["id"], self.token, webhook_base(self.hub.store.settings()), self.call, self.handle, on_mode, state=self.poll)

    async def say(self, conv, text, reply=None):
        text = (text or "").strip() or "Готово."
        for i in range(0, len(text), CHUNK["telegram"]):
            kw = {"reply_parameters": {"message_id": int(reply), "allow_sending_without_reply": True}} if reply else {}
            await self.call("sendMessage", chat_id=conv, text=text[i:i + CHUNK["telegram"]], **kw)

    async def handle(self, u):
        m = u.get("message") or {}
        text, chat, fr = (m.get("text") or m.get("caption") or "").strip(), m.get("chat") or {}, m.get("from") or {}
        if not chat.get("id") or not text or fr.get("is_bot"):
            return
        group = chat.get("type") != "private"
        cmd = re.match(r"^(/\w+)@(\w+)", text)
        if cmd:  # /new@this_bot; a command for another bot is not ours
            if cmd.group(2).casefold() != self.username.casefold():
                return
            text = cmd.group(1) + text[cmd.end():]
        elif group:
            mention = "@" + self.username
            if self.username and mention.casefold() in text.casefold():
                text = re.sub(re.escape(mention), "", text, flags=re.I).strip()
            elif ((m.get("reply_to_message") or {}).get("from") or {}).get("id") != self.me:
                return
        who = "@" + fr["username"] if fr.get("username") else (fr.get("first_name") or str(fr.get("id")))
        await self.deliver(chat["id"], fr.get("id"), who, text.strip(), group, reply=m.get("message_id") if group else None)


class SlackConn(Conn):
    platform = "slack"

    def __init__(self, hub, bot, web=None):
        super().__init__(hub, bot)
        self.web, self.me, self.seen = web, None, collections.deque(maxlen=500)

    async def run(self):
        from slack_sdk.socket_mode.aiohttp import SocketModeClient
        from slack_sdk.socket_mode.response import SocketModeResponse
        from slack_sdk.web.async_client import AsyncWebClient
        bot, app = self.secret("botToken"), self.secret("appToken")
        if not bot or not app:
            self.status = "нет токенов в сейфе"
            return
        self.web = AsyncWebClient(token=bot)
        auth = await self.web.auth_test()
        self.me = auth["user_id"]
        client = SocketModeClient(app_token=app, web_client=self.web)

        async def listener(cl, req):
            await cl.send_socket_mode_response(SocketModeResponse(envelope_id=req.envelope_id))
            if req.type == "events_api":
                asyncio.get_running_loop().create_task(self.handle_safe((req.payload or {}).get("event") or {}))
        client.socket_mode_request_listeners.append(listener)
        await client.connect()
        self.ready, self.status = True, "работает: @" + str(auth.get("user") or "")
        try:
            await asyncio.Event().wait()
        finally:
            self.ready = False
            await client.close()

    async def handle_safe(self, ev):
        try:
            await self.handle(ev)
        except Exception as e:
            log.warning("slack %s: %s", self.bot.get("name"), e)

    async def say(self, conv, text, reply=None):
        text = (text or "").strip() or "Готово."
        for i in range(0, len(text), CHUNK["slack"]):
            await self.web.chat_postMessage(channel=conv, text=text[i:i + CHUNK["slack"]], **({"thread_ts": reply} if reply else {}))

    async def handle(self, ev):
        uid, ch, ts, thread = ev.get("user"), ev.get("channel"), ev.get("ts"), ev.get("thread_ts")
        if ev.get("bot_id") or ev.get("subtype") or not uid or uid == self.me or not ch or ts in self.seen:
            return
        im = ev.get("channel_type") == "im"
        if ev.get("type") == "app_mention":
            thread = thread or ts
        elif ev.get("type") != "message" or not (im or thread and self.hub.known(self.key(ch, thread))):
            return  # in a channel the bot answers a mention, and then everything in that thread
        self.seen.append(ts)  # a mention in a thread comes twice: as app_mention and as message
        text = re.sub(rf"<@{re.escape(self.me or '')}>", "", ev.get("text") or "").strip()
        if text:
            await self.deliver(ch, uid, f"<@{uid}>", text, not im, thread=thread)


class Hub:
    """Starts and stops the bots' connections as their profiles change; maps conversations to chats."""
    KINDS = {"telegram": TelegramConn, "slack": SlackConn}

    def __init__(self, store, runner):
        self.store, self.runner, self.conns = store, runner, {}
        self.file = store.root / "socials.json"
        try:
            self.map = json.loads(self.file.read_text("utf-8")) if self.file.is_file() else {}
        except ValueError:
            log.warning("socials: %s is damaged, conversations start new chats", self.file)
            self.map = {}

    def secret(self, name):
        e = Vault(self.store.root).get(name) if name else None
        return e.get("secret") if e else None

    def bots(self) -> list:
        from .bots import bots
        return [b for b in bots(self.store.settings()) if b.get("socials")]

    def _sig(self, bot, p) -> str:
        cfg = bot["socials"][p]
        base = webhook_base(self.store.settings()) if p == "telegram" else ""
        return hashlib.sha256(json.dumps([cfg, [self.secret(cfg.get(k)) for k in TOKENS[p]], base]).encode()).hexdigest()

    def sync(self):
        want = {(b["id"], p): b for b in self.bots() for p in TITLE if b["socials"].get(p)}
        for k in list(self.conns):
            if k not in want or self.conns[k][0] != self._sig(want[k], k[1]):
                c = self.conns.pop(k)[1]
                c.stop()
                if getattr(c, "webhook", False) and (k not in want or self.secret(want[k]["socials"][k[1]].get("token")) != c.token):
                    asyncio.get_running_loop().create_task(self._unhook(c.token))
        for k, b in want.items():
            if k in self.conns:
                self.conns[k][1].bot = b
                continue
            c = self.KINDS[k[1]](self, b)
            if k[1] == "slack" and not slack_available():
                c.status = 'нужен модуль: pip install "mevin[socials]"'
            else:
                c.start()
            self.conns[k] = (self._sig(b, k[1]), c)

    async def _unhook(self, token):
        try:
            await tg_call(token, "deleteWebhook")
        except Exception as e:
            log.warning("telegram: webhook not removed: %s", type(e).__name__)

    async def loop(self):
        while True:
            try:
                self.sync()
            except Exception as e:
                log.warning("socials: %s", e)
            await asyncio.sleep(15)

    def stop(self):
        for _, c in self.conns.values():
            c.stop()

    def status(self) -> dict:
        out = {}
        for (bid, p), (_, c) in self.conns.items():
            out.setdefault(bid, {})[p] = c.status
        return out

    def _save(self):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.map), "utf-8")
        tmp.replace(self.file)

    def known(self, key) -> bool:
        return key in self.map

    def forget(self, key):
        """The next message of this conversation starts a new chat; the conversation itself stays known (a Slack thread keeps its replies)."""
        if self.map.get(key):
            self.map[key] = None
            self._save()

    def chat_for(self, key: str, bot: dict, title: str) -> str:
        cid = self.map.get(key)
        if not cid or self.store.chat(cid) is None:
            cid = self.store.create_chat(title)["id"]
            # Not a sub-agent chat, so it can ask the user and request approvals; "social" keeps it out of the owner's memory.
            self.runner.update(cid, lambda c: c.update(agentId=bot["id"], social=key.split(":", 1)[0]))
            self.map[key] = cid
            self._save()
        return cid

    async def watch_question(self, conn, conv, reply, cid):
        asked = None
        while True:
            await asyncio.sleep(3)
            w = (self.store.chat(cid) or {}).get("waiting")
            if w and w != asked:
                asked = w
                q = (w.get("question") or w.get("text") or json.dumps(w, ensure_ascii=False)) if isinstance(w, dict) else str(w)
                opts = w.get("options") if isinstance(w, dict) else None
                if q.startswith("Подтверждение в «Нужно вам»"):  # Runner.block: only the panel grants an approval
                    await conn.say(conv, q + "\nПодтвердите в веб-панели Mevin, раздел «Нужно вам».", reply)
                    continue
                await conn.say(conv, "Вопрос агента: " + q + ("\n" + "\n".join(f"• {o}" for o in opts) if opts else "") + "\nОтветьте сообщением.", reply)
            if cid not in self.runner.running() and not w:
                return

    async def post(self, bot_id: str, name: str, text: str):
        b = next((x for x in self.bots() if x["id"] == bot_id), None)
        chans = (b or {}).get("socials", {}).get("channels") or []
        ch = next((c for c in chans if c["name"] == name), None)
        if not ch:
            raise ValueError(f"Нет канала «{name}». Есть: {', '.join(c['name'] for c in chans) or 'нет'}")
        c = (self.conns.get((bot_id, ch["platform"])) or (None, None))[1]
        if not c or not c.ready:
            raise RuntimeError(f"{TITLE[ch['platform']]} у бота не подключён" + (f": {c.status}" if c else ""))
        await c.say(ch["id"], text)

    async def send_to(self, to: dict, text: str, wait: float = 5):
        """Posts into the conversation a schedule was made in; a bot that is still connecting after a restart gets a minute."""
        if not to["bot"]:
            token = self.secret("telegram")
            if not token:
                raise RuntimeError("нет токена Telegram в сейфе")
            for i in range(0, len(text), CHUNK["telegram"]):
                r = await tg_call(token, "sendMessage", chat_id=to["chat"], text=text[i:i + CHUNK["telegram"]])
                if not r.get("ok"):
                    raise RuntimeError("Telegram: " + str(r.get("description") or "запрос не принят"))
            return
        for attempt in range(13):
            c = (self.conns.get((to["bot"], to["platform"])) or (None, None))[1]
            if c and c.ready:
                return await c.say(to["chat"], text, to.get("thread") or None)
            if attempt < 12:
                await asyncio.sleep(wait)
        raise RuntimeError(f"{TITLE[to['platform']]} у бота не подключён" + (f": {c.status}" if c else ""))

    def deliver_result(self, to: dict, chat_id: str, title: str, status: str, final: str):
        """The result of a scheduled run goes back to the conversation that asked for it."""
        if status == "superseded":
            return
        text = final or "Готово." if status == "ok" else f"{title}: {'остановлено' if status == 'stopped' else 'ошибка'}\n\n{final or ''}".strip()

        async def go():
            try:
                await self.send_to(to, text)
            except Exception as e:
                log.warning("socials delivery %s: %s", title, e)
                self.store.add_event("error", chat_id, title, f"Не отправлено в {TITLE[to['platform']]}: {e}")
        asyncio.get_running_loop().create_task(go())

    def report(self, bot_id: str, title: str, status: str, final: str):
        """The result of a bot's scheduled run goes to its report channel, when it has one."""
        b = next((x for x in self.bots() if x["id"] == bot_id), None)
        name = ((b or {}).get("socials") or {}).get("report")
        if not name:
            return

        async def go():
            try:
                word = {"ok": "готово", "error": "ошибка", "stopped": "остановлено"}.get(status, status)
                await self.post(bot_id, name, f"{title}: {word}\n\n{final or ''}".strip())
            except Exception as e:
                log.warning("socials report %s: %s", bot_id, e)
        asyncio.get_running_loop().create_task(go())


def conversation(store, chat_id) -> tuple[str, bool]:
    """The top chat of chat_id (a sub-agent leads to its parent) and whether it is a Telegram/Slack conversation."""
    for _ in range(8):
        c = store.chat(chat_id) or {}
        if not c.get("parentId"):
            return chat_id, bool(c.get("social"))
        chat_id = c["parentId"]
    return chat_id, False


def origin(store, chat_id) -> dict | None:
    """The Telegram/Slack conversation behind a chat: where a schedule made in it can send its results."""
    top = conversation(store, chat_id)[0]
    for name in ("socials.json", "telegram.json"):
        try:
            found = json.loads((store.root / name).read_text("utf-8"))
        except (OSError, ValueError):
            continue
        key = next((k for k, v in found.items() if v == top), None)
        if key is None:
            continue
        if name == "telegram.json":  # the main bot's map: Telegram chat id -> chat
            return {"platform": "telegram", "bot": "", "chat": key, "thread": ""}
        platform, bot, conv, thread = key.split(":", 3)
        return {"platform": platform, "bot": bot, "chat": conv, "thread": thread}
    return None


def guard_tools(store, chat_id, tools: list) -> list:
    """Other people talk to a social bot, so it reads only its own conversation, not the owner's chats."""
    top, social = conversation(store, chat_id)
    if not social:
        return tools
    out = []
    for t in tools:
        if t.name == "chat_search":
            continue
        if t.name == "chat_read":
            async def read(a, run=t.run):
                if conversation(store, a.get("chat_id") or "")[0] != top:
                    return "Ошибка: из Telegram и Slack можно читать только этот разговор и его подзадачи."
                return await run(a)
            t = make_tool(t.name, t.description, t.params, t.required, read)
        out.append(t)
    return out


def social_tools(hub, prof: dict | None) -> list:
    chans = (((prof or {}).get("socials") or {}).get("channels") or []) if (prof or {}).get("bot") else []
    if not hub or not chans:
        return []

    async def post(a):
        await hub.post(prof["id"], a.get("channel") or "", a.get("text") or "")
        return f"Отправлено в {a.get('channel')}."
    return [make_tool("social_post", "Написать сообщение в канал Telegram или Slack, который тебе выдали: "
                      + ", ".join(f"{c['name']} ({TITLE[c['platform']]})" for c in chans)
                      + ". Отвечать собеседнику так не нужно: твой итоговый ответ уйдёт в его разговор сам.",
                      {"channel": {"type": "string", "enum": [c["name"] for c in chans]}, "text": P("string", "Текст сообщения")},
                      ["channel", "text"], post)]

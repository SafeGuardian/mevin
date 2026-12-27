"""Telegram bot: each Telegram chat is a Mevin chat; the agent's final answer (or its question) goes back to Telegram."""
import asyncio
import json
import logging

from .socials import tg_call, tg_listen, webhook_base
from .vault import Vault

log = logging.getLogger(__name__)


class Telegram:
    def __init__(self, store, runner):
        self.store, self.runner, self.polls = store, runner, {}
        self.file = store.root / "telegram.json"
        self.map = json.loads(self.file.read_text()) if self.file.is_file() else {}

    def token(self):
        e = Vault(self.store.root).get("telegram")
        return e.get("secret") if e else None

    def allowed(self) -> set:
        return {x.strip() for x in str(self.store.settings().get("telegramAllowed") or "").replace(",", " ").split() if x.strip()}

    async def say(self, tok, chat, text):
        text = (text or "").strip() or "Готово."
        for i in range(0, len(text), 4000):
            await tg_call(tok, "sendMessage", chat_id=chat, text=text[i:i + 4000])

    async def loop(self):
        while True:
            tok = self.token()
            if not tok:
                await asyncio.sleep(30)
                continue

            async def call(method, **kw):
                r = await tg_call(tok, method, **kw)
                if not r.get("ok"):
                    raise RuntimeError("Telegram: " + str(r.get("description") or "запрос не принят"))
                return r.get("result")
            try:
                base = webhook_base(self.store.settings())
                await tg_listen("main", tok, base, call, lambda u: self.handle(tok, u), lambda mode: log.info("telegram: %s", mode),
                                alive=lambda: self.token() == tok and webhook_base(self.store.settings()) == base,
                                state=self.polls.setdefault(tok, {}))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("telegram: %s", e)
                await asyncio.sleep(10)

    async def handle(self, tok, u):
        m = u.get("message") or {}
        text, chat, uid = (m.get("text") or m.get("caption") or "").strip(), (m.get("chat") or {}).get("id"), (m.get("from") or {}).get("id")
        if not chat or not text:
            return
        if str(uid) not in self.allowed():
            return await self.say(tok, chat, f"Нет доступа. Ваш id: {uid}. Добавьте его в Mevin → Настройки → Telegram.")
        if text in ("/new", "/start"):
            self.map.pop(str(chat), None)
            self.file.write_text(json.dumps(self.map))
            return await self.say(tok, chat, "Новый чат. Пишите задачу.")
        cid = self.map.get(str(chat))
        if not cid or self.store.chat(cid) is None:
            cid = self.store.create_chat("Telegram")["id"]
            self.map[str(chat)] = cid
            self.file.write_text(json.dumps(self.map))
        if cid in self.runner.running():
            self.runner.send(cid, text)
            return await self.say(tok, chat, "Добавил к текущей задаче, ответ придёт, когда агент закончит.")
        loop = asyncio.get_running_loop()
        if not self.runner.send(cid, text, on_done=lambda status, final: loop.create_task(self.say(tok, chat, final or status))):
            return await self.say(tok, chat, "Не получилось запустить агента.")
        loop.create_task(self.watch_question(tok, chat, cid))

    async def watch_question(self, tok, chat, cid):
        asked = None
        while True:
            await asyncio.sleep(3)
            c = self.store.chat(cid) or {}
            w = c.get("waiting")
            if w and w != asked:
                asked = w
                q = w.get("question") or w.get("text") or json.dumps(w, ensure_ascii=False) if isinstance(w, dict) else str(w)
                opts = w.get("options") if isinstance(w, dict) else None
                await self.say(tok, chat, "Вопрос агента: " + q + ("\n" + "\n".join(f"• {o}" for o in opts) if opts else "") + "\nОтветьте сообщением.")
            if cid not in self.runner.running() and not w:
                return

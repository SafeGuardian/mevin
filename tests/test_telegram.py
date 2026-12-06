import asyncio

from mevin import telegram
from mevin.store import Store
from mevin.vault import Vault


class FakeRunner:
    def __init__(self):
        self.sent, self.busy = [], set()

    def running(self):
        return list(self.busy)

    def send(self, cid, text, on_done=None):
        self.sent.append((cid, text))
        if on_done:
            on_done("ok", "Ответ агента")
        return True


def test_telegram_routes_messages(tmp_path, monkeypatch):
    st = Store(tmp_path)
    Vault(tmp_path).put({"name": "telegram", "kind": "token", "secret": "123:abc"}, 1)
    st.save_settings({**st.settings(), "telegramAllowed": "42"})
    out = []

    async def fake(tok, method, **kw):
        out.append((method, kw))
        return {"ok": True}
    monkeypatch.setattr(telegram, "tg_call", fake)
    r = FakeRunner()
    tg = telegram.Telegram(st, r)

    async def go():
        tok = tg.token()
        await tg.handle(tok, {"message": {"text": "привет", "chat": {"id": 7}, "from": {"id": 99}}})
        assert "Ваш id: 99" in out[-1][1]["text"] and not r.sent
        await tg.handle(tok, {"message": {"text": "сделай X", "chat": {"id": 7}, "from": {"id": 42}}})
        await asyncio.sleep(0.05)
        cid = tg.map["7"]
        assert r.sent == [(cid, "сделай X")] and st.chat(cid)["title"] == "Telegram"
        assert out[-1][1] == {"chat_id": 7, "text": "Ответ агента"}
        r.busy.add(cid)
        await tg.handle(tok, {"message": {"text": "ещё", "chat": {"id": 7}, "from": {"id": 42}}})
        assert r.sent[-1] == (cid, "ещё") and "Добавил" in out[-1][1]["text"]
        for t in asyncio.all_tasks() - {asyncio.current_task()}:
            t.cancel()
    asyncio.run(go())

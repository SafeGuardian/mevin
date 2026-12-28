import asyncio

from mevin import socials
from mevin.scheduler import Scheduler, task_tools
from mevin.store import Store
from mevin.vault import Vault


class FakeRunner:
    def __init__(self, st):
        self.st, self.sent, self.busy = st, [], set()

    def running(self):
        return list(self.busy)

    def update(self, cid, fn):
        c = self.st.chat(cid)
        fn(c)
        self.st.save_chat(c)
        return c

    def send(self, cid, text, on_done=None, task_title=None):
        self.sent.append((cid, text))
        if on_done:
            on_done("ok", "Ответ агента")
        return True


class FakeWeb:
    def __init__(self):
        self.out = []

    async def chat_postMessage(self, **kw):
        self.out.append(kw)


BOT = {"id": "botX", "bot": True, "name": "Новости", "chatId": "main-chat",
       "socials": socials.clean({"telegram": {"token": "tg-news", "allowed": "42"},
                                 "slack": {"botToken": "sl-bot", "appToken": "sl-app", "allowed": "U1, U2"},
                                 "channels": [{"name": "news", "platform": "telegram", "id": "-100500"},
                                              {"name": "releases", "platform": "slack", "id": "C9"},
                                              {"name": "bad", "platform": "irc", "id": "#x"}],
                                 "report": "releases"})}


def setup(tmp_path):
    st = Store(tmp_path)
    st.save_settings({**st.settings(), "agents": [BOT]})
    Vault(tmp_path).put({"id": "e1", "name": "tg-news", "kind": "token", "secret": "123:abc"}, 1)
    return st, FakeRunner(st)


def stop_tasks():
    for t in asyncio.all_tasks() - {asyncio.current_task()}:
        t.cancel()


def test_clean_keeps_only_known_platforms_and_vault_names():
    c = BOT["socials"]
    assert c["telegram"] == {"token": "tg-news", "allowed": "42"} and c["slack"]["allowed"] == "U1 U2"
    assert [x["name"] for x in c["channels"]] == ["news", "releases"] and c["report"] == "releases"
    assert socials.clean({"slack": {"botToken": "x"}, "report": "nope"}) == {"channels": [], "report": ""}


def test_telegram_dm_group_mention_and_access(tmp_path, monkeypatch):
    st, r = setup(tmp_path)
    out = []

    async def fake(tok, method, **kw):
        out.append((tok, method, kw))
        return {"ok": True, "result": {}}
    monkeypatch.setattr(socials, "tg_call", fake)
    hub = socials.Hub(st, r)
    c = socials.TelegramConn(hub, BOT)
    c.username, c.me = "news_bot", 777

    async def go():
        await c.handle({"message": {"text": "привет", "chat": {"id": 7, "type": "private"}, "from": {"id": 99}}})
        assert "Ваш id: 99" in out[-1][2]["text"] and out[-1][0] == "123:abc" and not r.sent
        await c.handle({"message": {"text": "сводка", "chat": {"id": 7, "type": "private"}, "from": {"id": 42, "username": "av"}}})
        await asyncio.sleep(0.01)
        cid = hub.map["telegram:botX:7:"]
        assert r.sent == [(cid, "[Telegram · @av] сводка")] and out[-1][2] == {"chat_id": 7, "text": "Ответ агента"}
        chat = st.chat(cid)
        assert chat["agentId"] == "botX" and not chat.get("parentId") and chat["social"] == "telegram"
        await c.handle({"message": {"text": "без упоминания", "chat": {"id": -5, "type": "group"}, "from": {"id": 42}}})
        await c.handle({"message": {"text": "/new@other_bot", "chat": {"id": -5, "type": "group"}, "from": {"id": 42}}})
        assert len(r.sent) == 1
        await c.handle({"message": {"message_id": 11, "text": "@News_Bot что нового?", "chat": {"id": -5, "type": "group"}, "from": {"id": 42, "first_name": "A"}}})
        await asyncio.sleep(0.01)
        assert r.sent[-1][1] == "[Telegram · A · в группе] что нового?" and out[-1][2]["reply_parameters"]["message_id"] == 11
        await c.handle({"message": {"message_id": 12, "text": "а ещё?", "chat": {"id": -5, "type": "group"}, "from": {"id": 42}, "reply_to_message": {"from": {"id": 777}}}})
        await asyncio.sleep(0.01)
        assert r.sent[-1][0] == hub.map["telegram:botX:-5:"] and len(r.sent) == 3
        await c.handle({"message": {"text": "/new", "chat": {"id": 7, "type": "private"}, "from": {"id": 42}}})
        assert hub.map["telegram:botX:7:"] is None
        await c.handle({"message": {"text": "снова", "chat": {"id": 7, "type": "private"}, "from": {"id": 42}}})
        await asyncio.sleep(0.01)
        assert hub.map["telegram:botX:7:"] not in (None, cid)
        stop_tasks()
    asyncio.run(go())


def test_slack_mention_thread_dm_and_dedupe(tmp_path):
    st, r = setup(tmp_path)
    hub = socials.Hub(st, r)
    web = FakeWeb()
    c = socials.SlackConn(hub, BOT, web=web)
    c.me = "UBOT"

    async def go():
        await c.handle({"type": "message", "channel": "C1", "user": "U1", "ts": "1.0", "text": "без упоминания"})
        assert not r.sent
        ev = {"type": "app_mention", "channel": "C1", "user": "U1", "ts": "2.0", "text": "<@UBOT> собери релиз"}
        await c.handle(ev)
        await c.handle({**ev, "type": "message"})
        await asyncio.sleep(0.01)
        assert r.sent == [(hub.map["slack:botX:C1:2.0"], "[Slack · <@U1> · в группе] собери релиз")]
        assert web.out[-1] == {"channel": "C1", "text": "Ответ агента", "thread_ts": "2.0"}
        await c.handle({"type": "message", "channel": "C1", "user": "U2", "ts": "3.0", "thread_ts": "2.0", "text": "и changelog"})
        await c.handle({"type": "message", "channel": "C1", "user": "U2", "ts": "4.0", "thread_ts": "2.0", "text": "свой", "bot_id": "B1"})
        await asyncio.sleep(0.01)
        assert len(r.sent) == 2 and r.sent[-1][0] == hub.map["slack:botX:C1:2.0"]
        await c.handle({"type": "message", "channel": "D1", "channel_type": "im", "user": "U3", "ts": "5.0", "text": "можно?"})
        assert "Ваш id: U3" in web.out[-1]["text"] and len(r.sent) == 2
        await c.handle({"type": "message", "channel": "D1", "channel_type": "im", "user": "U1", "ts": "6.0", "text": "лично"})
        await asyncio.sleep(0.01)
        assert r.sent[-1] == (hub.map["slack:botX:D1:"], "[Slack · <@U1>] лично") and "thread_ts" not in web.out[-1]
        old = hub.map["slack:botX:C1:2.0"]
        await c.handle({"type": "message", "channel": "C1", "user": "U1", "ts": "7.0", "thread_ts": "2.0", "text": "/new"})
        await c.handle({"type": "message", "channel": "C1", "user": "U1", "ts": "8.0", "thread_ts": "2.0", "text": "заново"})
        await asyncio.sleep(0.01)
        assert r.sent[-1][1].endswith("заново") and r.sent[-1][0] == hub.map["slack:botX:C1:2.0"] != old
        stop_tasks()
    asyncio.run(go())


def test_post_report_and_tool(tmp_path, monkeypatch):
    st, r = setup(tmp_path)
    hub = socials.Hub(st, r)
    web = FakeWeb()
    sl = socials.SlackConn(hub, BOT, web=web)
    sl.ready = True
    hub.conns[("botX", "slack")] = ("sig", sl)

    async def go():
        tools = socials.social_tools(hub, BOT)
        assert [t.name for t in tools] == ["social_post"] and tools[0].params["channel"]["enum"] == ["news", "releases"]
        assert await tools[0].run({"channel": "releases", "text": "v1.2 вышла"}) == "Отправлено в releases."
        assert web.out[-1] == {"channel": "C9", "text": "v1.2 вышла"}
        try:
            await tools[0].run({"channel": "news", "text": "x"})
            raise AssertionError("telegram is not connected")
        except RuntimeError as e:
            assert "Telegram у бота не подключён" in str(e)
        hub.report("botX", "Ночная сводка", "ok", "Всё зелёное")
        await asyncio.sleep(0.01)
        assert web.out[-1]["text"] == "Ночная сводка: готово\n\nВсё зелёное"
    asyncio.run(go())
    assert socials.social_tools(hub, {**BOT, "bot": False}) == [] and socials.social_tools(None, BOT) == []


def test_sync_starts_restarts_and_reports_missing_slack(tmp_path, monkeypatch):
    st, r = setup(tmp_path)
    hub = socials.Hub(st, r)
    started = []
    monkeypatch.setattr(socials.Conn, "start", lambda self: started.append(self.platform))
    monkeypatch.setattr(socials, "slack_available", lambda: False)

    async def go():
        hub.sync()
        assert started == ["telegram"] and hub.status()["botX"]["slack"].startswith("нужен модуль")
        hub.sync()
        assert started == ["telegram"]
        v = Vault(tmp_path)
        v.put({**v.get("tg-news"), "secret": "456:def"}, 1)
        hub.sync()
        assert started == ["telegram", "telegram"]
        st.save_settings({**st.settings(), "agents": []})
        hub.sync()
        assert hub.conns == {}
    asyncio.run(go())


def test_social_chats_read_only_their_own_conversation(tmp_path):
    from mevin.tools import make_tool
    st = Store(tmp_path)
    own = st.create_chat("owner")["id"]
    social = st.create_chat("tg")
    social["social"] = "telegram"
    st.save_chat(social)
    sub = st.create_chat("sub")
    sub["parentId"] = social["id"]
    st.save_chat(sub)

    async def run(a):
        return "ok " + a["chat_id"]
    tools = [make_tool("chat_read", "", {}, [], run), make_tool("chat_search", "", {}, [], run), make_tool("x", "", {}, [], run)]
    assert socials.guard_tools(st, own, tools) is tools
    for cid in (social["id"], sub["id"]):
        g = {t.name: t for t in socials.guard_tools(st, cid, tools)}
        assert set(g) == {"chat_read", "x"}
        assert asyncio.run(g["chat_read"].run({"chat_id": social["id"]})) == "ok " + social["id"]
        assert asyncio.run(g["chat_read"].run({"chat_id": sub["id"]})) == "ok " + sub["id"]
        assert asyncio.run(g["chat_read"].run({"chat_id": own})).startswith("Ошибка")


def test_tg_call_repeats_requests_that_did_not_get_through(monkeypatch):
    import httpx
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if len(calls) < 3:
            raise httpx.ProxyError("502 Bad Gateway")
        return httpx.Response(200, json={"ok": True, "result": 1})
    real = httpx.AsyncClient
    monkeypatch.setattr(socials.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    sleep = asyncio.sleep
    monkeypatch.setattr(socials.asyncio, "sleep", lambda s: sleep(0))
    assert asyncio.run(socials.tg_call("T", "sendMessage", chat_id=1, text="x")) == {"ok": True, "result": 1}
    assert calls == ["/botT/sendMessage"] * 3
    calls.clear()
    monkeypatch.setattr(socials.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ProxyError("502"))), **kw))
    try:
        asyncio.run(socials.tg_call("T", "getMe", tries=2))
        raise AssertionError("no error")
    except httpx.ProxyError:
        pass


def test_telegram_webhook_receives_and_falls_back_to_polling(monkeypatch):
    calls, got, modes = [], [], []
    real_sleep = asyncio.sleep

    async def call(method, **kw):
        calls.append((method, kw))
        if method == "setWebhook":
            assert not socials.webhook_hook("b1", "wrong")
            socials.webhook_update(socials.webhook_hook("b1", kw["secret_token"]), {"update_id": 2})
        if method == "getWebhookInfo":
            return {"pending_update_count": 1, "last_error_date": 2**40, "last_error_message": "timeout"}
        if method == "getUpdates":
            return [{"update_id": 3}]
        return True

    async def handle(u):
        got.append(u["update_id"])

    async def go():
        monkeypatch.setattr(socials.asyncio, "sleep", lambda s: real_sleep(0))
        await socials.tg_listen("b1", "123:abc", "https://x.example", call, handle, modes.append, alive=lambda: 3 not in got)
    asyncio.run(go())
    assert calls[0][1]["url"] == "https://x.example/api/telegram/b1" and calls[0][1]["max_connections"] == 1
    assert [m for m, _ in calls] == ["setWebhook", "getWebhookInfo", "getWebhookInfo", "deleteWebhook", "getUpdates"]
    assert got == [2, 3] and modes == ["webhook", "опрос"] and "b1" not in socials.WEBHOOKS


def test_webhook_base_needs_https(monkeypatch):
    monkeypatch.setattr(socials.config, "PUBLIC_URL", "http://127.0.0.1:8030")
    assert socials.webhook_base({}) == ""
    assert socials.webhook_base({"publicUrl": "https://m.example/"}) == "https://m.example"


def test_shutdown_drains_queued_webhook_updates():
    got = []

    async def handle(u):
        await asyncio.sleep(0.01)
        got.append(u["update_id"])

    async def go():
        hook = ("s", handle, asyncio.Lock())
        for i in (11, 12, 13):
            socials.webhook_update(hook, {"update_id": i})
        await socials.drain_webhooks()
    asyncio.run(go())
    assert got == [11, 12, 13]


def test_repeated_webhook_delivery_is_handled_once():
    got = []

    async def handle(u):
        got.append(u["update_id"])

    async def go():
        hook = ("dedupe", handle, asyncio.Lock())
        for i in (21, 21, 22, 21):
            socials.webhook_update(hook, {"update_id": i})
        await socials.drain_webhooks()
    asyncio.run(go())
    assert got == [21, 22]


def test_schedule_made_in_slack_comes_back_to_that_conversation(tmp_path):
    st, r = setup(tmp_path)
    hub = socials.Hub(st, r)
    web = FakeWeb()
    conn = socials.SlackConn(hub, BOT, web)
    conn.ready = True
    hub.conns[("botX", "slack")] = ("", conn)
    r.socials = hub
    sched = Scheduler(st, r)
    talk = hub.chat_for("slack:botX:C1:17.5", BOT, "Новости · Slack")
    tools = {t.name: t for t in task_tools(sched, [BOT], BOT, talk)}
    assert "Slack" in tools["schedule_task"].description and "deliver" in tools["schedule_task"].params
    assert "МОЖЕШЬ" in sched.note(talk)

    async def go():
        assert "чат Slack" in await tools["schedule_task"].run({"title": "Сводка", "prompt": "собери", "schedule": "0 9 * * *"})
        task = sched.list()[0]
        assert task["deliver"] == {"platform": "slack", "bot": "botX", "chat": "C1", "thread": "17.5"}
        run = st.chat(task["chat_id"])
        assert run["social"] == "slack" and not run.get("parentId") and run["agentId"] == "botX"
        assert "уйдёт в Slack" in sched.note(task["chat_id"])
        assert sched.run_now(task["id"])
        await asyncio.sleep(0.01)
        # the delivery replaces the bot's report to its channel
        assert web.out == [{"channel": "C1", "text": "Ответ агента", "thread_ts": "17.5"}]
        sched.save({"title": "Переименована"}, task["id"], deliver={"platform": "slack", "bot": "botX", "chat": "C2", "thread": ""})
        assert sched.get(task["id"])["deliver"]["chat"] == "C1"
        assert sched.resumed(task["chat_id"]) is None
        st.db.execute("UPDATE tasks SET last_status='running'")
        sched.resumed(task["chat_id"])("error", "нет сети")
        await asyncio.sleep(0.01)
        assert web.out[-1]["text"] == "Переименована: ошибка\n\nнет сети" and sched.get(task["id"])["last_status"] == "error"
    asyncio.run(go())


def test_schedule_delivery_to_main_telegram_bot_and_opt_out(tmp_path, monkeypatch):
    st, r = setup(tmp_path)
    Vault(tmp_path).put({"id": "e2", "name": "telegram", "kind": "token", "secret": "9:main"}, 1)
    (tmp_path / "telegram.json").write_text('{"42": "talk"}')
    out = []

    async def fake(token, method, **kw):
        out.append((token, method, kw))
        return {"ok": True}
    monkeypatch.setattr(socials, "tg_call", fake)
    r.socials = socials.Hub(st, r)
    sched = Scheduler(st, r)
    tool = next(t for t in task_tools(sched, [], None, "talk") if t.name == "schedule_task")

    async def go():
        await tool.run({"title": "A", "prompt": "a", "schedule": "every 1d"})
        await tool.run({"title": "B", "prompt": "b", "schedule": "every 1d", "deliver": "none"})
        tasks = {t["title"]: t for t in sched.list()}
        assert tasks["B"]["deliver"] is None
        for t in tasks.values():
            sched.run_now(t["id"])
        await asyncio.sleep(0.01)
        assert out == [("9:main", "sendMessage", {"chat_id": "42", "text": "Ответ агента"})]
    asyncio.run(go())
    assert "deliver" not in next(t for t in task_tools(sched, [], None, "panel-chat") if t.name == "schedule_task").params

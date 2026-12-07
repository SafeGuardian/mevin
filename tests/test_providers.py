import asyncio
import time

import httpx

from mevin import llm, main
from test_api import client  # noqa: F401

PROV = [{"id": "oa", "name": "OpenAI", "type": "openai", "apiKey": "k1", "proxy": "socks5://127.0.0.1:1080"},
        {"id": "an", "name": "Claude", "type": "anthropic", "apiKey": "k2", "models": ["claude-x"]}]


def test_resolve_picks_provider():
    s = {"model": "local:7b", "baseUrl": "http://main/v1", "apiKey": "m", "proxy": "http://p:1", "providers": PROV}
    assert llm.resolve(s)["baseUrl"] == "http://main/v1" and llm.resolve(s)["proxy"] == "http://p:1"
    r = llm.resolve(s, "oa|gpt-4o")
    assert (r["model"], r["baseUrl"], r["apiKey"], r["proxy"]) == ("gpt-4o", "https://api.openai.com/v1", "k1", "socks5://127.0.0.1:1080")
    a = llm.resolve(s, "an|claude-x")
    assert a["baseUrl"] == "https://api.anthropic.com/v1" and llm.headers_for(a)["x-api-key"] == "k2"
    assert llm.resolve(s, "nope|m")["model"] == "nope|m"


def test_list_models_groups(monkeypatch):
    def handler(req):
        if "anthropic" in req.url.host:
            return httpx.Response(401, json={"error": "bad"})
        return httpx.Response(200, json={"data": [{"id": "models/b"}, {"id": "a"}]})
    monkeypatch.setattr(llm, "client", lambda s, t: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    g = asyncio.run(llm.list_models({"baseUrl": "http://main/v1", "providers": PROV}))
    assert g[0]["models"] == ["a", "b"] and g[1]["models"] == ["oa|a", "oa|b"]
    assert g[2]["models"] == ["an|claude-x"] and "error" in g[2]


def test_chat_model_override(client, monkeypatch):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    s = main.store.settings()
    main.store.save_settings({**s, "providers": PROV, "autoMemory": False, "critic": False, "lessons": False})
    seen = []

    async def fake(settings, messages, tools, on_delta=None, reasoning_effort=None, temperature=None):
        seen.append(settings["model"])
        return {"content": "ok", "reasoning": "", "tool_calls": []}
    monkeypatch.setattr(llm, "chat", fake)
    c = client.post("/api/chats", json={"model": "oa|gpt-4o"}).json()
    assert c["model"] == "oa|gpt-4o"
    client.post(f"/api/chats/{c['id']}/send", json={"text": "привет"})
    for _ in range(100):
        if client.get(f"/api/chats/{c['id']}").json()["status"] != "working" and seen:
            break
        time.sleep(0.05)
    assert seen[0] == "oa|gpt-4o"
    assert client.put(f"/api/chats/{c['id']}/model", json={"model": ""}).json()["model"] == ""


def test_market_install(tmp_path, monkeypatch):
    from mevin import market
    from mevin.store import Store
    st = Store(tmp_path)
    mp = {"plugins": [{"name": "docs", "description": "PDF tools", "source": "./plugins/docs"}, {"name": "ext", "source": {"source": "npm"}}]}
    files = {"https://raw.githubusercontent.com/o/r/HEAD/.claude-plugin/marketplace.json": __import__("json").dumps(mp),
             "https://raw.githubusercontent.com/o/r/HEAD/plugins/docs/skills/pdf/SKILL.md": "---\nname: pdf\ndescription: Work with PDF\n---\nUse pypdf.",
             "https://raw.githubusercontent.com/o/r/HEAD/plugins/docs/skills/pdf/ref.md": "extra",
             "https://api.github.com/repos/o/r/git/trees/HEAD?recursive=1": __import__("json").dumps({"tree": [
                 {"path": "plugins/docs/skills/pdf/SKILL.md", "type": "blob", "size": 10}, {"path": "plugins/docs/skills/pdf/ref.md", "type": "blob", "size": 5}]})}

    async def get(self, url, api=False):
        if url not in files:
            raise market.MarketError("404")
        return files[url]
    monkeypatch.setattr(market.Market, "_get", get)
    m = market.Market(st)
    monkeypatch.setattr(m, "sources", lambda: ["o/r"])
    ps = asyncio.run(m.search("pdf"))
    assert [p["name"] for p in ps] == ["docs"] and asyncio.run(m.plugins("o/r"))[1]["repo"] is None
    sk = asyncio.run(m.skills(ps[0]))
    assert sk[0]["name"] == "pdf" and sk[0]["dir"] == "plugins/docs/skills/pdf"
    assert asyncio.run(m.install(sk[0])) == "pdf"
    assert (st.skills_dir / "pdf" / "ref.md").read_text() == "extra" and st.skills()[0]["description"] == "Work with PDF"

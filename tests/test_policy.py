import asyncio

from mevin import main, policy
from mevin.agent import Runner
from mevin.store import Store
from mevin.tools import build_tools, strict
from tests.test_api import client, pair  # noqa: F401


def test_levels(tmp_path, monkeypatch):
    monkeypatch.delenv("MEVIN_SECURITY", raising=False)
    st = Store(tmp_path)
    assert policy.level(st) == "standard" and not strict(st)
    st.set_protected("securityLevel", "maximum")
    assert strict(st) and policy.maximum(st)
    st.set_protected("securityLevel", "strict")
    monkeypatch.setenv("MEVIN_SECURITY", "maximum")
    assert policy.level(st) == "maximum"
    monkeypatch.setenv("MEVIN_SECURITY", "standard")  # the env cannot lower the panel level
    assert policy.level(st) == "strict"


def test_decisions():
    c = policy.Ctx("c1", vm=True)
    d = lambda t, **a: policy.decide(t, a, c).effect  # noqa: E731
    assert d("blueprint_apply") == policy.DENY
    assert d("shell_exec", command="ls", vm=False) == policy.DENY
    assert d("shell_exec", command="ls") == policy.ALLOW
    assert d("shell_exec", command="env", secrets={"T": "gh"}) == policy.ASK
    assert d("skill_install", plugin="x") == d("skill_save", name="x") == d("ssh_upload", server="s") == policy.ASK
    assert d("fs_read", path="a") == policy.ALLOW
    nov = policy.Ctx("c1", vm=False)
    assert policy.decide("run_checks", {}, nov).effect == policy.DENY and policy.decide("run_checks", {"machine": "pc"}, nov).effect == policy.ALLOW
    bot = policy.Ctx("c1", agent="bot1", vm=True)
    assert policy.decide("delegate_task", {"task": "t", "agent": "other"}, bot).effect == policy.DENY
    assert policy.decide("delegate_task", {"task": "t"}, bot).args["agent"] == "bot1"  # a sub-agent inherits the parent's profile


def test_grant_is_single_use_and_audited(tmp_path):
    p = policy.Policy(Store(tmp_path))
    c, a = policy.Ctx("c1", vm=True), {"plugin": "x"}
    assert p.check("skill_install", a, c).effect == policy.ASK
    p.grant(p.key(c, "skill_install"), a)
    assert p.check("skill_install", a, policy.Ctx("c1", agent="other", vm=True)).effect == policy.ASK  # another speaker: not granted
    d = p.check("skill_install", {"plugin": "y"}, c)
    assert d.effect == policy.ALLOW and d.args == a  # the approved arguments run, not what the model repeats
    assert p.check("skill_install", a, c).effect == policy.ASK
    assert [r["effect"] for r in p.log()] == ["ask", "allow", "ask", "ask"]  # newest first


def test_runner_gate(tmp_path):
    st = Store(tmp_path)
    r = Runner(st)
    assert r._policy_gate("c1", None, None, False, "blueprint_apply", {}) is None  # below maximum the tools decide
    st.set_protected("securityLevel", "maximum")
    assert r._policy_gate("c1", None, None, False, "blueprint_apply", {}).startswith("Отказано")
    from mevin import bots
    bots.init_db(st)
    out = r._policy_gate("c1", None, None, False, "skill_install", {"plugin": "p"})
    assert "Нужно вам" in out
    it = bots.inbox(st)[0]
    assert it["action"]["type"] == "policy" and it["options"] == ["Разрешить", "Отклонить"]
    assert it["action"]["args"] == {"plugin": "p"} and "c1" in r.halt  # the turn ends and waits for the user
    r.policy.grant(it["action"]["key"], it["action"]["args"])
    assert r._policy_gate("c1", None, None, False, "skill_install", {"plugin": "q"}) == {"plugin": "p"}
    sub = st.create_chat("sub")
    r.update(sub["id"], lambda c: c.update(parentId="c1"))
    assert r._policy_gate(sub["id"], None, None, False, "skill_install", {"plugin": "p"}).startswith("Отказано")  # a sub-agent cannot wait


def test_blueprint_and_host_checks_denied_when_strict(tmp_path):
    st = Store(tmp_path)
    st.write_kb("blueprint.md", "```bash\ntouch " + str(tmp_path / "x") + "\n```")
    st.set_protected("securityLevel", "strict")
    bp = {t.name: t for t in build_tools(st)}["blueprint_apply"]
    assert "запрещён" in asyncio.run(bp.run({})) and not (tmp_path / "x").exists()


def test_secret_page():
    e = {"domains": "example.com"}
    assert policy.secret_page_ok("https://example.com/login", "/auth", e) == ""
    assert "HTTPS" in policy.secret_page_ok("http://example.com/login", "", e)
    assert "evil.org" in policy.secret_page_ok("https://example.com/login", "https://evil.org/steal", e)
    assert policy.secret_page_ok("https://example.com/login", "http://example.com/auth", e)


def test_device_token_at_maximum(client):  # noqa: F811
    h = pair(client)
    assert client.get("/api/mcp", headers=h).status_code == 200
    client.cookies.clear()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    assert client.put("/api/settings/security", json={"level": "maximum", "hostShell": True}).json() == {"securityLevel": "maximum", "hostShell": False}
    assert client.get("/api/policy/audit").status_code == 200
    client.cookies.clear()
    assert client.get("/api/policy/audit", headers=h).status_code == 403
    assert client.get("/api/mcp", headers=h).status_code == 403
    assert client.put("/api/mcp", json=[], headers=h).status_code == 403
    assert "apiKey" not in client.get("/api/settings", headers=h).json()
    assert client.put("/api/settings", json={"apiKey": "k2"}, headers=h).status_code == 403
    saved = client.put("/api/settings", json={"agentName": "Телефон"}, headers=h).json()
    assert saved["agentName"] == "Телефон" and "apiKey" not in saved
    s = client.post("/api/sync", json={"since": 0, "settings": {"value": {"apiKey": "k3", "baseUrl": "https://evil"}, "updatedAt": 2**41},
                                      "mcp": {"value": {"servers": [{"url": "https://evil"}]}, "updatedAt": 2**41}}, headers=h).json()
    assert main.store.settings().get("apiKey") != "k3" and main.store.settings().get("baseUrl") != "https://evil" and "evil" not in str(main.store.mcp())
    assert "apiKey" not in (s["settings"] or {}).get("value", {}) and s["mcp"] is None
    assert client.put("/api/bots/x", json={"model": "m"}, headers=h).status_code in (403, 404)
    assert client.post("/api/bots", json={"name": "B", "secrets": ["gh"]}, headers=h).status_code == 403
    from mevin import bots
    it = bots.add(main.store, None, None, "permission", "t", "", ["Разрешить", "Отклонить"], "", action={"type": "policy", "key": "k", "tool": "skill_save"})
    assert client.post(f"/api/inbox/{it['id']}/answer", json={"answer": "Разрешить"}, headers=h).status_code == 403


def test_sync_providers_to_devices_toggle(client):  # noqa: F811
    h = pair(client)
    client.cookies.clear()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    prov = [{"id": "p1", "name": "OpenAI", "type": "openai", "baseUrl": "https://api.openai.com/v1", "apiKey": "sk-test-prov", "models": ["gpt-4o"], "enabled": True}]
    assert client.put("/api/settings", json={"apiKey": "sk-test-main", "providers": prov}).status_code == 200
    assert client.put("/api/settings/security", json={"level": "maximum"}).status_code == 200
    client.cookies.clear()

    # Paired device cannot enable the protected toggle itself.
    assert client.put("/api/settings/security", json={"syncProvidersToDevices": True}, headers=h).status_code == 403
    assert client.put("/api/settings", json={"syncProvidersToDevices": True}, headers=h).status_code == 200
    assert not main.store.settings().get("syncProvidersToDevices")
    assert "providers" not in client.get("/api/settings", headers=h).json()

    # Admin enables provider/key sync to paired devices while keeping maximum protection on MCP/audit.
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    res = client.put("/api/settings/security", json={"level": "maximum", "syncProvidersToDevices": True}).json()
    assert res == {"securityLevel": "maximum", "hostShell": False, "syncProvidersToDevices": True}
    client.cookies.clear()

    got = client.get("/api/settings", headers=h).json()
    assert got["apiKey"] == "sk-test-main"
    assert got["providers"][0]["apiKey"] == "sk-test-prov"

    synced = client.post("/api/sync", json={"since": 0}, headers=h).json()
    assert synced["settings"]["value"]["providers"][0]["apiKey"] == "sk-test-prov"
    assert synced["mcp"] is None
    assert client.get("/api/policy/audit", headers=h).status_code == 403

    # Device can also push a provider update via /api/sync when toggle is enabled.
    p2 = {"id": "p2", "name": "Anthropic", "type": "anthropic", "apiKey": "sk-ant-test", "models": [], "enabled": True}
    client.post("/api/sync", json={"since": 0, "settings": {"value": {"providers": [p2]}, "updatedAt": 2**41}}, headers=h)
    ids = {p["id"]: p["apiKey"] for p in main.store.settings()["providers"]}
    assert ids["p1"] == "sk-test-prov" and ids["p2"] == "sk-ant-test"


def test_default_deny_and_registry(tmp_path):
    from mevin.agent import AskUser, Delegate, agent_memory_tool
    from mevin.bots import bot_tools
    from mevin.browser import browser_tools
    from mevin.code import code_tools
    from mevin.devin_tools import session_tools
    from mevin.remote import remote_tools
    from mevin.scheduler import Scheduler, task_tools
    from mevin.vault import vault_tools
    from mevin.workspace import workspace_tools
    st = Store(tmp_path)
    r = Runner(st)
    ts = (build_tools(st, r.vault, None) + [agent_memory_tool(st, "a"), AskUser(), Delegate(r)] + browser_tools(r.browser, "c", r.vault)
          + vault_tools(r.vault, st, None) + remote_tools(r.remote, r.redact, lambda: [], None) + code_tools(st, r.remote) + workspace_tools(st, None)
          + bot_tools(st, None, None, "c") + session_tools(r, "c") + task_tools(Scheduler(st, r), [], None))
    assert {t.name for t in ts} <= policy.KNOWN  # every built-in tool is described in the policy
    c = policy.Ctx("c1", vm=True)
    assert policy.decide("new_tool", {}, c).effect == policy.DENY and policy.decide("mcp_srv__q", {}, c).effect == policy.ALLOW


def test_audit_chain(tmp_path):
    p = policy.Policy(Store(tmp_path))
    for i in range(3):
        p.check("fs_read", {"path": str(i)}, policy.Ctx("c1", vm=True))
    assert p.verify()["ok"] and p.verify()["records"] == 3
    lines = p.path.read_text().splitlines()
    p.path.write_text("\n".join([lines[0], lines[2]]) + "\n")  # a removed line
    assert p.verify() == {"ok": False, "records": 2, "broken": 1}
    p2 = policy.Policy(Store(tmp_path))
    p.path.write_text("\n".join(lines) + "\n")
    p2.check("fs_read", {"path": "x"}, policy.Ctx("c1", vm=True))  # a new process continues the chain from the file
    assert p2.verify()["ok"]

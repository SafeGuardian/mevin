import asyncio
import time

import pytest

from mevin import main
from mevin.store import Store
from mevin.tools import build_tools
from mevin.vault import Vault, site_ok, vault_tools
from tests.test_api import client, pair  # noqa: F401


def run(t, **a):
    return asyncio.run(t.run(a))


def test_device_token_cannot_change_vault_or_security(client):  # noqa: F811
    h = pair(client)
    assert client.put("/api/vault/x", json={"name": "x", "secret": "s"}, headers=h).status_code == 403
    assert client.delete("/api/vault/x", headers=h).status_code == 403
    assert client.put("/api/settings/security", json={"level": "standard"}, headers=h).status_code == 403
    assert client.get("/api/vault/audit", headers=h).status_code == 403
    assert client.get("/api/vault", headers=h).status_code == 200
    client.cookies.clear()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    assert client.put("/api/vault/x", json={"name": "x", "secret": "s"}).status_code == 200
    assert client.put("/api/settings/security", json={"level": "strict", "hostShell": True}).json() == {"securityLevel": "strict", "hostShell": False}
    client.cookies.clear()
    assert client.get("/api/vault", headers=h).status_code == 403
    # the phone's settings sync cannot lower the level
    main.store.save_settings({**main.store.settings(), "securityLevel": "standard", "hostShell": True})
    assert main.store.settings()["securityLevel"] == "strict" and not main.store.settings()["hostShell"]


def test_host_shell_needs_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("MEVIN_HOST_SHELL", "0")
    st, asked = Store(tmp_path), []

    async def confirm(kind, target, command, cwd):
        asked.append((kind, command))
        return "на подтверждении"
    sh = {t.name: t for t in build_tools(st, None, confirm)}["shell_exec"]
    assert run(sh, command="touch x", vm=False) == "на подтверждении" and asked == [("host", "touch x")]
    assert "только командам в VM" in run(sh, command="env", vm=False, secrets={"A": "x"})
    assert "выключены" in run({t.name: t for t in build_tools(st)}["shell_exec"], command="true", vm=False)
    assert not (tmp_path / "x").exists()
    st.set_protected("hostShell", True)
    assert run(sh, command="echo ok", vm=False).startswith("exit 0")
    st.set_protected("securityLevel", "strict")
    assert "запрещены" in run(sh, command="echo ok", vm=False) and len(asked) == 1


def test_shell_timeout_kills_the_whole_tree(tmp_path):
    st = Store(tmp_path)
    sh = {t.name: t for t in build_tools(st)}["shell_exec"]
    t0 = time.time()
    out = run(sh, command=f"(sleep 3; touch {tmp_path}/late) & sleep 30", vm=False, timeout=1)
    assert out.startswith("Таймаут") and time.time() - t0 < 5
    time.sleep(3.5)
    assert not (tmp_path / "late").exists()


def test_scoped_secrets_in_shell(tmp_path):
    from mevin.bots import ScopedVault
    st, v = Store(tmp_path), Vault(tmp_path)
    v.put({"id": "a", "name": "a", "secret": "alpha-secret"}, 1)
    v.put({"id": "b", "name": "b", "secret": "bravo-secret"}, 1)
    sh = {t.name: t for t in build_tools(st, ScopedVault(v, ["a"], "bot"))}["shell_exec"]
    out = run(sh, command="echo $A", vm=False, secrets={"A": "a"})
    assert "•••" in out and "alpha" not in out
    try:
        run(sh, command="echo $B", vm=False, secrets={"B": "b"})
        raise AssertionError("bot used another bot's secret")
    except ValueError as e:
        assert "нет записи" in str(e)
    log = v.audit_log()
    assert log[0]["entry"] == "a" and log[0]["who"] == "bot" and "alpha-secret" not in (tmp_path / "vault_audit.jsonl").read_text()


def test_password_only_for_its_sites():
    e = {"name": "mail", "domains": "mail.company.ru, *.sso.company.ru"}
    assert site_ok(e, "https://mail.company.ru/login") and site_ok(e, "https://a.sso.company.ru/x")
    assert not site_ok(e, "https://mail.company.ru.evil.com/") and not site_ok(e, "https://evil.com/?mail.company.ru")
    assert not site_ok({"name": "nodomain"}, "https://mail.company.ru/") and not site_ok(e, "file:///etc/passwd")


def test_dangerous_ssh_goes_to_user(tmp_path):
    st, v, asked = Store(tmp_path), Vault(tmp_path), []
    v.put({"id": "prod", "name": "prod", "kind": "ssh", "host": "127.0.0.1", "secret": "pw"}, 1)

    async def confirm(kind, target, command, cwd, **kw):
        asked.append((kind, target, command))
        return "на подтверждении"
    ssh = {t.name: t for t in vault_tools(v, st, confirm)}["ssh_exec"]
    assert run(ssh, server="prod", command="rm -rf /var/www") == "на подтверждении" and asked == [("ssh", "prod", "rm -rf /var/www")]
    assert "подтверждения" in run({t.name: t for t in vault_tools(v, st)}["ssh_exec"], server="prod", command="systemctl restart nginx")
    st.set_protected("securityLevel", "strict")
    assert run(ssh, server="prod", command="uptime") == "на подтверждении"


def test_own_vault_key_and_rekey(tmp_path, monkeypatch):
    from mevin.vault import rekey
    monkeypatch.delenv("MEVIN_VAULT_KEY_FILE", raising=False)
    Vault(tmp_path).put({"id": "a", "name": "a", "secret": "x1"}, 1)
    kf = tmp_path.parent / (tmp_path.name + "-key") / "vault.key"
    assert rekey(tmp_path, kf) == 1 and kf.stat().st_mode & 0o777 == 0o600
    assert Vault(tmp_path).get("a")["secret"] == "x1"
    monkeypatch.delenv("MEVIN_VAULT_KEY_FILE")
    try:
        Vault(tmp_path).get("a")
        raise AssertionError("old key still opens the vault")
    except Exception as e:
        assert isinstance(e, RuntimeError) and "перезапустите" in str(e)


def test_shell_session_log_is_redacted(client):  # noqa: F811
    main.runner.vault.put({"id": "t", "name": "t", "secret": "tok-123456789"}, 1)

    async def go():
        m = await main.runner.shells.start("s1", "echo tok-123456789; echo done", main.store.root, None, {})
        for _ in range(50):
            await asyncio.sleep(0.1)
            if "процесс завершён" in main.runner.shells.log(m["id"]).read_text():
                break
        return main.runner.shells.log(m["id"]).read_text()
    log = asyncio.run(go())
    assert "tok-123456789" not in log and "•••" in log and "done" in log


def test_disabled_skill_does_not_load(tmp_path):
    st = Store(tmp_path)
    st.put_skill("s", {"SKILL.md": "---\nname: s\ndescription: d\n---\nbody"}, enabled=False, b64=False)
    assert "отключён" in run({t.name: t for t in build_tools(st)}["skill_load"], name="s")


def test_closed_and_strict_approvals_do_not_run(client):  # noqa: F811
    from mevin import bots, main
    it = bots.add(main.store, None, None, "permission", "t", "", ["Выполнить", "Отклонить"], action={"type": "host_exec", "machine": "", "command": "true", "cwd": ""})
    bots.close(main.store, it["id"], "done", "Отклонить")
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.post(f"/api/inbox/{it['id']}/answer", json={"answer": "Выполнить"})
    assert r.status_code == 409


def test_rekey_refuses_before_touching_vault_when_env_not_writable(tmp_path, monkeypatch):
    import argparse
    import os
    from mevin import cli
    data, ro = tmp_path / "data", tmp_path / "ro"
    data.mkdir()
    ro.mkdir()
    Vault(data).put({"id": "a", "name": "a", "secret": "s"}, 1)
    before = (data / "vault.enc").read_bytes()
    ro.chmod(0o500)
    monkeypatch.delenv("MEVIN_VAULT_KEY_FILE", raising=False)
    monkeypatch.setenv("MEVIN_DATA", str(data))
    monkeypatch.setattr(cli, "ENV_FILE", ro / "mevin.env")
    try:
        assert cli.cmd_vault(argparse.Namespace(key_file=str(tmp_path / "k" / "vault.key"))) == 1
    finally:
        ro.chmod(0o700)
    assert (data / "vault.enc").read_bytes() == before and not (tmp_path / "k").exists() and os.environ.get("MEVIN_VAULT_KEY_FILE") is None


def test_vault_never_makes_a_new_key_for_an_existing_vault(tmp_path, monkeypatch):
    from mevin.vault import Vault
    for k in ("MEVIN_VAULT_KEY", "MEVIN_VAULT_KEY_FILE", "MEVIN_SECRET", "MIRAGE_SECRET"):
        monkeypatch.delenv(k, raising=False)
    v = Vault(tmp_path)
    v.put({"id": "a", "name": "a", "secret": "x"}, 1)
    (tmp_path / "vault.key").unlink()
    with pytest.raises(RuntimeError, match="Нет ключа"):
        Vault(tmp_path).list()
    assert not (tmp_path / "vault.key").exists()
    monkeypatch.setenv("MEVIN_VAULT_KEY", "other")
    with pytest.raises(RuntimeError, match="перезапустите"):
        Vault(tmp_path).list()

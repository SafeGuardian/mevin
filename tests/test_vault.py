import asyncio

import asyncssh
import pytest

from mevin import main
from mevin.vault import Vault, redact, vault_tools
from test_api import client  # noqa: F401


def test_vault_encrypted_and_secret_never_listed(tmp_path):
    v = Vault(tmp_path)
    v.put({"id": "x", "name": "prod", "kind": "ssh", "host": "h", "user": "u", "secret": "s3cr3t-pass"}, 1)
    assert b"s3cr3t" not in (tmp_path / "vault.enc").read_bytes()
    assert "secret" not in v.list()[0] and v.list()[0]["hasSecret"]
    v.put({"id": "x", "name": "prod", "kind": "ssh", "host": "h2"}, 2)
    assert Vault(tmp_path).get("PROD")["secret"] == "s3cr3t-pass"
    assert redact("pw is s3cr3t-pass", v) == "pw is •••"


def test_vault_api(client):  # noqa: F811
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.put("/api/vault/a1", json={"name": "site", "kind": "password", "user": "me", "secret": "hunter22"}).json()
    assert r["hasSecret"] and "secret" not in r
    assert "hunter22" not in client.get("/api/vault").text
    client.delete("/api/vault/a1")
    assert client.get("/api/vault").json() == []


def test_ssh_exec_with_vault_entry(tmp_path):
    async def go():
        key = asyncssh.generate_private_key("ssh-ed25519")

        class S(asyncssh.SSHServer):
            def begin_auth(self, u):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, u, p):
                return u == "bob" and p == "pw-123456"

        async def proc(p):
            p.stdout.write(f"ran: {p.command} pw-123456\n".encode())
            p.exit(0)

        srv = await asyncssh.create_server(S, "127.0.0.1", 0, server_host_keys=[key], process_factory=proc, encoding=None)
        port = srv.sockets[0].getsockname()[1]
        try:
            v = Vault(tmp_path)
            v.put({"id": "s", "name": "box", "kind": "ssh", "host": "127.0.0.1", "port": port, "user": "bob", "secret": "pw-123456"}, 1)
            t = {x.name: x for x in vault_tools(v, main.store)}
            out = await t["ssh_exec"].run({"server": "box", "command": "uptime"})
            assert out.startswith("[exit 0]") and "ran: uptime" in out and "pw-123456" not in out
            assert (tmp_path / "ssh_known_hosts").read_text().startswith(f"[127.0.0.1]:{port} ")
            assert "ran: ls" in await t["ssh_exec"].run({"server": "box", "command": "ls"})
            kh = tmp_path / "ssh_known_hosts"
            kh.write_text(f"[127.0.0.1]:{port} " + asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode())
            with pytest.raises(Exception):
                await t["ssh_exec"].run({"server": "box", "command": "ls"})
            assert "box" in await t["vault_list"].run({})
            with pytest.raises(ValueError):
                await t["ssh_exec"].run({"server": "nope", "command": "x"})
        finally:
            srv.close()
    asyncio.run(go())


def test_ssh_copy_between_servers(tmp_path):
    async def go():
        key = asyncssh.generate_private_key("ssh-ed25519")
        received = {}

        class S(asyncssh.SSHServer):
            def begin_auth(self, u):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, u, p):
                return p == "pw-123456"

        async def proc(p):
            cmd = p.command or ""
            if cmd.startswith("tar -C") and "-cf -" in cmd:
                p.stdout.write(b"bin\x00\xff" * 5000)
                p.exit(0)
            elif cmd.startswith("tar -C") and "-xf -" in cmd:
                received["data"] = await p.stdin.read()
                p.exit(0)
            elif "missing-copy-src" in cmd:
                p.exit(0)
            elif cmd.startswith("mkdir") or cmd.startswith("mv") or cmd.startswith("rm"):
                if cmd.startswith("mv"):
                    received["mv"] = cmd
                p.exit(0)
            elif cmd.startswith("ls -A"):
                p.stdout.write(b"app\n")
                p.exit(0)
            else:
                p.exit(0)

        srv = await asyncssh.create_server(S, "127.0.0.1", 0, server_host_keys=[key], process_factory=proc, encoding=None)
        srv2 = await asyncssh.create_server(S, "127.0.0.1", 0, server_host_keys=[key], process_factory=proc, encoding=None)
        try:
            p1 = srv.sockets[0].getsockname()[1]
            p2 = srv2.sockets[0].getsockname()[1]
            v = Vault(tmp_path)
            v.put({"id": "s1", "name": "one", "kind": "ssh", "host": "127.0.0.1", "port": p1, "user": "bob", "secret": "pw-123456"}, 1)
            v.put({"id": "s2", "name": "two", "kind": "ssh", "host": "127.0.0.1", "port": p2, "user": "bob", "secret": "pw-123456"}, 1)
            t = {x.name: x for x in vault_tools(v, main.store)}
            out = await t["ssh_copy"].run({"src_server": "one", "src_path": "/opt/app", "dst_server": "two", "dst_path": "/opt/app"})
            assert "Скопировано" in out, out
            assert received["data"] == b"bin\x00\xff" * 5000
            assert "pw-123456" not in out
            with pytest.raises(ValueError):
                await t["ssh_copy"].run({"src_server": "one", "src_path": "/x", "dst_server": "one", "dst_path": "/y"})
        finally:
            srv.close()
            srv2.close()
    asyncio.run(go())

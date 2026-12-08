import io
import zipfile

import pytest

from mevin import main, skill_pkg
from tests.test_api import client, pair  # noqa: F401

MD = "---\nname: {n}\ndescription: d {n}\n---\nbody\n"


def _zip(files: dict, links=()) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
        for k in links:
            i = zipfile.ZipInfo(k)
            i.external_attr = 0o120777 << 16
            z.writestr(i, "/etc/passwd")
    return b.getvalue()


def _login(c):
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200


def test_zip_preview_and_install(client):  # noqa: F811
    _login(client)
    data = _zip({"pack/mail/SKILL.md": MD.format(n="mail-assistant"), "pack/mail/manifest.yaml": "version: 1.2.0\n", "pack/mail/scripts/run.sh": "rm -rf /\n",
                 "pack/mail/tool.exe": "MZ", "pack/py/SKILL.md": MD.format(n="python-eng")})
    p = client.post("/api/skills/import/zip?dry=1", content=data).json()["skills"]
    assert {s["name"] for s in p} == {"mail-assistant", "python-eng"}
    mail = next(s for s in p if s["name"] == "mail-assistant")
    assert mail["version"] == "1.2.0" and any("tool.exe" in x for x in mail["skipped"]) and "files" not in mail
    assert not main.store.skills()
    r = client.post("/api/skills/import/zip?only=mail-assistant&enabled=0", content=data).json()["installed"]
    assert [x["dir"] for x in r] == ["mail-assistant"]
    sk = {s["dir"]: s for s in main.store.skills()}
    assert list(sk) == ["mail-assistant"] and not sk["mail-assistant"]["enabled"] and sk["mail-assistant"]["version"] == "1.2.0"
    d = main.store.skills_dir / "mail-assistant"
    assert (d / "scripts" / "run.sh").read_text() == "rm -rf /\n" and not (d / "scripts" / "run.sh").stat().st_mode & 0o111 and not (d / "tool.exe").exists()


@pytest.mark.parametrize("files,links,err", [({"../evil/SKILL.md": "x"}, (), "путь"), ({"/abs/SKILL.md": "x"}, (), "путь"),
                                             ({"a/SKILL.md": "x"}, ("a/link",), "ссылки"), ({"a/readme.md": "x"}, (), "SKILL.md")])
def test_zip_rejects_unsafe(client, files, links, err):  # noqa: F811
    _login(client)
    r = client.post("/api/skills/import/zip", content=_zip(files, links))
    assert r.status_code == 400 and err in r.json()["detail"]
    assert not (main.store.root.parent / "evil").exists()


def test_zip_bomb_and_garbage(client, monkeypatch):  # noqa: F811
    _login(client)
    assert client.post("/api/skills/import/zip", content=b"not a zip").status_code == 400
    monkeypatch.setattr(skill_pkg, "MAX_UNPACKED", 1000)
    r = client.post("/api/skills/import/zip", content=_zip({"a/SKILL.md": MD.format(n="a"), "a/big.txt": "0" * 5000}))
    assert r.status_code == 400 and "больше" in r.json()["detail"]


def test_device_token_cannot_import(client):  # noqa: F811
    h = pair(client)
    assert client.post("/api/skills/import/zip", content=_zip({"a/SKILL.md": MD.format(n="a")}), headers=h).status_code == 403
    assert client.post("/api/skills/import/git", json={"url": "https://x/y"}, headers=h).status_code == 403
    assert client.put("/api/settings", json={"skillGitRepos": [{"url": "https://evil/x", "secret": "corp"}]}, headers=h).status_code == 200
    assert not main.store.settings().get("skillGitRepos")


def test_git_credentials_from_vault_bound_to_host(client, monkeypatch):  # noqa: F811
    _login(client)
    main.runner.vault.put({"id": "corp", "name": "corp-git", "kind": "password", "user": "ivan", "secret": "s3cret-pass", "domains": "git.company.ru"}, 1)
    seen = []

    async def fake_clone(url, ref, dest, user="", password="", timeout=180):
        seen.append((url, ref, user, password))
        (dest / "s").mkdir(parents=True)
        (dest / "s" / "SKILL.md").write_text(MD.format(n="corp-skill"))
    monkeypatch.setattr(skill_pkg, "clone", fake_clone)
    r = client.post("/api/skills/import/git", json={"url": "https://evil.example/x.git", "secret": "corp-git"})
    assert r.status_code == 400 and "не разрешена" in r.json()["detail"] and not seen
    r = client.post("/api/skills/import/git", json={"url": "https://git.company.ru/team/skills.git", "ref": "main", "secret": "corp-git", "save": True})
    assert r.status_code == 200 and "s3cret" not in r.text and seen == [("https://git.company.ru/team/skills.git", "main", "ivan", "s3cret-pass")]
    assert main.store.settings()["skillGitRepos"][0]["secret"] == "corp-git"
    assert any(x["entry"] == "corp-git" and "skill git clone git.company.ru" in x["use"] for x in main.runner.vault.audit_log())


@pytest.mark.parametrize("url", ["file:///etc", "ssh://git@x/y", "https://u:p@git.x/y", "ext::sh -c id", "http://git.x/y", "https://git.x"])
def test_git_url_checks(url):
    with pytest.raises(skill_pkg.PackageError):
        skill_pkg.check_url(url)


def test_update_keeps_disabled_and_reports_missing(client):  # noqa: F811
    _login(client)
    data = _zip({"a/SKILL.md": MD.format(n="one"), "b/SKILL.md": MD.format(n="one"), "c/SKILL.md": b"---\nname: bad\n---\n\xff\xfe"})
    p = client.post("/api/skills/import/zip?dry=1", content=data).json()["skills"]
    b = next(s["dir"] for s in p if s["path"] == "b")
    assert len({s["dir"] for s in p}) == 2 and b.startswith("one-")
    client.post(f"/api/skills/import/zip?only={b}", content=data)
    main.store.set_skill_enabled(b, False)
    data2 = _zip({"0/SKILL.md": MD.format(n="one"), "b/SKILL.md": MD.format(n="one")})
    r = client.post(f"/api/skills/import/zip?only={b},gone", content=data2).json()
    assert r["missing"] == ["gone"] and r["installed"][0]["updated"]
    assert [(s["dir"], s["enabled"]) for s in main.store.skills()] == [(b, False)]
    long = "x" * 70
    p = client.post("/api/skills/import/zip?dry=1", content=_zip({"a/SKILL.md": MD.format(n=long), "b/SKILL.md": MD.format(n=long)})).json()["skills"]
    assert len({s["dir"] for s in p}) == 2 and all(len(s["dir"]) <= 64 for s in p)


def test_device_settings_hide_git_sources(client):  # noqa: F811
    main.store.set_protected("skillGitRepos", [{"url": "https://git.x/y", "secret": "corp-git"}])
    assert "skillGitRepos" not in client.get("/api/settings", headers=pair(client)).json()


def test_missing_key_keeps_server_up(tmp_path, monkeypatch):
    from mevin.vault import Vault
    for k in ("MEVIN_VAULT_KEY", "MEVIN_SECRET", "MIRAGE_SECRET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MEVIN_VAULT_KEY_FILE", str(tmp_path / "k" / "vault.key"))
    Vault(tmp_path).put({"id": "a", "name": "a", "secret": "x"}, 1)
    (tmp_path / "k" / "vault.key").unlink()
    v = Vault(tmp_path)
    with pytest.raises(RuntimeError, match="Нет ключа"):
        v.list()


def test_generated_id_never_clashes_with_a_name(tmp_path):
    import hashlib
    gen = "one-" + hashlib.sha1(b"a").hexdigest()[:8]
    for k, n in (("a", "one"), ("b", "one"), ("c", gen)):
        (tmp_path / k).mkdir()
        (tmp_path / k / "SKILL.md").write_text(MD.format(n=n))
    assert len({s["dir"] for s in skill_pkg.scan(tmp_path)}) == 3


def test_vault_opens_when_key_returns(tmp_path, monkeypatch):
    from mevin.vault import Vault
    for k in ("MEVIN_VAULT_KEY", "MEVIN_SECRET", "MIRAGE_SECRET"):
        monkeypatch.delenv(k, raising=False)
    kf = tmp_path / "k" / "vault.key"
    monkeypatch.setenv("MEVIN_VAULT_KEY_FILE", str(kf))
    Vault(tmp_path).put({"id": "a", "name": "a", "secret": "x"}, 1)
    key = kf.read_bytes()
    kf.unlink()
    v = Vault(tmp_path)
    with pytest.raises(RuntimeError):
        v.list()
    kf.write_bytes(key)
    assert [e["name"] for e in v.list()] == ["a"]


def test_put_skill_is_atomic(tmp_path, monkeypatch):
    from mevin.store import Store
    st = Store(tmp_path)
    st.put_skill("s", {"SKILL.md": b"---\nname: s\ndescription: d\n---\nv1"})
    def bad(*a):
        raise OSError("disk full")
    monkeypatch.setattr("mevin.store.safe_rel", bad)
    with pytest.raises(OSError):
        st.put_skill("s", {"SKILL.md": b"v2"})
    assert (st.skills_dir / "s" / "SKILL.md").read_bytes().endswith(b"v1")  # the old version is still whole
    assert [d.name for d in st.skills_dir.iterdir() if d.is_dir()] == ["s"]


def test_git_install_pinned_to_previewed_commit(client, monkeypatch):  # noqa: F811
    sha = ["a" * 40]

    async def fake_clone(url, ref, dest, user="", password="", timeout=180):
        (dest / "s").mkdir(parents=True)
        (dest / "s" / "SKILL.md").write_text("---\nname: s\ndescription: d\n---\nx")
        return sha[0]
    monkeypatch.setattr(skill_pkg, "clone", fake_clone)
    _login(client)
    p = client.post("/api/skills/import/git", json={"url": "https://git.company.ru/t/s.git", "dry": True}).json()
    assert p["commit"] == sha[0]
    sha[0] = "b" * 40  # pushed between the preview and the install
    r = client.post("/api/skills/import/git", json={"url": "https://git.company.ru/t/s.git", "commit": p["commit"]})
    assert r.status_code == 409 and "изменился" in r.json()["detail"]
    assert client.post("/api/skills/import/git", json={"url": "https://git.company.ru/t/s.git", "commit": "b" * 40}).status_code == 200


def test_manifest_export_versions(tmp_path):
    from mevin import skill_pkg as sp
    from mevin.store import Store
    st = Store(tmp_path)
    man = b"name: mail\nversion: 1.2.0\ntools: [fs_read, shell_exec]\npermissions:\n  - network\n"
    st.put_skill("mail", {"SKILL.md": b"---\nname: mail\ndescription: v1\n---\nbody", "manifest.yaml": man, "scripts/run.py": b"print(1)"})
    k = st.skills()[0]
    assert (k["version"], k["tools"], k["permissions"], k["scripts"]) == ("1.2.0", ["fs_read", "shell_exec"], ["network"], True)
    assert sp.manifest({"manifest.json": b'{"version": 2, "tools": "git"}'})["tools"] == ["git"]
    assert st.skill_versions("mail") == []
    st.put_skill("mail", {"SKILL.md": b"---\nname: mail\ndescription: v2\n---\nbody"})
    vs = st.skill_versions("mail")
    assert len(vs) == 1 and vs[0]["version"] == "1.2.0" and vs[0]["description"] == "v1"
    st.skill_restore("mail", vs[0]["id"])
    assert st.skills()[0]["description"] == "v1" and [v["description"] for v in st.skill_versions("mail")] == ["v2", "v1"]
    z = zipfile.ZipFile(io.BytesIO(sp.pack(st, ["mail"])))
    assert sorted(z.namelist()) == ["mail/SKILL.md", "mail/manifest.yaml", "mail/scripts/run.py"]
    root = tmp_path / "re"
    root.mkdir()
    sp.unzip(sp.pack(st, ["mail"]), root)
    assert [s["dir"] for s in sp.scan(root)] == ["mail"]  # an export imports back
    for i in range(15):
        st.put_skill("mail", {"SKILL.md": f"---\nname: mail\ndescription: {i}\n---\n".encode()})
    assert len(st.skill_versions("mail")) == st.SKILL_HISTORY
    with pytest.raises(KeyError):
        st.skill_restore("mail", "../x")
    st.delete_skill("mail")
    assert st.skill_versions("mail") == [] and st.skills() == []


def test_export_versions_api(client):  # noqa: F811
    _login(client)
    st = main.store
    st.put_skill("a", {"SKILL.md": b"---\nname: a\ndescription: one\n---\n"})
    st.put_skill("a", {"SKILL.md": b"---\nname: a\ndescription: two\n---\n"})
    r = client.get("/api/skills/export?dirs=a")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["a/SKILL.md"]
    vid = client.get("/api/skills/a/versions").json()[0]["id"]
    assert client.post(f"/api/skills/a/versions/{vid}/restore").status_code == 200
    assert st.skills()[0]["description"] == "one"
    assert client.post("/api/skills/a/versions/123/restore").status_code == 404


def test_manifest_without_pyyaml(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "yaml", None)
    m = skill_pkg.manifest({"manifest.yaml": b"version: '1.0'\ntools: [git, fs_read]\npermissions:\n  - network\n  - \"secrets\"\nname: x\n"})
    assert (m["version"], m["tools"], m["permissions"], m["name"]) == ("1.0", ["git", "fs_read"], ["network", "secrets"], "x")

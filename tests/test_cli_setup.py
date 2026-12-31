import argparse

from mevin import cli
from mevin.store import Store


def test_setup_model_step(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "check_model", lambda url, key: (["m1", "m2"], None))
    a = argparse.Namespace(yes=True, model_url="https://ai.example.com/v1/", model_key="k", model="")
    cli.setup_model(a, tmp_path, lambda q, d: d)
    s = Store(tmp_path).settings()
    assert (s["baseUrl"], s["apiKey"], s["model"]) == ("https://ai.example.com/v1", "k", "m1")
    cli.setup_model(argparse.Namespace(yes=True, model_url="https://ai.example.com/v1", model_key="", model="m2"), tmp_path, lambda q, d: d)
    s = Store(tmp_path).settings()
    assert (s["apiKey"], s["model"]) == ("k", "m2")  # same server: the key stays


def test_setup_without_model_leaves_it_to_the_panel(tmp_path, capsys):
    cli.setup_model(argparse.Namespace(yes=True), tmp_path, lambda q, d: d)
    assert Store(tmp_path).settings()["baseUrl"] == ""
    assert "при первом входе" in capsys.readouterr().out
    assert cli.check_model("ai.example.com", "")[1].startswith("адрес")


def test_serve_roles_and_ui_upstream(tmp_path, monkeypatch):
    import os
    import uvicorn

    made = []

    class Config:
        def __init__(self, app, **kw):
            self.app, self.kw = app, kw

    class Server:
        def __init__(self, config):
            self.config = config
            made.append(config)

        async def serve(self):
            return None

    monkeypatch.setattr(uvicorn, "Config", Config)
    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setenv("MEVIN_ADMIN_PASSWORD", "x")
    monkeypatch.setenv("MEVIN_SECRET", "x")
    monkeypatch.setenv("MEVIN_UPSTREAM", "")

    def args(role, upstream="", api_port=8030):
        return argparse.Namespace(data=str(tmp_path / str(role)), role=role, upstream=upstream, host="127.0.0.1", port=8031,
                                  api_port=api_port, expose_api=False, log_level="warning")

    cli.cmd_serve(args("core"))
    assert [c.app for c in made] == ["mevin.main:app"]

    made.clear()
    cli.cmd_serve(args("ui", "http://core.example:8030/"))
    assert [c.app for c in made] == ["mevin.v2:app"]
    assert os.environ["MEVIN_UPSTREAM"] == "http://core.example:8030"

    made.clear()
    cli.cmd_serve(args("all"))
    assert [c.app for c in made] == ["mevin.main:app", "mevin.v2:app"]
    assert os.environ["MEVIN_UPSTREAM"] == "http://127.0.0.1:8030"

    monkeypatch.delenv("MEVIN_UPSTREAM", raising=False)
    made.clear()
    cli.cmd_serve(args("ui", api_port=9030))
    assert os.environ["MEVIN_UPSTREAM"] == "http://127.0.0.1:9030"

    monkeypatch.delenv("MEVIN_UPSTREAM", raising=False)
    monkeypatch.setenv("MIRAGE_V2_UPSTREAM", "http://legacy-core:8030")
    made.clear()
    cli.cmd_serve(args("ui"))
    assert os.environ["MEVIN_UPSTREAM"] == "http://legacy-core:8030"

    env_file = tmp_path / "mevin.env"
    env_file.write_text("MEVIN_ROLE=ui\nMEVIN_UPSTREAM=http://file-core:8030\n")
    monkeypatch.setattr(cli, "ENV_FILE", env_file)
    monkeypatch.delenv("MEVIN_ROLE", raising=False)
    monkeypatch.delenv("MEVIN_UPSTREAM", raising=False)
    made.clear()
    cli.cmd_serve(args(None))
    assert [c.app for c in made] == ["mevin.v2:app"]
    assert os.environ["MEVIN_UPSTREAM"] == "http://file-core:8030"

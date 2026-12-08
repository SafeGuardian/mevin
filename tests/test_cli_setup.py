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

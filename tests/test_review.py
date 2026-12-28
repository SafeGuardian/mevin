import asyncio
import json

import pytest
from fastapi import HTTPException

from mevin import llm, main, review
from tests.test_api import client, pair  # noqa: F401

PATCH = "@@ -1,2 +1,3 @@\n a\n-b\n+c\n+d"


@pytest.fixture()
def gh(monkeypatch):
    calls = []

    async def call(tok, method, path, body=None, text=False):
        calls.append((method, path, body))
        p = path.split("?")[0]
        if method == "PUT":
            return {"merged": True, "message": "ok"}
        if method == "POST":
            return {"html_url": "https://github.com/o/r/pull/7#c"}
        if p == "/repos/o/r/pulls/7":
            return {"title": "T", "body": "B", "html_url": "u", "user": {"login": "ann"}, "state": "open", "base": {"ref": "main"},
                    "head": {"ref": "f", "sha": "abc"}, "changed_files": 2}
        if p == "/repos/o/r/pulls/7/files":
            return [{"filename": n, "status": "modified", "additions": 2, "deletions": 1, "patch": PATCH} for n in ("a.py", "b.py")]
        if p.endswith("check-runs"):
            raise ValueError("GitHub HTTP 403")
        if p.endswith("/status"):
            return {"statuses": [{"context": "ci", "state": "success"}]}
        if p == "/repos/o/r/pulls/7/comments":
            c = {"user": {"login": "bo"}, "body": "x", "path": "a.py"}
            return [{**c, "line": 2, "side": "LEFT", "original_line": 2}, {**c, "line": None, "side": "RIGHT", "original_line": 9}]
        return []

    monkeypatch.setattr(review, "gh_call", call)
    monkeypatch.setattr(review, "github_token", lambda vault: "t")
    return calls


def login(c):
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200


def test_review_from_phone_follows_the_protection_level(client, gh, monkeypatch):  # noqa: F811
    h = pair(client)
    merge = {"repo": "o/r", "number": 7, "sha": "abc", "base": "main"}
    assert client.get("/api/review/pr?url=o/r%237", headers=h).status_code == 200
    assert client.post("/api/review/merge", headers=h, json=merge).status_code == 200
    gh.clear()
    monkeypatch.setattr(main.runner.engines, "on", lambda name: name == "data_policy")
    assert client.get("/api/review/pr?url=o/r%237", headers=h).status_code == 403
    assert client.post("/api/review/merge", headers=h, json=merge).status_code == 403
    assert client.get("/api/review/pr?url=o/r%237").status_code == 401
    assert not gh


def test_parse_ref():
    assert review.parse_ref("https://github.com/o/r.x/pull/7/files") == ("o/r.x", 7)
    assert review.parse_ref("o/r#7") == ("o/r", 7)
    for bad in ("o/../pull/1", "https://evil.com/o/r/pull/1", "o/r"):
        with pytest.raises(HTTPException):
            review.parse_ref(bad)


def test_review_run_groups_findings_and_is_saved(client, gh, monkeypatch):  # noqa: F811
    login(client)

    async def fake(settings, messages, tools, *a, **k):
        return {"content": '{"summary":"s","groups":[{"title":"G","explanation":"e","files":["a.py","nope.py"]}],'
                           '"findings":[{"path":"a.py","line":"2","severity":"low","kind":"x","title":"l"},'
                           '{"path":"a.py","line":3,"severity":"high","kind":"security","title":"h"},{"path":"nope.py","title":"n"}]}'}

    monkeypatch.setattr(llm, "chat", fake)
    pr = client.get("/api/review/pr?url=o/r%237").json()
    assert pr["review"] is None and pr["checks"] == [{"name": "ci", "state": "success", "url": ""}]
    r = client.post("/api/review/run", json={"repo": "o/r", "number": 7}).json()
    assert [(g["title"], g["files"]) for g in r["groups"]] == [("G", ["a.py"]), ("Остальное", ["b.py"])]
    assert [(f["title"], f["line"], f["kind"]) for f in r["findings"]] == [("h", 3, "security"), ("l", 2, "note")]
    assert client.get("/api/review/pr?repo=o/r&number=7").json()["review"]["sha"] == "abc"


def test_review_bad_model_answer_and_chat(client, gh, monkeypatch):  # noqa: F811
    login(client)
    seen = []

    async def fake(settings, messages, tools, *a, **k):
        seen.append(messages)
        return {"content": "не знаю"}

    monkeypatch.setattr(llm, "chat", fake)
    assert client.post("/api/review/run", json={"repo": "o/r", "number": 7}).status_code == 502
    assert not (main.store.root / "reviews").exists()
    r = client.post("/api/review/chat", json={"repo": "o/r", "number": 7, "messages": [{"role": "system", "content": "x"}, {"role": "user", "content": "что тут?"}]})
    assert r.json() == {"content": "не знаю"}
    assert [m["role"] for m in seen[-1]] == ["system", "user"] and "### a.py" in seen[-1][0]["content"]


def test_review_comment_and_merge(client, gh):  # noqa: F811
    login(client)
    client.post("/api/review/comment", json={"repo": "o/r", "number": 7, "body": "hi"})
    client.post("/api/review/comment", json={"repo": "o/r", "number": 7, "body": "hi", "path": "a.py", "line": 2, "sha": "abc"})
    assert [p for m, p, _ in gh] == ["/repos/o/r/issues/7/comments", "/repos/o/r/pulls/7/comments"]
    assert client.post("/api/review/merge", json={"repo": "o/r", "number": 7}).status_code == 400
    assert client.post("/api/review/merge", json={"repo": "o/r", "number": 7, "sha": "abc", "base": "dev"}).status_code == 409
    assert client.post("/api/review/merge", json={"repo": "o/r", "number": 7, "sha": "abc"}).status_code == 400
    assert not any(m == "PUT" for m, _, _ in gh)
    assert client.post("/api/review/merge", json={"repo": "o/r", "number": 7, "sha": "abc", "base": "main", "method": "squash"}).json()["merged"]
    assert gh[-1] == ("PUT", "/repos/o/r/pulls/7/merge", {"merge_method": "squash", "sha": "abc"})


def test_review_model_calls_obey_data_policy(client, gh, monkeypatch):  # noqa: F811
    login(client)
    main.store.save_settings({**main.store.settings(), "baseUrl": "http://not-allowed/v1", "model": "m"})
    monkeypatch.setattr(main.runner.engines, "on", lambda name: name == "data_policy")
    ref = {"repo": "o/r", "number": 7}
    for path, body in (("run", ref), ("chat", {**ref, "messages": [{"role": "user", "content": "q"}]})):
        r = client.post(f"/api/review/{path}", json=body)
        assert r.status_code == 403 and "Data policy" in r.json()["detail"]


def test_review_keeps_comment_side_and_marks_outdated(client, gh):  # noqa: F811
    login(client)
    got = client.get("/api/review/pr?repo=o/r&number=7").json()["comments"]
    assert [(c["line"], c["side"], c["outdated"]) for c in got] == [(2, "LEFT", False), (None, "RIGHT", True)]


def test_review_uses_its_own_model_or_the_main_one(client, gh, monkeypatch):  # noqa: F811
    login(client)
    seen = []

    async def chat(settings, messages, tools, *a, **k):
        seen.append(settings["model"])
        return {"content": '{"summary": "s", "parts": [], "findings": []}'}

    monkeypatch.setattr(llm, "chat", chat)
    ref = {"repo": "o/r", "number": 7}
    for review_model in ("p1|reviewer", "", "gone|reviewer"):
        main.store.save_settings({"model": "main-m", "plannerModel": "planner-m", "reviewModel": review_model,
                                  "providers": [{"id": "p1", "baseUrl": "http://p1/v1"}]})
        assert client.post("/api/review/run", json=ref).status_code == 200
        assert client.post("/api/review/chat", json={**ref, "messages": [{"role": "user", "content": "q"}]}).status_code == 200
    assert seen == ["p1|reviewer", "p1|reviewer", "main-m", "main-m", "main-m", "main-m"]


def test_model_with_fixed_temperature_is_asked_without_it(monkeypatch):
    seen = []

    def handle(request):
        seen.append("temperature" in json.loads(request.content))
        if seen[-1]:
            return llm.httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature' does not support 0.1 with this model. "
                                                                      "Only the default (1) value is supported.", "param": "temperature"}})
        return llm.httpx.Response(200, text='data: {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}\n\n')

    monkeypatch.setattr(llm, "client", lambda s, timeout: llm.httpx.AsyncClient(transport=llm.httpx.MockTransport(handle)))
    monkeypatch.setattr(llm, "NO_TEMPERATURE", set())
    for _ in range(2):
        r = asyncio.run(llm.chat({"baseUrl": "http://x/v1", "model": "m"}, [{"role": "user", "content": "q"}], [], temperature=0.1))
        assert r["content"] == "ok"
    assert seen == [True, False, False]

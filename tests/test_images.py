import asyncio
import base64

import pytest
from fastapi.testclient import TestClient

from mevin import config, images, main
from mevin.agent import history
from mevin.store import Store

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_save_checks_type_and_mime(tmp_path):
    name = images.save(tmp_path, PNG)
    assert name.endswith(".png") and images.mime(name) == "image/png"
    assert images.data_url(tmp_path, name).startswith("data:image/png;base64,")
    with pytest.raises(ValueError):
        images.save(tmp_path, b"not an image")


def test_view_image_from_workspace_and_escape(tmp_path):
    st = Store(tmp_path)
    (st.workspace / "a").mkdir(parents=True)
    (st.workspace / "a" / "x.png").write_bytes(PNG)
    tool = images.image_tools(st)[0]
    out = asyncio.run(tool.run({"path": "workspace/a/x.png"}))
    name = out.split("[[image:")[1].rstrip("]")
    assert (tmp_path / "images" / name).read_bytes() == PNG
    assert "[[image:" in asyncio.run(tool.run({"path": "/workspace/a/x.png"}))
    assert asyncio.run(tool.run({"path": "workspace/../settings.json"})).startswith("Ошибка")
    (st.workspace / "t.txt").write_text("hi")
    assert "не изображение" in asyncio.run(tool.run({"path": "workspace/t.txt"}))


def test_view_image_from_pc():
    class R:
        async def run(self, name, command, cwd="", timeout=120, kind="exec", path=""):
            assert kind == "file" and path == "Pictures/p.png"
            return images.PC_PREFIX + base64.b64encode(PNG).decode()
    data, where = asyncio.run(images.fetch(None, {"machine": "pc1", "path": "Pictures/p.png"}, R()))
    assert data == PNG and where == "pc1:Pictures/p.png"


def test_uploaded_user_image_goes_to_vision_model(tmp_path):
    name = images.save(tmp_path, PNG, "up")
    msgs = [{"id": "u", "role": "user", "content": "что тут?", "images": [name]}]
    h = history(msgs, 10000, True, tmp_path)
    parts = h[0]["content"]
    assert parts[0]["text"] == "что тут?" and parts[1]["image_url"]["url"].startswith("data:image/png")
    assert isinstance(history(msgs, 10000, False, tmp_path)[0]["content"], str)


def test_upload_and_send_with_images(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    main.init(tmp_path)
    with TestClient(main.app) as c:
        assert c.post("/api/login", json={"password": "pw"}).status_code == 200
        assert c.post("/api/images", content=b"junk").status_code == 400
        name = c.post("/api/images", content=PNG).json()["name"]
        assert c.get(f"/api/images/{name}").headers["content-type"] == "image/png"
        cid = c.post("/api/chats", json={}).json()["id"]
        monkeypatch.setattr(main.runner, "start", lambda *a, **k: True)
        assert c.post(f"/api/chats/{cid}/send", json={"text": "", "images": [name, "../x"]}).status_code == 200
        m = [m for m in main.store.chat(cid)["messages"] if m["role"] == "user"][-1]
        assert m["images"] == [name]

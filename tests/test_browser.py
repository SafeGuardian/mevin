import asyncio

import pytest

from mevin.browser import Browser, browser_tools

pytest.importorskip("playwright")


def test_browser_snapshot_click_type(tmp_path):
    async def go():
        br = Browser(tmp_path)
        try:
            p = await br.page("c1")
            await p.set_content('<h1>Привет</h1><input placeholder="Имя" id="n"><button onclick="document.querySelector(\'h1\').textContent=\'Нажато \'+document.getElementById(\'n\').value">Ок</button>')
            snap = await br.snapshot(p)
            assert "Привет" in snap and "«Имя»" in snap and "«Ок»" in snap
            by = {t.name: t for t in browser_tools(br, "c1")}
            await by["browser_type"].run({"ref": 1, "text": "Август"})
            out = await by["browser_click"].run({"ref": 2})
            assert "Нажато Август" in out
            assert await by["browser_eval"].run({"code": "1+2"}) == "3"
        finally:
            await br.close()
    asyncio.run(go())


def test_browser_screenshot_reaches_vision_model(tmp_path):
    from mevin.agent import history

    async def go():
        br = Browser(tmp_path)
        try:
            p = await br.page("c1")
            await p.set_content("<h1 style='color:red'>Скрин</h1>")
            out = await {t.name: t for t in browser_tools(br, "c1")}["browser_screenshot"].run({})
            return out
        finally:
            await br.close()
    out = asyncio.run(go())
    name = out.split("[[image:")[1].rstrip("]")
    assert (tmp_path / "images" / name).stat().st_size > 500
    msgs = [{"id": "u", "role": "user", "content": "глянь"},
            {"id": "a", "role": "assistant", "content": "", "toolCalls": [{"id": "t1", "name": "browser_screenshot", "arguments": "{}"}]},
            {"id": "t", "role": "tool", "toolCallId": "t1", "toolName": "browser_screenshot", "content": "Скриншот", "images": [name]}]
    h = history(msgs, 100000, True, tmp_path)
    parts = h[-1]["content"]
    assert h[-1]["role"] == "user" and parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert all(isinstance(m["content"], str) for m in history(msgs, 100000, False, tmp_path))

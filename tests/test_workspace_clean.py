import asyncio
import os
import time

from mevin.store import Store
from mevin.tools import build_tools


def test_workspace_clean_and_blueprint(tmp_path):
    st = Store(tmp_path)
    ws = st.workspace
    (ws / ".npm/_cacache").mkdir(parents=True)
    (ws / ".npm/_cacache/x").write_bytes(b"1" * 5000)
    ro = ws / "go/pkg/mod/m@v1"
    ro.mkdir(parents=True)
    (ro / "a.go").write_text("package a")
    os.chmod(ro / "a.go", 0o444)
    os.chmod(ro, 0o555)
    old = ws / "oldproj"
    (old / "node_modules/x").mkdir(parents=True)
    (old / "main.js").write_text("1")
    os.utime(old, (time.time() - 30 * 86400,) * 2)
    fresh = ws / "newproj/node_modules"
    fresh.mkdir(parents=True)
    by = {t.name: t for t in build_tools(st)}
    dry = asyncio.run(by["workspace_clean"].run({}))
    assert ".npm" in dry and "go/pkg/mod" in dry and "oldproj/node_modules" in dry and "newproj" not in dry
    assert (ws / ".npm").exists()
    asyncio.run(by["workspace_clean"].run({"confirm": True}))
    assert not (ws / ".npm").exists() and not (ws / "go/pkg/mod").exists() and not (old / "node_modules").exists()
    assert (old / "main.js").exists() and fresh.exists()
    assert "Рабочая папка" in asyncio.run(by["workspace_usage"].run({}))
    assert "нет blueprint.md" in asyncio.run(by["blueprint_apply"].run({}))
    st.write_kb("blueprint.md", "# Окружение\n```bash\necho tools-ok > marker\n```\n")
    out = asyncio.run(by["blueprint_apply"].run({}))
    assert "[код 0]" in out and (ws / "marker").read_text().strip() == "tools-ok"

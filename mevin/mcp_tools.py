"""MCP servers from mcp.json (same format as the phone) exposed as mcp_<server>__<tool>."""
import re
from contextlib import AsyncExitStack


from .tools import Tool


def _norm(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", s)[:30]


async def connect(stack: AsyncExitStack, cfg: dict):
    try:
        from mcp import ClientSession
        from mcp.client.sse import sse_client
        from mcp.client.streamable_http import streamablehttp_client
    except ImportError:
        raise RuntimeError("MCP-клиент не установлен: pip install 'mevin[mcp]'") from None
    url, headers = cfg["url"], cfg.get("headers") or {}
    t = cfg.get("transport", "AUTO")
    if t == "SSE":
        r, w = await stack.enter_async_context(sse_client(url, headers=headers))
    else:
        r, w, _ = await stack.enter_async_context(streamablehttp_client(url, headers=headers))
    s = await stack.enter_async_context(ClientSession(r, w))
    await s.initialize()
    return s


async def load(stack: AsyncExitStack, servers: list) -> tuple[list, list]:
    tools, names = [], []
    for cfg in servers:
        if not cfg.get("enabled", True):
            continue
        try:
            sess = await connect(stack, cfg)
        except Exception:
            if cfg.get("transport", "AUTO") != "AUTO":
                continue
            try:
                sess = await connect(stack, {**cfg, "transport": "SSE"})
            except Exception:
                continue
        names.append(cfg["name"])
        disabled = set(cfg.get("disabledTools") or [])
        for t in (await sess.list_tools()).tools:
            if t.name in disabled:
                continue
            tool = Tool()
            tool.name = f"mcp_{_norm(cfg['name'])}__{_norm(t.name)}"
            tool.description = (t.description or t.name)[:1000]
            schema = t.inputSchema or {"type": "object", "properties": {}}
            tool.spec = (lambda sch, n, d: lambda: {"type": "function", "function": {"name": n, "description": d, "parameters": sch}})(schema, tool.name, tool.description)

            async def run(args, _s=sess, _n=t.name):
                r = await _s.call_tool(_n, args)
                parts = [getattr(c, "text", None) or f"[{c.type}]" for c in r.content]
                return ("Ошибка: " if r.isError else "") + "\n".join(parts)
            tool.run = run
            tools.append(tool)
    return tools, names

"""Mirage v2 web UI (devin.sf-family.ru): a separate port that serves the new interface and proxies /api to the main server,
so chats, memory, devices and the agent runner stay shared with v1 and the phone."""
import os
from http.cookiejar import CookieJar
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

UPSTREAM = (os.environ.get("MEVIN_UPSTREAM") or os.environ.get("MIRAGE_V2_UPSTREAM") or "http://127.0.0.1:8030").rstrip("/")
STATIC = Path(__file__).parent / "static_v2"
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade", "accept-encoding"}

app = FastAPI(title="Mirage v2")


class _NoJar(CookieJar):
    """The proxy is shared by every visitor, so it must never remember upstream cookies (that would leak an admin session)."""
    def extract_cookies(self, *a, **k):
        pass

    def set_cookie(self, *a, **k):
        pass


client = httpx.AsyncClient(base_url=UPSTREAM, timeout=httpx.Timeout(300, connect=10), cookies=_NoJar())


@app.api_route("/mcp", methods=["GET", "POST", "DELETE"])
async def mcp_proxy(request: Request):
    return await _forward(request, "/mcp")


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(path: str, request: Request):
    return await _forward(request, "/api/" + path)


async def _forward(request: Request, target: str):
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    headers["x-forwarded-host"] = request.headers.get("host", "")
    r = await client.request(request.method, target, params=request.query_params, content=await request.body(), headers=headers)
    out = Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))
    for k, v in r.headers.multi_items():
        if k.lower() in ("set-cookie", "x-url", "cache-control"):
            out.headers.append(k, v)
    return out


@app.get("/sites/{path:path}")
async def sites(path: str):
    r = await client.get("/sites/" + path)
    return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    import re
    # ?v= follows the installed file, so a browser that cached the old app.js takes the new one after every deploy.
    html = re.sub(r'/static/([\w.-]+)\?v=\w+', lambda m: f"/static/{m[1]}?v={int((STATIC / m[1]).stat().st_mtime)}" if (STATIC / m[1]).is_file() else m[0],
                  (STATIC / "index.html").read_text("utf-8"))
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

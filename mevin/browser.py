"""Headless Chromium for the agent: one persistent profile (cookies survive), one tab per chat."""
import asyncio
import os
import time
from collections import OrderedDict
from pathlib import Path

from .tools import P, make_tool

for _b in (os.environ.get("MEVIN_BROWSERS", ""), "/opt/mevin/browsers", "/opt/mirage-agent-server/browsers"):
    if _b and Path(_b).is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", _b)
        break

SNAP_JS = r"""() => {
  document.querySelectorAll('[data-mref]').forEach(e => e.removeAttribute('data-mref'));
  const sel = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[contenteditable=true],summary';
  const out = []; let n = 0;
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect(), st = getComputedStyle(e);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    e.setAttribute('data-mref', ++n);
    const t = (e.innerText || e.value || e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.getAttribute('title') || e.getAttribute('alt') || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    const tag = e.tagName.toLowerCase(), type = e.getAttribute('type');
    const extra = tag === 'a' ? ' → ' + (e.getAttribute('href') || '').slice(0, 80) : (tag === 'input' || tag === 'textarea') ? ` [${type || 'text'}${e.value ? ' = ' + String(e.value).slice(0, 40) : ''}]` : '';
    out.push(`[${n}] ${tag}${type && tag !== 'input' ? '' : ''} «${t}»${extra}`);
    if (n >= 150) break;
  }
  return {title: document.title, url: location.href, text: (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').slice(0, 12000), els: out};
}"""


class Browser:
    def __init__(self, data_dir: Path, max_tabs: int = 6):
        self.dir, self.max_tabs = Path(data_dir) / "browser", max_tabs
        self.pw = self.ctx = None
        self.pages: OrderedDict = OrderedDict()
        self.lock = asyncio.Lock()
        self.redact = None

    async def page(self, key: str):
        async with self.lock:
            if self.ctx is None:
                from playwright.async_api import async_playwright
                self.pw = await async_playwright().start()
                self.dir.mkdir(parents=True, exist_ok=True)
                self.ctx = await self.pw.chromium.launch_persistent_context(
                    str(self.dir), headless=True, locale="ru-RU", viewport={"width": 1280, "height": 900},
                    args=["--disable-dev-shm-usage", "--no-first-run"])
            p = self.pages.get(key)
            if p is None or p.is_closed():
                p = await self.ctx.new_page()
                self.pages[key] = p
                while len(self.pages) > self.max_tabs:
                    _, old = self.pages.popitem(last=False)
                    await old.close()
            self.pages.move_to_end(key)
            return p

    async def close(self):
        if self.ctx:
            await self.ctx.close()
            await self.pw.stop()
        self.ctx = self.pw = None
        self.pages.clear()

    async def snapshot(self, p, full: bool = True) -> str:
        await p.wait_for_load_state("domcontentloaded")
        try:
            await p.wait_for_load_state("networkidle", timeout=3000)
        except Exception:
            pass
        d = await p.evaluate(SNAP_JS)
        if self.redact:
            d = {**d, "text": self.redact(d["text"]), "els": [self.redact(x) for x in d["els"]]}
        out = [f"# {d['title']}", d["url"], ""]
        if full:
            out += ["## Текст страницы", d["text"], ""]
        out += ["## Элементы (номер для browser_click / browser_type)"] + d["els"]
        return "\n".join(out)


def browser_tools(br: Browser, key: str, vault=None) -> list:
    async def go(a):
        p = await br.page(key)
        url = (a.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        await p.goto(url, timeout=45000, wait_until="domcontentloaded")
        return await br.snapshot(p)

    def el(p, ref):
        return p.locator(f'[data-mref="{int(ref)}"]').first

    async def click(a):
        p = await br.page(key)
        await el(p, a["ref"]).click(timeout=10000)
        await asyncio.sleep(0.8)
        return await br.snapshot(p)

    async def type_(a):
        p = await br.page(key)
        e = el(p, a["ref"])
        text = a.get("text", "")
        if a.get("secret"):
            from .vault import site_ok
            v = vault.get(a["secret"]) if vault else None
            if not v:
                return f"В vault нет записи «{a['secret']}»"
            if not site_ok(v, p.url):
                return (f"Отказано: запись «{v.get('name')}» не разрешена для {p.url.split('?')[0].split('#')[0][:120]}. "
                        "Разрешённые сайты задаёт пользователь в «Сейфе» (поле «Сайты»). Не вводи этот секрет на эту страницу.")
            if getattr(br, "maximum", lambda: False)():
                from .policy import secret_page_ok
                doc, action = await e.evaluate("el => [location.href, el.form ? el.form.action : '']")  # .action: resolved by the browser (base href too)
                why = secret_page_ok(p.url, "", v) or (doc != p.url and not site_ok(v, doc) and "поле во фрейме с другого сайта") or secret_page_ok(doc, action, v)
                if why:
                    return f"Отказано политикой безопасности: {why}. Не вводи этот секрет здесь."
            from urllib.parse import urlsplit
            u = urlsplit(p.url)
            vault.audit(v.get("name") or "", f"browser_type {u.scheme}://{u.hostname}{u.path}"[:160])
            text = v.get("user") if a.get("field") == "user" else v.get("secret", "")
        await e.fill(text or "", timeout=10000)
        if a.get("submit"):
            await e.press("Enter")
            await asyncio.sleep(1)
        return await br.snapshot(p)

    async def press(a):
        p = await br.page(key)
        await p.keyboard.press(a.get("key") or "Enter")
        await asyncio.sleep(0.5)
        return await br.snapshot(p, full=False)

    async def snap(a):
        return await br.snapshot(await br.page(key))

    async def scroll(a):
        p = await br.page(key)
        await p.mouse.wheel(0, -800 if a.get("direction") == "up" else 800)
        await asyncio.sleep(0.4)
        return await br.snapshot(p)

    async def back(a):
        p = await br.page(key)
        await p.go_back(timeout=20000)
        return await br.snapshot(p)

    async def shot(a):
        p = await br.page(key)
        d = br.dir.parent / "images"
        d.mkdir(parents=True, exist_ok=True)
        name = f"shot-{int(time.time() * 1000)}.jpg"
        vs = p.viewport_size or {"width": 1280, "height": 900}
        try:
            w, h = int(float(a.get("width") or 0)), int(float(a.get("height") or 0))
        except (TypeError, ValueError):
            w = h = 0
        if w or h:
            vs = {"width": max(240, min(w or vs["width"], 3840)), "height": max(240, min(h or vs["height"], 2400))}
            await p.set_viewport_size(vs)
        await p.screenshot(path=str(d / name), type="jpeg", quality=70, full_page=bool(a.get("full")))
        return f"Скриншот {p.url} ({vs['width']}×{vs['height']})\n[[image:{name}]]"

    async def js(a):
        p = await br.page(key)
        r = await p.evaluate(a.get("code") or "null")
        return str(r)[:20000]

    return [
        make_tool("browser_open", "Открыть страницу в браузере на сервере (настоящий Chromium: JS, логины, cookies сохраняются). Возвращает текст и пронумерованные элементы.",
                  {"url": P("string", "Адрес")}, ["url"], go),
        make_tool("browser_click", "Нажать на элемент страницы по номеру из последнего снимка.", {"ref": P("integer", "Номер элемента")}, ["ref"], click),
        make_tool("browser_type", "Ввести текст в поле по номеру (submit=true — нажать Enter). Для логина: secret=<имя записи vault> вводит её пароль "
                  "(field=user — логин), сам секрет ты не видишь.",
                  {"ref": P("integer", "Номер поля"), "text": P("string", "Текст"), "submit": P("boolean", "Нажать Enter"),
                   "secret": P("string", "Имя записи vault вместо text"), "field": P("string", "secret|user")}, ["ref"], type_),
        make_tool("browser_press", "Нажать клавишу (Enter, Escape, Tab, ArrowDown…).", {"key": P("string", "Клавиша")}, ["key"], press),
        make_tool("browser_snapshot", "Заново прочитать текущую страницу браузера.", {}, [], snap),
        make_tool("browser_scroll", "Прокрутить страницу (direction=down|up).", {"direction": P("string", "down|up")}, [], scroll),
        make_tool("browser_back", "Назад в истории браузера.", {}, [], back),
        make_tool("browser_screenshot", "Скриншот страницы: показывает, как она выглядит (вёрстка, картинки, ошибки). full=true — вся страница целиком. "
                  "width/height меняют размер окна (390 — телефон, 1440 — ноутбук); размер остаётся до следующей смены.",
                  {"full": P("boolean", "Вся страница, а не только экран"), "width": P("integer", "Ширина окна, px"),
                   "height": P("integer", "Высота окна, px")}, [], shot),
        make_tool("browser_eval", "Выполнить JavaScript на странице и вернуть результат (для извлечения данных).", {"code": P("string", "JS-выражение или () => {...}")}, ["code"], js),
    ]

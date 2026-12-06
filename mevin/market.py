"""Claude skill marketplaces on GitHub (same logic as the Android app's Marketplace.kt)."""
import asyncio
import json
import re

import httpx

from .store import Store, parse_skill, slug

DEFAULT_SOURCES = ["anthropics/skills", "anthropics/claude-plugins-official"]
TEXT_EXT = {"md", "txt", "json", "yaml", "yml", "py", "js", "ts", "sh", "html", "css", "csv", "xml", "toml"}


class MarketError(Exception):
    pass


def normalize_repo(s: str) -> str | None:
    t = (s or "").strip().removesuffix("/").removesuffix(".git")
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", t)
    if m:
        return f"{m[1]}/{m[2]}"
    return t if re.fullmatch(r"[\w.-]+/[\w.-]+", t) else None


def join(*parts: str) -> str:
    return "/".join(x for p in parts for x in (p or "").split("/") if x and x != ".")


def raw(repo, ref, path):
    return f"https://raw.githubusercontent.com/{repo}/{ref}/{path.lstrip('/')}"


class Market:
    def __init__(self, store: Store, token=lambda: ""):
        self.store, self.token = store, token
        self.plugins_cache, self.skills_cache, self.trees = {}, {}, {}

    def sources(self) -> list:
        return [r for r in (normalize_repo(x) for x in self.store.settings().get("skillSources") or DEFAULT_SOURCES) if r] or DEFAULT_SOURCES

    async def _get(self, url, api=False) -> str:
        h = {"User-Agent": "MirageAgent", **({"Accept": "application/vnd.github+json"} if api else {})}
        if self.token():
            h["Authorization"] = f"Bearer {self.token()}"
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=15), follow_redirects=True) as c:
            r = await c.get(url, headers=h)
        if r.status_code >= 400:
            if api and r.status_code in (403, 429):
                raise MarketError("Лимит GitHub API исчерпан: добавьте токен GitHub в сейф (запись github)")
            raise MarketError(f"HTTP {r.status_code}: {url}")
        return r.text

    async def _get_or_none(self, url):
        try:
            return await self._get(url)
        except Exception:
            return None

    async def plugins(self, source: str, refresh=False) -> list:
        repo = normalize_repo(source)
        if not repo:
            raise MarketError(f"Неверный источник: {source} (нужно owner/repo или ссылка на GitHub)")
        if not refresh and repo in self.plugins_cache:
            return self.plugins_cache[repo]
        text = await self._get_or_none(raw(repo, "HEAD", ".claude-plugin/marketplace.json"))
        out = [{"marketplace": repo, "name": repo.split("/")[1], "description": f"Навыки из репозитория {repo}", "category": None,
                "repo": repo, "ref": "HEAD", "path": "", "skills": None}] if text is None else self._parse(repo, text)
        self.plugins_cache[repo] = out
        return out

    def _parse(self, repo, text) -> list:
        root = json.loads(text)
        meta = ((root.get("metadata") or {}).get("pluginRoot") or "").strip("./")
        out = []
        for o in root.get("plugins") or []:
            if not isinstance(o, dict) or not o.get("name"):
                continue
            prepo, ref, path, src = repo, "HEAD", "", o.get("source")
            if isinstance(src, str):
                path = join("" if src.startswith("./") else meta, src)
            elif isinstance(src, dict):
                ref = src.get("sha") or src.get("ref") or "HEAD"
                kind = src.get("source")
                if kind == "github":
                    prepo, path = src.get("repo"), src.get("path") or ""
                elif kind in ("url", "git"):
                    prepo = normalize_repo(src.get("url") or "")
                elif kind == "git-subdir":
                    prepo, path = normalize_repo(src.get("url") or ""), src.get("path") or ""
                else:
                    prepo = None
            sk = o.get("skills")
            out.append({"marketplace": repo, "name": o["name"], "description": o.get("description") or "", "category": o.get("category"),
                        "repo": prepo, "ref": ref, "path": path.strip("/"), "skills": [x for x in sk if isinstance(x, str)] if isinstance(sk, list) else None})
        return out

    async def _tree(self, repo, ref) -> list:
        k = f"{repo}@{ref}"
        if k not in self.trees:
            body = json.loads(await self._get(f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1", api=True))
            self.trees[k] = [e for e in body.get("tree") or [] if e.get("path")]
        return self.trees[k]

    async def find_plugin(self, name: str, source: str = "") -> dict:
        for src in [source] if source else self.sources():
            for p in await self.plugins(src):
                if p["name"] == name:
                    return p
        raise MarketError(f"Плагин {name} не найден")

    async def skills(self, p: dict, refresh=False) -> list:
        if not p.get("repo"):
            raise MarketError(f"Плагин «{p['name']}» не размещён на GitHub — установка недоступна")
        k = f"{p['marketplace']}/{p['name']}"
        if not refresh and k in self.skills_cache:
            return self.skills_cache[k]
        if p.get("skills") is not None:
            dirs = [join(p["path"], x) for x in p["skills"]]
        else:
            pre = p["path"].rstrip("/") + "/" if p["path"] else ""
            dirs = [e["path"].removesuffix("SKILL.md").rstrip("/") for e in await self._tree(p["repo"], p["ref"])
                    if e.get("type") == "blob" and (e["path"] == "SKILL.md" or e["path"].endswith("/SKILL.md")) and e["path"].startswith(pre)]
            dirs = [d for d in dirs if "node_modules" not in d and not any(x.startswith(".") and x != ".claude" for x in d.split("/"))]
        sem = asyncio.Semaphore(8)

        async def one(d):
            async with sem:
                t = await self._get_or_none(raw(p["repo"], p["ref"], join(d, "SKILL.md")))
            if t is None:
                return None
            s = parse_skill(t, d.rsplit("/", 1)[-1] or p["name"])
            return {"plugin": p["name"], "marketplace": p["marketplace"], "name": s["name"], "description": s.get("description") or "", "repo": p["repo"], "ref": p["ref"], "dir": d}
        res = [x for x in await asyncio.gather(*(one(d) for d in dirs[:150])) if x]
        self.skills_cache[k] = res
        return res

    async def install(self, s: dict) -> str:
        md = await self._get(raw(s["repo"], s["ref"], join(s["dir"], "SKILL.md")))
        files = {"SKILL.md": md}
        try:
            tree = await self._tree(s["repo"], s["ref"])
        except Exception:
            tree = []
        pre = s["dir"] + "/" if s["dir"] else ""
        extra = [e for e in tree if e.get("type") == "blob" and e["path"].startswith(pre) and e["path"] != pre + "SKILL.md"
                 and 0 <= (e.get("size") or 0) <= 300_000 and e["path"].rsplit(".", 1)[-1].lower() in TEXT_EXT][:60]
        sem = asyncio.Semaphore(6)

        async def one(e):
            async with sem:
                t = await self._get_or_none(raw(s["repo"], s["ref"], e["path"]))
            if t is not None:
                files[e["path"].removeprefix(pre)] = t
        await asyncio.gather(*(one(e) for e in extra))
        return self.store.put_skill(slug(parse_skill(md, s["name"])["name"]), files, b64=False)

    async def search(self, query: str) -> list:
        words = [w for w in query.lower().split() if len(w) > 1]
        allp = []
        for src in self.sources():
            try:
                allp += await self.plugins(src)
            except Exception:
                pass
        if not words:
            return allp

        def score(p):
            sk = self.skills_cache.get(f"{p['marketplace']}/{p['name']}") or []
            hay = " ".join([p["name"], p["description"], p.get("category") or ""] + [x["name"] + " " + x["description"] for x in sk]).lower()
            return sum(w in hay for w in words)
        return [p for sc, p in sorted(((score(p), p) for p in allp), key=lambda x: -x[0]) if sc > 0]

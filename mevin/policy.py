"""Security Policy Engine: one ALLOW / ASK / DENY decision for every agent tool call, with an audit log.
Works only at the «Максимальный» level; «Обычный» and «Усиленный» keep the checks inside the tools."""
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field

LEVELS = ("standard", "strict", "maximum")
ALLOW, ASK, DENY = "allow", "ask", "deny"
GRANT_TTL = 1800


def level(store) -> str:
    """The panel setting or MEVIN_SECURITY, whichever is higher: the env can only raise the level."""
    s = store.settings().get("securityLevel") or "standard"
    e = os.environ.get("MEVIN_SECURITY") or "standard"
    return LEVELS[max(LEVELS.index(x) if x in LEVELS else 0 for x in (s, e))]


def strict(store) -> bool:
    return level(store) != "standard"


def maximum(store) -> bool:
    return level(store) == "maximum"


@dataclass
class Ctx:
    chat: str = ""
    agent: str | None = None  # the agent profile this chat runs as
    bot: str | None = None
    jail: bool = False  # a sub-agent in a worktree
    vm: bool = False  # the VM is ready on this server


@dataclass
class Decision:
    effect: str
    rule: str = ""
    reason: str = ""
    args: dict = field(default_factory=dict)  # args to run with (e.g. a sub-agent inheriting the parent's profile)


HOST = "Максимальный уровень безопасности: команды на сервере вне VM запрещены. Выполни в VM (vm=true)."
ASK_TOOLS = {
    "skill_install": "установить навык из магазина",
    "skill_save": "создать или изменить навык",
    "ssh_upload": "записать файл на удалённый сервер",
    "playbook_save": "изменить плейбук",
}


def _key(chat: str, agent: str | None, tool: str) -> str:
    return hashlib.sha256(json.dumps([chat, agent or "", tool], ensure_ascii=False).encode()).hexdigest()


def decide(tool: str, args: dict, ctx: Ctx) -> Decision:
    a = args or {}
    if tool == "blueprint_apply":
        return Decision(DENY, "host-exec", HOST)
    if tool in ("shell_exec", "shell_start"):
        in_vm = ctx.jail or a.get("vm", ctx.vm)
        if not in_vm:
            return Decision(DENY, "host-exec", HOST)
        if a.get("secrets"):
            return Decision(ASK, "secret-env", "передать секреты из сейфа в окружение команды: " + ", ".join(sorted(map(str, _refs(a["secrets"])))))
    if tool in ("run_checks", "project_info") and not a.get("machine") and not (ctx.vm or ctx.jail):
        return Decision(DENY, "host-exec", HOST)
    if tool in ASK_TOOLS:
        return Decision(ASK, "change", ASK_TOOLS[tool])
    if tool == "delegate_task" and ctx.agent:
        want = (a.get("agent") or "").strip()
        if want and want.casefold() != ctx.agent.casefold():
            return Decision(DENY, "subagent-scope", "Максимальный уровень безопасности: субагент получает только права этого агента, другой профиль нельзя.")
        return Decision(ALLOW, "subagent-scope", args={**a, "agent": ctx.agent})
    return Decision(ALLOW)


def _refs(refs) -> dict:
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except ValueError:
            return {}
    return {str(k): str(v) for k, v in refs.items()} if isinstance(refs, dict) else {}


class Policy:
    def __init__(self, store, redact=lambda t: t):
        self.store, self.redact = store, redact
        self.grants: dict[str, tuple[float, dict]] = {}
        self.lock = threading.Lock()

    @property
    def path(self):
        return self.store.root / "policy_audit.jsonl"

    def check(self, tool: str, args: dict, ctx: Ctx) -> Decision:
        d = decide(tool, args, ctx)
        if d.effect == ASK and (ok := self.take(_key(ctx.chat, ctx.agent, tool))) is not None:
            d = Decision(ALLOW, d.rule, "подтверждено пользователем", ok)  # runs exactly the call the user saw, whatever the model repeats
        self.audit(tool, args, ctx, d)
        return d

    def grant(self, key: str, args: dict):
        """One approved call: this chat, this agent, this tool, with the arguments shown to the user."""
        with self.lock:
            self.grants[key] = (time.time() + GRANT_TTL, dict(args or {}))

    def take(self, key: str) -> dict | None:
        with self.lock:
            now = time.time()
            self.grants = {k: g for k, g in self.grants.items() if g[0] > now}
            g = self.grants.pop(key, None)
            return g[1] if g else None

    def key(self, ctx: Ctx, tool: str) -> str:
        return _key(ctx.chat, ctx.agent, tool)

    def audit(self, tool: str, args: dict, ctx: Ctx, d: Decision):
        what = {k: (v if isinstance(v, (int, float, bool)) else self.redact(str(v))[:200]) for k, v in (args or {}).items() if k not in ("content", "body", "patch")}
        rec = {"t": int(time.time() * 1000), "tool": tool, "effect": d.effect, "rule": d.rule, "chat": ctx.chat, "agent": ctx.agent or "", "args": what}
        with self.lock:
            with self.path.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if self.path.stat().st_size > 2 << 20:
                self.path.write_text("\n".join(self.path.read_text().splitlines()[-4000:]) + "\n")
            self.path.chmod(0o600)

    def log(self, n: int = 200) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines()[-n:]:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out[::-1]


def secret_page_ok(url: str, form_action: str, entry: dict) -> str:
    """Maximum level, browser_type with a secret: the page is HTTPS and the form sends the secret to an allowed site too. '' = ok."""
    from urllib.parse import urljoin, urlsplit

    from .vault import site_ok
    if urlsplit(url).scheme != "https":
        return "пароли вводятся только на страницах HTTPS"
    if form_action:
        to = urljoin(url, form_action)
        if urlsplit(to).scheme != "https" or not site_ok(entry, to):
            return f"форма отправляет данные на {urlsplit(to).scheme}://{urlsplit(to).hostname}, этот сайт не разрешён для записи"
    return ""

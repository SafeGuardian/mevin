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
VERSION = 3  # bump when the rules change: earlier approvals stop working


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
# Default deny: at maximum a tool runs only if it is listed here (or is a rule-checked one below). A new tool must be added
# on purpose. MCP tools (mcp_<server>__<tool>) are allowed: at maximum only the web panel can add MCP servers.
KNOWN = frozenset("""
agent_memory_update apply_patch ask_user blueprint_apply bot_automation browser_back browser_click browser_eval browser_open browser_press
browser_screenshot browser_scroll browser_snapshot browser_type chat_read chat_search code_def code_deps code_diagnostics code_refs code_symbols
delegate_task disable_task fs_delete fs_edit fs_list fs_mkdir fs_read fs_rename fs_search fs_write git github_api github_pr github_pr_checks
github_pr_comments github_pr_diff github_pr_reply github_pr_review grep kb_read kb_write list_tasks memory_update message_user needs_you pc_exec
pc_list pc_sync plan_update playbook_list playbook_read playbook_save project_info repo_map run_checks schedule_task shell_exec shell_input
shell_kill shell_list shell_output shell_start site_publish skill_install skill_load skill_market_search skill_save skill_search social_post ssh_copy ssh_exec ssh_upload infra_map infra_status
task_record task_records task_update task_propose memory_record memory_search artifact_capture artifact_records vault_list view_image vm_clean vm_status wait web_fetch workspace_clean workspace_drop workspace_list workspace_merge workspace_usage
""".split())
ASK_TOOLS = {
    "skill_install": "установить навык из магазина",
    "skill_save": "создать или изменить навык",
    "ssh_upload": "записать файл на удалённый сервер",
    "ssh_copy": "скопировать файлы между серверами",
    "playbook_save": "изменить плейбук",
}


def _key(chat: str, agent: str | None, tool: str) -> str:
    return hashlib.sha256(json.dumps([VERSION, chat, agent or "", tool], ensure_ascii=False).encode()).hexdigest()


def decide(tool: str, args: dict, ctx: Ctx) -> Decision:
    a = args or {}
    if tool not in KNOWN and not tool.startswith("mcp_") and not tool.startswith("skt_"):  # skt_: инструменты навыков — установка навыка на максимальном уровне и так идёт через подтверждение (skill_install)
        return Decision(DENY, "default-deny", f"Максимальный уровень безопасности: инструмент {tool} не описан в политике, поэтому запрещён.")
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
        self.prev = ""

    @property
    def path(self):
        return self.store.root / "policy_audit.jsonl"

    def check(self, tool: str, args: dict, ctx: Ctx) -> Decision:
        d = decide(tool, args, ctx)
        if d.effect == ASK and (ok := self.take(_key(ctx.chat, ctx.agent, tool))) is not None:
            current = decide(tool, ok, ctx)
            if current.effect == DENY:
                d = current
            else:
                d = Decision(ALLOW, current.rule, "подтверждено пользователем", ok)
                args = ok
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

    def _tail(self) -> str:
        """Hash of the last record: each record carries the previous one's, so an edited, inserted or removed line breaks the chain."""
        if not self.prev and self.path.exists():
            last = (self.path.read_text().splitlines() or [""])[-1]
            try:
                self.prev = json.loads(last).get("h", "")
            except ValueError:
                self.prev = "broken"
        return self.prev

    @staticmethod
    def _hash(rec: dict) -> str:
        return hashlib.sha256(json.dumps({k: v for k, v in rec.items() if k != "h"}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def audit(self, tool: str, args: dict, ctx: Ctx, d: Decision):
        what = {k: (v if isinstance(v, (int, float, bool)) else self.redact(str(v))[:200]) for k, v in (args or {}).items() if k not in ("content", "body", "patch")}
        rec = {"t": int(time.time() * 1000), "tool": tool, "effect": d.effect, "rule": d.rule, "chat": ctx.chat, "agent": ctx.agent or "", "args": what}
        with self.lock:
            rec["prev"] = self._tail()
            rec["h"] = self.prev = self._hash(rec)
            with self.path.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if self.path.stat().st_size > 2 << 20:  # the oldest kept record's "prev" is the anchor
                self.path.write_text("\n".join(self.path.read_text().splitlines()[-4000:]) + "\n")
            self.path.chmod(0o600)

    def verify(self) -> dict:
        """Chain check. It catches edits by anything that does not recompute every later hash; Mevin itself could, so copy
        the last hash ("head") elsewhere to anchor it."""
        lines = self.path.read_text().splitlines() if self.path.exists() else []
        prev = None
        for i, line in enumerate(lines):
            try:
                r = json.loads(line)
            except ValueError:
                return {"ok": False, "records": len(lines), "broken": i}
            if r.get("h") != self._hash(r) or (prev is not None and r.get("prev") != prev):
                return {"ok": False, "records": len(lines), "broken": i}
            prev = r["h"]
        return {"ok": True, "records": len(lines), "broken": None, "head": prev or ""}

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

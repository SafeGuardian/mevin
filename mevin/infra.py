"""Infrastructure: servers the user watches (settings.infraHosts), their metrics over SSH with history, threshold alerts in
the inbox, and tools so a bot can look at them. A server names an SSH key from the vault instead of holding one, so one key
serves many servers and the model never sees it."""
import asyncio
import json
import logging

from .store import new_id, now_ms
from .tools import P, make_tool

LOCAL = "local"
KEEP_MS = 7 * 24 * 3600 * 1000
ALERTS = {"disk": 95, "mem": 95, "gpuTemp": 85}
SCRIPT = r"""LC_ALL=C; export LC_ALL
echo "load=$(cut -d' ' -f1 /proc/loadavg)"; echo "cpus=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)"
echo "uptime=$(cut -d' ' -f1 /proc/uptime)"
awk '/^MemTotal:/{t=$2}/^MemAvailable:/{a=$2}END{print "mem="t"|"a}' /proc/meminfo
df -P -k -x tmpfs -x devtmpfs -x overlay -x squashfs -x efivarfs 2>/dev/null | awk 'NR>1&&$2>0{print "disk="$6"|"$2"|"$3}'
command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi --query-gpu=name,temperature.gpu,clocks.sm,utilization.gpu,memory.used,memory.total,power.draw --format=csv,noheader,nounits 2>/dev/null | sed 's/^/gpu=/'
command -v docker >/dev/null 2>&1 && docker ps -a --format '{{.Names}}|{{.Status}}' 2>/dev/null | sed 's/^/ct=/'
command -v systemctl >/dev/null 2>&1 && systemctl --failed --no-legend --plain 2>/dev/null | awk '$1!=""{print "failed="$1}'
true"""


def init_db(store):
    store.db.execute("CREATE TABLE IF NOT EXISTS infra_metrics(host TEXT, ts INTEGER, data TEXT)")
    store.db.execute("CREATE INDEX IF NOT EXISTS infra_metrics_host_ts ON infra_metrics(host, ts)")


def _num(x, cast=float):
    try:
        return cast(str(x).strip())
    except (TypeError, ValueError):
        return None


def parse(text: str) -> dict:
    d = {"disks": [], "gpus": [], "containers": [], "failed": []}
    for line in text.splitlines():
        k, _, v = line.strip().partition("=")
        if k == "load":
            d["load"] = _num(v)
        elif k == "cpus":
            d["cpus"] = _num(v, int)
        elif k == "uptime":
            d["uptime"] = _num(v)
        elif k == "mem":
            t, _, a = v.partition("|")
            if _num(t):
                d["mem"] = {"total": _num(t, int) * 1024, "avail": (_num(a, int) or 0) * 1024}
        elif k == "disk":
            p = v.rsplit("|", 2)
            if len(p) == 3 and _num(p[1]):
                d["disks"].append({"mount": p[0], "total": _num(p[1], int) * 1024, "used": (_num(p[2], int) or 0) * 1024})
        elif k == "gpu":
            p = [x.strip() for x in v.split(",")]
            if len(p) >= 6:
                d["gpus"].append({"name": p[0], "temp": _num(p[1]), "clock": _num(p[2]), "util": _num(p[3]), "memUsed": _num(p[4]),
                                  "memTotal": _num(p[5]), "power": _num(p[6]) if len(p) > 6 else None})
        elif k == "ct":
            n, _, st = v.partition("|")
            d["containers"].append({"name": n, "status": st, "up": st.startswith("Up")})
        elif k == "failed":
            d["failed"].append(v)
    return d


def hosts(s: dict) -> list:
    return [h for h in s.get("infraHosts") or [] if h.get("id") and h.get("name")]


def local_host() -> dict:
    return {"id": LOCAL, "name": "Сервер Mevin", "host": "", "local": True}


def all_hosts(s: dict) -> list:
    return ([local_host()] if s.get("infraLocal", True) else []) + hosts(s)


def find(s: dict, name: str) -> dict | None:
    n = (name or "").strip().casefold()
    return next((h for h in all_hosts(s) if n and n in (h["id"].casefold(), h["name"].casefold())), None)


def allowed(prof: dict | None, h: dict) -> bool:
    """The owner's agent sees every server; a bot sees the ones ticked on its page."""
    if not (prof and prof.get("bot")):
        return True
    names = {str(x).casefold() for x in prof.get("infra") or []}
    return h["id"].casefold() in names or h["name"].casefold() in names


def ssh_entry(vault, h: dict) -> dict:
    """The connection for a server: its address plus the secret of the vault key it names. Raises if the key is gone."""
    k = vault.get(h.get("key") or "")
    if not k or not k.get("secret"):
        raise ValueError(f"У сервера «{h['name']}» нет ключа: выберите запись сейфа в разделе «Инфраструктура»")
    return {"id": h["id"], "name": h["name"], "host": h.get("host"), "port": h.get("port") or 22, "user": h.get("user") or "root",
            "secret": k["secret"], "keyName": k.get("name") or ""}


def alerts(s: dict, d: dict) -> list:
    """Thresholds crossed by one sample, as (key, text)."""
    th = {**ALERTS, **(s.get("infraAlerts") or {})}
    out = []
    if d.get("error"):
        return [("down", f"не отвечает: {d['error'][:200]}")]
    for x in d.get("disks") or []:
        pct = 100 * x["used"] / x["total"] if x["total"] else 0
        if th.get("disk") and pct >= th["disk"]:
            out.append((f"disk:{x['mount']}", f"диск {x['mount']} заполнен на {pct:.0f}%"))
    m = d.get("mem")
    if m and m["total"] and th.get("mem"):
        pct = 100 * (m["total"] - m["avail"]) / m["total"]
        if pct >= th["mem"]:
            out.append(("mem", f"память занята на {pct:.0f}%"))
    for i, g in enumerate(d.get("gpus") or []):
        if th.get("gpuTemp") and g.get("temp") is not None and g["temp"] >= th["gpuTemp"]:
            out.append((f"gpu{i}", f"GPU {i} ({g['name']}) нагрелся до {g['temp']:.0f} °C, частота {g.get('clock') or 0:.0f} МГц"))
    for c in d.get("containers") or []:
        if not c["up"]:
            out.append((f"ct:{c['name']}", f"контейнер {c['name']} не работает: {c['status']}"))
    for u in d.get("failed") or []:
        out.append((f"unit:{u}", f"служба {u} упала"))
    return out


class Monitor:
    def __init__(self, store, vault):
        self.store, self.vault = store, vault
        self.last: dict[str, dict] = {}
        self.active: dict[str, dict] = {}  # host id -> {alert key: text}
        self.started: dict[str, set] = {}  # containers seen running; one that never ran is not an alert
        self.fails: dict[str, int] = {}
        self.wake = asyncio.Event()
        init_db(store)

    async def _run(self, h: dict) -> str:
        if h.get("local"):
            p = await asyncio.create_subprocess_exec("sh", "-c", SCRIPT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(p.communicate(), 30)
            return out.decode(errors="replace")
        from .vault import ssh_run
        e = ssh_entry(self.vault, h)
        out = await asyncio.wait_for(ssh_run(e, SCRIPT, 30, self.vault.root / "ssh_known_hosts"), 45)
        return out.split("\n", 1)[1] if out.startswith("[exit") else out

    async def check(self, h: dict) -> dict:
        t = now_ms()
        try:
            d = parse(await self._run(h))
        except Exception as ex:
            d = {"error": str(ex) or type(ex).__name__}
        d["ts"] = t
        self.last[h["id"]] = d
        self.store.db.execute("INSERT INTO infra_metrics VALUES(?,?,?)", (h["id"], t, json.dumps(d, ensure_ascii=False)))
        self._alert(h, d)
        return d

    def _alert(self, h: dict, d: dict):
        s = self.store.settings()
        if d.get("error"):
            self.fails[h["id"]] = self.fails.get(h["id"], 0) + 1
            if self.fails[h["id"]] < 3:  # one dropped SSH connection is not an outage
                return
        else:
            self.fails[h["id"]] = 0
        ran = self.started.setdefault(h["id"], set())
        ran |= {c["name"] for c in d.get("containers") or [] if c["up"]}
        now = {k: v for k, v in alerts(s, d) if not k.startswith("ct:") or k[3:] in ran}
        old = self.active.get(h["id"], {})
        new = [v for k, v in now.items() if k not in old]
        gone = [v for k, v in old.items() if k not in now]
        self.active[h["id"]] = now
        from . import bots
        if new:
            bots.add(self.store, None, None, "fyi", f"Инфраструктура: {h['name']}", "\n".join("- " + x for x in new))
        if gone and s.get("infraNotifyResolved", True):
            bots.add(self.store, None, None, "fyi", f"Инфраструктура: {h['name']} в норме", "\n".join("- прошло: " + x for x in gone))
        if new and self.notify:
            try:
                asyncio.get_running_loop().create_task(self.notify(h, new))
            except RuntimeError:
                pass

    notify = None  # async (host, [texts]): set by the app to post alerts to bot channels

    def history(self, hid: str, hours: float = 24, points: int = 240) -> list:
        since = now_ms() - int(hours * 3600 * 1000)
        rows = [json.loads(r[0]) for r in self.store.db.execute("SELECT data FROM infra_metrics WHERE host=? AND ts>=? ORDER BY ts", (hid, since))]
        step = max(1, len(rows) // points)
        return rows[::step]

    def prune(self):
        self.store.db.execute("DELETE FROM infra_metrics WHERE ts<?", (now_ms() - KEEP_MS,))

    async def loop(self):
        n = 0
        while True:
            s = self.store.settings()
            if s.get("infraSection", True):
                hs = all_hosts(s)
                await asyncio.gather(*(self.check(h) for h in hs), return_exceptions=True)
                n += 1
                if n % 60 == 1:
                    self.prune()
            try:
                await asyncio.wait_for(self.wake.wait(), max(15, int(s.get("infraInterval") or 60)))
            except asyncio.TimeoutError:
                pass
            self.wake.clear()


def summary(h: dict, d: dict | None, active: dict | None = None) -> str:
    if not d:
        return f"{h['name']}: ещё не опрашивался"
    if d.get("error"):
        return f"{h['name']}: не отвечает ({d['error'][:200]})"
    parts = []
    if d.get("load") is not None:
        parts.append(f"нагрузка {d['load']:.2f} на {d.get('cpus') or '?'} ядер")
    m = d.get("mem")
    if m and m["total"]:
        parts.append(f"память {(m['total'] - m['avail']) / 2**30:.1f}/{m['total'] / 2**30:.1f} ГБ")
    for x in d.get("disks") or []:
        parts.append(f"диск {x['mount']} {100 * x['used'] / x['total']:.0f}% ({(x['total'] - x['used']) / 2**30:.1f} ГБ свободно)")
    for g in d.get("gpus") or []:
        parts.append(f"GPU {g['name']}: {g.get('temp') or 0:.0f} °C, {g.get('clock') or 0:.0f} МГц, загрузка {g.get('util') or 0:.0f}%, "
                     f"память {g.get('memUsed') or 0:.0f}/{g.get('memTotal') or 0:.0f} МиБ")
    cs = d.get("containers") or []
    if cs:
        down = [c["name"] for c in cs if not c["up"]]
        parts.append(f"контейнеров {len(cs)}" + (f", не работают: {', '.join(down)}" if down else ", все работают"))
    if d.get("failed"):
        parts.append("упавшие службы: " + ", ".join(d["failed"]))
    al = list((active or {}).values())
    return f"{h['name']} ({h.get('host') or 'локально'}): " + "; ".join(parts) + (f". Тревоги: {'; '.join(al)}" if al else "")


def infra_tools(mon, store, prof: dict | None) -> list:
    async def status(a):
        s = store.settings()
        hs = [h for h in all_hosts(s) if allowed(prof, h)]
        if a.get("server"):
            h = find(s, a["server"])
            if not h or not allowed(prof, h):
                return f"Нет сервера «{a['server']}». Доступны: " + (", ".join(x["name"] for x in hs) or "ни одного")
            hs = [h]
        if not hs:
            return "Серверов нет. Пользователь добавляет их в разделе «Инфраструктура»."
        out = []
        for h in hs:
            d = await mon.check(h) if a.get("fresh") else mon.last.get(h["id"])
            out.append(summary(h, d, mon.active.get(h["id"])))
        return "\n".join(out)

    return [make_tool("infra_status", "Состояние серверов из раздела «Инфраструктура»: нагрузка, память, диски, GPU (температура, частота), "
                      "контейнеры, упавшие службы и активные тревоги. Команды на сервере: ssh_exec с server = имя сервера.",
                      {"server": P("string", "Имя сервера; без него все доступные"), "fresh": P("boolean", "Опросить сейчас, а не взять последний замер")},
                      [], status)]

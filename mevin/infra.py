"""Infrastructure: servers the user watches (settings.infraHosts), their metrics over SSH with history, threshold alerts in
the inbox, and tools so a bot can look at them. A server names an SSH key from the vault instead of holding one, so one key
serves many servers and the model never sees it."""
import asyncio
import json
import logging
import re
import uuid

from .store import new_id, now_ms
from .tools import P, make_tool

LOCAL = "local"
KEEP_MS = 7 * 24 * 3600 * 1000
ALERTS = {"disk": 95, "mem": 95, "gpuTemp": 85}
SCRIPT = r"""LC_ALL=C; export LC_ALL
echo "load=$(cut -d' ' -f1 /proc/loadavg)"; echo "cpus=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)"
c1=$(head -1 /proc/stat); sleep 1; c2=$(head -1 /proc/stat)
printf '%s\n%s\n' "$c1" "$c2" | awk '{t=0;for(i=2;i<=9&&i<=NF;i++)t+=$i;id=$5+$6;if(NR==1){t1=t;i1=id}else if(t>t1)printf "cpu=%.1f\n",100*(1-(id-i1)/(t-t1))}'
echo "uptime=$(cut -d' ' -f1 /proc/uptime)"
awk '/^MemTotal:/{t=$2}/^MemAvailable:/{a=$2}END{print "mem="t"|"a}' /proc/meminfo
df -P -k -x tmpfs -x devtmpfs -x overlay -x squashfs -x efivarfs 2>/dev/null | awk 'NR>1&&$2>0{printf "disk=%s|%.0f|%.0f\n",$6,$2,$2-$4}'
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
        elif k == "cpu":
            d["cpu"] = _num(v)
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
    return h["id"] in (prof.get("infra") or [])


def live(store, prof: dict | None) -> dict | None:
    """The profile as saved now, so a grant removed mid-run stops working at once. A deleted bot keeps no servers."""
    if not (prof and prof.get("bot")):
        return prof
    cur = next((a for a in store.settings().get("agents") or [] if a.get("id") == prof.get("id")), None)
    return cur or {**prof, "infra": []}


def ssh_entry(vault, h: dict, s: dict | None = None, depth: int = 0) -> dict:
    """The connection for a server: its address plus the secret of the vault key it names, and the same for the server
    it is reached through (h["via"]). Raises if a key or the jump server is gone."""
    k = vault.get(h.get("key") or "")
    if not k or not k.get("secret"):
        raise ValueError(f"У сервера «{h['name']}» нет ключа: выберите запись сейфа в разделе «Инфраструктура»")
    e = {"id": h["id"], "name": h["name"], "host": h.get("host"), "port": h.get("port") or 22, "user": h.get("user") or "root",
         "secret": k["secret"], "keyName": k.get("name") or ""}
    if h.get("via"):
        j = next((x for x in hosts(s or {}) if x["id"] == h["via"]), None)
        if not j or depth >= 3:
            raise ValueError(f"У сервера «{h['name']}» нет промежуточного сервера: проверьте поле «Через сервер»")
        e["via"] = ssh_entry(vault, j, s, depth + 1)
    return e


def via_loop(hs: list, hid: str, via: str) -> bool:
    """True when reaching hid through via would pass hid again, or the chain is longer than 3 jumps."""
    by, seen = {x["id"]: x for x in hs}, {hid}
    for _ in range(4):
        if not via:
            return False
        if via in seen or via not in by:
            return True
        seen.add(via)
        via = by[via].get("via") or ""
    return True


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
        self.unit0: dict[str, set] = {}  # units already failed when watching began: shown, but not an alert
        self.wake = asyncio.Event()
        init_db(store)

    async def _run(self, h: dict) -> str:
        if h.get("local"):
            p = await asyncio.create_subprocess_exec("sh", "-c", SCRIPT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
            try:
                out, _ = await asyncio.wait_for(p.communicate(), 30)
            except BaseException:
                import os
                import signal
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await p.wait()
                raise
            return out.decode(errors="replace")
        from .vault import ssh_run
        e = ssh_entry(self.vault, h, self.store.settings())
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
        old = self.active.get(h["id"], {})
        ran = self.started.setdefault(h["id"], set())
        if d.get("error"):  # what was wrong before the outage cannot be measured now, so it is neither new nor resolved
            now = {**old, **dict(alerts(s, d))}
        else:
            ran |= {c["name"] for c in d.get("containers") or [] if c["up"]}
            failed = set(d.get("failed") or [])
            u0 = self.unit0.setdefault(h["id"], set(failed))
            u0 &= failed  # a unit that came back and fails again is news
            now = {k: v for k, v in alerts(s, d) if not (k.startswith("ct:") and k[3:] not in ran) and not (k.startswith("unit:") and k[5:] in u0)}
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
    if d.get("cpu") is not None:
        parts.append(f"CPU {d['cpu']:.0f}%")
    if d.get("load") is not None:
        parts.append(f"очередь задач (load average) {d['load']:.2f} на {d.get('cpus') or '?'} ядрах")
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


MAP_KINDS = ("internet", "router", "pc", "cloud", "other")


def clean_map(m: dict) -> dict:
    nodes, ids = [], set()
    for n in (m.get("nodes") or [])[:200]:
        nid = str(n.get("id") or "")[:40]
        if re.fullmatch(r"n[\w-]{1,39}", nid) and nid not in ids:
            ids.add(nid)
            nodes.append({"id": nid, "label": str(n.get("label") or "")[:60], "kind": n.get("kind") if n.get("kind") in MAP_KINDS else "other",
                          **({"by": str(n["by"])[:40]} if n.get("by") else {})})
    links, seen = [], set()
    for ln in (m.get("links") or [])[:500]:
        a, b = str(ln.get("a") or "")[:40], str(ln.get("b") or "")[:40]
        if a and b and a != b and (a, b) not in seen and (b, a) not in seen:
            seen.add((a, b))
            links.append({"a": a, "b": b, "label": str(ln.get("label") or "")[:60]})
    pos = {str(k)[:40]: {"x": max(0, min(5000, int(v.get("x") or 0))), "y": max(0, min(5000, int(v.get("y") or 0)))}
           for k, v in list((m.get("pos") or {}).items())[:400] if isinstance(v, dict)}
    return {"nodes": nodes, "links": links, "pos": pos, "rev": int(m.get("rev") or 0), "name": str(m.get("name") or "")[:60]}


def clean_maps(mm: dict) -> dict:
    """Storage is {map_id: map}. A legacy flat map migrates into the first map."""
    if not isinstance(mm, dict):
        mm = {}
    if "nodes" in mm or "links" in mm or "pos" in mm or not mm:
        mm = {"m1": {**mm, "name": mm.get("name") or "Карта 1"}} if mm else {}
    out, ids = {}, set()
    for mid, m in list(mm.items())[:20]:
        mid = str(mid or "")[:40]
        if not re.fullmatch(r"m[\w-]{1,39}", mid) or mid in ids or not isinstance(m, dict):
            continue
        ids.add(mid)
        out[mid] = clean_map(m)
    return out


def map_text(s: dict, visible: list) -> str:
    mm = clean_maps(s.get("infraMaps") or s.get("infraMap") or {})
    hidden = {h["id"] for h in all_hosts(s)} - {h["id"] for h in visible}
    out = []
    for mid, m in mm.items():
        names = {h["id"]: h["name"] for h in visible} | {n["id"]: n.get("label") or n["kind"] for n in m.get("nodes") or []}
        rows = [f"{names[x['a']]} — {names[x['b']]}" + (f" ({x['label']})" if x.get("label") else "")
                for x in m.get("links") or [] if x["a"] in names and x["b"] in names and not {x["a"], x["b"]} & hidden]
        if rows:
            out.append((f"Карта «{m['name']}»: " if len(mm) > 1 else "Связи на карте: ") + "; ".join(rows))
    return "\n".join(out)


def infra_tools(mon, store, prof: dict | None) -> list:
    async def status(a):
        s, p = store.settings(), live(store, prof)
        hs = [h for h in all_hosts(s) if allowed(p, h)]
        if a.get("server"):
            h = find(s, a["server"])
            if not h or not allowed(p, h):
                return f"Нет сервера «{a['server']}». Доступны: " + (", ".join(x["name"] for x in hs) or "ни одного")
            hs = [h]
        if not hs:
            return "Серверов нет. Пользователь добавляет их в разделе «Инфраструктура»."
        out = []
        for h in hs:
            d = await mon.check(h) if a.get("fresh") else mon.last.get(h["id"])
            out.append(summary(h, d, mon.active.get(h["id"])))
        if not a.get("server") and (links := map_text(s, hs)):
            out.append(links)
        return "\n".join(out)

    async def edit_map(a):
        try:
            return change_map(a)
        except ValueError as x:
            return str(x)

    def change_map(a):
        with store.lock:
            return change(a)

    def change(a):
        s, p = store.settings(), live(store, prof)
        mm = clean_maps(s.get("infraMaps") or s.get("infraMap") or {})
        q = (a.get("map") or "").strip().casefold()
        mid = None
        if q:
            hit = [x for x in mm if x.casefold() == q] or [x for x in mm if mm[x]["name"].casefold() == q]
            if len(hit) > 1:
                return "Карт «%s» несколько, укажи id: %s" % (a["map"], ", ".join(hit))
            mid = hit[0] if hit else None
            if not mid:
                return "Нет карты «%s». Карты: %s" % (a["map"], ", ".join(x["name"] for x in mm.values()) or "ни одной")
        else:
            mid = next(iter(mm), None)
            if not mid:
                mid, mm[mid] = "m1", clean_map({"name": "Карта 1"})
        m = dict(mm[mid])
        mine = (p or {}).get("id") if p and p.get("bot") else None

        def node(name, own=False):
            n = (name or "").strip().casefold()
            if not n:
                return None
            h = find(s, name)
            if h:
                return h["id"] if allowed(p, h) else None
            hit = [x for x in m["nodes"] if n == x["id"].casefold()] or [x for x in m["nodes"] if n == x["label"].casefold()]
            if own and mine:  # a bot draws only around its own nodes and its servers
                hit = [x for x in hit if x.get("by") == mine]
            if len(hit) > 1:
                raise ValueError(f"Узлов «{name}» несколько, укажи id: " + ", ".join(x["id"] for x in hit))
            return hit[0]["id"] if hit else None
        act = a.get("action")
        if act == "add_node":
            if not (a.get("label") or "").strip():
                return "Нужно label: название узла"
            if node(a["label"]):
                return f"Узел «{a['label']}» уже есть"
            nid = "n" + uuid.uuid4().hex[:10]
            m["nodes"].append({"id": nid, "label": a["label"].strip(), "kind": a.get("kind") or "other", **({"by": mine} if mine else {})})
            done = f"Добавлен узел «{a['label'].strip()}»"
        elif act == "remove_node":
            nid = node(a.get("a"))
            n = next((x for x in m["nodes"] if x["id"] == nid), None)
            if not n:
                return f"Нет своего узла «{a.get('a')}»: серверы удаляет пользователь"
            if mine and n.get("by") != mine:
                return f"Узел «{n['label']}» добавил не этот бот: удалить его может пользователь"
            m["nodes"].remove(n)
            m["links"] = [x for x in m["links"] if nid not in (x["a"], x["b"])]
            m["pos"].pop(nid, None)
            done = f"Удалён узел «{n['label']}»"
        elif act in ("link", "unlink"):
            x, y = node(a.get("a"), True), node(a.get("b"), True)
            if not x or not y or x == y:
                return f"Нет узла «{a.get('a') if not x else a.get('b')}». Узлы: серверы из infra_status и узлы карты"
            m["links"] = [ln for ln in m["links"] if {ln["a"], ln["b"]} != {x, y}]
            if act == "link":
                m["links"].append({"a": x, "b": y, "label": (a.get("label") or "")[:60]})
            done = f"{'Связаны' if act == 'link' else 'Связь убрана'}: {a['a']} — {a['b']}"
        else:
            return "action: add_node, remove_node, link или unlink"
        m["rev"] += 1
        mm[mid] = clean_map(m)
        store.save_settings({"infraMaps": mm})
        return done

    return [make_tool("infra_map", "Изменить карту в разделе «Инфраструктура»: добавить или удалить узел (Интернет, роутер, ПК, облако) "
                      "и провести или убрать связь между узлами и серверами. Серверы добавляет пользователь.",
                      {"action": P("string", "add_node, remove_node, link или unlink", enum=["add_node", "remove_node", "link", "unlink"]),
                       "label": P("string", "add_node: название узла; link: подпись связи (VPN, SSH 2224, 1 Гбит/с)"),
                       "kind": P("string", "add_node: тип узла", enum=list(MAP_KINDS)),
                       "a": P("string", "Узел или сервер: имя или название (remove_node, link, unlink)"),
                       "b": P("string", "Второй узел или сервер (link, unlink)"),
                       "map": P("string", "Карта по имени или id; без него первая")},
                      ["action"], edit_map),
            make_tool("infra_status", "Состояние серверов из раздела «Инфраструктура»: нагрузка, память, диски, GPU (температура, частота), "
                      "контейнеры, упавшие службы и активные тревоги. Команды на сервере: ssh_exec с server = имя сервера.",
                      {"server": P("string", "Имя сервера; без него все доступные"), "fresh": P("boolean", "Опросить сейчас, а не взять последний замер")},
                      [], status)]

"""Persistent dependency-ordered workflows, with explicit uncertain outcomes."""
import hashlib
import re
from .ops import PRIORITIES, bounded, dump, ident, now

TERMINAL = {"done", "failed", "unverified", "cancelled"}
NODE_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")

def compile_workflow(engine, body, scheduler, key=None):
    engine.require("workflows")
    steps = body.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise ValueError("Workflow needs 1–20 steps")
    clean, ids = [], set()
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError("Invalid step")
        nid = step.get("id", f"step{i+1}")
        if not isinstance(nid, str) or not NODE_ID.fullmatch(nid) or nid in ids:
            raise ValueError("Duplicate or invalid step ID")
        ids.add(nid)
        after = step.get("after", [clean[-1]["id"]] if clean else [])
        if not isinstance(after, list) or any(not isinstance(x, str) or not NODE_ID.fullmatch(x) for x in after) or len(set(after)) != len(after):
            raise ValueError("Invalid dependencies")
        base = {"id":nid, "after":after, "type":step.get("type")}
        if base["type"] == "record":
            engine.require("tasks")
            p = step.get("priority", "P2")
            if p not in PRIORITIES:
                raise ValueError("Invalid priority")
            base.update(title=bounded(step.get("title"),240,"title"),priority=p)
        elif base["type"] == "dispatch":
            tid = bounded(step.get("task"),128,"schedule id")
            t = scheduler.get(tid)
            if not t or not t["enabled"]:
                raise ValueError("Choose an existing enabled schedule")
            base.update(task=tid,hash=engine.schedule_hash(t),requireVerified=step.get("requireVerified") is True)
        elif base["type"] == "approval":
            base.update(title=bounded(step.get("title"),240,"approval title"))
        else:
            raise ValueError("Supported steps: record, dispatch, approval")
        clean.append(base)
    seen = set()
    while len(seen)<len(clean):
        ready = {x["id"] for x in clean if set(x["after"])<=seen and x["id"] not in seen}
        if not ready:
            raise ValueError("Missing dependency or cycle")
        seen |= ready
    condition=body.get("condition")
    if condition is not None and (not isinstance(condition,dict) or set(condition)!={"field","equals"} or
            not isinstance(condition["field"],str) or len(condition["field"])>80 or
            type(condition["equals"]) not in (str,bool,int,type(None)) or len(str(condition["equals"]))>500):
        raise ValueError("Condition requires field and scalar equals")
    kind=bounded(body.get("event"),80,"event")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+",kind):
        raise ValueError("Invalid event kind")
    source=body.get("source","admin")
    if source!="admin":
        src=engine.get("source",source) if isinstance(source,str) else None
        if not src or not src["enabled"] or kind not in src["kinds"]:
            raise ValueError("Choose an enabled source authorized for this event")
    return {"id":key or ident(),"title":bounded(body.get("title"),240,"title"),"event":kind,"source":source,
            "condition":condition,"steps":clean,"enabled":body.get("enabled") is True}

def create_runs(engine,event):
    engine.require("workflows")
    out=[]
    for w in sorted(engine.list("workflow"),key=lambda x:x["id"]):
        if not w["enabled"] or w["event"]!=event["kind"] or w.get("source","admin")!=event.get("source","admin"):
            continue
        c=w.get("condition")
        if c is not None:
            v=event["data"].get(c["field"])
            if c["field"] not in event["data"] or type(v) is not type(c["equals"]) or v!=c["equals"]:
                continue
        if len(out)>=10:
            raise ValueError("More than ten matching workflows; narrow the triggers")
        key=hashlib.sha256(dump([w["id"],event["id"]]).encode()).hexdigest()
        old=engine.get("workflow_run",key)
        if old:
            out.append(old)
            continue
        if any("id" not in x or "after" not in x for x in w["steps"]):
            raise ValueError("Re-save legacy workflow to validate dependencies")
        run={"id":key,"workflow":w["id"],"event":event["id"],"status":"queued","at":now(),
             "definition":w,"nodes":{x["id"]:{"status":"pending"} for x in w["steps"]},"steps":[]}
        engine.put("workflow_run",key,run,unique=True)
        out.append(run)
    return out

def save(engine,run):
    run["updated"]=now()
    engine.put("workflow_run",run["id"],run)

def advance(engine,run,scheduler):
    if run["status"] in TERMINAL or not engine.on("workflows"):
        return run
    w=run.get("definition")
    if not w or engine.get("workflow",run["workflow"])!=w or (w.get("source","admin")!="admin" and not (engine.get("source",w["source"]) or {}).get("enabled")):
        run["status"]="unverified"
        save(engine,run)
        return run
    nodes=run["nodes"]
    if any(n["status"] in ("failed","unverified","cancelled") for n in nodes.values()):
        run["status"]="unverified" if any(n["status"]=="unverified" for n in nodes.values()) else "failed"
        save(engine,run)
        return run
    for step in w["steps"]:
        if not engine.on("workflows") or engine.get("workflow",w["id"])!=w:
            run["status"]="unverified"
            save(engine,run)
            return run
        n=nodes[step["id"]]
        if n["status"]!="pending" or any(nodes[x]["status"]!="done" for x in step["after"]):
            continue
        if step["type"]=="record":
            tid=hashlib.sha256(dump([run["id"],step["id"]]).encode()).hexdigest()
            try:
                if not engine.get("task",tid):
                    engine.task({"title":step["title"],"priority":step["priority"],"source":run["event"]},tid)
                n.update(status="done",task=tid)
            except (ValueError,PermissionError):
                n.update(status="failed",reason="Task record rejected")
        elif step["type"]=="approval":
            n.update(status="waiting",title=step["title"])
        else:
            t=scheduler.get(step["task"])
            if not t or not t["enabled"] or engine.schedule_hash(t)!=step["hash"]:
                n.update(status="failed",reason="Schedule changed; re-save workflow")
            else:
                n.update(status="dispatching")
                save(engine,run)
                try:
                    chat=scheduler.dispatch_workflow(t,workflow_run=run["id"],workflow_node=step["id"])
                    if not chat:
                        n.update(status="pending")
                        save(engine,run)
                        continue
                    n.update(status="running",chat=chat)
                except Exception:
                    n.update(status="unverified",reason="Uncertain dispatch; operator review required")
        save(engine,run)
        if n["status"] in ("failed","unverified","cancelled"):
            break
    statuses={n["status"] for n in nodes.values()}
    if statuses=={"done"}:
        run["status"]="done"
    elif "unverified" in statuses:
        run["status"]="unverified"
    elif "failed" in statuses or "cancelled" in statuses:
        run["status"]="failed"
    elif "running" in statuses or "dispatching" in statuses:
        run["status"]="running"
    elif "waiting" in statuses:
        run["status"]="waiting"
    else:
        run["status"]="queued"
    run["steps"]=[{"id":x["id"],"type":x["type"],**nodes[x["id"]]} for x in w["steps"]]
    save(engine,run)
    return run

def finish(engine,rid,nid,chat,status,verdict=None):
    if not rid or not nid or engine._db is None and not (engine.store.root/"operations.db").exists():
        return
    with engine.store.lock:
        run=engine.get("workflow_run",rid)
        if not run or run["status"] in TERMINAL:
            return
        n=run.get("nodes",{}).get(nid)
        if not n or n.get("chat")!=chat or n["status"]!="running":
            return
        step=next((x for x in run["definition"]["steps"] if x["id"]==nid),{})
        if status=="ok" and step.get("requireVerified") and verdict!="PASSED":
            status="unverified"
        n.update(status="done" if status=="ok" else "unverified" if status in ("drained","stopped","unverified") else "failed",
                 runtime_status=status,verification=verdict or "UNVERIFIED",finished=now())
        save(engine,run)

def decide(engine,rid,nid,approve):
    engine.require("workflows")
    with engine.store.lock:
        run=engine.get("workflow_run",rid)
        if not run or run["status"] in TERMINAL:
            raise KeyError(rid)
        if engine.get("workflow",run["workflow"])!=run.get("definition"):
            raise ValueError("Workflow definition changed")
        n=run.get("nodes",{}).get(nid)
        if not n or n["status"]!="waiting":
            raise ValueError("Node is not awaiting approval")
        n.update(status="done" if approve else "cancelled",approved=approve,finished=now())
        save(engine,run)
        return run

def recover(engine):
    if not engine.on("workflows"):
        return
    for run in engine.list("workflow_run"):
        if run["status"] in TERMINAL:
            continue
        nodes=run.get("nodes")
        if not nodes:
            run["status"]="unverified"
        else:
            for n in nodes.values():
                if n["status"] in ("dispatching","running"):
                    n.update(status="unverified",reason="Interrupted by service restart")
                    run["status"]="unverified"
        save(engine,run)

def tick(engine,scheduler):
    if not engine.on("workflows"):
        return
    for run in engine.list("workflow_run"):
        if run["status"] not in TERMINAL:
            advance(engine,run,scheduler)


def cancel(engine,rid):
    """Cancel future steps, without claiming to have stopped an already running agent."""
    engine.require("workflows")
    with engine.store.lock:
        r=engine.get("workflow_run",rid)
        if not r:
            raise KeyError(rid)
        if r["status"] in TERMINAL:
            raise ValueError("Workflow already terminal")
        for n in r.get("nodes",{}).values():
            if n["status"] in ("pending","waiting"):
                n["status"]="cancelled"
            elif n["status"] in ("dispatching","running"):
                n.update(status="unverified",reason="Future steps cancelled; check agent session separately")
        r["status"]="cancelled"
        r["steps"]=[{"id":x["id"],"type":x["type"],**r["nodes"][x["id"]]} for x in r.get("definition",{}).get("steps",[])]
        save(engine,r)
        return r

"""Personal and agent tasks share the existing record store."""
import hashlib
from datetime import date,datetime,timedelta,timezone
from .ops import bounded,dump,ident,now,PRIORITIES

STATES=("proposed","open","in_progress","waiting","done","cancelled","rejected")
CLOSED={"done","cancelled","rejected"}
FIELDS={"title","details","source","state","priority","due","project","parent","checklist",
        "estimateMinutes","spentMinutes","plannedDate","reminderAt","scope"}

class Conflict(ValueError):
    pass

def day(v):
    if v=="":
        return v
    if not isinstance(v,str) or len(v)!=10 or date.fromisoformat(v).isoformat()!=v:
        raise ValueError("Expected YYYY-MM-DD")
    return v

def number(v,maximum=525600):
    if type(v) is not int or not 0<=v<=maximum:
        raise ValueError("Invalid integer")
    return v

def normalize(t):
    return {"scope":"user" if t.get("owner")=="admin" else "agent","project":"","parent":"",
            "checklist":[],"estimateMinutes":0,"spentMinutes":0,"plannedDate":"","reminderAt":0,
            "reminderSent":0,"created":t.get("updated",0),
            "completed":t.get("updated",0) if t.get("state")=="done" else 0,
            "revision":0,"history":[],"timerStarted":0,"timerRemainder":0,**t}

def read(e,key):
    e.require("tasks")
    t=e.get("task",key)
    if not t:
        raise KeyError(key)
    return normalize(t)

def check_revision(t,revision):
    if type(revision) is not int or revision!=t.get("revision",0):
        raise Conflict("Task changed; refresh and retry")

def commit(e,t,actor,action,fields):
    t["updated"]=now()
    t["revision"]+=1
    t["history"]=(t["history"]+[{"at":t["updated"],"actor":actor,"action":action,
                  "fields":fields,"state":t["state"]}])[-40:]
    e.put("task",t["id"],t)
    return t

def stop(t):
    elapsed=max(0,(now()-t["timerStarted"])//1000)+t["timerRemainder"]
    t["spentMinutes"]=min(525600,t["spentMinutes"]+elapsed//60)
    t["timerRemainder"]=elapsed%60
    t["timerStarted"]=0

def save(e,body,key=None,owner=None,chat=None,proposal=False):
    e.require("tasks")
    if not isinstance(body,dict) or set(body)-FIELDS-{"revision"}:
        raise ValueError("Unknown task fields")
    key=key or ident()
    with e.store.lock:
        e.require("tasks")
        raw=e.get("task",key)
        old=normalize(raw) if raw else {}
        if owner is not None and old and (old["owner"]!=owner or old["scope"]!="agent"):
            if not (proposal and old["owner"]==owner and old["scope"]=="user" and old["state"]=="proposed"):
                raise PermissionError("Task controlled by user or another profile")
        if proposal and old and old["state"]!="proposed":
            raise PermissionError("Proposal already decided")
        if "revision" in body:
            check_revision(old,body["revision"])
        if owner is not None and "scope" in body:
            raise PermissionError("Agent cannot choose scope")
        if proposal and set(body)-{"title","details","source","priority","due","project","estimateMinutes"}:
            raise PermissionError("Only proposal fields allowed")
        b={**old,**{k:v for k,v in body.items() if k in FIELDS}}
        scope="user" if proposal else b.get("scope","agent" if owner is not None else "user")
        if scope not in ("user","agent") or old and scope!=old["scope"]:
            raise ValueError("Invalid or changed scope")
        state="proposed" if proposal else b.get("state","open")
        priority=b.get("priority","P2")
        if state not in STATES or priority not in PRIORITIES or scope=="agent" and state in ("proposed","rejected"):
            raise ValueError("Invalid status or priority")
        checks=b.get("checklist",[])
        if not isinstance(checks,list) or len(checks)>40:
            raise ValueError("Checklist limit 40")
        items=[]
        for x in checks:
            if not isinstance(x,dict) or set(x)-{"title","done"} or type(x.get("done",False)) is not bool:
                raise ValueError("Invalid checklist item")
            items.append({"title":bounded(x.get("title"),240,"checklist"),"done":x.get("done",False)})
        parent=bounded(b.get("parent",""),128,"parent",True)
        if owner is not None and parent:
            raise PermissionError("Only user can link subtasks")
        seen={key}
        cursor=parent
        while cursor:
            if cursor in seen or len(seen)>32:
                raise ValueError("Parent cycle or excessive nesting")
            seen.add(cursor)
            p=read(e,cursor)
            if p["scope"]!=scope:
                raise ValueError("Parent scope mismatch")
            cursor=p["parent"]
        reminder=number(b.get("reminderAt",0),253402300799999)
        t={"id":key,"title":bounded(b.get("title"),240,"title"),
           "details":bounded(b.get("details",""),4000,"details",True),
           "source":bounded(b.get("source",""),500,"source",True),
           "state":state,"scope":scope,"priority":priority,"due":day(b.get("due","")),
           "project":bounded(b.get("project",""),120,"project",True),"parent":parent,"checklist":items,
           "estimateMinutes":number(b.get("estimateMinutes",0)),"spentMinutes":number(b.get("spentMinutes",0)),
           "plannedDate":day(b.get("plannedDate","")),"reminderAt":reminder,
           "reminderSent":old.get("reminderSent",0) if reminder==old.get("reminderAt") else 0,
           "owner":owner if owner is not None else old.get("owner","admin"),
           "chat":chat if chat is not None else old.get("chat",""),
           "created":old.get("created",now()),"completed":(old.get("completed") or now()) if state=="done" else 0,
           "revision":old.get("revision",0),"history":old.get("history",[]),
           "timerStarted":old.get("timerStarted",0),"timerRemainder":old.get("timerRemainder",0)}
        if state in CLOSED and t["timerStarted"]:
            stop(t)
        return commit(e,t,owner or "user","proposal" if proposal else "create" if not raw else "update",
                      sorted(k for k in FIELDS if old.get(k)!=t.get(k)))

def query(e,owner=None,state=None,priority=None,q="",limit=50,offset=0,scope="",project="",planned="",today=""):
    e.require("tasks")
    if (state and state not in STATES) or (priority and priority not in PRIORITIES) or scope not in ("","user","agent"):
        raise ValueError("Invalid filter")
    q=bounded(q,500,"query",True).casefold()
    planned=day(planned)
    today=day(today) or datetime.now(timezone.utc).date().isoformat()
    rows=[]
    for raw in e.list("task"):
        t=normalize(raw)
        if owner is not None and (t["owner"]!=owner or t["scope"]!="agent"):
            continue
        if scope and t["scope"]!=scope or state and t["state"]!=state or priority and t["priority"]!=priority:
            continue
        if project and t["project"]!=project or planned and t["plannedDate"]!=planned:
            continue
        if q and q not in " ".join(t[k] for k in ("title","details","source","project")).casefold():
            continue
        t["overdue"]=bool(t["due"] and t["due"]<today and t["state"] not in CLOSED|{"proposed"})
        rows.append(t)
    rows.sort(key=lambda t:(t["state"] in CLOSED,t["priority"],t["due"] or "9999-12-31",-t["updated"],t["id"]))
    return rows[max(0,offset):max(0,offset)+max(1,min(limit,2000))]

def propose(e,body,owner,chat):
    source=bounded(body.get("source"),500,"source")
    key=hashlib.sha256(dump(["user-proposal",owner,source]).encode()).hexdigest()
    return save(e,body,key,owner,chat,proposal=True)

def decide(e,key,accept,revision):
    with e.store.lock:
        t=read(e,key)
        check_revision(t,revision)
        if t["scope"]!="user" or t["state"]!="proposed":
            raise Conflict("Proposal already decided")
        return save(e,{"state":"open" if accept else "rejected","revision":revision},key)

def timer(e,key,start,revision):
    with e.store.lock:
        t=read(e,key)
        check_revision(t,revision)
        if t["scope"]!="user" or t["state"] in CLOSED|{"proposed"}:
            raise ValueError("Timer requires active user task")
        if start==bool(t["timerStarted"]):
            return t
        if start:
            t["timerStarted"]=now()
        else:
            stop(t)
        return commit(e,t,"user","timer_start" if start else "timer_stop",["timerStarted","spentMinutes"])

def remove(e,key):
    with e.store.lock:
        read(e,key)
        if any(normalize(x)["parent"]==key for x in e.list("task")):
            raise Conflict("Move or delete subtasks first")
        return e.delete("task",key)

def dashboard(e,today,scope="user"):
    today=day(today)
    if not today:
        raise ValueError("Select a date")
    rows=query(e,scope=scope,today=today,limit=2000)
    active=[t for t in rows if t["state"] not in CLOSED|{"proposed"}]
    start=date.fromisoformat(today)-timedelta(days=6)
    daily=[]
    for i in range(7):
        ds=(start+timedelta(days=i)).isoformat()
        daily.append({"date":ds,"completed":sum(bool(t["completed"]) and datetime.fromtimestamp(t["completed"]/1000,timezone.utc).date().isoformat()==ds for t in rows)})
    plan=[t for t in active if t["plannedDate"]==today or t["due"] and t["due"]<=today or t["priority"]=="P0"]
    return {"today":today,"counts":{s:sum(t["state"]==s for t in rows) for s in STATES},
            "projects":sorted({t["project"] for t in rows if t["project"]}),"overdue":sum(t["overdue"] for t in active),
            "plan":plan,"plannedMinutes":sum(max(0,t["estimateMinutes"]-t["spentMinutes"]) for t in plan),
            "spentMinutes":sum(t["spentMinutes"] for t in rows),"completedByDay":daily}

def reminders(e):
    if not e.on("tasks"):
        return
    from . import bots
    with e.store.lock:
        if not e.on("tasks"):
            return
        bots.init_db(e.store)
        at=now()
        for t in query(e,scope="user",limit=2000):
            r=t["reminderAt"]
            if not r or r>at or t["reminderSent"]==r or t["state"] in CLOSED|{"proposed"}:
                continue
            iid="task-reminder-"+hashlib.sha256(dump([t["id"],r]).encode()).hexdigest()
            e.store.db.execute("INSERT OR IGNORE INTO inbox VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (iid,None,None,"fyi","Напоминание о задаче",t["title"][:200],"[]","","",None,"open",None,None,at,at))
            t.pop("overdue",None)
            t["reminderSent"]=r
            e.put("task",t["id"],t)

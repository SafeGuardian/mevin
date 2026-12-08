import pytest
from mevin.ops import Engines,validate_config,now
from mevin.store import Store
from mevin import task_registry as tr,bots

def make(tmp_path):
    st=Store(tmp_path)
    st.set_protected("optionalEngines",validate_config({"modules":{"tasks":True}}))
    return st,Engines(st)

def test_proposal_isolation(tmp_path):
    _,e=make(tmp_path)
    p=tr.propose(e,{"title":"Email","source":"mail1","priority":"P1"},"bot","chat")
    assert p["state"]=="proposed" and p["scope"]=="user"
    assert e.task_query("bot")==[]
    assert tr.decide(e,p["id"],True,p["revision"])["state"]=="open"
    with pytest.raises(PermissionError):
        tr.propose(e,{"title":"Changed","source":"mail1"},"bot","chat")
    with pytest.raises(PermissionError):
        e.task({"state":"done"},p["id"],"bot")
    with pytest.raises(tr.Conflict):
        e.task({"title":"stale","revision":p["revision"]},p["id"])

def test_subtasks(tmp_path):
    _,e=make(tmp_path)
    a=e.task({"title":"Parent","project":"Release"})
    b=e.task({"title":"Child","parent":a["id"],"checklist":[{"title":"check","done":False}]})
    with pytest.raises(ValueError):
        e.task({"parent":b["id"]},a["id"])
    with pytest.raises(tr.Conflict):
        tr.remove(e,a["id"])
    b=e.task({"state":"in_progress","checklist":[{"title":"check","done":True}]},b["id"])
    assert b["history"][-1]["state"]=="in_progress"
    assert e.task_query(scope="user",project="Release")[0]["id"]==a["id"]

def test_timer_plan_and_reminder(tmp_path,monkeypatch):
    st,e=make(tmp_path)
    t=e.task({"title":"Work","due":"2026-12-08","plannedDate":"2026-12-08","estimateMinutes":120,"reminderAt":now()-1})
    tr.reminders(e)
    tr.reminders(e)
    assert len(bots.inbox(st))==1
    t=tr.read(e,t["id"])
    t=tr.timer(e,t["id"],True,t["revision"])
    monkeypatch.setattr(tr,"now",lambda:t["timerStarted"]+121000)
    t=tr.timer(e,t["id"],False,t["revision"])
    assert t["spentMinutes"]==2
    assert tr.dashboard(e,"2026-12-08")["plannedMinutes"]==118

def test_legacy_and_disabled(tmp_path):
    st,e=make(tmp_path)
    e.put("task","legacy",{"id":"legacy","title":"old","owner":"bot","state":"open","priority":"P2","details":"","due":"","source":"","chat":"","updated":1})
    assert e.task_query("bot")[0]["scope"]=="agent"
    st.set_protected("optionalEngines",validate_config({}))
    with pytest.raises(PermissionError):
        tr.read(e,"legacy")

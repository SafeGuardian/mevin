import asyncio
import os
from types import SimpleNamespace
import pytest
from mevin.ops import Engines, validate_config
from mevin.store import Store
from tests.test_api import client  # noqa: F401

def make(tmp_path, **mods):
    st = Store(tmp_path)
    st.set_protected("optionalEngines", validate_config({"modules": mods}))
    return st, Engines(st)

def test_disabled_and_protected(tmp_path):
    st, e = make(tmp_path)
    assert not (tmp_path / "operations.db").exists()
    with pytest.raises(PermissionError):
        e.task({"title": "test"})
    st.save_settings({"optionalEngines": {"modules": {"tasks": True}}})
    assert not e.on("tasks")

def test_tasks_scoped(tmp_path):
    _, e = make(tmp_path, tasks=True)
    t = e.task({"title":"Mail", "priority":"P1", "due":"2026-12-10"}, owner="a")
    assert e.task({"state":"done"}, t["id"], "a")["state"] == "done"
    with pytest.raises(PermissionError):
        e.task({"title":"bad"}, t["id"], "b")

def test_event_idempotency_and_schedule_change(tmp_path):
    _, e = make(tmp_path, tasks=True, events=True, workflows=True)
    t = {"id":"s", "prompt":"fixed", "agent":"bot", "title":"S", "chat_id":"c", "enabled":True}
    calls = []
    sched = SimpleNamespace(get=lambda k: t, dispatch_workflow=lambda task, **kw: calls.append(task["id"]) or "fresh-chat")
    e.workflow({"title":"w","event":"mail","enabled":True,"steps":[{"type":"record","title":"Review"},{"type":"dispatch","task":"s"}]}, sched)
    event, fresh = e.event({"id":"a","kind":"mail","data":{"text":"untrusted"}})
    assert fresh and e.dispatch(event,sched)[0]["status"] == "running"
    assert not e.event({"id":"a","kind":"mail","data":{"text":"untrusted"}})[1]
    e.dispatch(event,sched)
    assert calls == ["s"] and len(e.list("task")) == 1
    t["prompt"] = "changed"
    event, _ = e.event({"id":"b","kind":"mail"})
    assert e.dispatch(event,sched)[0]["status"] == "failed"
    assert calls == ["s"]

def test_permission_and_endpoint(tmp_path):
    st, e = make(tmp_path)
    st.set_protected("optionalEngines", validate_config({"modules":{"permissions":True,"data_policy":True},
        "permissions":{"bot":["fs_read","delegate_task"]},"endpoints":["https://local.example/v1"]}))
    assert e.permission("bot","fs_read")
    assert not e.permission("bot","delegate_task") and not e.permission("other","fs_read")
    e.data_guard({"baseUrl":"https://local.example/v1"})
    with pytest.raises(PermissionError):
        e.data_guard({"baseUrl":"https://other.example/v1"})

@pytest.mark.skipif(not hasattr(os,"O_NOFOLLOW"),reason="POSIX")
def test_artifact_no_symlinks(tmp_path):
    st, e = make(tmp_path, artifacts=True)
    (st.workspace / "report.txt").write_text("ok")
    (tmp_path / "private.txt").write_text("secret")
    (st.workspace / "link.txt").symlink_to(tmp_path / "private.txt")
    with pytest.raises(OSError):
        e.capture("link.txt")
    with pytest.raises(ValueError):
        e.capture("../private.txt")
    a = e.capture("report.txt")
    assert e.artifact(a["id"])[1] == b"ok"
    (st.root / "operations-artifacts" / a["id"]).write_text("changed")
    with pytest.raises(ValueError):
        e.artifact(a["id"])

def test_provider_quota(tmp_path):
    st, e = make(tmp_path)
    st.set_protected("optionalEngines", validate_config({"modules":{"providers":True},
        "providerLimits":{"http://localhost:8000/v1":{"concurrency":1,"dailyCalls":1}}}))
    async def call():
        async with e.provider_slot({"baseUrl":"http://localhost:8000/v1"}):
            pass
    asyncio.run(call())
    with pytest.raises(PermissionError):
        asyncio.run(call())

def test_memory_scope_and_expiry(tmp_path):
    _, e = make(tmp_path,memory=True)
    e.memory_record("one",{"text":"release Friday","source":"mail-1"})
    e.memory_record("two",{"text":"release other","source":"mail-2"})
    e.memory_record("one",{"text":"release old","source":"mail-3","expires":"2000-01-01"})
    assert [x["source"] for x in e.memory_search("one","release")] == ["mail-1"]


def test_backup_no_overwrite_and_no_key(tmp_path):
    from mevin import backup
    root=tmp_path/"data";root.mkdir()
    (root/"settings.json").write_text('{"optionalEngines":{"modules":{"backup":true}}}')
    (root/"vault.enc").write_bytes(b"encrypted")
    (root/"vault.key").write_text("private")
    a=tmp_path/"backup.zip"
    assert backup.create(root,a)==2
    target=tmp_path/"restored"
    assert backup.restore(a,target)==2
    assert (target/"vault.enc").read_bytes()==b"encrypted" and not (target/"vault.key").exists()
    with pytest.raises(ValueError):
        backup.restore(a,target)

def test_admin_only_new_routes(client):
    from tests.test_api import pair
    h=pair(client)
    assert client.get("/api/ops/config",headers=h).status_code==403
    assert client.put("/api/ops/config",headers=h,json={"modules":{"tasks":True}}).status_code==403
    assert client.post("/api/login",json={"password":"pw"}).status_code==200
    assert client.get("/api/ops/records/task").status_code==403
    assert client.put("/api/ops/config",json={"modules":{"tasks":True}}).status_code==200
    assert client.put("/api/ops/tasks/new",json={"title":"Test"}).status_code==200
    assert len(client.get("/api/ops/records/task").json())==1


def test_workflow_fresh_session(tmp_path):
    from mevin.scheduler import Scheduler
    st, e = make(tmp_path, events=True, workflows=True)
    old = st.create_chat("old")
    calls = []
    runner = SimpleNamespace(running=lambda: [], send=lambda cid, text, **kw: calls.append((cid,text,kw)) or True)
    sched = Scheduler(st, runner)
    task = {"title":"review", "prompt":"fixed task", "chat_id":old["id"]}
    cid = sched.dispatch_workflow(task)
    assert cid != old["id"]
    assert calls == [(cid,"fixed task",{"task_title":"review","expand_macros":False})]

def test_model_guard_before_transport(tmp_path):
    from mevin import llm
    _, e = make(tmp_path)
    e.store.set_protected("optionalEngines", validate_config({"modules":{"data_policy":True},"endpoints":["https://approved.example/v1"]}))
    with pytest.raises(PermissionError):
        asyncio.run(llm.chat({"model":"x","baseUrl":"https://denied.example/v1","_ops_guard":e.data_guard},[],[]))


def test_dag_approval_and_recovery(tmp_path):
    from mevin.ops_workflow import decide,advance,recover,finish
    _,e=make(tmp_path,tasks=True,events=True,workflows=True)
    t={"id":"s","prompt":"fixed","agent":None,"title":"T","chat_id":"c","enabled":True}
    calls=[]
    sched=SimpleNamespace(get=lambda k:t,dispatch_workflow=lambda task,**kw:calls.append(kw) or "fresh")
    e.workflow({"title":"w","event":"mail","enabled":True,"steps":[
        {"id":"a","type":"approval","title":"Confirm"},
        {"id":"b","type":"dispatch","task":"s","after":["a"]},
        {"id":"c","type":"record","title":"Follow-up","after":["b"]}]},sched)
    _,_,runs=e.publish({"id":"event1","kind":"mail"},sched)
    r=runs[0]
    assert r["status"]=="waiting" and not calls
    r=advance(e,decide(e,r["id"],"a",True),sched)
    assert r["status"]=="running" and len(calls)==1 and not e.list("task")
    finish(e,r["id"],"b","fresh","ok")
    e.workflow_tick(sched)
    assert e.get("workflow_run",r["id"])["status"]=="done" and len(e.list("task"))==1
    _,_,rs=e.publish({"id":"event2","kind":"mail"},sched)
    r2=advance(e,decide(e,rs[0]["id"],"a",True),sched)
    recover(e)
    assert e.get("workflow_run",r2["id"])["status"]=="unverified"
    e.workflow_tick(sched)
    assert len(calls)==2

def test_dag_cycle_is_rejected(tmp_path):
    _,e=make(tmp_path,tasks=True,events=True,workflows=True)
    with pytest.raises(ValueError):
        e.workflow({"title":"cycle","event":"x","steps":[
            {"id":"a","type":"record","title":"a","after":["b"]},
            {"id":"b","type":"record","title":"b","after":["a"]}]},None)


def test_ingress_scoped_replay_and_revoke(tmp_path):
    from mevin.ops_events import create,ingest,revoke,public,RateLimited
    from mevin.ops import now
    _,e=make(tmp_path,tasks=True,events=True,workflows=True)
    source=create(e,{"title":"mail","kinds":["mail"],"perMinute":1})
    key,auth=source["id"],"Bearer "+source["token"]
    e.workflow({"title":"admin only","event":"mail","enabled":True,"steps":[{"type":"record","title":"admin"}]},None)
    e.workflow({"title":"source","event":"mail","source":key,"enabled":True,"steps":[{"type":"record","title":"source"}]},None)
    body={"id":"1","kind":"mail","timestamp":now(),"data":{"untrusted":"ignored"}}
    r=ingest(e,key,auth,body,None)
    assert r["new"] and len(e.list("task"))==1 and e.list("task")[0]["title"]=="source"
    assert not ingest(e,key,auth,body,None)["new"]
    with pytest.raises(ValueError):
        ingest(e,key,auth,{**body,"data":{"changed":True}},None)
    with pytest.raises(RateLimited):
        ingest(e,key,auth,{**body,"id":"2"},None)
    with pytest.raises(PermissionError):
        ingest(e,key,auth,{**body,"kind":"other"},None)
    with pytest.raises(PermissionError):
        ingest(e,key,"Bearer wrong",body,None)
    assert "token_hash" not in public(e.get("source",key))
    revoke(e,key)
    with pytest.raises(PermissionError):
        ingest(e,key,auth,body,None)


def test_control_plane_not_device_scope(client):
    from tests.test_api import pair
    from mevin import main
    h=pair(client)
    assert client.post("/api/login",json={"password":"pw"}).status_code==200
    assert client.put("/api/ops/config",json={"modules":{"data_policy":True},"endpoints":["http://localhost:8080/v1"]}).status_code==200
    client.cookies.clear()
    assert client.put("/api/settings",headers=h,json={"proxy":"http://other:1234"}).status_code==403
    assert client.put("/api/mcp",headers=h,json=[]).status_code==403
    assert client.post("/api/login",json={"password":"pw"}).status_code==200
    assert client.put("/api/ops/config",json={"modules":{"permissions":True}}).status_code==200
    client.cookies.clear()
    assert client.get("/api/chats",headers=h).status_code==403
    assert client.post("/api/login",json={"password":"pw"}).status_code==200
    assert client.get("/api/chats").status_code==200


def test_task_filters_and_artifact_tool(tmp_path):
    st,e=make(tmp_path,tasks=True,artifacts=True)
    e.task({"title":"Low","priority":"P3"},owner="a")
    e.task({"title":"Urgent","priority":"P1"},owner="a")
    e.task({"title":"Other","priority":"P0"},owner="b")
    assert [x["title"] for x in e.task_query("a")]==["Urgent","Low"]
    if hasattr(os,"O_NOFOLLOW"):
        (st.workspace/"r.txt").write_text("file")
        tools={t.name:t for t in e.artifact_tools("a","c",st.workspace)}
        import json
        result=json.loads(asyncio.run(tools["artifact_capture"].run({"path":"r.txt"})))
        assert result["owner"]=="a" and result["chat"]=="c"
        assert e.artifact(result["id"])[1]==b"file"


def test_provider_counts_physical_attempts(tmp_path):
    st,e=make(tmp_path)
    st.set_protected("optionalEngines",validate_config({"modules":{"providers":True},"providerLimits":{
        "http://localhost:8080/v1":{"concurrency":1,"dailyCalls":2}}}))
    r={"baseUrl":"http://localhost:8080/v1"}
    async def call():
        async with e.provider_slot(r,count=False):
            e.provider_request(r)
            e.provider_request(r)
            with pytest.raises(PermissionError):
                e.provider_request(r)
    asyncio.run(call())
    assert e.provider_status()[0]["calls"]==2 and e.provider_status()[0]["active"]==0

def test_benchmark_no_code_execution(tmp_path,monkeypatch):
    from mevin import llm
    from mevin.ops_benchmark import execute
    st,e=make(tmp_path,benchmark=True)
    st.save_settings({"baseUrl":"http://localhost:8080/v1","model":"x"})
    async def fake(s,messages,tools,**kw):
        if tools:
            return {"tool_calls":[{"name":"lookup_record","arguments":'{"id":"synthetic-17"}'}]}
        content={"Return only the integer 17 + 25.":"42","Return only the word BLUE in lowercase.":"blue"}.get(messages[0]["content"],"[4,16]")
        return {"content":content,"usage":{"in":10,"out":2}}
    monkeypatch.setattr(llm,"chat",fake)
    r=asyncio.run(execute(e,{"model":"x","suite":"quick"}))
    assert r["status"]=="done" and len(r["cases"])==4 and all(x["status"]=="passed" for x in r["cases"])


def test_direct_judge_obeys_policy(tmp_path):
    from mevin import llm,smart
    st,e=make(tmp_path)
    st.set_protected("optionalEngines",validate_config({"modules":{"data_policy":True},"endpoints":["https://allowed.example/v1"]}))
    async def check():
        token=llm.OPS_CONTEXT.set(e)
        try:
            with pytest.raises(PermissionError):
                await smart.judge({"model":"x","baseUrl":"https://denied.example/v1"},"system","secret",0)
        finally:
            llm.OPS_CONTEXT.reset(token)
    asyncio.run(check())

def test_workflow_requires_verified_result(tmp_path):
    from mevin.ops_workflow import finish
    _,e=make(tmp_path,events=True,workflows=True)
    t={"id":"s","prompt":"test","agent":None,"title":"T","chat_id":"c","enabled":True}
    sched=SimpleNamespace(get=lambda k:t,dispatch_workflow=lambda task,**kw:"fresh")
    e.workflow({"title":"w","event":"test","enabled":True,"steps":[
        {"id":"a","type":"dispatch","task":"s","requireVerified":True}]},sched)
    _,_,runs=e.publish({"id":"e","kind":"test"},sched)
    finish(e,runs[0]["id"],"a","fresh","ok")
    e.workflow_tick(sched)
    assert e.get("workflow_run",runs[0]["id"])["status"]=="unverified"


def test_cancel_workflow_preserves_uncertainty(tmp_path):
    from mevin.ops_workflow import cancel
    _,e=make(tmp_path,events=True,workflows=True)
    t={"id":"s","prompt":"test","agent":None,"title":"T","chat_id":"c","enabled":True}
    sched=SimpleNamespace(get=lambda k:t,dispatch_workflow=lambda task,**kw:"fresh")
    e.workflow({"title":"w","event":"test","enabled":True,"steps":[
        {"id":"a","type":"dispatch","task":"s"},{"id":"b","type":"approval","title":"Next"}]},sched)
    _,_,runs=e.publish({"id":"e","kind":"test"},sched)
    r=cancel(e,runs[0]["id"])
    assert r["status"]=="cancelled" and r["nodes"]["a"]["status"]=="unverified" and r["nodes"]["b"]["status"]=="cancelled"

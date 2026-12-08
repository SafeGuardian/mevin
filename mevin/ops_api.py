"""Administrator-only management API for optional engines."""
import asyncio
import json
import time
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Query
from urllib.parse import quote
from fastapi.responses import Response

from . import llm
from .ops import MODULES, settings, validate_config, dump, ident, now
from . import task_registry as tr

def router_for(get, admin):
    router = APIRouter(prefix="/api/ops", dependencies=[Depends(admin)])

    def run(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except tr.Conflict as e:
            raise HTTPException(409,str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, "Record not found") from e
        except (ValueError, TypeError, OSError) as e:
            raise HTTPException(400, str(e) if not isinstance(e, OSError) else "Filesystem operation failed") from e

    @router.get("/config")
    def config():
        e, _ = get()
        return {"available": MODULES, "config": settings(e.store)}

    @router.put("/config")
    def configure(body: dict = Body(...)):
        e, _ = get()
        conf = run(validate_config, body)
        with e.store.lock:
            was_workflows=e.on("workflows")
            e.store.set_protected("optionalEngines", conf)
            if conf["modules"]["workflows"] and not was_workflows:
                from .ops_workflow import recover
                recover(e)
        return conf

    @router.get("/shards")
    def shard_status():
        e,_=get()
        return run(e.shard_status)

    @router.get("/records/{kind}")
    def records(kind: str, q: str = "", state: str = "", priority: str = "", owner: str | None = None,
                limit: int = Query(100,ge=1,le=200),offset: int = Query(0,ge=0,le=2000),
                scope: str = "",project: str = "",planned: str = "",today: str = ""):
        e, _ = get()
        mod = {"task":"tasks", "event":"events", "workflow":"workflows", "workflow_run":"workflows",
               "artifact":"artifacts", "benchmark":"benchmark", "memory":"memory"}.get(kind)
        if not mod:
            raise HTTPException(404, "Unknown record type")
        run(e.require, mod)
        if kind=="task":
            return run(e.task_query,owner,state,priority,q,limit,offset,scope=scope,project=project,planned=planned,today=today)
        rows=e.list(kind)
        if q:
            q=q[:500].casefold()
            rows=[r for r in rows if q in dump(r).casefold()]
        return rows[offset:offset+limit]

    @router.get("/task-dashboard")
    def task_dashboard(today: str,scope: str="user"):
        e,_=get()
        return run(tr.dashboard,e,today,scope)

    @router.get("/tasks/{key}")
    def task_detail(key: str):
        e,_=get()
        return run(tr.read,e,key)

    @router.post("/tasks/{key}/decision")
    def task_decision(key: str,body: dict=Body(...)):
        e,_=get()
        if type(body.get("accept")) is not bool:
            raise HTTPException(400,"accept must be boolean")
        return run(tr.decide,e,key,body["accept"],body.get("revision"))

    @router.post("/tasks/{key}/timer")
    def task_timer(key: str,body: dict=Body(...)):
        e,_=get()
        if type(body.get("start")) is not bool:
            raise HTTPException(400,"start must be boolean")
        return run(tr.timer,e,key,body["start"],body.get("revision"))

    @router.put("/tasks/{key}")
    def task(key: str, body: dict = Body(...)):
        e, _ = get()
        if len(key) > 128:
            raise HTTPException(400, "Invalid ID")
        return run(e.task, body, key if key != "new" else None)

    @router.delete("/tasks/{key}")
    def task_delete(key: str):
        e, _ = get()
        run(e.require, "tasks")
        return {"ok": run(tr.remove,e,key)}

    @router.put("/workflows/{key}")
    def workflow(key: str, body: dict = Body(...)):
        e, sched = get()
        if len(key) > 128:
            raise HTTPException(400, "Invalid ID")
        return run(e.workflow, body, sched, key if key != "new" else None)

    @router.delete("/workflows/{key}")
    def workflow_delete(key: str):
        e, _ = get()
        run(e.require, "workflows")
        return {"ok": e.delete("workflow", key)}

    @router.get("/sources")
    def sources():
        from .ops_events import public
        e,_=get()
        run(e.require,"events")
        return [public(x) for x in e.list("source")]

    @router.post("/sources")
    def source_create(body: dict = Body(...)):
        from .ops_events import create
        e,_=get()
        return run(create,e,body)

    @router.delete("/sources/{key}")
    def source_revoke(key: str):
        from .ops_events import revoke
        e,_=get()
        return run(revoke,e,key)

    @router.post("/events")
    async def event(body: dict = Body(...)):
        e, sched = get()
        item, fresh, runs = run(e.publish, body, sched)
        return {"event": item, "new": fresh, "runs": runs}

    @router.post("/runs/{rid}/nodes/{nid}/decision")
    async def node_decision(rid: str,nid: str,body: dict = Body(...)):
        from .ops_workflow import decide,advance
        e,sched=get()
        if type(body.get("approve")) is not bool:
            raise HTTPException(400,"approve must be boolean")
        with e.store.lock:
            return run(advance,e,run(decide,e,rid,nid,body["approve"]),sched)

    @router.post("/runs/{rid}/cancel")
    def cancel_run(rid: str):
        from .ops_workflow import cancel
        e,_=get()
        return run(cancel,e,rid)

    @router.post("/artifacts")
    def capture(body: dict = Body(...)):
        e, _ = get()
        return run(e.capture, body.get("path"))

    @router.get("/artifacts/{key}")
    def download(key: str):
        e, _ = get()
        item, data = run(e.artifact, key)
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": f"attachment; filename=\"{item['id']}.bin\"; filename*=UTF-8''{quote(item['name'],safe='')}",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @router.delete("/artifacts/{key}")
    def artifact_delete(key: str):
        e, _ = get()
        return {"ok": run(e.forget_artifact, key)}

    @router.delete("/memory/{key}")
    def memory_delete(key: str):
        e, _ = get()
        run(e.require, "memory")
        return {"ok": e.delete("memory", key)}

    @router.get("/inspector")
    def inspector():
        e, _ = get()
        run(e.require, "inspector")
        with e.store.lock:
            return dict(e.inspect)

    @router.get("/providers")
    def providers():
        e,_=get()
        return run(e.provider_status)

    @router.get("/metrics")
    def metrics():
        e, _ = get()
        return run(e.metrics)

    @router.get("/snapshot")
    def snapshot():
        e, _ = get()
        return Response(dump(run(e.snapshot)), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="mevin-operations.json"', "Cache-Control": "no-store"})

    @router.post("/benchmark")
    async def benchmark(body: dict = Body(...)):
        from .ops_benchmark import execute
        e,_=get()
        try:
            return await execute(e,body)
        except PermissionError as ex:
            raise HTTPException(403,str(ex)) from ex
        except ValueError as ex:
            raise HTTPException(400,str(ex)) from ex

    return router


def ingress_for(get):
    router=APIRouter(prefix="/api/ops/ingress")

    @router.post("/{source}")
    async def receive(source: str,request: Request):
        from .ops_events import ingest,authenticate,MAX_BODY,RateLimited
        e,sched=get()
        auth=request.headers.get("authorization","")
        try:
            authenticate(e,source,auth)
        except PermissionError:
            raise HTTPException(403,"Event ingress unavailable or invalid credentials") from None
        data=bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>MAX_BODY:
                raise HTTPException(413,"Event body too large")
            data.extend(chunk)
        try:
            return ingest(e,source,auth,json.loads(data),sched)
        except RateLimited:
            raise HTTPException(429,"Event source rate limit exceeded") from None
        except PermissionError:
            raise HTTPException(403,"Event source not permitted") from None
        except (ValueError,TypeError):
            raise HTTPException(400,"Invalid or conflicting event") from None
    return router

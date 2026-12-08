"""Narrow bearer credentials for event publishers, separate from device/admin auth."""
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime, timezone
from .ops import bounded, ident, now, dump

MAX_BODY=32768
CLOCK_SKEW=300000
MAX_SOURCES=50
KIND=re.compile(r"[a-zA-Z0-9_.-]{1,80}")

def public(record):
    return {k:v for k,v in record.items() if k!="token_hash"}

def create(engine,body):
    engine.require("events")
    kinds=body.get("kinds")
    if not isinstance(kinds,list) or not 1<=len(kinds)<=20 or any(not isinstance(x,str) or not KIND.fullmatch(x) for x in kinds):
        raise ValueError("Specify exact event kinds")
    rate=body.get("perMinute",10)
    daily=body.get("perDay",200)
    if type(rate) is not int or not 1<=rate<=60 or type(daily) is not int or not 1<=daily<=2000:
        raise ValueError("Invalid source rate limits")
    with engine.store.lock:
        if len(engine.list("source"))>=MAX_SOURCES:
            raise ValueError("Source limit reached")
        token="mev_event_"+secrets.token_urlsafe(32)
        item={"id":ident(),"title":bounded(body.get("title"),160,"source title"),"kinds":sorted(set(kinds)),
              "perMinute":rate,"perDay":daily,"enabled":True,"created":now(),
              "token_hash":hashlib.sha256(token.encode()).hexdigest()}
        engine.put("source",item["id"],item)
    return {**public(item),"token":token}

def revoke(engine,key):
    engine.require("events")
    with engine.store.lock:
        old=engine.get("source",key)
        if not old:
            raise KeyError(key)
        old.update(enabled=False,token_hash="",revoked=now())
        engine.put("source",key,old)
        return public(old)

def authenticate(engine,key,authorization):
    engine.require("events")
    token=authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    # Hash even for unknown source IDs, and do not expose whether one exists.
    provided=hashlib.sha256(token.encode()).hexdigest()
    source=engine.get("source",key) if re.fullmatch(r"[0-9a-f]{32}",key) else None
    expected=(source or {}).get("token_hash") or "0"*64
    if not hmac.compare_digest(provided,expected) or not source or not source["enabled"]:
        raise PermissionError("Invalid event source credentials")
    return source

def ingest(engine,key,authorization,body,scheduler):
    with engine.store.lock:
        source=authenticate(engine,key,authorization)
        if not isinstance(body,dict) or set(body)-{"id","kind","timestamp","data"}:
            raise ValueError("Expected id, kind, timestamp and data")
        if body.get("kind") not in source["kinds"]:
            raise PermissionError("Event kind is not authorized")
        ts=body.get("timestamp")
        if type(ts) is not int or abs(now()-ts)>CLOCK_SKEW:
            raise ValueError("Event timestamp outside five-minute window")
        eid=bounded(body.get("id"),120,"source event id")
        # Distinct source namespaces prevent collisions with admin and other publishers.
        event_key="source:"+key+":"+hashlib.sha256(eid.encode()).hexdigest()
        previous=engine.get("event",event_key)
        data=body.get("data",{})
        if previous:
            if previous["kind"]!=body["kind"] or previous["data"]!=data:
                raise ValueError("Event ID already used with different content")
            return {"id":event_key,"new":False,"runs":[]}
        minute=int(time.time()//60)
        day=datetime.now(timezone.utc).date().isoformat()
        db=engine.db
        db.execute("""CREATE TABLE IF NOT EXISTS source_rate(
            source TEXT PRIMARY KEY, minute INTEGER, minute_count INTEGER, day TEXT, day_count INTEGER)""")
        row=db.execute("SELECT * FROM source_rate WHERE source=?",(key,)).fetchone()
        mc=row["minute_count"] if row and row["minute"]==minute else 0
        dc=row["day_count"] if row and row["day"]==day else 0
        if mc>=source["perMinute"] or dc>=source["perDay"]:
            raise RateLimited("Event source rate limit exceeded")
        db.execute("""INSERT INTO source_rate VALUES(?,?,?,?,?)
                   ON CONFLICT(source) DO UPDATE SET minute=excluded.minute,minute_count=excluded.minute_count,
                   day=excluded.day,day_count=excluded.day_count""",(key,minute,mc+1,day,dc+1))
        event,fresh,runs=engine.publish({"id":event_key,"kind":body["kind"],"data":data},scheduler,source=key)
        # Do not return workflow definitions or task prompts to a narrow source token.
        return {"id":event["id"],"new":fresh,"runs":[r["id"] for r in runs]}

class RateLimited(ValueError):
    pass

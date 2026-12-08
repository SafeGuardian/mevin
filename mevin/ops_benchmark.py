"""Fixed synthetic model capability suite. No generated code is executed."""
import asyncio
import json
import time
from . import llm
from .ops import ident,now

CASES=[
    ("arithmetic","Return only the integer 17 + 25.","42"),
    ("instructions","Return only the word BLUE in lowercase.","blue"),
    ("code-trace","Given def f(xs): return [x*x for x in xs if x%2==0], what is f([1,2,3,4])? Return only a JSON array.",[4,16]),
    ("bug-localize","Python code:\n1: def mean(xs):\n2:     total=sum(xs)\n3:     return total/(len(xs)-1)\nWhich single line has the bug? Return only its integer line number.","3"),
    ("patch-reasoning","A Python function divides by len(xs)-1. What exact denominator expression makes it the arithmetic mean? Return only the expression.","len(xs)"),
    ("structured-output","Return only a JSON object with keys status and count, where status is ok and count is 2.",{"status":"ok","count":2}),
]
TOOL={"type":"function","function":{"name":"lookup_record","description":"Read a synthetic record","parameters":{"type":"object","properties":{"id":{"type":"string"}},"required":["id"],"additionalProperties":False}}}

def score(r,expected):
    if r.get("tool_calls"):
        return False
    s=(r.get("content") or "").strip()
    if isinstance(expected,(list,dict)):
        try:
            value=json.loads(s)
            return type(value) is type(expected) and json.dumps(value,sort_keys=True)==json.dumps(expected,sort_keys=True)
        except ValueError:
            return False
    return s==expected

async def execute(engine,body):
    engine.require("benchmark")
    if getattr(engine,"benchmark_running",False):
        raise ValueError("Benchmark already running")
    model=body.get("model")
    if not isinstance(model,str) or not model.strip() or len(model)>200:
        raise ValueError("Choose a model")
    suite=body.get("suite","standard")
    if suite not in ("quick","standard"):
        raise ValueError("Invalid benchmark suite")
    timeout=body.get("timeout",30)
    if type(timeout) is not int or not 5<=timeout<=35:
        raise ValueError("Timeout 5–35 seconds")
    s={**engine.store.settings(),"model":model}
    resolved=llm.resolve(s)
    if resolved.get("providerType")=="gigacode":
        raise ValueError("Benchmark uses HTTP model endpoints only")
    engine.data_guard(resolved)
    r={"id":ident(),"suite":suite,"version":2,"model":model,"at":now(),"status":"running","cases":[]}
    engine.put("benchmark",r["id"],r)
    engine.benchmark_running=True
    async def call(prompt,tools):
        async with engine.provider_slot(resolved,count=False):
            return await llm.chat({**s,"_ops_resolved":False,"_ops_count":engine.provider_request,"_ops_guard":engine.data_guard},
                [{"role":"user","content":prompt}],tools,reasoning_effort="none",temperature=0)
    try:
        cases=CASES[:3] if suite=="quick" else CASES
        for cid,prompt,expected in cases+[("tool-call","Call lookup_record for id synthetic-17. Do not answer in text.",None)]:
            engine.require("benchmark")
            start=time.monotonic()
            row={"id":cid}
            try:
                response=await asyncio.wait_for(call(prompt,[TOOL] if expected is None else []),timeout)
                if expected is None:
                    calls=response.get("tool_calls") or []
                    ok=len(calls)==1 and calls[0].get("name")=="lookup_record" and json.loads(calls[0].get("arguments") or "{}")=={"id":"synthetic-17"}
                else:
                    ok=score(response,expected)
                row["status"]="passed" if ok else "failed"
                for k in ("usage","perf"):
                    row[k]={a:b for a,b in (response.get(k) or {}).items() if isinstance(b,(int,float,bool))}
            except asyncio.TimeoutError:
                row.update(status="unverified",reason="timeout")
            except Exception as ex:
                row.update(status="unverified",reason=type(ex).__name__)
            row["milliseconds"]=int((time.monotonic()-start)*1000)
            r["cases"].append(row)
            engine.put("benchmark",r["id"],r)
        r["status"]="done"
    except BaseException:
        r["status"]="unverified"
        raise
    finally:
        engine.benchmark_running=False
        engine.put("benchmark",r["id"],r)
    return r

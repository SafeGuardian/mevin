import json
import pytest
from mevin.ops import Engines,validate_config
from mevin.store import Store
from mevin.shards import names

def build(tmp_path,enabled=True):
    st=Store(tmp_path)
    st.set_protected("optionalEngines",validate_config({"modules":{"sharding":enabled,"tasks":True,"backup":True},"shardMiB":1}))
    return st,Engines(st)

def fill(e):
    for i in range(48):
        e.put("task",str(i),{"value":"x"*60000,"id":str(i)})

def test_rollover_global_read_update_delete(tmp_path):
    st,e=build(tmp_path)
    fill(e)
    assert len(names(e.db))>=2
    assert len(e.list("task"))==48
    old=e.shards.locate("task","0")
    e.put("task","0",{"id":"0","value":"changed"})
    assert e.shards.locate("task","0") is old
    assert not e.put("task","0",{},unique=True)
    e.delete("task","47")
    assert e.get("task","47") is None
    e.close()
    st.set_protected("optionalEngines",validate_config({"modules":{"tasks":True}}))
    e=Engines(st)
    assert e.get("task","0")["value"]=="changed"
    assert len(e.list("task"))==47
    e.put("task","new",{"id":"new"})
    assert e.get("task","new")["id"]=="new"
    e.close()

def test_disabled_and_transaction_boundary(tmp_path):
    _,e=build(tmp_path,False)
    fill(e)
    assert not names(e.db)
    e.db.execute("BEGIN IMMEDIATE")
    with pytest.raises(RuntimeError):
        e.put("task","transaction",{"id":"transaction"})
    e.put("event","e",{"id":"e"})
    e.db.execute("ROLLBACK")
    assert e.get("event","e") is None
    e.close()

def test_missing_shard_fails_closed(tmp_path):
    st,e=build(tmp_path)
    fill(e)
    n=names(e.db)[0]
    e.close()
    (tmp_path/n).unlink()
    e=Engines(st)
    with pytest.raises((OSError,RuntimeError)):
        e.get("task","0")
    e.close()

def test_backup_roundtrip(tmp_path):
    from mevin import backup
    root=tmp_path/"data"
    st,e=build(root)
    fill(e)
    e.close()
    st.db.close()
    arc=tmp_path/"backup.zip"
    backup.create(root,arc)
    target=tmp_path/"restore"
    backup.restore(arc,target)
    restored=Engines(Store(target))
    assert len(restored.list("task"))==48
    assert restored.get("task","47")["id"]=="47"
    restored.close()

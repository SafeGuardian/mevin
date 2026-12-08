"""Opt-in forward-only SQLite partition rotation for independent operation records.

The primary DB remains the source of truth for the shard catalogue. Existing records
are never relocated online. Calls are serialized by the Store RLock; a deployment
must have one writer process. Missing/corrupt registered shards fail closed.
"""
import os
import re
import sqlite3
import stat
import uuid
from pathlib import Path

KINDS = frozenset({"task", "memory", "artifact", "benchmark"})
NAME = re.compile(r"operations-shard-[0-9a-f]{32}\.db")
MAX_SHARDS = 64
SCHEMA = """CREATE TABLE records(kind TEXT NOT NULL,id TEXT NOT NULL,body TEXT NOT NULL,
 created INTEGER NOT NULL,PRIMARY KEY(kind,id));
 CREATE INDEX records_created ON records(kind,created DESC,id);
 CREATE TABLE shard_identity(id TEXT PRIMARY KEY);"""

def live_bytes(db):
    return db.execute("PRAGMA page_size").fetchone()[0] * (
        db.execute("PRAGMA page_count").fetchone()[0] -
        db.execute("PRAGMA freelist_count").fetchone()[0])

def names(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ops_shards'").fetchone():
        return []
    rows=[r[0] for r in db.execute("SELECT name FROM ops_shards ORDER BY seq")]
    if len(rows)>MAX_SHARDS or len(set(rows))!=len(rows) or any(not NAME.fullmatch(n) for n in rows):
        raise RuntimeError("Invalid shard catalogue")
    return rows

def checked_file(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
        raise RuntimeError("Invalid shard file")
    return path

def open_existing(root,name,readonly=False):
    if not NAME.fullmatch(name):
        raise RuntimeError("Invalid shard name")
    p=checked_file(Path(root)/name)
    db=sqlite3.connect(p.resolve().as_uri()+"?mode="+("ro" if readonly else "rw"),
                       uri=True,isolation_level=None,check_same_thread=False)
    try:
        row=db.execute("SELECT id FROM shard_identity").fetchall()
        if row!=[(name,)]:
            raise RuntimeError("Shard identity mismatch")
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        if not readonly:
            db.execute("PRAGMA synchronous=FULL")
        return db
    except BaseException:
        db.close()
        raise

class Shards:
    def __init__(self,root,primary):
        self.root=Path(root)
        self.primary=primary
        self.connections={}

    def close(self):
        for db in self.connections.values():
            db.close()
        self.connections.clear()

    def all(self,kind):
        if kind not in KINDS:
            return [self.primary]
        result=[self.primary]
        for n in names(self.primary):
            # Check existence even on a cached connection: unlink must not look like an empty shard.
            checked_file(self.root/n)
            if n not in self.connections:
                self.connections[n]=open_existing(self.root,n)
            result.append(self.connections[n])
        return result

    def locate(self,kind,key):
        found=None
        for db in self.all(kind):
            if db.execute("SELECT 1 FROM records WHERE kind=? AND id=?",(kind,key)).fetchone():
                if found is not None:
                    raise RuntimeError("Duplicate record across shards")
                found=db
        return found

    def new_shard(self):
        if self.primary.in_transaction:
            raise RuntimeError("Cannot rotate during a primary transaction")
        if len(names(self.primary))>=MAX_SHARDS:
            raise ValueError("Shard limit reached; perform offline maintenance")
        self.primary.execute("CREATE TABLE IF NOT EXISTS ops_shards(seq INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT UNIQUE NOT NULL)")
        name="operations-shard-"+uuid.uuid4().hex+".db"
        p=self.root/name
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        os.close(fd)
        db=None
        try:
            db=sqlite3.connect(p,isolation_level=None,check_same_thread=False)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(SCHEMA)
            db.execute("INSERT INTO shard_identity VALUES(?)",(name,))
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            # Persist the directory entry before publishing the catalogue row.
            if hasattr(os,"O_DIRECTORY"):
                fd=os.open(self.root,os.O_DIRECTORY|os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            self.primary.execute("PRAGMA synchronous=FULL")
            self.primary.execute("INSERT INTO ops_shards(name) VALUES(?)",(name,))
            db.row_factory=sqlite3.Row
            self.connections[name]=db
            return db
        except BaseException:
            if db is not None:
                db.close()
            # Never delete a file if catalogue publication might have succeeded.
            # An orphan created before publication contains no user records.
            raise

    def target(self,kind,key,rotate,threshold,payload_bytes):
        existing=self.locate(kind,key)
        if existing is not None:
            return existing,True
        dbs=self.all(kind)
        if kind not in KINDS:
            return self.primary,False
        if self.primary.in_transaction:
            raise RuntimeError("Sharded record writes cannot join a primary transaction")
        last=dbs[-1]
        if rotate and live_bytes(last)+payload_bytes>=threshold:
            last=self.new_shard()
        return last,False

    def count(self,kind):
        return sum(db.execute("SELECT count(*) FROM records WHERE kind=?",(kind,)).fetchone()[0]
                   for db in self.all(kind))

    def rows(self,kind,limit):
        rows=[]
        seen=set()
        for db in self.all(kind):
            for r in db.execute("SELECT id,body,created FROM records WHERE kind=? ORDER BY created DESC,id LIMIT ?",(kind,limit)):
                if r["id"] in seen:
                    raise RuntimeError("Duplicate record across shards")
                seen.add(r["id"])
                rows.append(r)
        rows.sort(key=lambda r:(-r["created"],r["id"]))
        return rows[:limit]

    def status(self):
        out=[]
        for db in self.all("task"):
            path=Path(db.execute("PRAGMA database_list").fetchone()[2])
            wal=Path(str(path)+"-wal")
            out.append({"name":path.name,"bytes":path.stat().st_size,
                        "walBytes":wal.stat().st_size if wal.exists() else 0,
                        "liveBytes":live_bytes(db),
                        "records":db.execute("SELECT count(*) FROM records").fetchone()[0]})
        return out

def backup_names(root):
    """Validate catalogued shards before backup and after restore, without creating DBs."""
    root=Path(root)
    primary=root/"operations.db"
    actual={p.name for p in root.iterdir() if NAME.fullmatch(p.name)}
    if not primary.exists():
        if actual:
            raise ValueError("Shard files without operations database")
        return []
    checked_file(primary)
    db=sqlite3.connect(primary.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        expected=names(db)
    finally:
        db.close()
    if not set(expected)<=actual:
        raise ValueError("Missing registered shard")
    # An orphan is never a source of records; require explicit offline review.
    if actual!=set(expected):
        raise ValueError("Unregistered shard files; review offline before backup")
    for n in expected:
        db=open_existing(root,n,readonly=True)
        try:
            if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                raise ValueError("Shard integrity check failed")
        finally:
            db.close()
    return expected

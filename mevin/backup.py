"""Offline local backup/restore. Archive contains sensitive data; no encryption is implied."""
import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from .shards import NAME,backup_names

ROOT_FILES = {"settings.json","mcp.json","mirage.db","operations.db","vault.enc","usage.json",
              "policy_audit.jsonl","vault_audit.jsonl","ssh_known_hosts","playbooks.json"}
ROOT_DIRS = {"chats","knowledge","files","images","operations-artifacts"}
MAX_FILES = 20000
MAX_TOTAL = 2 * 1024**3

def allowed(name, workspace=False):
    p = PurePosixPath(name)
    return (not p.is_absolute() and "\\" not in name and ":" not in name and
            all(x not in ("", ".", "..") for x in name.split("/")) and
            (name in ROOT_FILES or NAME.fullmatch(name) or (len(p.parts)>1 and p.parts[0] in ROOT_DIRS | ({"workspace"} if workspace else set()))))

def create(root, output, workspace=False):
    root, output = Path(root).resolve(), Path(output).expanduser().absolute()
    if not root.is_dir() or output.resolve().is_relative_to(root):
        raise ValueError("Choose an existing data folder and an archive outside it")
    try:
        conf=json.loads((root/"settings.json").read_text())
    except (OSError,ValueError):
        raise ValueError("Cannot read data settings") from None
    if conf.get("optionalEngines",{}).get("modules",{}).get("backup") is not True:
        raise PermissionError("Enable Backup Engine in the panel first")
    # Require a stopped instance and checkpointed DB. A WAL can contain committed data.
    # Reject uncheckpointed files before opening the catalogue read-only.
    shard_files=[p.name for p in root.iterdir() if NAME.fullmatch(p.name)]
    for db in ("mirage.db","operations.db",*shard_files):
        wal=root/(db+"-wal")
        if wal.exists() and wal.stat().st_size:
            raise ValueError("Nonempty SQLite WAL; stop Mevin cleanly and checkpoint before backup")
    backup_names(root)
    if not hasattr(os,"O_NOFOLLOW"):
        raise ValueError("Offline backup requires POSIX no-follow support")
    files=[]
    for base,dirs,names in os.walk(root,followlinks=False):
        b=Path(base)
        dirs[:]=[x for x in dirs if not (b/x).is_symlink() and (b!=root or x in ROOT_DIRS or (workspace and x=="workspace"))]
        for n in names:
            p=b/n
            rel=p.relative_to(root).as_posix()
            if allowed(rel,workspace) and not p.is_symlink() and p.is_file():
                files.append((p,rel))
    if len(files)>MAX_FILES or sum(p.stat().st_size for p,_ in files)>MAX_TOTAL:
        raise ValueError("Backup limits exceeded")
    fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"wb") as raw, zipfile.ZipFile(raw,"w",compression=zipfile.ZIP_DEFLATED) as z:
            manifest={"format":1,"workspace":bool(workspace),"files":[]}
            total=0
            for p,name in sorted(files):
                h=hashlib.sha256(); size=0
                srcfd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
                with os.fdopen(srcfd,"rb") as src:
                    st=os.fstat(src.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
                        raise ValueError("Source changed during backup")
                    with z.open("data/"+name,"w") as dst:
                        while chunk:=src.read(1024*1024):
                            size+=len(chunk);total+=len(chunk)
                            if total>MAX_TOTAL:raise ValueError("Backup too large")
                            h.update(chunk);dst.write(chunk)
                manifest["files"].append({"path":name,"size":size,"sha256":h.hexdigest(),"executable":bool(st.st_mode&stat.S_IXUSR)})
            z.writestr("manifest.json",json.dumps(manifest,ensure_ascii=False))
        return len(files)
    except BaseException:
        output.unlink(missing_ok=True)
        raise

def restore(archive,target):
    target=Path(target).expanduser().absolute()
    if target.exists() or target.is_symlink():
        raise ValueError("Restore requires a new destination")
    stage=Path(tempfile.mkdtemp(prefix=".mevin-restore-",dir=target.parent))
    try:
        with zipfile.ZipFile(archive) as z:
            infos=z.infolist()
            if len(infos)>MAX_FILES+1 or len({i.filename for i in infos})!=len(infos):
                raise ValueError("Invalid archive entries")
            mi=z.getinfo("manifest.json")
            if mi.file_size>8*1024*1024:
                raise ValueError("Manifest too large")
            m=json.loads(z.read(mi))
            if m.get("format")!=1 or not isinstance(m.get("files"),list):
                raise ValueError("Unsupported backup")
            files=m["files"]; names=set(); total=0
            for item in files:
                name=item["path"]
                if not allowed(name,m.get("workspace") is True) or name in names:
                    raise ValueError("Invalid restore path")
                names.add(name)
                i=z.getinfo("data/"+name)
                if i.is_dir() or i.file_size!=item["size"] or stat.S_ISLNK(i.external_attr>>16):
                    raise ValueError("Invalid restore entry")
                total+=i.file_size
                if total>MAX_TOTAL:raise ValueError("Restore too large")
                p=stage/name;p.parent.mkdir(parents=True,exist_ok=True)
                h=hashlib.sha256();size=0
                with z.open(i) as src, os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as dst:
                    while chunk:=src.read(1024*1024):
                        size+=len(chunk)
                        if size>i.file_size:raise ValueError("Entry exceeds manifest")
                        h.update(chunk);dst.write(chunk)
                if size!=i.file_size or h.hexdigest()!=item["sha256"]:
                    raise ValueError("Backup integrity mismatch")
                if item.get("executable") is True:
                    p.chmod(0o700)
            if set(i.filename for i in infos)!={"manifest.json"}|{"data/"+n for n in names}:
                raise ValueError("Unexpected archive entries")
        backup_names(stage)
        # No overwrite, including an empty pre-existing directory; copy only after complete validation.
        target.mkdir(mode=0o700)
        try:
            marker=target/".restore-incomplete"
            marker.touch()
            for p in stage.iterdir():
                p.rename(target/p.name)
            marker.unlink()
        except BaseException:
            shutil.rmtree(target)
            raise
        return len(names)
    finally:
        shutil.rmtree(stage,ignore_errors=True)

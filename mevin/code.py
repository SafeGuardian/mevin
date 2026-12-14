"""Code Engine, symbol part: an index of definitions, references and imports per project, kept in SQLite and updated
only for files whose size or mtime changed. Python is parsed with ast; other languages with Tree-sitter when
mevin[code] is installed, otherwise with regular expressions (definitions only, references by word)."""
import ast
import asyncio
import json
import os
import re
import sqlite3
import threading
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", "build", "dist", ".idea",
             ".gradle", "target", ".next", ".tox", "vendor", ".mevin-trash"}
SCHEMA = 2  # bump when parse() output changes
MAX_FILE = 1_000_000
LANGS = {".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript",
         ".tsx": "tsx", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".c": "c", ".h": "c",
         ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php",
         ".swift": "swift", ".scala": "scala", ".lua": "lua", ".sh": "bash"}
DEF_NODES = {
    "function_definition": "function", "function_declaration": "function", "function_item": "function", "method_declaration": "method",
    "method_definition": "method", "method": "method", "singleton_method": "method", "constructor_declaration": "method",
    "class_definition": "class", "class_declaration": "class", "class_specifier": "class", "class": "class", "module": "module",
    "struct_item": "struct", "struct_specifier": "struct", "enum_item": "enum", "enum_declaration": "enum", "enum_specifier": "enum",
    "trait_item": "trait", "impl_item": "impl", "interface_declaration": "interface", "type_spec": "type", "type_alias_declaration": "type",
    "object_declaration": "object", "protocol_declaration": "interface", "namespace_definition": "namespace", "mod_item": "module",
}
IMPORT_NODES = {"import_statement", "import_from_statement", "import_declaration", "import_spec", "use_declaration", "preproc_include",
                "import_header", "using_directive", "namespace_use_declaration"}
IDENT_NODES = {"identifier", "field_identifier", "type_identifier", "property_identifier", "simple_identifier", "constant",
               "shorthand_property_identifier", "namespace_identifier", "package_identifier"}
RX_DEF = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:public\s+|private\s+|protected\s+|static\s+|final\s+|abstract\s+|async\s+|open\s+|override\s+|inline\s+)*"
                    r"(def|class|function|fun|func|fn|interface|object|struct|enum|trait|type|impl)\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", re.M)
RX_IMPORT = re.compile(r"^\s*(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?['\"]([^'\"]+)['\"]|(?:const|let|var)\s+\w+\s*=\s*require\(['\"]([^'\"]+)['\"]\)|"
                       r"import\s+([\w.]+)|from\s+([\w.]+)\s+import|use\s+([\w:]+)|#include\s+[<\"]([^>\"]+)[>\"])", re.M)
WORD = re.compile(r"[A-Za-z_]\w*")
_lock = threading.Lock()


def lang_of(p: Path) -> str | None:
    return LANGS.get(p.suffix.lower())


_parsers: dict = {}


def ts_parser(lang: str):
    """Tree-sitter parser for a language, or None without mevin[code]."""
    if lang not in _parsers:
        try:
            from tree_sitter_language_pack import get_parser
            _parsers[lang] = get_parser(lang)
        except Exception:
            _parsers[lang] = None
    return _parsers[lang]


def tree_sitter_ready() -> bool:
    return ts_parser("python") is not None


def _py(src: str):
    tree = ast.parse(src)
    defs, refs, imps = [], [], []
    lines = src.split("\n")

    def walk(nodes, parent):
        for n in nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(n, ast.ClassDef) else ("method" if parent and parent[1] == "class" else "function")
                q = f"{parent[0]}.{n.name}" if parent else n.name
                defs.append((n.name, q, kind, n.lineno, getattr(n, "end_lineno", n.lineno), lines[n.lineno - 1].strip()[:200]))
                walk(n.body, (q, kind))
            elif isinstance(n, (ast.If, ast.Try, ast.With, ast.AsyncWith)) and not parent:
                walk([x for f in ("body", "orelse", "finalbody") for x in getattr(n, f, [])], parent)
            elif isinstance(n, ast.Assign) and not parent:
                for t in n.targets:
                    if isinstance(t, ast.Name) and t.id.isupper():
                        defs.append((t.id, t.id, "constant", n.lineno, n.lineno, lines[n.lineno - 1].strip()[:200]))
    walk(tree.body, None)
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            refs.append((n.id, n.lineno))
        elif isinstance(n, ast.Attribute):
            refs.append((n.attr, getattr(n, "end_lineno", n.lineno)))
        elif isinstance(n, ast.Import):
            imps += [(a.name, n.lineno) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mod = "." * n.level + (n.module or "")
            imps.append((mod, n.lineno))
            sep = "" if mod.endswith(".") else "."
            imps += [(mod + sep + a.name, n.lineno) for a in n.names if a.name != "*"]  # from pkg import submodule
            refs += [(a.name, n.lineno) for a in n.names]
    return defs, refs, imps


def _name(node):
    n = node.child_by_field_name("name")
    if n is None:
        d = node.child_by_field_name("declarator")
        while d is not None and d.type not in IDENT_NODES and d.type not in ("qualified_identifier", "destructor_name", "operator_name"):
            d = d.child_by_field_name("declarator") or next((c for c in d.named_children if c.type in IDENT_NODES), None)
        n = d
    if n is None and node.type in ("impl_item",):
        n = node.child_by_field_name("type")
    if n is None:
        n = next((c for c in node.named_children if c.type in IDENT_NODES), None)
    return n


def _ts(src: str, lang: str):
    p = ts_parser(lang)
    b = src.encode()
    tree = p.parse(b)
    defs, refs, imps, def_ids = [], [], [], set()
    lines = src.split("\n")
    stack = [(tree.root_node, None)]
    while stack:
        node, parent = stack.pop()
        t = node.type
        if t in DEF_NODES:
            nm = _name(node)
            if nm is not None:
                name = b[nm.start_byte:nm.end_byte].decode(errors="replace").split("::")[-1]
                kind = DEF_NODES[t]
                if kind == "function" and parent and parent[1] in ("class", "struct", "impl", "trait", "interface", "object"):
                    kind = "method"
                q = f"{parent[0]}.{name}" if parent else name
                ln = node.start_point[0] + 1
                defs.append((name, q, kind, ln, node.end_point[0] + 1, lines[ln - 1].strip()[:200]))
                def_ids.add((nm.start_byte, nm.end_byte))
                parent = (q, kind)
        elif t in ("lexical_declaration", "variable_declaration") and node.parent is not None and node.parent.type in ("program", "export_statement"):
            for d in node.named_children:
                v, nm = d.child_by_field_name("value"), d.child_by_field_name("name")
                if v is not None and nm is not None and v.type in ("arrow_function", "function", "function_expression", "class"):
                    name, ln = b[nm.start_byte:nm.end_byte].decode(errors="replace"), node.start_point[0] + 1
                    defs.append((name, name, "function", ln, node.end_point[0] + 1, lines[ln - 1].strip()[:200]))
                    def_ids.add((nm.start_byte, nm.end_byte))
        elif t in IMPORT_NODES:
            s = next((c for c in _walk(node) if c.type in ("string", "string_literal", "interpreted_string_literal", "system_lib_string",
                                                             "string_content", "dotted_name", "scoped_identifier", "identifier")), None)
            if s is not None:
                imps.append((b[s.start_byte:s.end_byte].decode(errors="replace").strip("'\"<>"), node.start_point[0] + 1))
            if t == "import_spec" or t == "import_declaration" and lang == "go":
                pass
        if t in IDENT_NODES and (node.start_byte, node.end_byte) not in def_ids:
            refs.append((b[node.start_byte:node.end_byte].decode(errors="replace"), node.start_point[0] + 1))
        stack += [(c, parent) for c in reversed(node.children)]
    return defs, refs, imps


def _walk(node):
    st = [node]
    while st:
        n = st.pop(0)
        yield n
        st += n.children


def _rx(src: str):
    defs, refs = [], []
    lines = src.split("\n")
    for m in RX_DEF.finditer(src):
        ln = src.count("\n", 0, m.start()) + 1
        kind = {"def": "function", "fun": "function", "func": "function", "fn": "function"}.get(m.group(1), m.group(1))
        defs.append((m.group(2), m.group(2), kind, ln, ln, lines[ln - 1].strip()[:200]))
    for i, line in enumerate(lines, 1):
        refs += [(w, i) for w in set(WORD.findall(line))]
    imps = [(next(g for g in m.groups() if g), src.count("\n", 0, m.start()) + 1) for m in RX_IMPORT.finditer(src)]
    return defs, refs, imps


def parse(src: str, lang: str):
    """(defs, refs, imports): defs are (name, qualified name, kind, line, end line, first line)."""
    if lang == "python":
        try:
            return _py(src)
        except SyntaxError:
            pass
    if ts_parser(lang) is not None:
        try:
            return _ts(src, lang)
        except Exception:
            pass
    return _rx(src)


class Index:
    """One SQLite file per Mevin data folder; rows are keyed by the project root."""

    def __init__(self, db_path: Path):
        self.db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cfiles(root TEXT, path TEXT, mtime INTEGER, size INTEGER, lang TEXT, PRIMARY KEY(root, path));
            CREATE TABLE IF NOT EXISTS csyms(root TEXT, path TEXT, name TEXT, qname TEXT, kind TEXT, line INTEGER, end_line INTEGER, sig TEXT);
            CREATE INDEX IF NOT EXISTS csyms_name ON csyms(root, name);
            CREATE TABLE IF NOT EXISTS crefs(root TEXT, path TEXT, name TEXT, line INTEGER);
            CREATE INDEX IF NOT EXISTS crefs_name ON crefs(root, name);
            CREATE TABLE IF NOT EXISTS cimps(root TEXT, path TEXT, module TEXT, line INTEGER);
            CREATE INDEX IF NOT EXISTS csyms_path ON csyms(root, path);
            CREATE INDEX IF NOT EXISTS crefs_path ON crefs(root, path);
            CREATE INDEX IF NOT EXISTS cimps_path ON cimps(root, path);
        """)
        if self.db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA:
            self.db.executescript("DELETE FROM cfiles; DELETE FROM csyms; DELETE FROM crefs; DELETE FROM cimps;")
            self.db.execute(f"PRAGMA user_version={SCHEMA}")  # parser output changed: reindex everything

    def update(self, root: Path) -> dict:
        """Reindex changed files; returns {"files", "changed", "removed"}."""
        root = root.resolve()
        r = str(root)
        with _lock:
            self.db.execute("BEGIN")
            try:
                out = self._update(root, r)
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")
        return out

    def _update(self, root: Path, r: str) -> dict:
        known = {p: (m, s) for p, m, s in self.db.execute("SELECT path, mtime, size FROM cfiles WHERE root=?", (r,))}
        seen, changed = set(), 0
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".") and not os.path.islink(os.path.join(d, x)))
            for n in sorted(files):
                f = Path(d) / n
                lang = lang_of(f)
                if not lang or f.is_symlink():
                    continue  # a link may point outside the project
                try:
                    st = f.stat()
                except OSError:
                    continue
                if st.st_size > MAX_FILE:
                    continue
                rel = f.relative_to(root).as_posix()
                seen.add(rel)
                if known.get(rel) == (st.st_mtime_ns, st.st_size):
                    continue
                src = f.read_text("utf-8", errors="replace")
                defs, refs, imps = parse(src, lang)
                self._drop(r, rel)
                self.db.execute("INSERT OR REPLACE INTO cfiles VALUES(?,?,?,?,?)", (r, rel, st.st_mtime_ns, st.st_size, lang))
                self.db.executemany("INSERT INTO csyms VALUES(?,?,?,?,?,?,?,?)", [(r, rel, *x) for x in defs])
                self.db.executemany("INSERT INTO crefs VALUES(?,?,?,?)", [(r, rel, n_, ln) for n_, ln in set(refs)])
                self.db.executemany("INSERT INTO cimps VALUES(?,?,?,?)", [(r, rel, m, ln) for m, ln in dict.fromkeys(imps)])
                changed += 1
        gone = set(known) - seen
        for rel in gone:
            self._drop(r, rel)
            self.db.execute("DELETE FROM cfiles WHERE root=? AND path=?", (r, rel))
        return {"files": len(seen), "changed": changed, "removed": len(gone)}

    def _drop(self, r, rel):
        for t in ("csyms", "crefs", "cimps"):
            self.db.execute(f"DELETE FROM {t} WHERE root=? AND path=?", (r, rel))

    def symbols(self, root: Path, path: str = "", query: str = "", limit: int = 300) -> list:
        sql, args = "SELECT path, name, qname, kind, line, end_line, sig FROM csyms WHERE root=?", [str(root.resolve())]
        if path:
            sql += " AND (path=? OR path LIKE ?)"
            args += [path, path.rstrip("/") + "/%"]
        if query:
            sql += " AND (name LIKE ? OR qname LIKE ?)"
            args += [f"%{query}%"] * 2
        return self.db.execute(sql + " ORDER BY path, line LIMIT ?", (*args, limit)).fetchall()

    def defs(self, root: Path, name: str) -> list:
        short = name.split(".")[-1].split("::")[-1]
        rows = self.db.execute("SELECT path, name, qname, kind, line, end_line, sig FROM csyms WHERE root=? AND name=? ORDER BY path, line",
                               (str(root.resolve()), short)).fetchall()
        if "." in name or "::" in name:
            exact = [x for x in rows if x[2].endswith(name.replace("::", "."))]
            rows = exact or rows
        return rows

    def refs(self, root: Path, name: str, limit: int = 200) -> list:
        short = name.split(".")[-1].split("::")[-1]
        r = str(root.resolve())
        defs = {(p, ln) for p, ln in self.db.execute("SELECT path, line FROM csyms WHERE root=? AND name=?", (r, short))}
        rows = self.db.execute("SELECT path, line FROM crefs WHERE root=? AND name=? ORDER BY path, line", (r, short)).fetchall()
        return [x for x in rows if x not in defs][:limit]

    def imports(self, root: Path) -> dict:
        out: dict = {}
        for p, m in self.db.execute("SELECT path, module FROM cimps WHERE root=?", (str(root.resolve()),)):
            out.setdefault(p, []).append(m)
        return out

    def files(self, root: Path) -> set:
        return {p for (p,) in self.db.execute("SELECT path FROM cfiles WHERE root=?", (str(root.resolve()),))}


def resolve_import(module: str, frm: str, files: set) -> str | None:
    """Project file an import points to, or None for a library."""
    base = Path(frm).parent
    cands = []
    if module.startswith("."):
        if "/" in module:  # JS/TS relative path
            p = os.path.normpath((base / module).as_posix())
            cands = [p, *(p + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.tsx", "/index.js"))]
        else:  # Python relative import
            lvl = len(module) - len(module.lstrip("."))
            b = base
            for _ in range(lvl - 1):
                b = b.parent
            rest = module.lstrip(".").replace(".", "/")
            p = (b / rest).as_posix() if rest else b.as_posix()
            cands = [p + ".py", p + "/__init__.py"]
    else:
        mod = module.replace("::", "/").replace(".", "/")
        if mod.startswith("crate/"):
            mod = mod[6:]
        for pre in ("", "src/", "lib/", "app/"):
            p = pre + mod
            cands += [p + ".py", p + "/__init__.py", p + ".go", p + ".rs", p + "/mod.rs", p + ".ts", p + ".js", p + ".java", p + ".kt", p, p + ".h"]
        # Go: an import path ends with the package folder
        tail = module.rsplit("/", 1)[-1]
        cands += sorted(f for f in files if f.endswith(".go") and Path(f).parent.name == tail and module.endswith(Path(f).parent.as_posix()))[:1]
        # C includes relative to the including file
        cands.append(os.path.normpath((base / module).as_posix()))
    return next((c for c in cands if c in files), None)


def snippet(root: Path, path: str, start: int, end: int, cap: int = 60) -> str:
    try:
        lines = (root / path).read_text("utf-8", errors="replace").split("\n")
    except OSError:
        return ""
    stop = min(end, start + cap - 1, len(lines))
    body = "\n".join(f"{i:5}| {lines[i - 1]}" for i in range(start, stop + 1))
    return body + (f"\n    …ещё {end - stop} строк, читай fs_read" if end > stop else "")


# ---- tools ----
import time  # noqa: E402

from .store import safe_rel  # noqa: E402
from .tools import P, make_tool  # noqa: E402

_indexes: dict = {}
_synced: dict = {}
_changed: dict = {}  # project root -> files changed since the last full green run_checks
BASELINE_TTL = 7 * 86400


def changed_in(root: Path) -> set:
    """Files changed under root since the last full green run_checks, including edits filed under a nested project."""
    r, out = Path(root).resolve(), set()
    for k, fs in _changed.items():
        d = Path(k)
        if d == r or d.is_relative_to(r):
            pre = d.relative_to(r).as_posix()
            out |= {f"{pre}/{f}" if pre != "." else f for f in fs}
    return out


def forget_changes(root: Path):
    r = Path(root).resolve()
    for k in [k for k in _changed if Path(k) == r or Path(k).is_relative_to(r)]:
        _changed.pop(k)


def git_rev(root: Path) -> str:
    """The commit the project is at, read from .git without running git; "" outside a repository."""
    for d in (root, *root.parents):
        g = d / ".git"
        if g.is_file():  # worktree or submodule: "gitdir: …"
            m = re.match(r"gitdir: (.+)", g.read_text("utf-8", errors="replace").strip())
            g = (d / m[1]).resolve() if m else g
        if g.is_dir():
            try:
                head = (g / "HEAD").read_text("utf-8").strip()
                if not head.startswith("ref: "):
                    return head
                ref = head[5:]
                common = (g / (g / "commondir").read_text("utf-8").strip()).resolve() if (g / "commondir").is_file() else g
                for base in dict.fromkeys((g, common)):  # a linked worktree keeps its branches in the main .git
                    if (base / ref).is_file():
                        return (base / ref).read_text("utf-8").strip()
                for line in _read_text(common / "packed-refs").splitlines():
                    if line.endswith(" " + ref):
                        return line.split()[0]
            except OSError:
                pass
            return ""
    return ""


def _read_text(p: Path) -> str:
    try:
        return p.read_text("utf-8")
    except OSError:
        return ""


async def sync_pc(remote, machine: str):
    """Sync the PC's workspace now; raises when it did not happen (a timeout or a failed sync comes back as text)."""
    out = await remote.run(machine, "", "", 600, kind="sync")
    if not re.search(r"\[код выхода 0\]\s*$", out or ""):
        raise RuntimeError((out or "нет ответа").strip()[-300:])
    _synced[machine] = time.time()


class Baselines:
    """Tests that already failed in the first run, before the agent's edits, per project folder and commit. On disk, so a
    restart keeps them; a new commit starts a new baseline, so old failures do not stay exempt forever."""

    def __init__(self, path: Path):
        self.path = path

    def _all(self) -> dict:
        try:
            d = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in d.items() if time.time() - v.get("at", 0) < BASELINE_TTL}

    def key(self, root: Path) -> str:
        return f"{root}@{git_rev(root)}"

    def get(self, root: Path) -> set | None:
        v = self._all().get(self.key(root))
        return None if v is None else set(v["failed"])

    def put(self, root: Path, failed: set):
        d = self._all()
        d[self.key(root)] = {"failed": sorted(failed), "at": int(time.time())}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
        tmp.replace(self.path)


def snippet_line(root: Path, path: str, line: int) -> str:
    try:
        ls = (root / path).read_text("utf-8", errors="replace").split("\n")
    except OSError:
        return ""
    return ls[line - 1] if 0 < line <= len(ls) else ""


def note_change(f: Path):
    """fs_edit/fs_write report edits here, so related tests and the baseline know about them."""
    f = f.resolve()
    for d in f.parents:
        if str(d) in _changed or any((d / m).exists() for m in (".git", "pyproject.toml", "go.mod", "package.json", "Cargo.toml")):
            _changed.setdefault(str(d), set()).add(f.relative_to(d).as_posix())
            return


def index_of(store) -> Index:
    k = str(store.root)
    if k not in _indexes:
        _indexes[k] = Index(store.root / "code-index.db")
    return _indexes[k]


def machine_folder(store, machine: str):
    """Workspace subfolder synced with that PC: "" for the whole workspace, None when the PC syncs nothing."""
    from .remote import pcs
    ms = pcs(store)
    if machine not in ms:
        raise ValueError(f"Компьютер «{machine}» не подключён. Подключённые: {', '.join(ms) or 'нет'}")
    return ms[machine].get("folder")


async def project_dir(store, path: str, machine: str = "", remote=None, fresh: bool = False) -> tuple:
    """Project folder on this server. With machine= the path is inside that PC's workspace, which is synced here,
    so the index and the edits work on the same files the PC builds."""
    rel, note = safe_rel(path or ""), ""
    if machine:
        folder = machine_folder(store, machine)
        if folder is None:
            raise ValueError(f"На «{machine}» не включена синхронизация workspace (mevin_pc.py --workspace). Без неё работай через pc_exec.")
        if remote is not None and machine not in remote.online():
            note = f"⚠ ПК «{machine}» не в сети: работаю с копией с последней синхронизации, на ПК файлы могут быть новее."
        elif remote is not None and (fresh or time.time() - _synced.get(machine, 0) > 20):
            try:
                await sync_pc(remote, machine)
            except Exception as e:
                note = f"⚠ Синхронизация с ПК «{machine}» не прошла ({e}): индекс и файлы могут быть устаревшими, проверь через pc_exec или pc_sync."
        rel = rel[len("workspace/"):] if rel.startswith("workspace/") else rel
        real = getattr(store, "_store", store)
        base = real.workspace / folder if folder else real.workspace
        d = store.workspace / rel if getattr(store, "jail", False) else base / rel
        if getattr(store, "jail", False) and not d.resolve().is_relative_to(Path(base).resolve()):
            raise ValueError(f"Твой worktree не в папке, которую «{machine}» синхронизирует (workspace/{folder}): на этом ПК его нет.")
    else:
        head, _, rest = rel.partition("/")
        if head == "workspace" or not head:
            base, d = store.workspace, store.workspace / rest
        elif head in store.folders():
            base = store.folder_dir(head)
            d = base / rest
        else:
            base, d = store.workspace, store.workspace / rel
    d = d.resolve()
    if getattr(store, "jail", False) and not d.is_relative_to(store.workspace.resolve()):
        raise ValueError(f"Папка {path} — за пределами твоего worktree ({d}).")
    if not d.is_relative_to(Path(base).resolve()):
        raise ValueError(f"Папка {path} — ссылка за пределы {'workspace' if base == store.workspace else 'папки'} ({d}): с ней Code Engine не работает.")
    if d.is_file():
        d = d.parent
    if not d.is_dir():
        raise ValueError(f"Нет папки {path}" + (f" в workspace компьютера «{machine}»" if machine else ""))
    return d, note


CI_ENV = {"CI": "1", "FORCE_COLOR": "0", "NO_COLOR": "1", "PYTHONUNBUFFERED": "1"}  # non-interactive: no watch mode in jest/vitest, plain output


def fingerprint(root: Path, cap: int = 50000) -> str:
    """Cheap "did anything change" mark of a project: file count, sizes and newest mtime (skipping caches and dependencies)."""
    n = size = newest = 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".mevin")]
        for f in files:
            try:
                st = os.stat(os.path.join(d, f))
            except OSError:
                continue
            n, size, newest = n + 1, size + st.st_size, max(newest, st.st_mtime_ns)
            if n >= cap:
                return f"{n}:{size}:{newest}:cap"
    return f"{n}:{size}:{newest}"


class RunState:
    """The last run_checks of each project, saved after every step: a stopped or timed-out run continues from where it was."""

    def __init__(self, d: Path):
        self.d = d

    def path(self, root, machine):
        import hashlib
        return self.d / (hashlib.sha1(f"{machine}|{root}".encode()).hexdigest()[:16] + ".json")

    def load(self, root, machine):
        try:
            return json.loads(self.path(root, machine).read_text())
        except (OSError, ValueError):
            return None

    def save(self, root, machine, state):
        self.d.mkdir(parents=True, exist_ok=True)
        p = self.path(root, machine)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False))
        tmp.replace(p)


def code_tools(store, remote=None, shell: bool = True) -> list:
    from .tools import PROGRESS
    ix = index_of(store)
    run_state = RunState(store.root / "checks")
    baselines = Baselines(store.root / "code_baselines.json")

    notes: dict = {}

    async def prep(a, fresh=False):
        root, note = await project_dir(store, a.get("path") or "", a.get("machine") or "", remote, fresh)
        notes["last"] = note
        st = await asyncio.to_thread(ix.update, root)
        return root, st

    def warned(fn):
        async def run(a):
            notes["last"] = ""
            out = await fn(a)
            return f"{notes['last']}\n{out}" if notes["last"] else out
        return run

    def where(a):
        return f" (ПК {a['machine']})" if a.get("machine") else ""

    async def code_symbols(a):
        root, st = await prep(a)
        rows = ix.symbols(root, safe_rel(a.get("file") or ""), a.get("query") or "")
        if not rows:
            return f"Символов не найдено{where(a)}. В индексе {st['files']} файлов кода."
        out, cur = [], None
        for p, name, q, kind, ln, end, sig in rows:
            if p != cur:
                out.append(p)
                cur = p
            out.append(f"  {ln}-{end} {kind} {q}" + (f"  {sig}" if kind in ("function", "method") else ""))
        return "\n".join(out)[:20000]

    async def code_def(a):
        root, _ = await prep(a)
        if a.get("file") and a.get("line"):
            return await def_at(root, a)
        if not a.get("name"):
            return "Нужно name=… или file=… и line=…"
        rows = ix.defs(root, a["name"])
        if not rows:
            return f"Определение «{a['name']}» не найдено{where(a)}. Проверь имя через code_symbols query=… или grep."
        out = [f"{p}:{ln} {kind} {q}\n{snippet(root, p, ln, end, int(a.get('max_lines') or 60))}" for p, _, q, kind, ln, end, _ in rows[:5]]
        more = f"\n…ещё {len(rows) - 5} определений с этим именем" if len(rows) > 5 else ""
        return "\n\n".join(out) + more

    def lines_of(root, rows):
        cache, out = {}, []
        for p, ln in rows:
            if p not in cache:
                try:
                    cache[p] = (root / p).read_text("utf-8", errors="replace").split("\n")
                except OSError:
                    cache[p] = []
            text = cache[p][ln - 1].strip()[:160] if 0 < ln <= len(cache[p]) else ""
            out.append(f"{p}:{ln}: {text}")
        return out

    def inside(root, f: Path):
        try:
            return f.resolve().relative_to(root).as_posix()
        except ValueError:
            return None  # the standard library or a dependency

    async def lsp_refs(root, defs) -> tuple:
        """Type-resolved references of these definitions, or (None, reason) without a language server."""
        from . import lsp
        found, used = [], set()
        for p, short, _, _, ln, _, _ in defs[:3]:
            c = await lsp.client(root, lang_of(root / p) or "")
            if not c:
                return None, ""
            used.add(Path(c.cmd[0]).name)
            line = snippet_line(root, p, ln)
            try:
                async with c.lock:
                    await c.refresh(root)
                    for q in sorted({x for x, _ in ix.refs(root, short, 2000)} - {p})[:60]:  # servers search open files sooner than the disk
                        await c.sync(root / q)
                    locs = await c.locations("textDocument/references", root / p, ln, lsp.name_col(line, short), 60)
            except Exception as e:
                return None, f"сервер языка не ответил ({str(e)[:80]})"
            found += [(rel, l2) for f, l2, _ in locs if (rel := inside(root, f))]
        return sorted(set(found)), ", ".join(sorted(used))

    async def def_at(root, a):
        from . import lsp
        rel = safe_rel(a["file"])
        f, ln = (root / rel).resolve(), int(a["line"])
        if not inside(root, f) or not f.is_file():
            return f"Нет файла {a['file']} в проекте"
        line = snippet_line(root, rel, ln)
        col = lsp.name_col(line, a["name"]) if a.get("name") else int(a.get("col") or len(line) - len(line.lstrip()))
        c = await lsp.client(root, lang_of(f) or "")
        if not c:
            return "Сервера языка для этого файла нет: ищи по имени — code_def name=…"
        try:
            async with c.lock:
                locs = await c.locations("textDocument/definition", f, ln, col, 60)
        except Exception as e:
            return f"Сервер языка не ответил ({str(e)[:120]}): ищи по имени — code_def name=…"
        if not locs:
            return f"Сервер языка не нашёл определения для {rel}:{ln}:{col + 1}."
        out = []
        for g, l2, _ in locs[:3]:
            r2 = inside(root, g)
            out.append(f"{r2}:{l2}\n{snippet(root, r2, l2, l2 + 40, int(a.get('max_lines') or 40))}" if r2 else f"{g}:{l2} (вне проекта — библиотека)")
        return "\n\n".join(out)

    async def code_diagnostics(a):
        from . import lsp
        root, _ = await prep(a)
        files = [safe_rel(x) for x in (a.get("files") or [])] or sorted(changed_in(root))
        if not files:
            return "Укажи files=[…]: какие файлы проверить сервером языка (изменённых с последнего полного run_checks нет)."
        res = await lsp.file_diagnostics(root, files[:20], 30)
        if res is None:
            have = ", ".join(f"{k}: {v}" for k, v in lsp.available().items()) or "ни одного"
            return f"Для этих файлов сервера языка нет (установлены: {have}). Проверь сборкой: run_checks."
        rows = [f"{p}:{ln}:{col}: {sev}: {msg}" for p, ds in res.items() for ln, col, sev, msg in ds]
        n_err = sum(1 for p, ds in res.items() for d in ds if d[2] == "error")
        head = f"Сервер языка{where(a)}: {n_err} ошибок, {len(rows) - n_err} предупреждений в {len(res)} файлах"
        return head + (":\n" + "\n".join(rows[:80]) if rows else ".")

    async def code_refs(a):
        root, _ = await prep(a)
        name = a["name"]
        defs = ix.defs(root, name)
        why = ""
        if defs and a.get("exact", True):
            rows, why = await lsp_refs(root, defs)
            if rows is not None:
                more = f" (определений с этим именем {len(defs)}, учтены первые 3)" if len(defs) > 3 else ""
                if not rows:
                    return f"Использований «{name}» не найдено{where(a)} — по серверу языка {why}{more}."
                return f"{len(rows)} мест (точно, по типам — сервер языка {why}{where(a)}{more}):\n" + "\n".join(lines_of(root, rows[:200]))
        rows = ix.refs(root, name)
        scope = ""
        if "." in name or "::" in name:
            homes = {p for p, *_ in ix.defs(root, name)}
            if homes:
                files = ix.files(root)
                users = {p for p, ms in ix.imports(root).items() if any(resolve_import(m, p, files) in homes for m in ms)}
                rows = [x for x in rows if x[0] in homes | users]
                scope = f", только в файлах определения и тех, что их импортируют"
        if not rows:
            return f"Использований «{a['name']}» не найдено{where(a)}."
        short = name.split(".")[-1].split("::")[-1]
        why = f"; {why}" if why else "; сервера языка для этого проекта нет" if defs else ""
        return f"{len(rows)} мест (поиск по имени «{short}» без разбора типов{scope}{why}; одноимённые символы тоже попадут):\n" + "\n".join(lines_of(root, rows))

    async def code_deps(a):
        root, _ = await prep(a)
        files, imps = ix.files(root), ix.imports(root)
        graph = {p: sorted({x for x in (resolve_import(m, p, files) for m in ms) if x and x != p}) for p, ms in imps.items()}
        f = safe_rel(a.get("file") or "")
        if f:
            if f not in files:
                return f"Файла {f} нет в индексе (пути — относительно папки проекта)"
            libs = sorted({m for m in imps.get(f, []) if not resolve_import(m, f, files)
                           and not ("." in m.strip(".") and resolve_import(m.rsplit(".", 1)[0], f, files))})
            users = sorted(p for p, ds in graph.items() if f in ds)
            return (f"{f}\nИмпортирует из проекта: {', '.join(graph.get(f, [])) or 'ничего'}\nБиблиотеки: {', '.join(libs) or 'нет'}\n"
                    f"Его импортируют: {', '.join(users) or 'никто'}")
        lines = [f"{p} → {', '.join(ds)}" for p, ds in sorted(graph.items()) if ds]
        return ("Связи между файлами проекта (файл → что импортирует):\n" + "\n".join(lines))[:20000] if lines else "Внутренних импортов не найдено"

    async def apply_patch(a):
        from . import patch
        from .tools import checkpoint
        m = a.get("machine") or ""
        root, notes["last"] = await project_dir(store, a.get("path") or "", m, remote)
        if not m and store.workspace.resolve() not in (root, *root.parents):
            return "apply_patch работает с проектами в workspace сервера или на ПК (machine=). Папки телефона правь через fs_edit."
        await checkpoint(root / "x")
        try:
            r = await asyncio.to_thread(patch.apply, root, a.get("patch") or "")
        except patch.PatchError as e:
            return f"Патч не применён, ни один файл не изменён{where(a)}. {e}"
        if r["errors"]:
            return (f"Патч откатан, файлы как были{where(a)}: после применения синтаксис сломан — "
                    + "; ".join(f"{p}: {e}" for p, e in r["errors"].items()) + ". Исправь патч и примени снова.")
        sync = ""
        if m and remote is not None and m in remote.online():
            try:
                await sync_pc(remote, m)
                sync = f"\nСинхронизировано с ПК {m}."
            except Exception as e:
                sync = f"\n⚠ Синхронизация с ПК {m} не прошла ({e}): на ПК изменения появятся при следующей синхронизации (pc_sync)."
        elif m:
            sync = f"\n⚠ ПК {m} сейчас не в сети: изменения уйдут на него при подключении."
        _changed.setdefault(str(root), set()).update(p for p, *_ in r["files"])
        types = ""
        from . import lsp
        try:
            res = await lsp.file_diagnostics(root, [p for p, *_, kind in r["files"] if kind != "удалён"], 20, errors_only=True)
        except Exception:
            res = None
        if res:
            errs = [f"  {p}:{ln}:{col}: {msg}" for p, ds in res.items() for ln, col, _, msg in ds]
            if errs:
                types = f"\n⚠ Сервер языка видит ошибки типов ({len(errs)}), патч оставлен — исправь:\n" + "\n".join(errs[:15])
        rows = "\n".join(f"  {p}: {kind} +{plus} −{minus}" for p, plus, minus, kind in r["files"])
        return f"Патч применён{where(a)}, синтаксис проверен:\n{rows}{sync}{types}\nТесты по изменённым файлам: run_checks scope=related; перед итогом — полный run_checks."

    async def run_step(root: Path, machine: str, cmd: str, timeout: float, on_out=None) -> tuple:
        """(exit code or None on timeout, output) for one command in the project folder, on the PC or this server's machine."""
        timeout = max(1, int(timeout))
        if machine:
            folder, real = machine_folder(store, machine) or "", getattr(store, "_store", store)
            base = (real.workspace / folder).resolve() if folder else real.workspace.resolve()
            cwd = root.relative_to(base).as_posix() if root != base else ""
            out = await remote.run(machine, cmd, cwd, timeout)
            m = re.search(r"\n\[код выхода (-?\d+)\]$", out)
            body = out[:m.start()] if m else out
            return (None if not m or body.rstrip().endswith("[время вышло]") else int(m[1])), body
        from .shells import run_cmd, shell_env
        from .vm import vm_command, vm_guard, vm_ready
        env, command = {**shell_env(store), **CI_ENV}, cmd
        ws = store.workspace.resolve()
        if getattr(store, "jail", False) and not vm_ready(store):
            return 1, "Ошибка: команды субагента в worktree выполняются только в машине (VM), а её на этом сервере нет"
        if ws in (root, *root.parents) and vm_ready(store):
            await vm_guard(store)
            command, extra = vm_command(store, cmd, root.relative_to(ws).as_posix())
            env.update(extra)
        else:
            from .tools import STRICT_DENIED, strict
            if strict(store):
                return 1, STRICT_DENIED
        code, out = await run_cmd(command, root, env, timeout, on_out)
        out = out.decode(errors="replace")
        return (None, out[-6000:] + f"\nНе уложилось в {timeout} с: процесс и все дочерние остановлены") if code is None else (code, out)

    async def project_info(a):
        from . import checks
        root, _ = await prep(a)
        info = checks.detect(root)
        st = ix.update(root)
        from . import lsp
        body = {"languages": info["languages"], "language_servers": lsp.available(), "steps": info["steps"], "cwd": info["cwd"], "why": info["why"], "code_files": st["files"],
                "where": f"ПК {a['machine']}" if a.get("machine") else "сервер"}
        return json.dumps(body, ensure_ascii=False, indent=1)

    async def run_checks(a):
        from . import checks
        m = a.get("machine") or ""
        if m and a.get("command") and getattr(store, "jail", False):
            return "Ошибка: на ПК субагент запускает только найденные сборку, линтер и тесты. Свою команду выполняй без machine, в VM."
        if m and (remote is None or m not in remote.online()):
            return f"run_checks: UNVERIFIED — ПК «{m}» не в сети, проверить на нём нельзя."
        if not m and not shell:
            return "run_checks: UNVERIFIED — терминал на сервере выключен в настройках, команды проверки здесь не запускаются."
        root, notes["last"] = await project_dir(store, a.get("path") or "", m, remote, bool(m))  # the PC must build what was just edited here
        # no symbol index: checks don't read it, and its reindex of a big tree would hold the index lock for minutes
        if m and notes["last"]:
            note, notes["last"] = notes["last"], ""
            return f"run_checks: UNVERIFIED — {note.lstrip('⚠ ')} Проверка на ПК шла бы по старой копии, поэтому не запускалась."
        info = checks.detect(root)
        want = [x for x in (a.get("steps") or ["build", "lint", "test"]) if x in ("build", "lint", "test")]
        order = {"build": 0, "lint": 1, "test": 2}  # tests must see the binary this run builds
        steps = dict(sorted(((k, v) for k, v in info["steps"].items() if k.split(":")[0] in want), key=lambda kv: order[kv[0].split(":")[0]]))
        dirs = dict(info.get("cwd") or {})
        scope = "full"
        if a.get("command"):
            steps, dirs, scope = {"custom": a["command"]}, {}, "custom"  # may run one test: says nothing about the rest
        if a.get("scope") == "related":
            changed = list(a.get("files") or changed_in(root))
            for k in [k for k in steps if k.split(":")[0] == "test"]:
                sub = dirs.get(k, "")
                mine = [c[len(sub) + 1:] for c in changed if c.startswith(sub + "/")] if sub else changed
                rel = checks.related_tests(root / sub, info, mine, step=k) if mine else None
                if rel:
                    steps[k], scope = rel, "related"
                elif sub and changed and not mine:
                    steps.pop(k)  # nothing changed in that nested project
                    scope = "related"
        if m:
            from .remote import dangerous
            bad = [c for c in steps.values() if dangerous(c)]
            if bad:
                return f"run_checks: UNVERIFIED — команда «{bad[0][:200]}» опасна; на ПК её можно выполнить только через pc_exec с подтверждением владельца."
        if not steps and info["steps"]:
            return (f"run_checks: UNVERIFIED — для шагов {', '.join(want)} команд нет (есть: {', '.join(info['steps'])}). "
                    "Запусти run_checks без steps= или передай command=….")
        if not steps:
            return ("run_checks: UNVERIFIED — не нашёл, как собирать и тестировать проект (нет pyproject/go.mod/package.json/Cargo.toml/pom.xml/CMakeLists/Makefile). "
                    "Передай command=… с командой проверки.")
        budget = max(10, min(int(a.get("timeout") or 600), 1800))  # for the whole call, not per step
        start, deadline = checks.now(), checks.now() + budget
        results, broken, skipped = [], set(), set()
        saved = run_state.load(root, m)
        fp = await asyncio.to_thread(fingerprint, root)
        reuse = saved if (a.get("resume", True) and saved and not saved.get("done") and saved.get("fp") == fp) else None
        resumed = []
        state = {"fp": fp, "steps": steps, "results": [], "done": False}
        prog = {"title": "Проверки", "budget": budget, "steps": [{"step": k, "status": "pending"} for k in steps], "tail": ""}
        show = PROGRESS.get()

        def emit(final=False):
            if show:
                show({**prog, "steps": [dict(x) for x in prog["steps"]], "elapsed": round(checks.now() - start, 1), "final": final})

        def row(key, **kw):
            next(x for x in prog["steps"] if x["step"] == key).update(kw)
        for key, cmd in steps.items():
            kind, sub = ("test" if key == "custom" else key.split(":")[0]), dirs.get(key, "")
            if sub in broken:
                skipped.add(sub)
                row(key, status="SKIPPED", note="сборка не прошла")
                continue  # tests of a project that does not build only repeat its errors
            old = next((r for r in (reuse or {}).get("results", []) if r.get("step") == key and r.get("command") == cmd and r["status"] in ("PASSED", "FAILED")), None)
            if old:
                r = {**old, "resumed": True}
                resumed.append(key)
            else:
                left = deadline - checks.now()
                if left < 3:
                    r = {"step": key, "kind": kind, "command": cmd, "exit": None, "seconds": 0, "status": "NOT_RUN", "note": "общий лимит времени вызова исчерпан"}
                else:
                    row(key, status="running", limit=round(left))
                    t0, tail = checks.now(), bytearray()

                    def on_out(chunk, key=key, t0=t0, tail=tail):
                        tail.extend(chunk)
                        del tail[:-2000]
                        prog["tail"] = "\n".join(tail.decode(errors="replace").splitlines()[-6:])
                        row(key, seconds=round(checks.now() - t0, 1))
                        emit()
                    emit()
                    code, out = await run_step(root / sub, m, cmd, left, on_out)
                    r = checks.summarize(kind, cmd, code, out, checks.now() - t0, root / sub)
            r["kind"], r["step"] = kind, key
            results.append(r)
            row(key, status=r["status"], seconds=r.get("seconds"), **({"resumed": True} if r.get("resumed") else {}))
            state["results"], state["fp"] = results, await asyncio.to_thread(fingerprint, root)  # what the steps themselves wrote is not an edit
            run_state.save(root, m, state)
            emit()
            if kind == "build" and r["status"] != "PASSED":
                broken.add(sub)
        known = baselines.get(root)
        edited = bool(changed_in(root))
        nested = [d for d in set(dirs.values()) if d]

        def unrun(t):  # a known failure of a suite this run skipped keeps its place on the baseline
            d = next((d for d in nested if t.startswith(d + "/")), "")
            return d in skipped
        tests = [r for r in results if r["kind"] == "test"]
        failed_all = {(dirs.get(r["step"], ""), t) for r in tests for t in r.get("failed_tests") or []}
        failed_all = {f"{d}/{t}" if d else t for d, t in failed_all}
        red = [r for r in tests if r["status"] == "FAILED" and r.get("failed_tests")]
        if red and known is None and not edited:
            known = failed_all
            baselines.put(root, known)  # no edits yet: these failures are the project's own
            for r in red:
                r["baseline"] = "первый прогон до правок: эти падения были до тебя, их исправление не обязательно"
        elif red and known is not None:
            if scope == "full" and not any(r["status"] in ("TIMEOUT", "NOT_RUN") for r in tests):  # a suite cut by the budget: nothing known about it
                baselines.put(root, (known & failed_all) | {t for t in known if unrun(t)})  # fixed ones are no longer exempt
            for r in red:
                d = dirs.get(r["step"], "")
                mine = {f"{d}/{t}" if d else t for t in r["failed_tests"]}
                r["preexisting"] = sorted(mine & known)
                r["new_failures"] = sorted(mine - known)
                if not r["new_failures"] and r["failed"] <= len(mine & known):
                    r["status"] = "PASSED"
                    r["note"] = "упали только тесты, которые падали до правок"
        if scope == "full" and tests and not skipped and (known is not None or not edited) and all(
                r["status"] == "PASSED" and not r.get("failed") for r in tests):
            baselines.put(root, set())
        status = checks.overall([r for r in results if r["status"] != "NOT_RUN"])
        unfinished = [r["step"] for r in results if r["status"] in ("TIMEOUT", "NOT_RUN")]
        if unfinished and not any(r["status"] == "FAILED" for r in results):
            status = "UNVERIFIED"  # ran out of time: nothing is known about these steps
        state["done"] = not unfinished
        run_state.save(root, m, state)
        prog["status"] = status
        emit(final=True)
        if status == "PASSED" and scope == "full" and set(want) >= {"build", "lint", "test"}:
            forget_changes(root)
        parts = []
        for r in results:
            x = r["status"]
            if r["kind"] == "test" and ("passed" in r):
                x += f" {r['passed']} ok/{r['failed']} упало"
            parts.append(f"{r['step']} {x}")
        head = f"run_checks: {status} ({scope}{where(a)}, {round(checks.now() - start)} из {budget} с) — " + ", ".join(parts)
        if resumed:
            head += f"\nПродолжено с прерванного прогона: {', '.join(resumed)} взяты из него (файлы с тех пор не менялись)."
        if unfinished:
            head += (f"\nНе успели за общий лимит {budget} с: {', '.join(unfinished)}. Готовые шаги сохранены: повторный run_checks продолжит с них "
                     "(или дай больше timeout, или scope=related / steps=[…]).")
        return head + "\n" + json.dumps({"status": status, "scope": scope, "results": results}, ensure_ascii=False, indent=1)

    mp = {"machine": P("string", "Компьютер пользователя из pc_list, если проект у него (путь — внутри его workspace)")}
    base = {"path": P("string", "Папка проекта, например workspace/proj"), **mp}
    return [
        make_tool("code_symbols", "Индекс кода проекта: классы, функции, методы с номерами строк (Python, JS/TS, Go, Rust, Java, Kotlin, C/C++ и др.). "
                  "Фильтры: file — один файл или папка, query — часть имени. Индекс обновляется сам по изменённым файлам.",
                  {**base, "file": P("string", "Файл или папка внутри проекта"), "query": P("string", "Часть имени символа")}, ["path"], warned(code_symbols)),
        make_tool("code_def", "Где определён класс/функция/метод и его код (до 60 строк). Имя можно с классом: Engine.run. Читает только нужный кусок вместо всего файла. "
                  "С file= и line= (и name= — какое слово в строке) — куда ведёт этот вызов, по типам через сервер языка.",
                  {**base, "name": P("string", "Имя символа"), "file": P("string", "Файл с вызовом, от папки проекта"), "line": P("integer", "Строка вызова"),
                   "col": P("integer", "Колонка с 0, если не задано name"), "max_lines": P("integer", "Сколько строк кода показать")}, ["path"], warned(code_def)),
        make_tool("code_refs", "Где используется символ: файл:строка: текст, без мест определения. Перед переименованием или изменением сигнатуры. "
                  "Если есть сервер языка (LSP) — точно, по типам; иначе по имени.",
                  {**base, "name": P("string", "Имя символа"), "exact": P("boolean", "false — искать по имени, без сервера языка")}, ["path", "name"], warned(code_refs)),
        make_tool("code_diagnostics", "Ошибки типов и предупреждения сервера языка (LSP) по файлам без сборки: файл:строка:колонка: уровень: сообщение. "
                  "По умолчанию — файлы, изменённые с последнего полного run_checks.",
                  {**base, "files": {"type": "array", "items": {"type": "string"}, "description": "Файлы от папки проекта"}}, ["path"], warned(code_diagnostics)),
        make_tool("apply_patch", "Применить unified diff сразу к нескольким файлам проекта: всё или ничего. Пути в патче — от папки проекта "
                  "(--- a/src/x.py, +++ b/src/x.py; новый файл: --- /dev/null; удалить: +++ /dev/null). Блок @@ должен совпадать с текущим файлом, "
                  "иначе конфликт и ничего не пишется. После записи проверяется синтаксис, при ошибке все файлы откатываются. "
                  "Одну небольшую замену проще сделать через fs_edit.",
                  {**base, "patch": P("string", "Текст unified diff")}, ["path", "patch"], warned(apply_patch)),
        make_tool("project_info", "Что за проект: языки и команды сборки, линтера и тестов, найденные по его файлам (pyproject, go.mod, package.json, Cargo.toml, pom.xml, Gradle, CMake, Makefile).",
                  base, ["path"], warned(project_info)),
        make_tool("run_checks", "Собрать, проверить линтером и протестировать проект; ответ — статус PASSED/FAILED/UNVERIFIED и JSON: код выхода, время, "
                  "сколько тестов прошло и упало, какие именно, и ошибки файл:строка: сообщение. scope=related — только тесты, связанные с изменёнными файлами "
                  "(после правки); перед итогом задачи — полный прогон. Работает на сервере и на ПК (machine=).",
                  {**base, "scope": P("string", "full (по умолчанию) или related"), "files": {"type": "array", "items": {"type": "string"}, "description": "Изменённые файлы для scope=related"},
                   "steps": {"type": "array", "items": {"type": "string"}, "description": "Подмножество build, lint, test (с вложенными проектами)"},
                   "command": P("string", "Своя команда проверки вместо найденных"), "timeout": P("integer", "Секунд на весь вызов (все шаги вместе), по умолчанию 600, до 1800"),
                   "resume": P("boolean", "true (по умолчанию) — продолжить прерванный прогон: готовые шаги не повторяются, если файлы не менялись")},
                  ["path"], warned(run_checks)),
        make_tool("code_deps", "Граф импортов проекта: что импортирует файл, кто импортирует его, какие библиотеки. Без file — все связи между файлами.",
                  {**base, "file": P("string", "Файл внутри проекта")}, ["path"], warned(code_deps)),
    ]

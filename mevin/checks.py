"""Test & Diagnostic Engine: finds how a project is built and tested, runs it on the server machine or the user's PC,
and turns the output into structured results (passed/failed tests, file:line diagnostics) instead of raw terminal text."""
import json
import re
import shlex
import time
from pathlib import Path

MARKERS = [
    ("pyproject.toml", "python"), ("setup.py", "python"), ("requirements.txt", "python"), ("go.mod", "go"),
    ("package.json", "javascript"), ("Cargo.toml", "rust"), ("pom.xml", "java"), ("build.gradle", "java"),
    ("build.gradle.kts", "kotlin"), ("settings.gradle", "java"), ("settings.gradle.kts", "kotlin"), ("CMakeLists.txt", "cpp"), ("Makefile", "make"),
]


def _read(p: Path) -> str:
    try:
        return p.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def detect(root: Path, nested: bool = True) -> dict:
    """{"languages": [...], "steps": {"build"|"lint"|"test"[":part"]: command}, "cwd": {step: subfolder}, "why": {...}}
    from the project's own files. Each language and each nested project (backend/go.mod, frontend/package.json) gets
    its own commands: one failing suite does not hide the others, and no shell has to chain them."""
    langs, steps, why, cwd = [], {}, {}, {}
    seen, group = set(), [""]

    def put(kind, cmd, reason, g=None):
        # The first command of a kind wins within one language; another language adds its own step.
        g = g or group[0]
        if (kind, g) in seen or (g == "make" and any(k.split(":")[0] == kind for k in steps)):
            return
        seen.add((kind, g))
        key = kind if kind not in steps else f"{kind}:{g}"
        steps[key], why[key] = cmd, reason

    for f, lang in MARKERS:
        if (root / f).is_file() and lang not in langs:
            langs.append(lang)
    if "python" in langs or any(root.glob("*.py")):
        group[0] = "python"
        if "python" not in langs:
            langs.append("python")
        py = ".venv/bin/python" if (root / ".venv" / "bin" / "python").exists() else "python3"
        cfg = _read(root / "pyproject.toml") + _read(root / "setup.cfg")
        put("lint", f"{py} -m compileall -q -x '(^|/)(\\.venv|venv|node_modules|build)/' .", "синтаксис .py")
        if "ruff" in cfg or (root / "ruff.toml").exists() or (root / ".ruff.toml").exists():
            put("lint", "ruff check .", "ruff", "ruff")
        if "mypy" in cfg or (root / "mypy.ini").exists():
            put("lint", f"{py} -m mypy .", "mypy", "mypy")
        if (root / "tests").is_dir() or any(root.glob("test_*.py")) or "pytest" in cfg:
            put("test", f"{py} -m pytest -q -p no:cacheprovider", "pytest")
    if "go" in langs:
        group[0] = "go"
        put("build", "go build ./...", "go.mod")
        put("lint", "go vet ./...", "go.mod")
        put("test", "go test ./...", "go.mod")
    if "javascript" in langs:
        group[0] = "js"
        try:
            scripts = json.loads(_read(root / "package.json") or "{}").get("scripts") or {}
        except ValueError:
            scripts = {}
        pm = "pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists() else "npm"
        run = f"{pm} run" if pm != "yarn" else "yarn"
        if (root / "tsconfig.json").exists():
            langs.append("typescript")
        for k in ("build", "lint", "test"):
            if k in scripts and not (k == "test" and "no test specified" in scripts[k]):
                put(k, f"{run} {k}" + (" --silent" if pm == "npm" and k == "test" else ""), f"scripts.{k} в package.json")
        if any(root.glob("eslint.config.*")) or any(root.glob(".eslintrc*")):
            put("lint", "npx --no-install eslint .", "настройки ESLint")
        if (root / "tsconfig.json").exists():
            put("lint", "npx --no-install tsc --noEmit", "tsconfig.json")
        if any(root.glob("vitest.config.*")):
            put("test", "npx --no-install vitest run", "vitest.config")
    if "rust" in langs:
        group[0] = "rust"
        put("build", "cargo check --quiet", "Cargo.toml (быстрее полной сборки)")
        put("lint", "cargo clippy --quiet", "Cargo.toml")
        put("test", "cargo test --quiet", "Cargo.toml")
    if "java" in langs or "kotlin" in langs:
        group[0] = "jvm"
        if (root / "pom.xml").exists():
            put("test", "mvn -q -B test", "pom.xml")
            put("build", "mvn -q -B -DskipTests package", "pom.xml")
        else:
            g = "./gradlew" if (root / "gradlew").exists() else "gradle"
            gradle = _read(root / "build.gradle") + _read(root / "build.gradle.kts") + "".join(_read(x) for x in root.glob("*/build.gradle*"))
            if "com.android" in gradle:
                langs.append("android")
                put("build", f"{g} -q assembleDebug", "Android Gradle")
                put("lint", f"{g} -q lintDebug", "Android Gradle")
                put("test", f"{g} -q testDebugUnitTest", "Android Gradle")
            put("build", f"{g} -q assemble", "Gradle")
            put("test", f"{g} -q test", "Gradle")
    if "cpp" in langs:
        group[0] = "cpp"
        put("build", "cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug >/dev/null && cmake --build build -j", "CMakeLists.txt")
        put("test", "ctest --test-dir build --output-on-failure", "CMakeLists.txt")
    if "make" in langs:
        group[0] = "make"
        mk = _read(root / "Makefile")
        put("build", "make", "Makefile")
        if re.search(r"(?m)^test\s*:", mk):
            put("test", "make test", "цель test в Makefile")
    if nested and not _one_build(root):
        for sub in _go_work(root) or _subprojects(root):
            rel = sub.relative_to(root).as_posix()
            info = detect(sub, nested=False)
            langs += [x for x in info["languages"] if x not in langs]
            for k, cmd in info["steps"].items():
                kind, _, part = k.partition(":")
                key = f"{kind}:{rel}" + (f":{part}" if part else "")
                if key in steps:
                    key = f"{kind}:{rel}/" + (f":{part}" if part else "")  # a folder named like a root language group (go/, web/)
                steps[key], why[key], cwd[key] = cmd, f"{rel}: {info['why'][k]}", rel
    return {"languages": langs, "steps": steps, "why": why, "cwd": cwd}


SKIP_DIRS = {"node_modules", "venv", ".venv", "build", "dist", "target", "vendor", "out", "__pycache__", "site-packages"}


def _one_build(root: Path) -> bool:
    """The root build already covers its modules: Gradle/Maven multi-module, npm/pnpm workspaces, Cargo or Go workspace."""
    # go.work is not here: "./..." never crosses into another module, so each module is checked on its own.
    if (root / "settings.gradle").exists() or (root / "settings.gradle.kts").exists():
        return True
    if "<modules>" in _read(root / "pom.xml") or "[workspace]" in _read(root / "Cargo.toml") or (root / "pnpm-workspace.yaml").exists():
        return True
    try:
        return bool(json.loads(_read(root / "package.json") or "{}").get("workspaces"))
    except ValueError:
        return False


def _go_work(root: Path) -> list:
    """With go.work, its `use` list is the set of Go modules, at any depth; other nested projects come from the scan.
    None without go.work."""
    w = _read(root / "go.work")
    if not w:
        return None
    w = re.sub(r"//.*", "", w)
    use = re.findall(r"(?m)^\s*use\s+(?!\()(\S+)", w) + [x for b in re.findall(r"(?s)\buse\s*\((.*?)\)", w) for x in b.split()]
    mods = []
    for u in use:
        d = (root / u.strip('"')).resolve()
        if d != root.resolve() and d.is_relative_to(root.resolve()) and (d / "go.mod").is_file() and d not in mods:
            mods.append(d)
    other = [d for d in _subprojects(root) if not (d / "go.mod").is_file()]
    return [root / d.relative_to(root.resolve()) for d in mods] + other


def _subprojects(root: Path, limit: int = 8) -> list:
    """Folders one or two levels down with their own project file (Makefile alone does not count)."""
    found = []
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if not d.is_dir() or d.is_symlink() or d.name.startswith(".") or d.name in SKIP_DIRS:
            continue
        if any((d / f).is_file() for f, lang in MARKERS if lang != "make"):
            found.append(d)
            continue
        for e in sorted(d.iterdir()):
            if e.is_dir() and not e.is_symlink() and not e.name.startswith(".") and e.name not in SKIP_DIRS \
                    and any((e / f).is_file() for f, lang in MARKERS if lang != "make"):
                found.append(e)
    return found[:limit]


def related_tests(root: Path, info: dict, changed: list, index=None, step: str = "test") -> str | None:
    """A narrower test command for the changed files, or None to run the full suite."""
    changed = [c for c in changed if c]
    if not changed or step not in info["steps"]:
        return None
    cmd = info["steps"][step]
    if "pytest" in cmd:
        tests = set()
        stems = {Path(c).stem for c in changed if c.endswith(".py")}
        for c in changed:
            if Path(c).name.startswith("test_") and (root / c).is_file():
                tests.add(c)
        for t in [*root.glob("test_*.py"), *root.glob("tests/**/test_*.py"), *root.glob("**/tests/test_*.py")]:
            rel = t.relative_to(root).as_posix()
            if any(s and (t.stem == f"test_{s}" or re.search(rf"\b(?:import|from)\s+[\w.]*\b{re.escape(s)}\b", _read(t))) for s in stems):
                tests.add(rel)
        return f"{cmd} " + " ".join(shlex.quote(x) for x in sorted(tests)[:30]) if tests else None
    if cmd.startswith("go test"):
        pkgs = sorted({"./" + (Path(c).parent.as_posix() if Path(c).parent.as_posix() != "." else "") for c in changed if c.endswith(".go")})
        return "go test " + " ".join(shlex.quote(p.rstrip("/") or ".") for p in pkgs) if pkgs else None
    return None


DIAG = [
    # path:line:col: severity: message  (gcc, clang, go, ruff, eslint unix, mypy, tsc --pretty false)
    re.compile(r"^\s*(?P<file>[\w./\\@+-]+\.\w{1,5}):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?:(?P<sev>error|warning|note|fatal error)(?:\[\w+\])?:\s*)?(?P<msg>.+)$"),
    # tsc: src/a.ts(3,5): error TS2304: ...
    re.compile(r"^\s*(?P<file>[\w./\\@+-]+\.\w{1,5})\((?P<line>\d+),(?P<col>\d+)\):\s*(?P<sev>error|warning)\s+(?P<msg>.+)$"),
    # python traceback
    re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<msg>.+))?$'),
    # maven/javac: [ERROR] /path/A.java:[3,5] msg
    re.compile(r"^\[(?P<sev>ERROR|WARNING)\]\s+(?P<file>[^\s:]+\.\w+):\[(?P<line>\d+),(?P<col>\d+)\]\s*(?P<msg>.+)$"),
]
RUST_HEAD = re.compile(r"^(?P<sev>error|warning)(?:\[\w+\])?:\s*(?P<msg>.+)$")
RUST_LOC = re.compile(r"^\s*-->\s*(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+)")


def diagnostics(out: str, root: Path | None = None, limit: int = 30) -> list:
    res, seen, rust = [], set(), None
    for ln in out.splitlines():
        m = RUST_HEAD.match(ln)
        if m:
            rust = m
            continue
        m = RUST_LOC.match(ln)
        if m and rust:
            d = {"file": m["file"], "line": int(m["line"]), "col": int(m["col"]), "severity": rust["sev"], "message": rust["msg"][:300]}
            rust = None
        else:
            d = None
            for rx in DIAG:
                m = rx.match(ln)
                if m:
                    g = m.groupdict()
                    if "site-packages" in g["file"] or g["file"].startswith(("/usr/", "<")):
                        break
                    sev = (g.get("sev") or "").lower().replace("fatal ", "") or ("error" if rx is not DIAG[2] else "trace")
                    d = {"file": g["file"], "line": int(g["line"]), "col": int(g["col"]) if g.get("col") else None,
                         "severity": sev, "message": (g.get("msg") or "").strip()[:300]}
                    break
        if not d:
            continue
        if root is not None and d["file"].startswith(str(root)):
            d["file"] = d["file"][len(str(root)):].lstrip("/")
        k = (d["file"], d["line"], d["message"])
        if k not in seen:
            seen.add(k)
            res.append(d)
    return res[:limit]


def test_counts(out: str) -> dict:
    """passed / failed / skipped and failing test names, from pytest, go test, cargo, jest/vitest, maven, ctest, unittest."""
    p = f = s = 0
    names = []
    gen = re.sub(r"test result: .*", "", out)  # cargo's "3 passed; 0 failed" is counted below
    m = re.findall(r"(\d+) (passed|failed|errors?|skipped)", gen)  # pytest, jest "Tests: 1 failed, 3 passed"
    for n, k in m:
        if k == "passed":
            p += int(n)
        elif k == "skipped":
            s += int(n)
        else:
            f += int(n)
    for a, b in re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed", out):  # cargo
        p, f = p + int(a), f + int(b)
    for a, b, c in re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)[-1:]:  # maven summary
        p, f = p + int(a) - int(b) - int(c), f + int(b) + int(c)
    m2 = re.search(r"(\d+)% tests passed, (\d+) tests failed out of (\d+)", out)  # ctest
    if m2:
        f, p = f + int(m2[2]), p + int(m2[3]) - int(m2[2])
    m3 = re.search(r"Ran (\d+) tests?", out)  # unittest
    if m3 and not m:
        fails = sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", out))
        p, f = p + int(m3[1]) - fails, f + fails
    go_ok = len(re.findall(r"(?m)^ok\s+\S+", out))
    names += re.findall(r"(?m)^FAILED (\S+)", out)  # pytest
    names += _go_failures(out)
    names += re.findall(r"(?m)^test (\S+) \.\.\. FAILED", out)  # cargo
    names += re.findall(r"(?m)^\s*[✕×] (.+?)(?: \(\d+ ?ms\))?$", out)  # jest/vitest
    if not f and names:
        f = len(names)
    if not p and not f and go_ok:
        p = go_ok  # go reports packages, not tests, without -v
    return {"passed": p, "failed": f, "skipped": s, "failed_tests": names[:30]}


def _go_failures(out: str) -> list:
    """Failed Go tests as package.Test: the same test name in two packages is two different tests."""
    names, pending = [], []
    for line in out.splitlines():
        m = re.match(r"\s*--- FAIL: (\S+)", line)
        if m:
            pending.append(m[1])
            continue
        m = re.match(r"FAIL\s+(\S+)\s+[\d.]+s$|FAIL\s+(\S+)\s+\[", line)
        if m and pending:
            names += [f"{m[1] or m[2]}.{t}" for t in pending]
            pending = []
    return names + pending


def summarize(kind: str, cmd: str, code: int | None, out: str, secs: float, root: Path | None = None) -> dict:
    r = {"step": kind, "command": cmd, "exit": code, "seconds": round(secs, 1),
         "status": "TIMEOUT" if code is None else "PASSED" if code == 0 else "FAILED"}
    if kind == "test":
        r.update(test_counts(out))
    diags = diagnostics(out, root)
    if code != 0 and diags:
        r["diagnostics"] = diags
    if code != 0:
        lines = out.strip().splitlines()
        r["tail"] = "\n".join(lines[-25:])[-4000:]
    if code == 127 or re.search(r"(?m)(command not found|No module named (pytest|ruff)|not found: \w+)$", out[-2000:]):
        r["status"] = "ERROR"
        r["hint"] = "Нет нужной программы на этой машине: установи её или запусти шаг на другой машине."
    return r


def overall(results: list) -> str:
    st = [r["status"] for r in results]
    if not st:
        return "UNVERIFIED"
    if "FAILED" in st or "TIMEOUT" in st:
        return "FAILED"
    if "ERROR" in st:
        return "UNVERIFIED"
    return "PASSED"


def now() -> float:
    return time.monotonic()


TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|_test\.(go|py)$|\.(test|spec)\.[jt]sx?$|(^|/)src/test/|Tests?\.(java|kt|cs)$")


def is_test(path: str) -> bool:
    return bool(TEST_FILE.search(path or ""))

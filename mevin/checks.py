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


def detect(root: Path) -> dict:
    """{"languages": [...], "steps": {"build"|"lint"|"test": command}, "why": {...}} from the project's own files."""
    langs, steps, why = [], {}, {}
    seen, group = set(), [""]

    def put(kind, cmd, reason):
        # The first command of a kind wins within one language; a project in several languages checks each of them.
        if (kind, group[0]) in seen or (group[0] == "make" and kind in steps):
            return
        seen.add((kind, group[0]))
        steps[kind], why[kind] = (steps[kind] + " && " + cmd, why[kind] + "; " + reason) if kind in steps else (cmd, reason)

    for f, lang in MARKERS:
        if (root / f).is_file() and lang not in langs:
            langs.append(lang)
    if "python" in langs or any(root.glob("*.py")):
        group[0] = "python"
        if "python" not in langs:
            langs.append("python")
        py = ".venv/bin/python" if (root / ".venv" / "bin" / "python").exists() else "python3"
        cfg = _read(root / "pyproject.toml") + _read(root / "setup.cfg")
        lint = [f"{py} -m compileall -q -x '(^|/)(\\.venv|venv|node_modules|build)/' ."]
        if "ruff" in cfg or (root / "ruff.toml").exists() or (root / ".ruff.toml").exists():
            lint.append("ruff check .")
        if "mypy" in cfg or (root / "mypy.ini").exists():
            lint.append(f"{py} -m mypy .")
        put("lint", " && ".join(lint), "синтаксис .py" + (", ruff" if "ruff check" in lint[-1] or len(lint) > 2 else "") + (", mypy" if "mypy" in lint[-1] else ""))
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
    return {"languages": langs, "steps": steps, "why": why}


def related_tests(root: Path, info: dict, changed: list, index=None) -> str | None:
    """A narrower test command for the changed files, or None to run the full suite."""
    changed = [c for c in changed if c]
    if not changed or "test" not in info["steps"]:
        return None
    cmd = info["steps"]["test"]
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

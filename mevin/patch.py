"""Patch Engine: one unified diff over several files, applied all-or-nothing.

Every hunk must match the file as the model last saw it (its context and removed lines); a file changed since then
is a conflict and nothing is written. After writing, each changed file is syntax-checked; one bad file rolls the
whole patch back."""
import difflib
import json
import os
import re
import tempfile
from pathlib import Path

from . import code
from .store import safe_rel

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


FUZZ = 30  # how far a hunk may sit from its @@ line, after the shift of earlier hunks


class PatchError(ValueError):
    pass


def _name(s: str) -> str | None:
    s = s.split("\t")[0].strip()
    if s == "/dev/null":
        return None
    if s[:2] in ("a/", "b/"):
        s = s[2:]
    return safe_rel(s)


def parse(diff: str) -> list:
    """[{old, new, hunks: [(start, [(op, text)])]}] from a unified diff (git diff headers are fine)."""
    files, cur, hunk = [], None, None
    lines = diff.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            cur = {"old": _name(ln[4:]), "new": _name(lines[i + 1][4:]), "hunks": []}
            files.append(cur)
            hunk = None
            i += 2
            continue
        m = HUNK.match(ln)
        if m:
            if cur is None:
                raise PatchError("Нет заголовков --- a/файл и +++ b/файл перед @@")
            hunk = (int(m.group(1)), [])
            cur["hunks"].append(hunk)
            cur.setdefault("counts", []).append((int(m.group(2) or 1), int(m.group(4) or 1)))
        elif hunk is not None and ln[:1] in (" ", "-", "+"):
            hunk[1].append((ln[0], ln[1:]))
        elif hunk is not None and ln == "":
            hunk[1].append(("~", ""))  # an empty context line whose leading space may have been lost
        elif ln.startswith("\\"):
            pass  # "\ No newline at end of file"
        i += 1
    for f in files:
        for k, (start, body) in enumerate(f["hunks"]):
            while body and body[-1][0] == "~":
                body.pop()  # blank lines after a hunk separate files, they are not context
            f["hunks"][k] = (start, [(" " if op == "~" else op, t) for op, t in body])
            want_old, want_new = f["counts"][k]
            got_old, got_new = sum(op != "+" for op, _ in f["hunks"][k][1]), sum(op != "-" for op, _ in f["hunks"][k][1])
            if got_old < want_old or got_new < want_new:
                raise PatchError(f"{f['new'] or f['old']}: блок {k + 1} (@@ -{start}) обрезан — в заголовке {want_old}/{want_new} строк, "
                                 f"в теле {got_old}/{got_new}. Пришли патч целиком.")
    if not files:
        raise PatchError("Не нашёл ни одного файла в патче: нужен unified diff с --- a/путь, +++ b/путь и блоками @@")
    return files


def _find(lines: list, block: list, hint: int) -> int:
    """Index where block starts, nearest to hint; -1 if it is not there."""
    if not block:
        return min(max(hint, 0), len(lines))
    hits = [j for j in range(len(lines) - len(block) + 1) if lines[j:j + len(block)] == block]
    if not hits:
        strip = [x.rstrip() for x in block]
        hits = [j for j in range(len(lines) - len(block) + 1) if [x.rstrip() for x in lines[j:j + len(block)]] == strip]
    near = [j for j in hits if abs(j - hint) <= FUZZ]
    if hits and not near:
        raise PatchError(f"такой блок есть только в строке {hits[0] + 1}, а патч указывает на {hint + 1}: место изменилось или номер @@ неверный. "
                         "Перечитай файл и пересобери патч")
    return min(near, key=lambda j: abs(j - hint)) if near else -1


def apply_hunks(text: str, hunks: list, path: str) -> str:
    lines = text.split("\n")
    shift = 0
    for n, (start, body) in enumerate(hunks, 1):
        old = [t for op, t in body if op != "+"]
        new = [t for op, t in body if op != "-"]
        try:
            j = _find(lines, old, start - 1 + shift)
        except PatchError as e:
            raise PatchError(f"{path}: блок {n} (@@ -{start}): {e}.") from None
        if j < 0:
            first = next((t for op, t in body if op != "+" and t.strip()), "")
            near = [k + 1 for k, x in enumerate(lines) if first and x.strip() == first.strip()][:3]
            raise PatchError(f"{path}: блок {n} (@@ -{start}) не совпадает с файлом — файл изменился с момента чтения "
                             f"или в патче не те строки контекста." + (f" Первая строка блока есть в строках {near}." if near else "")
                             + " Перечитай нужное место (fs_read/code_def) и пересобери патч.")
        lines[j:j + len(old)] = new
        shift = j - (start - 1) + len(new) - len(old)
    return "\n".join(lines)


def syntax_error(f: Path, text: str) -> str:
    suf = f.suffix.lower()
    if suf == ".py":
        try:
            compile(text, str(f), "exec")
        except SyntaxError as e:
            return f"строка {e.lineno}: {e.msg}"
        return ""
    if suf == ".json":
        try:
            json.loads(text)
        except ValueError as e:
            return str(e)
        return ""
    lang = code.lang_of(f)
    p = code.ts_parser(lang) if lang and lang != "python" else None
    if p is None:
        return ""
    root = p.parse(text.encode()).root_node
    if not root.has_error:
        return ""
    bad = [root]
    while bad:
        nd = bad.pop(0)
        if nd.type == "ERROR" or nd.is_missing:
            return f"строка {nd.start_point[0] + 1}: синтаксическая ошибка ({lang})"
        bad += [c for c in nd.children if c.has_error or c.is_missing]
    return f"синтаксическая ошибка ({lang})"


def plan(base: Path, diff: str) -> list:
    """[(path, original text or None, new text or None)] — computed in memory, nothing written."""
    out, seen = [], set()
    for fp in parse(diff):
        rel = fp["new"] or fp["old"]
        if not rel:
            raise PatchError("Файл без имени в патче")
        if rel in seen:
            raise PatchError(f"{rel} встречается в патче дважды — объедини блоки")
        seen.add(rel)
        f = base / rel
        for x in {rel, fp["old"] or rel}:
            if not (base / x).resolve().is_relative_to(base.resolve()):
                raise PatchError(f"{x} ведёт за пределы проекта (символическая ссылка)")
        if fp["old"] is None:
            if f.exists():
                raise PatchError(f"{rel} уже существует, а патч создаёт его заново (--- /dev/null)")
            out.append((rel, None, "\n".join(t for op, t in (x for _, b in fp["hunks"] for x in b) if op != "-") + "\n"))
            continue
        src = base / fp["old"]
        if not src.is_file():
            raise PatchError(f"Нет файла {fp['old']}")
        text = src.read_text("utf-8", errors="replace")
        if fp["new"] is None:
            if fp["hunks"] and apply_hunks(text, fp["hunks"], rel).strip():
                raise PatchError(f"{rel}: патч удаляет файл, но его содержимое не совпадает с текущим — файл изменился. Перечитай его.")
            out.append((fp["old"], text, None))
            continue
        new = apply_hunks(text, fp["hunks"], rel)
        if fp["old"] != fp["new"]:
            out.append((fp["old"], text, None))
            seen.add(fp["old"])
            if f.exists():
                raise PatchError(f"{rel} уже существует")
            out.append((rel, None, new))
        else:
            out.append((rel, text, new))
    return out


def _put(f: Path, text: str | None):
    if text is None:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=f".{f.name}.", suffix=".mevin")  # O_EXCL: a planted link cannot redirect it
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(text)
        if f.exists() and not f.is_symlink():
            os.chmod(tmp, f.stat().st_mode & 0o7777)
        os.replace(tmp, f)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def apply(base: Path, diff: str, check: bool = True) -> dict:
    """Applies the whole diff or nothing. {files: [(path, +, -)], errors: {path: msg}} — errors mean it was rolled back."""
    changes = plan(base, diff)
    done = []
    try:
        for rel, old, new in changes:
            _put(base / rel, new)
            done.append((rel, old))
    except OSError as e:
        for rel, old in reversed(done):
            _put(base / rel, old)
        raise PatchError(f"Запись не удалась ({e}), всё откатил") from None
    errors = {rel: e for rel, _, new in changes if check and new is not None and (e := syntax_error(base / rel, new))}
    if errors:
        for rel, old in reversed(done):
            _put(base / rel, old)
    stats = []
    for rel, old, new in changes:
        a, b = (old or "").split("\n") if old is not None else [], (new or "").split("\n") if new is not None else []
        d = list(difflib.unified_diff(a, b, lineterm="", n=0))
        stats.append((rel, sum(1 for x in d if x[:1] == "+" and not x.startswith("+++")), sum(1 for x in d if x[:1] == "-" and not x.startswith("---")),
                      "создан" if old is None else "удалён" if new is None else "изменён"))
    return {"files": stats, "errors": errors}

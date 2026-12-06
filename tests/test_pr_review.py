from mevin.devin_tools import annotate_patch, fit_comments

PATCH = "@@ -1,3 +1,4 @@\n a\n-b\n+B\n+C\n c\n\\ No newline at end of file\n@@ -10,2 +11,2 @@\n x\n+y"


def test_annotate_and_fit():
    text, ok = annotate_patch(PATCH)
    assert ok == {1, 2, 3, 4, 11, 12}
    assert "   2 +B" in text and "     -b" in text
    inline, rest = fit_comments([
        {"path": "f.py", "line": 3, "body": "bug"},
        {"path": "/f.py", "line": 8, "body": "far"},
        {"path": "g.py", "line": 1, "body": "other"},
        {"path": "f.py", "line": 2, "body": ""},
    ], {"f.py": ok})
    assert inline[0] == {"path": "f.py", "line": 3, "side": "RIGHT", "body": "bug"}
    assert inline[1]["line"] == 11 and inline[1]["body"].startswith("(строка 8)")
    assert rest == ["- `g.py:1` other"]

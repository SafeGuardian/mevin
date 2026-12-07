from mevin.smart import apply_mode

S = {"maxSteps": 30, "contextChars": 60000, "plannerModel": "big", "ultraModel": "u"}


def test_modes():
    eco = apply_mode(S, {"mode": "lite"})
    assert eco["maxSteps"] == 15 and eco["contextChars"] == 30000 and not eco["critic"] and not eco["plannerModel"] and not eco["lessons"]
    assert apply_mode(S, {})["contextChars"] == 60000
    mx = apply_mode({**S, "defaultMode": "ultra"}, {})
    assert mx["maxSteps"] == 60 and mx["contextChars"] == 90000 and mx["model"] == "u" and mx["reasoningEffort"] == "high"
    assert apply_mode({**S, "defaultMode": "ultra"}, {"mode": "lite"})["maxSteps"] == 15

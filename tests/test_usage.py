from mevin.agent import add_chat_usage
from mevin.llm import token_usage
from mevin.store import Store


def test_usage(tmp_path):
    out = {"content": "abcd" * 10, "reasoning": "", "tool_calls": []}
    assert token_usage({"prompt_tokens": 120, "completion_tokens": 7}, [], out) == {"in": 120, "out": 7}
    est = token_usage(None, [{"role": "user", "content": "x" * 400}], out)
    assert est == {"in": 100, "out": 10, "est": True}
    st = Store(tmp_path)
    st.add_usage("m1", {"in": 10, "out": 2})
    st.add_usage("m1", est)
    day = next(iter(st.usage().values()))
    assert day["m1"] == {"in": 110, "out": 12, "calls": 2, "est": 1}
    c = {}
    add_chat_usage(c, {"in": 5, "out": 1}); add_chat_usage(c, {"in": 5, "out": 1})
    assert c["usage"] == {"in": 10, "out": 2, "calls": 2}

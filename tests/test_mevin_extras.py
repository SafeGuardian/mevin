from mevin import llm, smart


def test_modes_and_effort():
    s = {"maxSteps": 30, "model": "a", "ultraModel": "p|big", "plannerModel": "pl"}
    lite = smart.apply_mode(s, {"mode": "lite"})
    assert lite["maxSteps"] == 15 and lite["critic"] is False and lite["plannerModel"] == ""
    ultra = smart.apply_mode(s, {"mode": "ultra"})
    assert ultra["maxSteps"] == 60 and ultra["model"] == "p|big" and ultra["reasoningEffort"] == "high"
    assert smart.apply_mode(s, {"mode": "ultra", "model": "x"})["model"] == "a"  # chat model wins
    assert smart.apply_mode(s, {"effort": "off"})["reasoningEffort"] == "off"


def test_macros():
    s = {"macros": [{"name": "review", "text": "Проверь PR {args}"}, {"name": "/tests", "text": "Запусти тесты"}]}
    assert smart.expand_macro(s, "/review 12") == "Проверь PR 12"
    assert smart.expand_macro(s, "/tests быстро") == "Запусти тесты\n\nбыстро"
    assert smart.expand_macro(s, "/compress") == "/compress"
    assert smart.expand_macro(s, "привет") == "привет"


def test_skill_hints():
    skills = [{"dir": "pdf", "name": "pdf", "description": "Работа с PDF документами: извлечение текста", "enabled": True},
              {"dir": "xlsx", "name": "xlsx", "description": "Excel таблицы", "enabled": True}]
    h = smart.skill_hints(skills, [{"role": "user", "content": "Извлеки текст из PDF документа"}])
    assert "pdf" in h and "xlsx" not in h
    assert smart.skill_hints(skills, [{"role": "user", "content": "привет"}]) == ""


def test_model_caps():
    assert set(llm.guess_caps("p|openai/gpt-5.1")) >= {"tools", "thinking", "vision"}
    assert llm.guess_caps("perplexity/sonar-pro") == ["search"]
    i = llm.model_info("p|openai/gpt-5.1", "openai/gpt-5.1", {"max_input_tokens": 272000}, None, None)
    assert i["src"] == "guess" and i["ctx"] == 272000
    assert llm.model_info("m", "m", {}, {"caps": ["tools"], "ctx": 8192}, None) == {"caps": ["tools"], "src": "server", "ctx": 8192}
    assert llm.model_info("m", "m", {}, None, ["vision"])["src"] == "manual"

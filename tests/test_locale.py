from bmahs.agent.locale import normalize_ui_language, set_ui_language, ui_language, user_language_rule


def test_ui_language_normalizes_english_codes() -> None:
    assert normalize_ui_language("en") == "en"
    assert normalize_ui_language("en-US") == "en"
    assert normalize_ui_language("zh-CN") == "zh"
    assert normalize_ui_language("") == "zh"


def test_user_language_rule_follows_setting() -> None:
    set_ui_language("en")
    assert ui_language() == "en"
    assert "Answer the user in English" in user_language_rule()
    set_ui_language("zh")
    assert "简体中文" in user_language_rule()

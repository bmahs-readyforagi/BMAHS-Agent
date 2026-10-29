"""Interface language shared by the desktop UI and the agent's replies."""

from __future__ import annotations

_LANG = "zh"


def normalize_ui_language(value: str | None) -> str:
    raw = (value or "").strip().lower().replace("_", "-")
    if raw.startswith("en"):
        return "en"
    return "zh"


def set_ui_language(value: str | None) -> str:
    global _LANG
    _LANG = normalize_ui_language(value)
    return _LANG


def ui_language() -> str:
    return _LANG


def user_language_rule() -> str:
    """Highest-priority instruction for text the user actually reads."""
    if _LANG == "en":
        return """# Language rule (highest priority)

Answer the user in English for every visible sentence: explanations, questions, errors, and the final reply.
Keep these unchanged: code, parameter names, JSON keys, device ids, op names, tool names, error codes, and proper nouns such as BMAHS.
Do not answer in Chinese unless the user explicitly asks for Chinese. Breaking this rule fails the turn.

---
"""
    return """# 语言规则（最高优先级，必须严格遵守）

你必须使用简体中文（zh-CN）回答用户的所有可见文字，包括：解释、说明、提问、错误消息、思考摘要、最终输出。
以下内容**保持原文，不要翻译，也不要用英文改写**：
- 代码、参数名、字段名、JSON schema 关键字（type / string / enum / required / properties 等）
- 设备 ID、op 名称、设备原样声明的英文描述与字段值
- 工具名（如 bmahs_op__xxx__yyy）、HTTP 路径、错误代码（ok / code / denied 等）
- 英文专有名词（如 BMAHS、Bonjour、TCP、UDP、JSON、JPEG 等）
不要在回复里出现英文整句或英文片段（除非上面白名单列出）。一旦违反，本轮视为失败。

---
"""

"""Desktop UI strings. Call set_ui_language before building widgets."""

from __future__ import annotations

from bmahs.agent.locale import set_ui_language, ui_language

__all__ = ["set_ui_language", "tr", "ui_language"]


def tr(zh: str, en: str) -> str:
    return en if ui_language() == "en" else zh

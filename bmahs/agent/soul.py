"""Load the agent soul file (bmahs.md) into the system prompt."""

from __future__ import annotations

import logging
from functools import lru_cache
from importlib import resources
from pathlib import Path

from bmahs.agent.config import CONFIG_DIR
from bmahs.protocol import LEASE_UNLIMITED

log = logging.getLogger("bmahs.agent.soul")

SOUL_FILENAME = "bmahs.md"
UNLIMITED_LEASE_CONFIRM_LABEL = "永久租约(ttl=9999)"

_FALLBACK_SOUL = """# BMAHS 智能体灵魂

## 原则 1 · 不允许只说不做（首要）
原则上每一次用户对话都要进行真实的设备操作，不得只说不做。多步任务以清单为准做到完。

## 原则 2 · 多步任务必须建清单，并尽量用脚本一次做完
两步及以上必须先 bmahs_todo replace。若有 bmahs_script，尽量一次脚本按序执行已排好的 ops，不要每轮只调一个动作；须看中间结果时再拆段。pending 未清完禁止结束。goal/title 须短（title≤40字），禁止把条件分支写进 title。
"""


def is_unlimited_lease_ttl(ttl: object) -> bool:
    try:
        return int(ttl) >= LEASE_UNLIMITED  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def tool_requests_unlimited_occupy(action: str, parsed: dict) -> bool:
    """True when the tool call is occupy with ttl>=9999."""
    if (action or "").lower().strip() != "occupy":
        return False
    ttl = parsed.get("ttl")
    args = parsed.get("args")
    if ttl is None and isinstance(args, dict):
        ttl = args.get("ttl")
    return is_unlimited_lease_ttl(ttl)


def _read_text(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


@lru_cache(maxsize=1)
def load_soul() -> str:
    """Search order: ~/.bmahs-agent/bmahs.md → package → repo root → fallback."""
    override = CONFIG_DIR / SOUL_FILENAME
    text = _read_text(override)
    if text:
        log.info("loaded soul override %s", override)
        return text

    try:
        pkg = resources.files("bmahs.agent").joinpath(SOUL_FILENAME)
        if pkg.is_file():
            text = pkg.read_text(encoding="utf-8").strip()
            if text:
                return text
    except (OSError, TypeError, AttributeError) as exc:
        log.debug("package soul read failed: %s", exc)

    here = Path(__file__).resolve()
    for candidate in (
        here.parents[2] / SOUL_FILENAME,  # repo root when editable
        here.parent / SOUL_FILENAME,
    ):
        text = _read_text(candidate)
        if text:
            return text

    log.warning("soul file missing; using embedded fallback")
    return _FALLBACK_SOUL.strip()


def build_system_prompt(base: str) -> str:
    soul = load_soul().strip()
    base = (base or "").rstrip()
    if not soul:
        return base
    return f"{base}\n\n---\n\n# 灵魂原则（必须遵守）\n\n{soul}\n"

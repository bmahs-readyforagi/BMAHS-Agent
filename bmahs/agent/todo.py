"""In-process task board so multi-step device work can finish (P1)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

STATUSES = frozenset({"pending", "done", "blocked"})
OPEN_STATUSES = frozenset({"pending", "running"})

# Keep todo text short so tool args / system prompt stay within context.
MAX_GOAL_CHARS = 160
MAX_TITLE_CHARS = 40
MAX_NOTE_CHARS = 120
MAX_STEPS = 12
# Stop accumulating runaway tool-call argument streams.
MAX_TODO_ARGS_CHARS = 1200

TODO_JSON_TRUNCATED_ERROR = (
    "bmahs_todo 参数不是合法 JSON（常见于 title 过长被截断）。"
    "请用简短步骤重新 replace：每步 title ≤40 字，禁止在 title 里写条件分支或重复「若…则…」。"
)


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    # Strip conditional / loop junk early (common model failure mode).
    if "若" in value and ("则" in value or "若需" in value or "若无" in value):
        idx = value.find("若")
        if idx > 4:
            value = value[:idx].rstrip("，,。.;；、 ")
    if len(value) <= limit:
        return value
    cut = value.find("。")
    if 0 < cut < limit:
        return value[: cut + 1]
    return value[: max(0, limit - 1)].rstrip() + "…"


def _read_json_string_prefix(raw: str, start: int, *, cap: int = 500) -> str:
    """Read a JSON string value from start; tolerate truncation (no closing quote)."""
    out: list[str] = []
    i = start
    while i < len(raw) and len(out) < cap:
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            out.append(raw[i + 1])
            i += 2
            continue
        if ch == '"':
            break
        out.append(ch)
        i += 1
    return "".join(out)


def salvage_todo_args(raw: str) -> dict[str, Any] | None:
    """Rebuild a minimal valid bmahs_todo payload from truncated / runaway JSON."""
    text = (raw or "").strip()
    if not text:
        return None
    action_m = re.search(r'"action"\s*:\s*"(\w+)"', text)
    if not action_m:
        return None
    action = action_m.group(1).strip().lower()
    if action == "clear":
        return {"action": "clear", "_salvaged": True}

    goal = ""
    goal_m = re.search(r'"goal"\s*:\s*"', text)
    if goal_m:
        goal = _clip(_read_json_string_prefix(text, goal_m.end()), MAX_GOAL_CHARS)

    if action == "update":
        out: dict[str, Any] = {"action": "update", "_salvaged": True}
        if goal:
            out["goal"] = goal
        return out

    if action != "replace":
        return None

    sid = "1"
    id_m = re.search(r'"id"\s*:\s*"([^"]*)"', text)
    if id_m and id_m.group(1).strip():
        sid = id_m.group(1).strip()[:32]

    title = ""
    title_m = re.search(r'"title"\s*:\s*"', text)
    if title_m:
        title = _clip(_read_json_string_prefix(text, title_m.end()), MAX_TITLE_CHARS)
    if not title:
        title = _clip(goal, MAX_TITLE_CHARS) or "执行目标"

    return {
        "action": "replace",
        "goal": goal or title,
        "steps": [{"id": sid, "title": title, "status": "pending"}],
        "_salvaged": True,
    }


def _norm_status(raw: Any) -> str:
    text = str(raw or "pending").strip().lower()
    if text in {"todo", "open"}:
        return "pending"
    if text in {"complete", "completed", "ok"}:
        return "done"
    if text in {"fail", "failed", "error"}:
        return "blocked"
    if text == "running":
        return "running"
    return text if text in STATUSES | {"running"} else "pending"


@dataclass
class TodoStep:
    id: str
    title: str
    status: str = "pending"
    note: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "status": self.status, "note": self.note}


@dataclass
class TaskBoard:
    goal: str = ""
    steps: list[TodoStep] = field(default_factory=list)

    def clear(self) -> None:
        self.goal = ""
        self.steps = []

    def has_open_steps(self) -> bool:
        return any(step.status in OPEN_STATUSES for step in self.steps)

    def next_step(self) -> TodoStep | None:
        for step in self.steps:
            if step.status in OPEN_STATUSES:
                return step
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "steps": [step.as_dict() for step in self.steps],
            "open": self.has_open_steps(),
        }

    def prompt_block(self) -> str:
        if not self.steps:
            return (
                "【任务清单】当前无进行中的多步任务。"
                "若用户目标需要两步及以上设备操作，必须先调用 bmahs_todo（action=replace）列出步骤，再执行。"
            )
        lines = [f"【任务清单】goal={self.goal or '（未写）'}"]
        for step in self.steps:
            mark = {
                "pending": "[ ]",
                "running": "[~]",
                "done": "[x]",
                "blocked": "[!]",
            }.get(step.status, "[ ]")
            extra = f" — {step.note}" if step.note else ""
            lines.append(f"  {mark} {step.id}: {step.title} ({step.status}){extra}")
        nxt = self.next_step()
        if nxt is not None:
            lines.append(
                f"【下一步】必须立刻调用工具推进：{nxt.id} {nxt.title}。禁止在清单未完成时只做文字总结。"
            )
        elif any(step.status == "blocked" for step in self.steps):
            lines.append("【任务阻塞】向用户说明 blocked 原因，不要假装成功。")
        else:
            lines.append("【任务完成】清单步骤均已 done。")
        return "\n".join(lines)

    def continue_prompt(self) -> str:
        nxt = self.next_step()
        nxt_s = f"{nxt.id} {nxt.title}" if nxt is not None else "（检查 blocked 步骤）"
        return (
            "系统续跑：任务清单尚未完成，禁止只做文字总结。"
            f"请立即调用工具执行下一步：{nxt_s}。"
            "完成后用 bmahs_todo action=update 将该步标为 done；无法继续则标 blocked 并说明原因。"
            "若下一步的设备操作已经能排成步骤，用一次 bmahs_script 执行，任何设备都可以，不要一轮只调一个动作。"
        )

    def apply(self, args: dict[str, Any]) -> dict[str, Any]:
        salvaged = bool(args.pop("_salvaged", False))
        action = str(args.get("action") or "").strip().lower()
        if action == "clear":
            self.clear()
            out = {"ok": True, "action": "clear", **self.as_dict()}
            if salvaged:
                out["note"] = "已自动修复过长参数"
            return out
        if action == "replace":
            result = self._replace(args)
            if salvaged and result.get("ok"):
                result["note"] = "已自动缩短过长 title；请勿再写若则分支，后续用短 title 的 update"
            return result
        if action == "update":
            result = self._update(args)
            if salvaged and result.get("ok"):
                result["note"] = "已自动修复过长参数"
            return result
        return {
            "ok": False,
            "error": "action 须为 replace、update 或 clear",
        }

    def _parse_steps(self, raw: Any) -> list[TodoStep] | str:
        if not isinstance(raw, list) or not raw:
            return "steps 必须是非空数组"
        if len(raw) > MAX_STEPS:
            return f"steps 最多 {MAX_STEPS} 步，请拆成更短的步骤"
        steps: list[TodoStep] = []
        seen: set[str] = set()
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                return f"steps[{index}] 须为对象"
            sid = str(item.get("id") or f"s{index + 1}").strip() or f"s{index + 1}"
            if sid in seen:
                sid = f"{sid}_{index + 1}"
            seen.add(sid)
            title = _clip(item.get("title") or item.get("name") or sid, MAX_TITLE_CHARS)
            steps.append(
                TodoStep(
                    id=sid,
                    title=title or sid,
                    status=_norm_status(item.get("status")),
                    note=_clip(item.get("note") or "", MAX_NOTE_CHARS),
                )
            )
        return steps

    def _replace(self, args: dict[str, Any]) -> dict[str, Any]:
        parsed = self._parse_steps(args.get("steps"))
        if isinstance(parsed, str):
            return {"ok": False, "error": parsed}
        self.goal = _clip(args.get("goal") or "", MAX_GOAL_CHARS)
        self.steps = parsed
        return {"ok": True, "action": "replace", **self.as_dict()}

    def _update(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("goal"):
            self.goal = _clip(args.get("goal") or "", MAX_GOAL_CHARS)
        raw = args.get("steps")
        if raw is None:
            return {"ok": True, "action": "update", **self.as_dict()}
        if not isinstance(raw, list):
            return {"ok": False, "error": "steps 须为数组"}
        by_id = {step.id: step for step in self.steps}
        for item in raw:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "").strip()
            if not sid:
                continue
            existing = by_id.get(sid)
            if existing is None:
                title = _clip(item.get("title") or sid, MAX_TITLE_CHARS) or sid
                step = TodoStep(
                    id=sid,
                    title=title,
                    status=_norm_status(item.get("status")),
                    note=_clip(item.get("note") or "", MAX_NOTE_CHARS),
                )
                self.steps.append(step)
                by_id[sid] = step
                continue
            if item.get("title"):
                existing.title = _clip(item.get("title") or existing.title, MAX_TITLE_CHARS) or existing.title
            if "status" in item:
                existing.status = _norm_status(item.get("status"))
            if "note" in item:
                existing.note = _clip(item.get("note") or "", MAX_NOTE_CHARS)
        return {"ok": True, "action": "update", **self.as_dict()}

"""Run a planned device script through the agent control path.

Steps may target any discovered device and any declared op. Each step is
one control call, the same path as ``bmahs_call``. A planned sequence runs
in one submission; ``repeat`` only replays that sequence.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

# A planned sequence of different devices, or one sequence repeated.
MAX_REPEAT = 2000
MAX_STEPS = 32
MAX_CALLS = 2000

CallFn = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]


def normalize_script(args: dict[str, Any]) -> dict[str, Any] | str:
    """Return a runnable spec, or an error string."""
    if not isinstance(args, dict):
        return "脚本参数必须是对象"
    try:
        repeat = int(args.get("repeat") if args.get("repeat") is not None else 1)
    except (TypeError, ValueError):
        return "repeat 必须是整数"
    if repeat < 1 or repeat > MAX_REPEAT:
        return f"repeat 须在 1 到 {MAX_REPEAT} 之间"
    raw_steps = args.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        return "steps 必须是非空数组"
    if len(raw_steps) > MAX_STEPS:
        return f"steps 最多 {MAX_STEPS} 步"
    steps: list[dict[str, Any]] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            return "每一步必须是对象，含 device_id 与 action"
        device_id = str(item.get("device_id") or "").strip()
        action = str(item.get("action") or "").strip().lower()
        if not device_id or not action:
            return "每一步都要有 device_id 和 action"
        step_args = item.get("args") if isinstance(item.get("args"), dict) else {}
        extra = {
            key: value
            for key, value in item.items()
            if key not in {"device_id", "action", "args"}
        }
        steps.append({"device_id": device_id, "action": action, "args": {**extra, **step_args}})
    total = repeat * len(steps)
    if total > MAX_CALLS:
        return f"一次脚本最多 {MAX_CALLS} 次控制调用，当前是 {total} 次"
    return {"repeat": repeat, "steps": steps}


def _brief(reply: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(reply, dict):
        return None
    keep = ("ok", "action", "code", "error", "state", "lamp_on", "power", "level", "holder")
    brief = {key: reply[key] for key in keep if key in reply}
    return brief or {"ok": reply.get("ok")}


async def run_script(args: dict[str, Any], call: CallFn) -> dict[str, Any]:
    """Execute steps by calling ``call`` once per control action."""
    spec = normalize_script(args)
    if isinstance(spec, str):
        return {"ok": False, "error": spec, "calls": 0}
    repeat = int(spec["repeat"])
    steps: list[dict[str, Any]] = spec["steps"]
    done = 0
    last: dict[str, Any] | None = None
    for _ in range(repeat):
        for step in steps:
            last = await call(step["device_id"], step["action"], dict(step["args"]))
            done += 1
            if not isinstance(last, dict) or last.get("ok") is False:
                error = ""
                if isinstance(last, dict):
                    error = str(last.get("error") or last.get("code") or "控制失败")
                else:
                    error = "控制没有返回结果"
                return {
                    "ok": False,
                    "calls": done,
                    "repeat": repeat,
                    "failed_at": done,
                    "error": error,
                    "last": _brief(last if isinstance(last, dict) else None),
                }
    return {
        "ok": True,
        "calls": done,
        "repeat": repeat,
        "steps": len(steps),
        "last": _brief(last),
    }

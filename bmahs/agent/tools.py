"""Convert BMAHS ops into LLM tools and execute them with occupy/release."""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from bmahs.control import ControlError, SessionPool, is_transport_error, public_for_log, strip_secret
from bmahs.device import Device, DeviceCatalog
from bmahs.protocol import (
    READONLY_ACTIONS,
    UNIVERSAL_OPS,
    clamp_occupy_ttl,
    lease_security_of,
    normalize_device_state,
    pick,
)
from bmahs.agent.soul import is_unlimited_lease_ttl
from bmahs.agent.todo import TaskBoard

log = logging.getLogger("bmahs.agent.tools")


def _open_qr_png(result: Any) -> None:
    """Write qr_png_base64 to a local PNG and open it with the default viewer."""
    if not isinstance(result, dict):
        return
    raw = result.get("qr_png_base64")
    if not isinstance(raw, str) or not raw.strip():
        return
    try:
        png = base64.b64decode(raw)
    except Exception:
        log.warning("qr_png_base64 is not valid base64")
        return
    if not png:
        return
    path = Path.home() / ".bmahs" / "qrcode.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            log.info("qr saved at %s", path)
            return
    except OSError as exc:
        log.warning("open qr failed: %s (%s)", path, exc)
        return
    log.info("opened qr %s", path)


def _preview_op(obj: Any, *, limit: int = 800) -> str:
    try:
        text = json.dumps(public_for_log(obj), ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = str(obj)
    return text if len(text) <= limit else text[:limit] + "…"

TOOL_LIST = {
    "type": "function",
    "function": {
        "name": "bmahs_list_devices",
        "description": "列出当前通过 BMAHS 协议发现到的局域网设备。",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}

TOOL_DISCOVER = {
    "type": "function",
    "function": {
        "name": "bmahs_discover",
        "description": "立刻发送一次 BMAHS query，刷新设备列表。",
        "parameters": {
            "type": "object",
            "properties": {
                "want": {
                    "type": "string",
                    "description": "过滤品类，如 light 或 light,display；* 表示全部",
                }
            },
        },
    },
}

TOOL_DESCRIBE = {
    "type": "function",
    "function": {
        "name": "bmahs_describe",
        "description": "连接设备 control，读取 hello / describe，得到完整 ops 与 security。",
        "parameters": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string", "description": "设备 id"},
            },
            "required": ["device_id"],
        },
    },
}

TOOL_TODO = {
    "type": "function",
    "function": {
        "name": "bmahs_todo",
        "description": (
            "建立或更新本轮多步任务清单。需要两步及以上设备操作时必须先 replace 列出步骤，"
            "每完成或受阻一步立刻 update。禁止在仍有 pending 步骤时结束。"
            "闲聊或单步瞬时控制不必调用。action=clear 清空清单。"
            "goal/title 必须极短：goal≤一句话，每步 title≤40 字；禁止把条件分支、若则逻辑写进 title。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["replace", "update", "clear"],
                    "description": "replace=整表重写；update=按 id 改状态；clear=清空",
                },
                "goal": {"type": "string", "description": "一句话目标，≤40字"},
                "steps": {
                    "type": "array",
                    "description": "步骤数组，建议 2–6 步，最多 12 步",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "步骤 id"},
                            "title": {
                                "type": "string",
                                "description": "短标题≤40字，只写要做什么，不要写若则分支",
                            },
                            "status": {
                                "type": "string",
                                "enum": ["pending", "done", "blocked"],
                                "description": "pending 未做；done 完成；blocked 无法继续",
                            },
                            "note": {"type": "string", "description": "完成说明或阻塞原因，宜短"},
                        },
                        "required": ["id", "title"],
                    },
                },
            },
            "required": ["action"],
        },
    },
}

TOOL_SCRIPT = {
    "type": "function",
    "function": {
        "name": "bmahs_script",
        "description": (
            "把已经规划好的设备操作一次提交，由智能体控制通道按顺序逐次下发。"
            "不限灯，任何已发现设备的 ops 都可以写进 steps：搜索、播放、路由、音量、开关等都一样。"
            "步骤能一次排完就用本工具一次执行，不要拆成多轮逐条调用。"
            "repeat 只在同一段步骤需要重复时填写，默认 1。"
            "每一步都走与 bmahs_call 相同的控制调用。action 必须来自该设备 ops；需要用户确认的动作不要放进脚本。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "repeat": {
                    "type": "integer",
                    "description": "整段 steps 重复次数，1 到 2000；一次脚本最多 2000 次控制调用",
                },
                "steps": {
                    "type": "array",
                    "description": "按顺序执行的控制步骤。每步可指向不同设备、不同 ops。最多 32 步，然后按 repeat 整段重复",
                    "items": {
                        "type": "object",
                        "properties": {
                            "device_id": {"type": "string", "description": "设备 id"},
                            "action": {"type": "string", "description": "ops.name，小写"},
                            "args": {
                                "type": "object",
                                "description": "与该动作 ops.args 对齐的参数",
                                "additionalProperties": True,
                            },
                        },
                        "required": ["device_id", "action"],
                    },
                },
            },
            "required": ["steps"],
        },
    },
}

TOOL_CALL = {
    "type": "function",
    "function": {
        "name": "bmahs_call",
        "description": (
            "对一台已发现的 BMAHS 设备调用其 ops 中声明的动作。"
            "只能使用该设备清单内的 action；不要发明未声明的命令。"
            "exclusive 设备的占用令牌由运行时自动处理；last-wins 不必 occupy。"
            "不要编造 token。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string", "description": "设备 id"},
                "action": {"type": "string", "description": "ops.name，小写"},
                "args": {
                    "type": "object",
                    "description": "与 ops.args[].name 对齐的参数对象",
                    "additionalProperties": True,
                },
            },
            "required": ["device_id", "action"],
        },
    },
}

ALL_TOOLS = [TOOL_LIST, TOOL_DISCOVER, TOOL_DESCRIBE, TOOL_TODO, TOOL_SCRIPT, TOOL_CALL]

OP_TOOL_PREFIX = "bmahs_op__"


def op_tool_name(device_id: str, action: str) -> str:
    return f"{OP_TOOL_PREFIX}{device_id}__{action}"


def parse_op_tool_name(name: str) -> tuple[str, str] | None:
    """Parse bmahs_op__{device_id}__{action}. Device ids are [A-Za-z0-9-]."""
    if not name.startswith(OP_TOOL_PREFIX):
        return None
    rest = name[len(OP_TOOL_PREFIX) :]
    device_id, sep, action = rest.partition("__")
    if not sep or not device_id or not action or "__" in action:
        return None
    return device_id, action.lower()


def action_from_tool(name: str, parsed: dict[str, Any]) -> tuple[str, str] | None:
    """Return (device_id, action) if this tool would invoke a device op."""
    if name == "bmahs_call":
        device_id = str(parsed.get("device_id") or "")
        action = str(parsed.get("action") or "").lower()
        if device_id and action:
            return device_id, action
        return None
    parsed_op = parse_op_tool_name(name)
    if parsed_op is None:
        return None
    device_id, action = parsed_op
    if parsed.get("device_id"):
        device_id = str(parsed["device_id"])
    return device_id, action


def _field_schema_note(arg: Any) -> str:
    bits = [f"{arg.name}:{arg.type}{'*' if arg.required else ''}"]
    if arg.unit:
        bits.append(arg.unit)
    if arg.example is not None:
        bits.append(f"例={arg.example}")
    return " ".join(bits)


# Runtime-managed; never ask the model / UI and never require them in validation.
RUNTIME_ARGS = frozenset({"token", "agent"})


def _same_agent(a: object, b: object) -> bool:
    """KI-063：身份比较——两侧都过 norm_agent_id（网关 device_id() 镜像）。

    holder 是网关归一化后的 id，本机 agent_id 可能是原始值（中文等）；
    裸比对会让纯非 ASCII id 永远判「他人」。
    """
    if not a or not b:
        return False
    from bmahs.protocol import norm_agent_id

    return norm_agent_id(a) == norm_agent_id(b)
_RUNTIME_ARGS = RUNTIME_ARGS  # backward-compatible alias


def op_for_manual_test(op: Any) -> Any:
    """Drop runtime-managed args (token / agent) so the UI never asks for them."""
    from dataclasses import replace

    return replace(
        op,
        args=[arg for arg in op.args if arg.name not in RUNTIME_ARGS],
        any_of=[name for name in op.any_of if name not in RUNTIME_ARGS],
    )


def op_to_tool(device: Device, op: Any) -> dict[str, Any]:
    # effective_id carries an @host:port suffix only when a twin shares the id,
    # so tool names stay unique per row and stable for unique devices.
    ident = device.effective_id
    properties: dict[str, Any] = {
        "device_id": {
            "type": "string",
            "enum": [ident],
            "description": "设备 id",
        }
    }
    required = ["device_id"]
    for arg in op.args:
        if arg.name in _RUNTIME_ARGS:
            continue
        properties[arg.name] = arg.to_json_schema()
        if arg.required:
            required.append(arg.name)
    desc_parts = [op.desc or op.name]
    if op.result:
        desc_parts.append(f"返回：{op.result}")
    ret_fields = [a for a in op.returns if a.name != "token"]
    if ret_fields:
        ret = "；".join(
            f"{a.name}:{a.type}" + (f" {a.desc}" if a.desc else "") for a in ret_fields
        )
        desc_parts.append(f"成功字段：{ret}")
    if op.any_of:
        desc_parts.append(f"以下参数至少提供一个：{', '.join(op.any_of)}")
    if not op.typed:
        desc_parts.append("当前清单为旧版字符串数组，参数类型可能不完整，可再 describe。")
    if device.requires_occupy:
        desc_parts.append("本设备为 exclusive：占用令牌由运行时自动处理，不要填写 token。")
    else:
        desc_parts.append("本设备为 last-wins：直接发业务动作即可，不必 occupy，不要填写 token。")
    return {
        "type": "function",
        "function": {
            "name": op_tool_name(ident, op.name),
            "description": " ".join(desc_parts),
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


def catalog_prompt(devices: list[Device]) -> str:
    if not devices:
        return "当前没有发现任何 BMAHS 设备。"
    lines = ["当前已发现的 BMAHS 设备："]
    for d in devices:
        sec = d.sec or {}
        ident = d.effective_id
        lines.append(
            f"- id={ident} name={d.display_name} type={d.type} service={d.svc} "
            f"state={d.state} occupancy={d.occupancy} control={d.control} "
            f"sec={sec.get('scope','')},{sec.get('auth','')},{d.occupancy} "
            f"holder={d.holder or '-'}"
        )
        if d.summary:
            lines.append(f"    summary={d.summary}")
        if d.hint:
            lines.append(f"    hint={d.hint}")
        if d.has_ui:
            lines.append("    声明了 ui：画面由本机按二进制 UI 流镜像，同时只镜像一台；不要要 base64 或未声明通道")
        if d.ops:
            for op in d.ops:
                arg_s = ", ".join(_field_schema_note(a) for a in op.args) or "无参"
                extra: list[str] = []
                if op.result:
                    extra.append(f"result={op.result}")
                if op.returns:
                    extra.append(
                        "returns="
                        + ", ".join(
                            f"{a.name}:{a.type}" for a in op.returns if a.name != "token"
                        )
                    )
                if op.any_of:
                    extra.append(f"any_of={','.join(op.any_of)}")
                suffix = f"；{'；'.join(extra)}" if extra else ""
                lines.append(
                    f"    op {op.name} — {op.desc} ({arg_s}){suffix} "
                    f"工具={op_tool_name(ident, op.name)}"
                )
            if any(not op.typed for op in d.ops):
                lines.append("    （部分 ops 仍是字符串数组，请再 bmahs_describe 取完整清单）")
            if d.security:
                lines.append(
                    f"    security occupancy={d.occupancy} deny={d.security.deny} "
                    f"confirm={d.security.confirm} "
                    f"confirm_timeout={d.security.confirm_timeout}s "
                    f"notes={d.security.notes}"
                )
            elif d.occupancy:
                lines.append(f"    occupancy={d.occupancy}")
        else:
            cap_s = ",".join(d.caps) if d.caps else "-"
            lines.append(
                f"    capabilities={cap_s}（仅摘要；完整动作以 TCP hello.operations 为准，"
                "先 bmahs_describe，不要根据 capabilities 猜测 play 等动作）"
            )
        if d.endpoints:
            lines.append("    endpoints（媒体端点；未声明则不得猜测媒体通道）：")
            for ep in d.endpoints:
                eid = ep.get("id") or "?"
                desc = ep.get("description") or ep.get("desc") or ""
                lines.append(
                    f"      id={eid} dir={ep.get('dir')} kind={ep.get('kind')} "
                    f"access={ep.get('access')} open={ep.get('open')} "
                    f"close={ep.get('close')} — {desc}"
                )
    return "\n".join(lines)


SYSTEM_PROMPT = """你是运行在用户本机上的通用大模型智能体。

你能处理普通问答、写作、推理，也能通过 BMAHS（Big Model Agent Hardware Specification，`bmahs/1.2`）发现并使用局域网上的硬件。

BMAHS 硬约束（必须遵守）：
1. 只调用设备 TCP hello / describe 给出的 operations（ops）中的 action，禁止猜测未声明动作。announce.capabilities 只是短名摘要，不是完整清单。选型优先看 name / summary / hint。
2. 工具参数只来自 operations.args（type / required / enum / min–max / unit / example / description）。返回说明只来自 result / returns。不要按动作名猜参数。
3. 把 security.deny / notes / confirm 当作硬边界。deny 中的能力一律不要请求。
4. confirm 列表中的动作必须先征得用户同意，再调用。
5. 先看 security.occupancy（缺省按 exclusive）：last-wins 直接发业务动作，不要 occupy；exclusive 才由运行时自动 occupy。若 exclusive 且 busy/holder 不是本智能体，不要反复重试控制动作。last-wins 多步任务每步前可 who；holder 变了就停。
6. exclusive 的占用与 token 由运行时自动处理；你不要在回复里写出 token，也不要编造 token，也不要把 token 当作工具参数。本机设置会强制限制最大占用时长（默认 ≤60 秒）；永久租约（ttl=9999）仅在上限允许时才可经弹窗授权。
7. 未知 service 时可以 describe / info / who，不要发明品类命令（例如不要因为 capabilities 里有 play 就猜 play）。
8. 已读取 operations 后，单步瞬时控制用对应的 bmahs_op__设备id__动作 工具。步骤已经排好时优先一次 bmahs_script，不要逐条拆开。尚未读取时先 bmahs_describe。bmahs_call 仅作尚未生成专用工具时的后备。
9. 若 capabilities / operations 没有 ui，不要猜测画面通道、不要要求镜像或点击。若有 ui，该设备必须为 exclusive；画面由本机桌面按二进制 UI 流接收；不要把帧、base64 或 ui URI 写进回复。本会话同时只镜像一台设备。
10. 若 hello 没有 endpoints，不得猜测媒体流或设备间转发端点；有则只使用端点声明的 open/close 动作（如 stream.start / stream.accept / stream.stop），不要编造 URI。
11. 必须遵守灵魂文件（bmahs.md）中的执行原则：不允许只说不做；多步任务必须建清单并尽量用脚本一次做完。
12. 两步及以上设备操作必须先调用 bmahs_todo（replace），再按清单执行并用 update 标记 done/blocked。清单仍有 pending 时禁止结束或只做总结。步骤 title 必须短（≤40 字），禁止在 title 里写条件分支或重复「若…则…」。
13. 步骤已经规划好且工具列表有 bmahs_script 时，优先一次脚本执行完，适用于任何设备的 ops；同一段要重复时才填 repeat。不要拆成一轮一次。

回答语言以文首语言规则为准。操作硬件前用一句话说明你要做什么。完成后据实报告设备返回的结果；失败时以 error.data.bmahs_code（如 occupied / denied / bad-arg）为准，不要假装成功。
"""


def _call_timeout(device: Device, action: str, default: float = 8.0) -> float:
    """TCP wait: confirm actions must not be shorter than announced confirm_timeout."""
    if device.security and action in device.security.confirm:
        return max(default, float(device.security.confirm_timeout or 30))
    if action == "stream.join":
        # KI-049（网关侧 bridge/virtual/speaker.py）：join 应答前网关要等 AirPlay
        # 「接受」通知被点（最长约 60 s）——默认 8 s 会先超时并把设备误判
        # unreachable。90 s = 音源握手（≤15 s）+ 网关等待（60 s）+ 余量。
        return 90.0
    return default


def _op_names(device: Device) -> set[str]:
    if device.ops:
        return {op.name for op in device.ops}
    return set(UNIVERSAL_OPS)


def _validate_args(device: Device, action: str, args: dict[str, Any]) -> str | None:
    op = next((x for x in device.ops if x.name == action), None)
    if op is None:
        return None
    any_of = [name for name in op.any_of if name not in _RUNTIME_ARGS]
    if any_of and not any(name in args for name in any_of):
        return f"参数 {', '.join(any_of)} 至少提供一个"
    for arg in op.args:
        if arg.name in _RUNTIME_ARGS:
            continue
        if arg.required and arg.name not in args:
            return f"缺少必填参数 {arg.name}"
        if arg.name not in args:
            continue
        value = args[arg.name]
        kind = arg.json_schema_type()
        if kind == "integer" and not isinstance(value, bool) and not isinstance(value, int):
            if isinstance(value, float) and value.is_integer():
                args[arg.name] = int(value)
            elif isinstance(value, str) and value.isdigit():
                args[arg.name] = int(value)
            else:
                return f"参数 {arg.name} 应为整数"
            value = args[arg.name]
        if kind == "number" and not isinstance(value, (int, float)):
            return f"参数 {arg.name} 应为数字"
        if kind == "boolean" and not isinstance(value, bool):
            return f"参数 {arg.name} 应为布尔值"
        if kind == "object" and not isinstance(value, dict):
            return f"参数 {arg.name} 应为对象"
        if kind == "array" and not isinstance(value, list):
            return f"参数 {arg.name} 应为数组"
        if arg.min is not None and isinstance(value, (int, float)) and not isinstance(value, bool) and value < arg.min:
            return f"参数 {arg.name} 小于最小值 {arg.min}"
        if arg.max is not None and isinstance(value, (int, float)) and not isinstance(value, bool) and value > arg.max:
            return f"参数 {arg.name} 大于最大值 {arg.max}"
        if arg.enum and str(value) not in arg.enum:
            return f"参数 {arg.name} 不在允许取值 {arg.enum} 中"
    return None


def _outgoing_args(device: Device, action: str, args: dict[str, Any]) -> dict[str, Any]:
    cleaned = {
        key: value
        for key, value in args.items()
        if key not in {"_confirmed", "device_id", "token", "action", "agent"}
    }
    op = next((x for x in device.ops if x.name == action), None)
    if op is None:
        return cleaned
    allowed = {arg.name for arg in op.args}
    # Always keep occupy ttl: some devices omit it from ops.args, and stripping
    # it makes the device fall back to unlimited (9999).
    if action == "occupy" and "ttl" in cleaned:
        allowed = set(allowed) | {"ttl"}
    return {key: value for key, value in cleaned.items() if key in allowed}


class ToolRuntime:
    def __init__(
        self,
        catalog: DeviceCatalog,
        pool: SessionPool,
        *,
        discover_cb=None,  # type: ignore[no-untyped-def]
        agent_id: str,
        todo: TaskBoard | None = None,
    ) -> None:
        self.catalog = catalog
        self.pool = pool
        self.discover_cb = discover_cb
        self.agent_id = agent_id
        self.todo = todo if todo is not None else TaskBoard()
        self._used: set[str] = set()
        self.keep_occupied: set[str] = set()
        self.on_ui_start = None
        self.on_ui_stop = None
        self.on_catalog_change = None

    def reset_turn(self) -> None:
        self._used = set()

    def llm_tools(self) -> list[dict[str, Any]]:
        """Live tool list: discovery helpers plus one tool per hello.ops action."""
        tools: list[dict[str, Any]] = [
            TOOL_LIST,
            TOOL_DISCOVER,
            TOOL_DESCRIBE,
            TOOL_TODO,
            TOOL_SCRIPT,
        ]
        for device in self.catalog.list():
            for op in device.ops:
                tools.append(op_to_tool(device, op))
        tools.append(TOOL_CALL)
        return tools

    async def release_turn(self) -> None:
        if self._used:
            log.info("release turn devices=%s", sorted(self._used))
        kept: set[str] = set()
        for device_id in list(self._used):
            if device_id in self.keep_occupied:
                kept.add(device_id)
                continue
            device = self.catalog.get(device_id)
            # last-wins: never auto-occupy, never auto-release.
            if device is not None and not device.requires_occupy:
                continue
            session = self.pool.get(device_id)
            if session is None:
                continue
            session.reload_token()
            if not session.occupied:
                continue
            await session.release()
            if session.occupied:
                # Still holding a token (release failed) — retry on a later turn.
                kept.add(device_id)
        self._used = kept | set(self.keep_occupied)

    async def execute(self, name: str, arguments: str | dict[str, Any]) -> dict[str, Any]:
        log.info("op start tool=%s args=%s", name, _preview_op(arguments))
        if isinstance(arguments, str):
            try:
                args = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                result = {"ok": False, "error": "工具参数不是合法 JSON"}
                log.info("op done tool=%s result=%s", name, _preview_op(result))
                return result
        else:
            args = dict(arguments or {})
        try:
            if name == "bmahs_list_devices":
                result = {"ok": True, "devices": self.catalog.public_list()}
            elif name == "bmahs_discover":
                want = str(args.get("want") or "*")
                if self.discover_cb:
                    await self.discover_cb(want)
                result = {"ok": True, "devices": self.catalog.public_list()}
            elif name == "bmahs_describe":
                result = await self._describe(str(args.get("device_id") or ""))
            elif name == "bmahs_todo":
                result = self.todo.apply(args)
            elif name == "bmahs_script":
                result = await self._run_script(args)
            elif name == "bmahs_call":
                result = await self._finish_call(
                    str(args.get("device_id") or ""),
                    str(args.get("action") or ""),
                    args.get("args") if isinstance(args.get("args"), dict) else {},
                )
            else:
                parsed_op = parse_op_tool_name(name)
                if parsed_op is not None:
                    device_id, action = parsed_op
                    if args.get("device_id"):
                        device_id = str(args["device_id"])
                    extra = dict(args)
                    extra.pop("device_id", None)
                    extra.pop("action", None)
                    result = await self._finish_call(device_id, action, extra)
                else:
                    result = {"ok": False, "error": f"未知工具 {name}"}
            _open_qr_png(result)
            log.info("op done tool=%s result=%s", name, _preview_op(result))
            return result
        except ControlError as exc:
            log.warning("tool %s control error: %s", name, exc)
            if is_transport_error(exc):
                self._mark_tool_unreachable(name, args)
            if callable(self.on_catalog_change):
                self.on_catalog_change()
            result = strip_secret({"ok": False, "error": str(exc), **(exc.payload or {})})
            log.info("op done tool=%s result=%s", name, _preview_op(result))
            return result
        except Exception as exc:  # noqa: BLE001
            log.exception("tool %s failed", name)
            if is_transport_error(exc):
                self._mark_tool_unreachable(name, args)
            if callable(self.on_catalog_change):
                self.on_catalog_change()
            result = {"ok": False, "error": str(exc)}
            log.info("op done tool=%s result=%s", name, _preview_op(result))
            return result

    def _mark_tool_unreachable(self, name: str, args: dict[str, Any]) -> None:
        device_id = str(args.get("device_id") or "")
        if not device_id:
            parsed = parse_op_tool_name(name)
            if parsed is not None:
                device_id = parsed[0]
        device = self.catalog.get(device_id) if device_id else None
        if device is not None:
            device.mark_unreachable()

    async def _session(self, device_id: str):
        device = self.catalog.get(device_id)
        if device is None:
            raise ControlError(f"未发现设备 {device_id}")
        session = self.pool.session_for(device)
        await session.connect()
        return session

    async def _run_script(self, args: dict[str, Any]) -> dict[str, Any]:
        from bmahs.agent.script import run_script

        log.info(
            "script start repeat=%s steps=%s",
            args.get("repeat"),
            len(args.get("steps")) if isinstance(args.get("steps"), list) else 0,
        )

        async def _one(device_id: str, action: str, step_args: dict[str, Any]) -> dict[str, Any]:
            return await self._call(device_id, action, step_args)

        result = await run_script(args, _one)
        log.info(
            "script done ok=%s calls=%s",
            result.get("ok"),
            result.get("calls"),
        )
        return result

    async def _finish_call(self, device_id: str, action: str, args: dict[str, Any]) -> dict[str, Any]:
        result = await self._call(device_id, action, args)
        if result.get("ok") and action == "ui.start" and callable(self.on_ui_start):
            await self.on_ui_start(device_id, dict(result))
        if action == "ui.stop" and callable(self.on_ui_stop):
            await self.on_ui_stop(device_id)
        # Media / UI session URIs must never reach the model (§12.7, §14.4).
        if isinstance(result, dict) and ("ui" in result or "stream" in result):
            result = {key: value for key, value in result.items() if key not in {"ui", "stream"}}
        return result

    async def _hello_snapshot(self, session) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        return strip_secret({"ok": True, "device": session.device.public_dict()})

    async def _describe(self, device_id: str) -> dict[str, Any]:
        log.info("describe %s", device_id)
        session = await self._session(device_id)
        if session.device.ops:
            # TCP hello already carried the full ops; still refresh via describe when possible.
            pass
        try:
            reply = await session.call("describe")
        except ControlError as exc:
            if session.device.ops and not session.device.control_unreachable:
                log.warning("describe unreadable, using hello ops: %s", exc)
                return await self._hello_snapshot(session)
            raise
        if reply.get("ok") is False:
            if session.device.ops:
                log.warning("describe ok=false, using hello ops: %s", reply.get("error") or reply.get("code"))
                return await self._hello_snapshot(session)
            return strip_secret(reply)
        session.device.apply_hello(
            {
                **(session.device.hello or {}),
                "ops": pick(reply, "operations", "ops")
                or (session.device.hello or {}).get("ops"),
                "operations": pick(reply, "operations", "ops")
                or (session.device.hello or {}).get("operations"),
                "security": reply.get("security")
                or (session.device.hello or {}).get("security"),
                "summary": pick(reply, "summary") or (session.device.hello or {}).get("summary"),
                "hint": pick(reply, "hint") or (session.device.hello or {}).get("hint"),
                "endpoints": reply.get("endpoints")
                if isinstance(reply.get("endpoints"), list)
                else (session.device.hello or {}).get("endpoints"),
            }
        )
        return await self._hello_snapshot(session)

    async def _call(self, device_id: str, action: str, args: dict[str, Any]) -> dict[str, Any]:
        action = action.lower().strip()
        log.info("call %s %s", device_id, action)
        if not device_id or not action:
            return {"ok": False, "code": "bad-arg", "error": "需要 device_id 和 action"}
        session = await self._session(device_id)
        device = session.device
        names = _op_names(device)
        if action not in names:
            return {
                "ok": False,
                "code": "unknown-action",
                "error": f"动作 {action} 不在设备 ops 中",
                "ops": sorted(names),
            }
        confirmed = bool(args.pop("_confirmed", False))
        if device.security:
            if action in device.security.confirm and not confirmed:
                # Caller (runtime) should have confirmed; we still allow if user confirmed
                # via a prior explicit call. The web UI injects confirmed=true.
                return {
                    "ok": False,
                    "code": "confirm-required",
                    "error": f"动作 {action} 需要用户确认",
                    "action": action,
                    "device_id": device_id,
                }
            notes = device.security.notes or ""
            deny = device.security.deny
            # Hard stop on obvious deny tags if the model tries to smuggle them as actions.
            if action in {d.lower() for d in deny}:
                return {"ok": False, "code": "denied", "error": "触犯 security.deny"}
            _ = notes
        # Force occupy TTL under agent.max_occupy_ttl before any unlimited confirm.
        if action == "occupy":
            raw = args.get("ttl")
            try:
                requested = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                requested = None
            args = dict(args)
            args["ttl"] = clamp_occupy_ttl(requested, cap=self.pool.max_occupy_ttl)
        # Soul principle 2: unlimited lease requires an explicit user popup.
        if action == "occupy" and is_unlimited_lease_ttl(args.get("ttl")) and not confirmed:
            return {
                "ok": False,
                "code": "confirm-required",
                "error": "永久租约(ttl=9999)需要用户弹窗授权",
                "action": "occupy",
                "device_id": device_id,
                "ttl": args.get("ttl"),
            }
        args.pop("token", None)
        arg_error = _validate_args(device, action, args)
        if arg_error:
            return {"ok": False, "code": "bad-arg", "error": arg_error}
        args = _outgoing_args(device, action, args)

        if device.is_held_by_other(self.agent_id) and action not in READONLY_ACTIONS:
            # KI-063：报错必须带出双方身份——本地拦截与网关拒用（gateway
            # occupied）长得一样，但网关侧日志会零 deny；两侧 id 是否一致
            # 是这类「一直 occupied、无法 release」的第一排查点。提示用
            # 原始名（holder_name，如「桌面音乐盒」），派生 id 括注。
            who = device.holder_name or device.holder or "其他智能体"
            if device.holder_name and device.holder and device.holder_name != device.holder:
                who = f"{device.holder_name}（{device.holder}）"
            return {
                "ok": False,
                "code": "occupied",
                "error": (
                    f"设备已被 {who} 占用（本机 id={self.agent_id}，"
                    "两者不一致时通常是本机 agent id 与网关归一化结果不匹配，"
                    "先检查 agent 设置里的 id 是否为纯中文/符号）"
                ),
                "holder": device.holder,
                "holder_name": device.holder_name,
                "local_agent_id": self.agent_id,
                "occupancy": device.occupancy,
                "retryable": True,
            }

        if action == "release":
            if not device.requires_occupy:
                # last-wins may treat release as a no-op; never require a token.
                reply = await session.call(action, args, timeout=_call_timeout(device, action))
                self._used.discard(device.row_key)
                self._used.discard(device.id)
                self.keep_occupied.discard(device.row_key)
                self.keep_occupied.discard(device.id)
                if action in UNIVERSAL_OPS or action in names:
                    self._apply_control_snapshot(device, reply)
                return strip_secret(reply)
            session.reload_token()
            if not session.occupied and (
                _same_agent(device.holder, self.agent_id) or device.busy
            ):
                # Best-effort: some devices re-issue to the same holder without a
                # token. Strict protocol only refreshes when the correct token is
                # presented — if reclaim fails, wait for limited lease expiry.
                log.info("reclaim occupy token before release %s", device.id)
                occ = await session.occupy()
                if occ.get("ok") is False and not session.occupied:
                    holder = device.holder or occ.get("holder") or "?"
                    until = device.until if device.until is not None else occ.get("until")
                    lease_sec = lease_security_of(occ)
                    if isinstance(until, (int, float)) and until > 0:
                        left = max(0, int(until - time.time()))
                        wait = f"；约 {left} 秒后有限租约到期会自动释放"
                    elif lease_sec == 9999 or until == 0:
                        wait = "；当前为无限期占用（lease_security=9999），须重启设备才能清掉"
                    else:
                        wait = "；默认有限租约到期后会自动释放"
                    return {
                        "ok": False,
                        "code": "no-token",
                        "error": (
                            "本地没有占用令牌，无法 release。"
                            f"设备仍显示 holder={holder}{wait}。"
                        ),
                        "holder": device.holder or occ.get("holder"),
                        "until": until,
                        "lease_security": lease_sec,
                        "retryable": True,
                    }
            if not session.occupied:
                return {
                    "ok": False,
                    "code": "no-token",
                    "error": "本地没有占用令牌，无法 release（设备当前也未显示由本机占用）。",
                    "holder": device.holder,
                    "until": device.until,
                    "retryable": True,
                }

        if action not in READONLY_ACTIONS and action != "release":
            if device.requires_occupy:
                session.reload_token()
                if not session.occupied:
                    log.info("occupy %s for %s", device.id, action)
                    occ = await session.occupy()
                    if occ.get("ok") is False:
                        if (
                            occ.get("code") == "unauthorized"
                            and (
                                _same_agent(occ.get("holder"), self.agent_id)
                                or _same_agent(device.holder, self.agent_id)
                            )
                        ):
                            until = occ.get("until")
                            lease_sec = lease_security_of(occ)
                            if lease_sec == 9999 or until == 0:
                                hint = (
                                    "设备为无限期占用（lease_security=9999），不会自动释放；"
                                    "请重启该 BMAHS 设备后再试。"
                                )
                            elif isinstance(until, (int, float)) and until > 0:
                                left = max(0, int(until - time.time()))
                                hint = f"请等待约 {left} 秒租约到期自动释放后再试。"
                            else:
                                hint = "请等待默认有限租约（约 60 秒）到期后再试。"
                            return strip_secret(
                                {
                                    **occ,
                                    "error": (
                                        "设备仍显示由本机占用，但本地令牌已丢失，无法重新 occupy。"
                                        + hint
                                    ),
                                }
                            )
                        return strip_secret(occ)
                self._used.add(device.row_key)
            # last-wins: do not auto-occupy and do not schedule auto-release.

        reply = await session.call(action, args, timeout=_call_timeout(device, action))
        if action not in READONLY_ACTIONS and device.requires_occupy:
            self._used.add(device.row_key)
        if action == "release" and reply.get("ok") is True:
            self._used.discard(device.row_key)
            self._used.discard(device.id)
            self.keep_occupied.discard(device.row_key)
            self.keep_occupied.discard(device.id)
            if callable(self.on_ui_stop):
                await self.on_ui_stop(device_id)
        if action in UNIVERSAL_OPS or action in names:
            self._apply_control_snapshot(device, reply)
        return strip_secret(reply)

    @staticmethod
    def _apply_control_snapshot(device: Device, reply: dict[str, Any]) -> None:
        """Update local occupy snapshot from a control reply (empty holder clears)."""
        if not isinstance(reply, dict):
            return
        if reply.get("occupancy") is not None and device.security is not None:
            from bmahs.protocol import normalize_occupancy

            device.security.occupancy = normalize_occupancy(reply.get("occupancy"))
            device.sec = {
                **(device.sec or {}),
                "occupancy": device.security.occupancy,
            }
        elif reply.get("occupancy") is not None:
            from bmahs.protocol import normalize_occupancy

            occ = normalize_occupancy(reply.get("occupancy"))
            device.sec = {**(device.sec or {}), "occupancy": occ}
        if reply.get("state") is not None:
            busy_arg = reply.get("busy") if "busy" in reply else None
            device.state, device.busy = normalize_device_state(
                reply.get("state"), busy=busy_arg
            )
        elif "busy" in reply:
            device.busy = bool(reply["busy"])
        if "holder" in reply:
            holder = reply.get("holder")
            device.holder = str(holder) if holder else None
        if "until" in reply:
            until = reply.get("until")
            device.until = int(until) if isinstance(until, (int, float)) else None
        if "event" in reply and reply.get("event") is not None:
            device.event = str(reply.get("event") or "")

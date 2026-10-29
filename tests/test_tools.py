from __future__ import annotations

from bmahs.control import SessionPool
from bmahs.device import Device, DeviceCatalog
from bmahs.messages import Op, OpArg
from bmahs.agent.tools import (
    ToolRuntime,
    _op_names,
    _validate_args,
    action_from_tool,
    catalog_prompt,
    op_for_manual_test,
    op_to_tool,
    op_tool_name,
    parse_op_tool_name,
)
from bmahs.protocol import UNIVERSAL_OPS


def test_apply_control_snapshot_clears_empty_holder() -> None:
    device = Device(id="phone-1", state="online", busy=True, holder="bmahs-ctl", until=99)
    ToolRuntime._apply_control_snapshot(
        device,
        {
            "ok": True,
            "action": "release",
            "state": "registered",
            "event": "release",
            "busy": False,
            "holder": "",
            "until": 0,
        },
    )
    assert device.state == "online"
    assert device.busy is False
    assert device.holder is None
    assert device.until == 0


def test_validate_args_skips_runtime_token() -> None:
    device = Device(id="phone-1")
    device.ops = [
        Op(
            name="release",
            desc="释放",
            args=[
                OpArg(name="agent", type="string", required=False),
                OpArg(name="token", type="string", required=True),
            ],
        )
    ]
    assert _validate_args(device, "release", {}) is None


def test_op_to_tool_hides_token_and_agent() -> None:
    device = Device(id="phone-1")
    op = Op(
        name="release",
        desc="释放受管",
        args=[
            OpArg(name="agent", type="string", required=False, example="alice"),
            OpArg(name="token", type="string", required=True, example="a1b2"),
        ],
    )
    tool = op_to_tool(device, op)
    props = tool["function"]["parameters"]["properties"]
    assert set(props) == {"device_id"}
    assert tool["function"]["parameters"]["required"] == ["device_id"]
    assert "不要填写 token" in tool["function"]["description"]


def test_op_for_manual_test_skips_runtime_args() -> None:
    op = Op(
        name="release",
        desc="释放",
        args=[
            OpArg(name="agent", type="string", required=True),
            OpArg(name="token", type="string", required=True),
            OpArg(name="holder", type="string", required=False),
        ],
        any_of=["token", "holder"],
    )
    visible = op_for_manual_test(op)
    assert [a.name for a in visible.args] == ["holder"]
    assert visible.any_of == ["holder"]
    empty = op_for_manual_test(
        Op(
            name="release",
            desc="释放",
            args=[
                OpArg(name="agent", type="string", required=True),
                OpArg(name="token", type="string", required=True),
            ],
        )
    )
    assert empty.args == []


def test_validate_args_range() -> None:
    device = Device(id="x")
    device.ops = [
        Op(
            name="brightness",
            desc="亮度",
            args=[OpArg(name="level", type="int", required=True, min=0, max=100)],
        )
    ]
    args = {"level": 40}
    assert _validate_args(device, "brightness", args) is None
    assert "大于" in (_validate_args(device, "brightness", {"level": 200}) or "")
    assert "缺少" in (_validate_args(device, "brightness", {}) or "")


def test_validate_args_any_of() -> None:
    device = Device(id="x")
    op = Op.from_dict(
        {
            "name": "scene",
            "desc": "按名称或序号切换场景",
            "args": [
                {"name": "name", "type": "string", "required": False, "example": "reading", "desc": "场景名"},
                {"name": "index", "type": "int", "required": False, "min": 0, "example": 0, "desc": "序号"},
            ],
            "any_of": ["name", "index"],
            "result": "成功时回当前场景名",
            "returns": [{"name": "name", "type": "string", "desc": "当前场景", "example": "reading"}],
        }
    )
    assert op is not None
    device.ops = [op]
    assert "至少" in (_validate_args(device, "scene", {}) or "")
    assert _validate_args(device, "scene", {"name": "reading"}) is None
    assert _validate_args(device, "scene", {"index": 0}) is None


def test_catalog_prompt_empty() -> None:
    assert "没有发现" in catalog_prompt([])


def test_op_names_uses_ops_not_caps() -> None:
    device = Device(id="mhs-speaker-02", caps=["play", "pause", "describe"])
    assert "play" not in _op_names(device)
    assert set(UNIVERSAL_OPS) <= _op_names(device)
    device.ops = [Op(name="play", desc="播放")]
    assert _op_names(device) == {"play"}


def test_catalog_prompt_does_not_treat_caps_as_ops() -> None:
    device = Device(id="mhs-speaker-02", type="speaker", caps=["play", "pause"])
    text = catalog_prompt([device])
    assert "hello.operations" in text
    assert "不要根据 capabilities 猜测" in text


def test_parse_op_tool_name() -> None:
    assert parse_op_tool_name("bmahs_op__acme-lamp-00a1__brightness") == (
        "acme-lamp-00a1",
        "brightness",
    )
    assert parse_op_tool_name("bmahs_call") is None
    assert parse_op_tool_name("bmahs_op__only") is None
    assert op_tool_name("lamp-1", "on") == "bmahs_op__lamp-1__on"
    assert action_from_tool(
        "bmahs_call", {"device_id": "lamp-1", "action": "on"}
    ) == ("lamp-1", "on")
    assert action_from_tool("bmahs_op__lamp-1__on", {}) == ("lamp-1", "on")


def test_op_to_tool_schema_from_args_only() -> None:
    device = Device(id="lamp-1")
    op = Op.from_dict(
        {
            "name": "brightness",
            "desc": "设置灯的亮度",
            "args": [
                {
                    "name": "level",
                    "type": "int",
                    "required": True,
                    "min": 0,
                    "max": 100,
                    "unit": "%",
                    "example": 40,
                    "desc": "亮度，0 最暗、100 最亮",
                }
            ],
            "result": "成功时回开关状态与当前亮度",
            "returns": [
                {"name": "state", "type": "string", "desc": "灯是否亮着", "example": "on"},
                {"name": "level", "type": "int", "min": 0, "max": 100, "unit": "%", "desc": "当前亮度"},
            ],
        }
    )
    assert op is not None
    tool = op_to_tool(device, op)
    fn = tool["function"]
    assert fn["name"] == "bmahs_op__lamp-1__brightness"
    props = fn["parameters"]["properties"]
    assert set(props) == {"device_id", "level"}
    assert props["level"]["type"] == "integer"
    assert props["level"]["minimum"] == 0
    assert props["level"]["maximum"] == 100
    assert "40" in props["level"]["description"]
    assert "token" not in props
    assert fn["parameters"]["additionalProperties"] is False
    assert fn["parameters"]["required"] == ["device_id", "level"]
    assert "成功时回开关状态" in fn["description"]
    assert "state:string" in fn["description"]


def test_llm_tools_includes_ops_from_catalog() -> None:
    catalog = DeviceCatalog()
    device = Device(id="lamp-1", name="灯")
    device.ops = [Op(name="on", desc="开灯", result="灯亮")]
    catalog._devices[device.id] = device
    runtime = ToolRuntime(catalog, SessionPool(agent_id="t"), agent_id="t")
    names = [item["function"]["name"] for item in runtime.llm_tools()]
    assert names[0] == "bmahs_list_devices"
    assert "bmahs_op__lamp-1__on" in names
    assert names[-1] == "bmahs_call"

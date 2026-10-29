from __future__ import annotations

import time

from bmahs.control import strip_secret
from bmahs.messages import (
    dumps,
    loads_json_obj,
    loads_obj,
    normalize_args,
    parse_control_uri,
    parse_udp,
    want_matches,
    control_json_status,
    Op,
)
from bmahs.protocol import MAX_UDP_BYTES, PROTO, VERSION
from bmahs.sim import SimulatedLight


def test_parse_udp_accepts_canonical_fields() -> None:
    msg = {
        "version": VERSION,
        "protocol": PROTO,
        "kind": "announce",
        "timestamp": 1,
        "id": "acme-lamp-00a1",
        "type": "light",
        "service": "light/1",
        "capabilities": ["on", "off"],
        "hb": 5,
    }
    parsed = parse_udp(dumps(msg))
    assert parsed is not None
    assert parsed["service"] == "light/1"


def test_parse_udp_accepts_announce() -> None:
    msg = {
        "v": VERSION,
        "proto": PROTO,
        "kind": "announce",
        "ts": 1,
        "id": "acme-lamp-00a1",
        "type": "light",
    }
    parsed = parse_udp(dumps(msg))
    assert parsed is not None
    assert parsed["id"] == "acme-lamp-00a1"


def test_parse_udp_accepts_legacy_proto() -> None:
    msg = {"v": 1, "proto": "bmahs/1", "kind": "query", "ts": 1, "id": "bmahs-ctl", "want": "*"}
    assert parse_udp(dumps(msg)) is not None


def test_parse_udp_drops_bad_version() -> None:
    msg = {"v": 2, "proto": PROTO, "kind": "query", "ts": 1, "id": "x"}
    assert parse_udp(dumps(msg)) is None


def test_want_matches() -> None:
    assert want_matches("*", "light")
    assert want_matches("bmahs", "lock")
    assert want_matches("light,display", "LIGHT")
    assert not want_matches("lock", "light")


def test_args_compat_string_array() -> None:
    args = normalize_args(["level", "speed"])
    assert [a.name for a in args] == ["level", "speed"]
    assert args[0].type == "string"
    assert args[0].required is False


def test_args_typed_objects() -> None:
    args = normalize_args(
        [{"name": "level", "type": "int", "required": True, "min": 0, "max": 100, "example": 40}]
    )
    assert args[0].json_schema_type() == "integer"
    assert args[0].required is True
    assert args[0].example == 40


def test_op_returns_object_array() -> None:
    op = Op.from_dict(
        {
            "name": "on",
            "desc": "开灯",
            "args": [],
            "result": "成功时灯亮，回 state=on",
            "returns": [
                {
                    "name": "state",
                    "type": "string",
                    "enum": ["on", "off"],
                    "desc": "灯是否亮着",
                    "example": "on",
                }
            ],
        }
    )
    assert op is not None
    assert op.typed is True
    assert op.result.startswith("成功时灯亮")
    assert op.returns[0].name == "state"
    assert op.returns[0].type == "string"
    assert "required" not in op.to_public_dict()["returns"][0]


def test_op_legacy_string_returns_compat() -> None:
    op = Op.from_dict(
        {"name": "on", "desc": "开灯", "args": ["x"], "returns": ["state", "power"]}
    )
    assert op is not None
    assert op.typed is False
    assert [a.name for a in op.returns] == ["state", "power"]
    assert op.returns[0].type == "string"
    assert op.returns[0].required is False


def test_op_any_of_and_object_return_type() -> None:
    op = Op.from_dict(
        {
            "name": "info",
            "desc": "设备描述",
            "args": [],
            "result": "回身份与清单",
            "returns": [
                {"name": "ops", "type": "array", "desc": "完整操作清单"},
                {"name": "security", "type": "object", "desc": "安全边界"},
            ],
        }
    )
    assert op is not None
    assert op.returns[0].json_schema_type() == "array"
    assert op.returns[1].json_schema_type() == "object"


def test_control_uri_ipv4_and_ipv6() -> None:
    host, port, family = parse_control_uri("tcp://192.168.1.42:9527")
    assert host == "192.168.1.42" and port == 9527
    host, port, family = parse_control_uri("tcp://[fd12::42]:9527")
    assert host == "fd12::42" and port == 9527
    assert family != 0


def test_strip_secret_drops_token() -> None:
    cleaned = strip_secret({"ok": True, "token": "secret", "state": "managed", "nested": {"token": "x"}})
    assert "token" not in cleaned
    assert cleaned["state"] == "managed"
    assert "token" not in cleaned["nested"]


def test_sim_occupy_and_unknown_action() -> None:
    light = SimulatedLight(name="测试灯", device_id="test-lamp")
    occ = light._handle_locked({"action": "occupy", "agent": "alice"})
    assert occ["ok"] is True
    assert occ["lease_security"] == 60
    assert occ["until"] > 0
    token = occ["token"]
    assert token
    hello = light.hello_msg()
    # 1.2 hello is a JSON-RPC notification with no id and no token (§8.5).
    assert hello["jsonrpc"] == "2.0"
    assert hello["method"] == "hello"
    assert "id" not in hello
    assert "token" not in hello["params"]
    denied = light._handle_locked({"action": "on", "agent": "bob"})
    assert denied["code"] == "occupied"
    ok = light._handle_locked({"action": "brightness", "agent": "alice", "token": token, "level": 40})
    assert ok["ok"] is True
    assert ok["level"] == 40
    assert ok["until"] > 0
    unknown = light._handle_locked({"action": "explode", "agent": "alice", "token": token})
    assert unknown["code"] == "unknown-action"
    rel = light._handle_locked({"action": "release", "agent": "alice", "token": token})
    assert rel["ok"] is True
    assert light.state == "online"
    assert light.busy is False


def test_sim_occupy_ttl_and_expire() -> None:
    light = SimulatedLight(name="测试灯", device_id="test-lamp-ttl")
    bad = light._handle_locked({"action": "occupy", "agent": "alice", "ttl": 5})
    assert bad["ok"] is False
    assert bad["code"] == "bad-arg"
    occ = light._handle_locked({"action": "occupy", "agent": "alice", "ttl": 10})
    assert occ["ok"] is True
    assert occ["lease_security"] == 10
    assert occ["until"] > 0
    token = occ["token"]
    # Force expire
    light.until = int(time.time()) - 1
    assert light._expire_if_needed() is True
    assert light.state == "online"
    assert light.busy is False
    assert light.token is None
    # Same holder reclaim after new occupy
    occ2 = light._handle_locked({"action": "occupy", "agent": "alice", "ttl": 9999})
    assert occ2["until"] == 0
    # Lost token reclaim
    reclaim = light._handle_locked({"action": "occupy", "agent": "alice"})
    assert reclaim["ok"] is True
    assert reclaim["token"] == occ2["token"]


def test_udp_loads_obj_rejects_oversize() -> None:
    huge = ("{" + '"k":"' + ("x" * (MAX_UDP_BYTES * 4)) + '"}').encode()
    assert loads_obj(huge) is None
    assert loads_json_obj(huge) is not None


def test_control_json_status_pretty_print() -> None:
    assert control_json_status("") == "empty"
    assert control_json_status("{") == "incomplete"
    assert control_json_status('{\n  "ok": true') == "incomplete"
    assert control_json_status('{\n  "ok": true\n}') == "ok"
    assert control_json_status("not-json") == "invalid"

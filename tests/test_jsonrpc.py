"""bmahs/1.2 JSON-RPC 2.0 control-channel encoding (§8 / §9 / §19)."""

from __future__ import annotations

import pytest

from bmahs.messages import (
    is_jsonrpc_envelope,
    jsonrpc_error,
    jsonrpc_error_body,
    jsonrpc_notification,
    jsonrpc_request,
    jsonrpc_result,
    jsonrpc_result_body,
)
from bmahs.protocol import (
    BM_ERRORS,
    PROTO,
    PROTO_V11,
    bmahs_error_info,
    proto_uses_jsonrpc,
    proto_version,
)
from bmahs.sim import SimulatedLight


def test_request_envelope_is_jsonrpc_2_0() -> None:
    msg = jsonrpc_request(7, "brightness", {"agent": "alice", "level": 40})
    assert msg == {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "brightness",
        "params": {"agent": "alice", "level": 40},
    }
    assert is_jsonrpc_envelope(msg)


def test_params_always_object() -> None:
    assert jsonrpc_request(1, "who")["params"] == {}
    assert jsonrpc_result(1) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_notification_has_no_id() -> None:
    msg = jsonrpc_notification("hello", {"protocol": PROTO})
    assert "id" not in msg
    assert msg["method"] == "hello"


def test_error_envelope_maps_bmahs_code() -> None:
    msg = jsonrpc_error(2, "occupied", "设备已被占用", {"holder": "alice", "until": 123})
    err = msg["error"]
    assert err["code"] == -32001
    assert err["message"] == "设备已被占用"
    assert err["data"]["bmahs_code"] == "occupied"
    assert err["data"]["retryable"] is True
    assert err["data"]["holder"] == "alice"


def test_error_envelope_unknown_code_falls_back() -> None:
    msg = jsonrpc_error(3, "made-up")
    assert msg["error"]["code"] == -32603
    assert msg["error"]["data"]["retryable"] is False


def test_result_body_normalizes_to_legacy_shape() -> None:
    body = jsonrpc_result_body("on", {"state": "online", "power": True})
    assert body == {"ok": True, "action": "on", "state": "online", "power": True}


def test_result_body_rejects_non_object() -> None:
    body = jsonrpc_result_body("on", "oops")
    assert body["ok"] is False
    assert body["code"] == "internal-error"


def test_error_body_normalizes_and_flattens_data() -> None:
    error = {
        "code": -32001,
        "message": "设备已被 alice 占用",
        "data": {"bmahs_code": "occupied", "retryable": True, "holder": "alice", "until": 1712345738},
    }
    body = jsonrpc_error_body("tap", error)
    assert body["ok"] is False
    assert body["code"] == "occupied"
    assert body["error"] == "设备已被 alice 占用"
    assert body["retryable"] is True
    assert body["holder"] == "alice"
    assert body["jsonrpc_code"] == -32001


def test_error_body_missing_data_maps_from_integer_code() -> None:
    body = jsonrpc_error_body("who", {"code": -32601, "message": "no"})
    assert body["code"] == "unknown-action"
    assert body["retryable"] is False


def test_error_info_and_code_table() -> None:
    assert bmahs_error_info("bad-arg", None) == ("bad-arg", False)
    assert bmahs_error_info(None, -32003) == ("busy", True)
    assert BM_ERRORS["occupied"] == (-32001, True)


def test_proto_version_and_jsonrpc_detection() -> None:
    assert PROTO == "bmahs/1.2"
    assert proto_version(PROTO) == (1, 2)
    assert proto_version(PROTO_V11) == (1, 1)
    assert proto_version("bmahs/1") == (1, 0)
    assert proto_version("nope") is None
    assert proto_uses_jsonrpc("bmahs/1.2") is True
    assert proto_uses_jsonrpc("bmahs/1.1") is False
    assert proto_uses_jsonrpc(None) is False


@pytest.mark.asyncio
async def test_sim_rejects_invalid_request_and_unknown_method() -> None:
    light = SimulatedLight(name="协议灯", device_id="proto-lamp")
    bad = await light._rpc_reply(b"not json\n")
    assert bad["error"]["data"]["bmahs_code"] == "parse-error"
    assert bad["error"]["code"] == -32700
    assert bad["id"] is None

    no_envelope = await light._rpc_reply(b'{"method":"who"}\n')
    assert no_envelope["error"]["data"]["bmahs_code"] == "invalid-request"

    unknown = await light.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "explode", "params": {}}
    )
    assert unknown["error"]["code"] == -32601
    assert unknown["error"]["data"]["bmahs_code"] == "unknown-action"

    notification = await light.handle_jsonrpc({"jsonrpc": "2.0", "method": "who", "params": {}})
    assert notification is None


@pytest.mark.asyncio
async def test_sim_hello_is_notification_without_token() -> None:
    light = SimulatedLight(name="协议灯", device_id="proto-lamp-2")
    light._handle_locked({"action": "occupy", "agent": "alice"})
    hello = light.hello_msg()
    assert hello["jsonrpc"] == "2.0"
    assert hello["method"] == "hello"
    assert "id" not in hello
    assert "token" not in hello["params"]
    assert hello["params"]["protocol"] == PROTO
    assert hello["params"]["security"]["occupancy"] == "exclusive"

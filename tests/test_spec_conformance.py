"""BMAHS-1.2 规范符合性测试（对照 BMAHS-1.2-Specification v1.1 §8/§9/§10/§11/§18.3）。

用原始 TCP 套接字直连 SimulatedLight，按规范条文逐条断言信封、错误码、
占用与通用方法形状；不经过 bmahs.control 的归一化层，避免实现自我印证。
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from bmahs.sim import SimulatedLight

PORT_BASE = 19633

TOKEN_RE = re.compile(r"^[0-9a-f]{16,}$")


async def _open(port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection("127.0.0.1", port)


async def _send(writer: asyncio.StreamWriter, obj: object) -> None:
    writer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    await writer.drain()


async def _send_raw(writer: asyncio.StreamWriter, raw: str) -> None:
    writer.write((raw + "\n").encode("utf-8"))
    await writer.drain()


async def _recv(reader: asyncio.StreamReader, timeout: float = 3.0) -> dict:
    line = await asyncio.wait_for(reader.readline(), timeout)
    assert line, "connection closed while waiting for a response"
    return json.loads(line.decode("utf-8"))


async def _rpc(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    req_id: int,
    method: str,
    params: dict | None = None,
) -> dict:
    await _send(writer, {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
    return await _recv(reader)


@pytest.fixture()
async def light():
    sim = SimulatedLight(name="合规测试灯", device_id="spec-lamp", port=PORT_BASE)
    await sim.start()
    yield sim
    await sim.close()


@pytest.fixture()
async def conn(light):
    reader, writer = await _open(light.port)
    yield light, reader, writer
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:  # noqa: BLE001
        pass


@pytest.mark.asyncio
async def test_s81_hello_notification_first_line(conn) -> None:
    """§8.5/§16.1：连接后第一行必须是 hello 通知（JSON-RPC、无 id、无 token）。"""
    _light, reader, _writer = conn
    hello = await _recv(reader)
    assert hello["jsonrpc"] == "2.0"
    assert "id" not in hello
    assert hello["method"] == "hello"
    params = hello["params"]
    assert params["protocol"] == "bmahs/1.2"
    assert params["id"] == "spec-lamp"
    assert "token" not in params
    assert isinstance(params["operations"], list)
    assert params["security"]["occupancy"] == "exclusive"


@pytest.mark.asyncio
async def test_s81_s9_parse_error_and_invalid_request(conn) -> None:
    """§8.1/§9：非法 JSON → -32700(id=null)；缺信封/批量数组/id=null → -32600。"""
    _light, reader, writer = conn
    await _recv(reader)  # hello
    await _send_raw(writer, "this is not json")
    err = await _recv(reader)
    assert err["error"]["code"] == -32700
    assert err["error"]["data"]["bmahs_code"] == "parse-error"
    assert err["id"] is None
    await _send_raw(writer, json.dumps({"id": 7, "method": "describe"}))
    err = await _recv(reader)
    assert err["error"]["code"] == -32600
    assert err["error"]["data"]["bmahs_code"] == "invalid-request"
    assert err["id"] == 7
    await _send_raw(writer, "[1,2,3]")  # §8.6 批量数组不得使用
    err = await _recv(reader)
    assert err["error"]["code"] == -32600
    assert err["id"] is None
    await _send(writer, {"jsonrpc": "2.0", "id": None, "method": "describe"})
    err = await _recv(reader)
    assert err["error"]["code"] == -32600
    assert err["id"] is None


@pytest.mark.asyncio
async def test_s82_params_must_be_object(conn) -> None:
    """§8.2：params 不得为数组位置参数。"""
    _light, reader, writer = conn
    await _recv(reader)
    await _send(writer, {"jsonrpc": "2.0", "id": 3, "method": "describe", "params": [1, 2]})
    err = await _recv(reader)
    assert err["error"]["code"] == -32602
    assert err["error"]["data"]["bmahs_code"] == "bad-arg"


@pytest.mark.asyncio
async def test_s9_unknown_action_and_error_shape(conn) -> None:
    """§9/§8.4：未知方法 → -32601；error.data 必含 bmahs_code+retryable。"""
    _light, reader, writer = conn
    await _recv(reader)
    err = await _rpc(reader, writer, 9, "frobnicate")
    assert err["id"] == 9
    assert err["error"]["code"] == -32601
    data = err["error"]["data"]
    assert data["bmahs_code"] == "unknown-action"
    assert data["retryable"] is False
    assert isinstance(err["error"]["message"], str) and err["error"]["message"]


@pytest.mark.asyncio
async def test_s81_pipelining_id_correlation(conn) -> None:
    """§8.1：请求流水线——响应按 id 关联，不要求与请求同序。"""
    _light, reader, writer = conn
    await _recv(reader)
    writer.write(
        (
            json.dumps({"jsonrpc": "2.0", "id": 21, "method": "describe"}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 22, "method": "info"}) + "\n"
        ).encode("utf-8")
    )
    await writer.drain()
    ids = set()
    for _ in range(2):
        msg = await _recv(reader)
        ids.add(msg["id"])
        assert msg.get("result")  # 两个都成功
    assert ids == {21, 22}


@pytest.mark.asyncio
async def test_s82_readonly_without_agent_ok(conn) -> None:
    """§8.2：只读方法缺失 agent 不得拒绝。"""
    _light, reader, writer = conn
    await _recv(reader)
    body = await _rpc(reader, writer, 30, "describe", {})
    assert body.get("result")


@pytest.mark.asyncio
async def test_s11_occupy_lease_shape_and_token(conn) -> None:
    """§10.4.2/§11.3：occupy result 形状、默认租约 60s、token ≥16 位十六进制。"""
    _light, reader, writer = conn
    await _recv(reader)
    body = await _rpc(reader, writer, 40, "occupy", {"agent": "alice"})
    result = body["result"]
    assert result["state"] == "online"
    assert result["event"] == "occupy"
    assert result["busy"] is True
    assert result["holder"] == "alice"
    assert result["lease_security"] == 60
    assert result["until"] > 0
    assert TOKEN_RE.match(result["token"])


@pytest.mark.asyncio
async def test_s11_occupy_ttl_bounds(conn) -> None:
    """§11.3：ttl 合法范围 10–9999，越界回 bad-arg。"""
    _light, reader, writer = conn
    await _recv(reader)
    for bad in (5, 0, 10000, -1):
        err = await _rpc(reader, writer, 50, "occupy", {"agent": "alice", "ttl": bad})
        assert err["error"]["code"] == -32602, f"ttl={bad}"
        assert err["error"]["data"]["bmahs_code"] == "bad-arg"


@pytest.mark.asyncio
async def test_s11_occupied_error_includes_holder_until(conn) -> None:
    """§11.3.8：受管期间他人控制 → -32001，data 附 holder/until、不含 token。"""
    _light, reader, writer = conn
    await _recv(reader)
    occ = await _rpc(reader, writer, 60, "occupy", {"agent": "alice"})
    token = occ["result"]["token"]
    # 另一条连接（其它 agent）
    reader2, writer2 = await _open(_light.port)
    try:
        await _recv(reader2)
        err = await _rpc(reader2, writer2, 61, "on", {"agent": "bob"})
        assert err["error"]["code"] == -32001
        data = err["error"]["data"]
        assert data["bmahs_code"] == "occupied"
        assert data["retryable"] is True
        assert data["holder"] == "alice"
        assert data["until"] > 0
        assert "token" not in data
    finally:
        writer2.close()
    rel = await _rpc(reader, writer, 62, "release", {"agent": "alice", "token": token})
    assert rel["result"]["busy"] is False


@pytest.mark.asyncio
async def test_s11_token_agent_binding(conn) -> None:
    """§11.3：token 与 agent 绑定；错 token → unauthorized；重占回同一 token。"""
    _light, reader, writer = conn
    await _recv(reader)
    occ = await _rpc(reader, writer, 70, "occupy", {"agent": "alice"})
    token = occ["result"]["token"]
    err = await _rpc(reader, writer, 71, "on", {"agent": "alice", "token": "0" * 16})
    assert err["error"]["code"] == -32004
    assert err["error"]["data"]["bmahs_code"] == "unauthorized"
    again = await _rpc(
        reader, writer, 72, "occupy", {"agent": "alice", "token": token, "ttl": 9999}
    )
    assert again["result"]["token"] == token  # 同 holder 正确 token → 刷新并回同一 token
    assert again["result"]["until"] == 0  # 9999 = 无限期


@pytest.mark.asyncio
async def test_s104_describe_info_who_shapes(conn) -> None:
    """§10.4：describe/info/who 权威形状；占用中的 who 不得丢身份字段。"""
    _light, reader, writer = conn
    await _recv(reader)
    desc = (await _rpc(reader, writer, 80, "describe"))["result"]
    assert isinstance(desc["operations"], list) and desc["operations"]
    assert desc["security"]["occupancy"] == "exclusive"
    assert desc["state"] == "online"
    info = (await _rpc(reader, writer, 81, "info"))["result"]
    for key in ("id", "type", "service", "name", "summary", "model", "state", "occupancy"):
        assert key in info, key
    who = (await _rpc(reader, writer, 82, "who"))["result"]
    for key in ("id", "name", "type", "service", "occupancy", "streams"):
        assert key in who, key
    assert "token" not in who
    # 占用后：who 必须同时含身份字段与租约字段（§10.4.2）
    await _rpc(reader, writer, 83, "occupy", {"agent": "alice"})
    who_busy = (await _rpc(reader, writer, 84, "who", {"agent": "alice"}))["result"]
    for key in ("id", "name", "type", "occupancy", "streams", "holder",
                "until", "lease_security"):
        assert key in who_busy, key
    assert "token" not in who_busy  # §11.3.5：token 禁止出现在 who


@pytest.mark.asyncio
async def test_s15_announce_fields(light) -> None:
    """§15.1：announce 关键字段与 bmahs/1.2 标识。"""
    msg = light.announce_msg()
    assert msg["protocol"] == "bmahs/1.2"
    assert msg["version"] == 1
    assert msg["kind"] == "announce"
    for key in ("id", "type", "service", "name", "ip", "port", "control",
                "capabilities", "security", "state", "busy", "hb"):
        assert key in msg, key
    assert msg["state"] == "online"
    assert msg["control"].startswith("tcp://")
    assert "token" not in msg  # §11.3.5
    bye = light.goodbye_msg()
    assert bye["kind"] == "goodbye"
    assert bye["state"] == "offline"
    assert bye["event"] == "offline"

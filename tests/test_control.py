from __future__ import annotations

import asyncio
import json

import pytest

from bmahs.control import ControlError, DeviceSession
from bmahs.device import Device
from bmahs.sim import SimulatedLight


@pytest.mark.asyncio
async def test_tcp_hello_occupy_control_release() -> None:
    light = SimulatedLight(name="联调灯", device_id="itest-lamp", port=19527)
    await light.start()
    try:
        device = Device(id=light.id, control=f"tcp://127.0.0.1:{light.port}")
        session = DeviceSession(device, agent_id="alice")
        hello = await session.connect()
        assert hello["action"] == "hello"
        assert "token" not in hello
        assert any(op["name"] == "brightness" for op in hello["ops"])
        occ = await session.occupy()
        assert occ["ok"] is True
        assert occ.get("token")
        on = await session.call("on")
        assert on["ok"] is True
        assert on["power"] is True
        rel = await session.release()
        assert rel is None or rel.get("ok") is True
        await session.close()
    finally:
        await light.close()


async def _pretty_device_server(hello: dict, replies: dict[str, dict]) -> tuple[asyncio.AbstractServer, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write((json.dumps(hello, ensure_ascii=False, indent=2) + "\n").encode())
            await writer.drain()
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                req = json.loads(raw.decode())
                action = str(req.get("action") or "")
                body = replies.get(action) or {"ok": False, "code": "unknown-action", "action": action}
                writer.write((json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode())
                await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


async def _jsonrpc_device_server() -> tuple[asyncio.AbstractServer, int]:
    """Minimal bmahs/1.2 device: JSON-RPC hello notification + interleaved events."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hello = {
                "jsonrpc": "2.0",
                "method": "hello",
                "params": {
                    "protocol": "bmahs/1.2",
                    "type": "light",
                    "service": "light/1",
                    "id": "jr-lamp",
                    "name": "JSON-RPC 灯",
                    "capabilities": ["on", "describe", "who"],
                    "operations": [
                        {"name": "on", "description": "开灯", "args": [], "result": "灯亮", "returns": []},
                    ],
                    "security": {"scope": "lan", "auth": "none", "occupancy": "last-wins", "deny": [], "notes": "直接控制"},
                    "state": "online",
                    "busy": False,
                    "control": "tcp://127.0.0.1:0",
                },
            }
            writer.write((json.dumps(hello, ensure_ascii=False) + "\n").encode())
            await writer.drain()
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                req = json.loads(raw.decode())
                method = req.get("method")
                # Emit an event notification before the response; clients must skip it (§8.5).
                event = {"jsonrpc": "2.0", "method": "event", "params": {"event": "occupy", "holder": "alice"}}
                writer.write((json.dumps(event, ensure_ascii=False) + "\n").encode())
                if method == "describe":
                    body = {"jsonrpc": "2.0", "id": req["id"], "result": {"operations": hello["params"]["operations"], "security": hello["params"]["security"]}}
                elif method == "who":
                    body = {"jsonrpc": "2.0", "id": req["id"], "result": {"state": "online", "holder": "alice", "streams": []}}
                elif method == "on":
                    body = {"jsonrpc": "2.0", "id": req["id"], "result": {"state": "online", "power": True}}
                else:
                    body = {
                        "jsonrpc": "2.0",
                        "id": req["id"],
                        "error": {"code": -32601, "message": "没有这个方法", "data": {"bmahs_code": "unknown-action", "retryable": False}},
                    }
                writer.write((json.dumps(body, ensure_ascii=False) + "\n").encode())
                await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


@pytest.mark.asyncio
async def test_jsonrpc_hello_detected_and_events_skipped() -> None:
    server, port = await _jsonrpc_device_server()
    try:
        device = Device(id="jr-lamp", control=f"tcp://127.0.0.1:{port}")
        session = DeviceSession(device, agent_id="alice")
        hello = await session.connect()
        assert hello["action"] == "hello"
        assert session.uses_jsonrpc is True
        assert device.proto == "bmahs/1.2"
        assert device.occupancy == "last-wins"
        assert device.requires_occupy is False
        # last-wins: control without occupy/token.
        reply = await session.call("on")
        assert reply["ok"] is True and reply["power"] is True
        assert device.holder == "alice"  # event notification applied
        who = await session.call("who")
        assert who["ok"] is True and who["holder"] == "alice"
        bad = await session.call("explode")
        assert bad["ok"] is False and bad["code"] == "unknown-action"
        await session.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_tcp_reads_until_newline_pretty_and_large() -> None:
    ops = [
        {"name": "play", "desc": "播放", "args": [{"name": "uri", "type": "string", "required": False}], "returns": ["state"]},
        {"name": "describe", "desc": "查询", "args": [], "returns": ["ops"]},
    ]
    hello = {
        "ok": True,
        "action": "hello",
        "proto": "bmahs/1.1",
        "type": "speaker",
        "svc": "speaker/1",
        "id": "mhs-speaker-02",
        "name": "音箱",
        "caps": ["play", "describe"],
        "ops": ops,
        "security": {"scope": "lan", "auth": "token", "deny": [], "confirm": []},
        "state": "registered",
        "event": "register",
        "busy": False,
        "pad": "x" * 6000,
    }
    describe = {
        "ok": True,
        "action": "describe",
        "ops": ops,
        "security": hello["security"],
        "id": "mhs-speaker-02",
        "type": "speaker",
        "svc": "speaker/1",
        "name": "音箱",
        "notes": "y" * 6000,
    }
    server, port = await _pretty_device_server(hello, {"describe": describe})
    try:
        device = Device(id="mhs-speaker-02", control=f"tcp://127.0.0.1:{port}")
        session = DeviceSession(device, agent_id="alice")
        got = await session.connect()
        assert got["action"] == "hello"
        assert any(op["name"] == "play" for op in got["ops"])
        assert len(json.dumps(got)) > 5600
        reply = await session.call("describe")
        assert reply["ok"] is True
        assert reply["ops"][0]["name"] == "play"
        await session.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_token_survives_close_and_reload(tmp_path, monkeypatch) -> None:
    import bmahs.token_store as token_store

    monkeypatch.setattr(token_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(token_store, "STORE_PATH", tmp_path / "occupy-tokens.json")

    light = SimulatedLight(name="令牌灯", device_id="token-lamp", port=19528)
    await light.start()
    try:
        device = Device(id=light.id, control=f"tcp://127.0.0.1:{light.port}")
        session = DeviceSession(device, agent_id="alice")
        await session.connect()
        occ = await session.occupy()
        assert occ["ok"] is True
        token = occ.get("token")
        assert token
        assert session.occupy_token == token

        await session.close()
        assert session.occupy_token == token  # TCP gone, token kept

        # Simulate agent restart: new session object should reload from disk.
        again = DeviceSession(device, agent_id="alice")
        assert again.occupy_token == token
        rel = await again.release()
        assert rel is not None and rel.get("ok") is True
        assert again.occupy_token is None
        assert token_store.load_token("alice", light.id) is None
        # Close before the sim shuts down: on Python ≥3.12 Server.wait_closed()
        # also waits for open client handlers, so a live TCP would block it.
        await again.close()
    finally:
        await light.close()

    device = Device(
        id="bmahs-phone-01",
        control="tcp://127.0.0.1:1",
        state="managed",
        holder="bmahs-ctl",
        busy=True,
    )
    session = DeviceSession(device, agent_id="bmahs-ctl")
    with pytest.raises(ControlError, match="connect failed"):
        await session.connect()
    assert device.state == "offline"
    assert device.busy is False
    assert device.holder is None
    assert device.control_unreachable is True


@pytest.mark.asyncio
async def test_call_and_probe_hello_serialize() -> None:
    """Reachability probe must not race a control call on the same socket."""
    light = SimulatedLight(name="串行灯", device_id="itest-serial-lamp", port=19528)
    await light.start()
    try:
        device = Device(id=light.id, control=f"tcp://127.0.0.1:{light.port}")
        session = DeviceSession(device, agent_id="alice")
        await session.connect()
        await session.occupy()

        async def many_calls() -> None:
            for _ in range(8):
                reply = await session.call("on")
                assert reply.get("ok") is True
                reply = await session.call("off")
                assert reply.get("ok") is True

        async def many_probes() -> None:
            for _ in range(8):
                hello = await session.probe_hello(timeout=3.0)
                assert hello.get("action") == "hello"

        await asyncio.gather(many_calls(), many_probes())
        await session.close()
    finally:
        await light.close()

    async def handler(reader, writer):
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    device = Device(
        id="bmahs-phone-01",
        control=f"tcp://127.0.0.1:{port}",
        state="managed",
        holder="bmahs-ctl",
        busy=True,
    )
    session = DeviceSession(device, agent_id="bmahs-ctl")
    try:
        with pytest.raises(ControlError):
            await session.connect()
        assert device.state == "offline"
        assert device.holder is None
        assert device.busy is False
        assert device.control_unreachable is True
    finally:
        server.close()
        await server.wait_closed()

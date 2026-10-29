from __future__ import annotations

import asyncio

import pytest

from bmahs.control import DeviceSession
from bmahs.desktop.session import _ui_start_args
from bmahs.device import Device
from bmahs.messages import Op, OpArg
from bmahs.protocol import PROTO, UI_AUTH_OK, UI_CODEC_JPEG
from bmahs.sim_display import SimulatedDisplay
from bmahs.ui_stream import (
    UiFrame,
    UiStream,
    UiStreamError,
    pack_auth,
    pack_frame,
    parse_frame_header,
    ui_uri_candidates,
)


def test_proto_is_1_2() -> None:
    assert PROTO == "bmahs/1.2"


def test_has_ui_from_caps() -> None:
    device = Device(id="phone-1", caps=["ui", "tap"])
    assert device.has_ui is True
    assert device.public_dict()["has_ui"] is True
    lamp = Device(id="lamp-1", caps=["on", "off"])
    assert lamp.has_ui is False


def test_pack_and_parse_frame() -> None:
    frame = UiFrame(width=360, height=640, codec=UI_CODEC_JPEG, flags=1, payload=b"\xff\xd8jpeg")
    raw = pack_frame(frame)
    header, payload = raw[:10], raw[10:]
    payload_len, width, height, codec, flags = parse_frame_header(header)
    assert payload_len == len(frame.payload)
    assert (width, height, codec, flags) == (360, 640, UI_CODEC_JPEG, 1)
    assert payload == frame.payload


def test_pack_auth_length_prefix() -> None:
    token = "a1b2c3d4"
    packed = pack_auth(token)
    assert packed[0] == len(token)
    assert packed[1:] == token.encode()


def test_ui_uri_candidates_prefer_control_peer() -> None:
    assert ui_uri_candidates(
        "tcp://192.168.11.98:9531",
        "192.168.162.63",
        "192.168.11.98",
        "2409:8a00:1a42:1481::1",
    ) == [
        "tcp://192.168.162.63:9531",
        "tcp://192.168.11.98:9531",
        "tcp://[2409:8a00:1a42:1481::1]:9531",
    ]


def test_ui_uri_candidates_dedupes_and_strips_zone() -> None:
    assert ui_uri_candidates("tcp://192.168.11.195:9531", "192.168.11.195") == [
        "tcp://192.168.11.195:9531"
    ]
    assert ui_uri_candidates(
        "tcp://[fe80::1%en0]:9531",
        "fe80::1%en0",
    ) == ["tcp://[fe80::1]:9531"]


@pytest.mark.asyncio
async def test_ui_stream_auth_and_one_frame() -> None:
    frame = UiFrame(320, 480, UI_CODEC_JPEG, 1, b"\xff\xd8\xff\xd9")
    token = "secret-token"

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            n = (await reader.readexactly(1))[0]
            got = (await reader.readexactly(n)).decode()
            if got != token:
                writer.write(b"\x01")
                await writer.drain()
                return
            writer.write(bytes([UI_AUTH_OK]))
            writer.write(pack_frame(frame))
            await writer.drain()
            await asyncio.sleep(0.05)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    stream = UiStream(f"tcp://127.0.0.1:{port}", token)
    try:
        await stream.connect()
        got = await stream.read_frame()
        assert got.width == 320 and got.height == 480
        assert got.is_jpeg and got.payload == frame.payload
    finally:
        await stream.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_ui_stream_auth_timeout_message() -> None:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(2)
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    stream = UiStream(f"tcp://127.0.0.1:{port}", "secret-token")
    try:
        with pytest.raises(UiStreamError, match=r"timeout waiting ui auth from 127.0.0.1:"):
            await stream.connect(timeout=0.2)
    finally:
        await stream.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_simulated_display_ui_start_and_frame() -> None:
    def fake_jpeg(width: int, height: int, title: str, subtitle: str) -> bytes:
        return b"\xff\xd8" + title.encode("utf-8") + b"\xff\xd9"

    display = SimulatedDisplay(
        name="演示屏",
        device_id="itest-display",
        port=19530,
        frame_factory=fake_jpeg,
    )
    await display.start()
    try:
        device = Device(id=display.id, control=f"tcp://127.0.0.1:{display.port}")
        session = DeviceSession(device, agent_id="alice")
        hello = await session.connect()
        assert "ui" not in hello
        assert device.has_ui is True
        occ = await session.occupy()
        assert occ["ok"] is True
        started = await session.call("ui.start", {"codec": "jpeg", "fps": 5, "max_width": 360})
        assert started["ok"] is True
        uri = started["ui"]
        token = session.occupy_token
        assert uri and token
        stream = UiStream(uri, token)
        await stream.connect()
        frame = await stream.read_frame(timeout=3.0)
        assert frame.is_jpeg
        assert frame.width == display.width
        await stream.close()
        stopped = await session.call("ui.stop")
        assert stopped["ok"] is True
        await session.release()
        await session.close()
    finally:
        await display.close()


def test_ui_start_args_pc_asks_device_max_width() -> None:
    device = Device(
        id="pc-1",
        type="pc",
        ops=[
            Op(
                name="ui.start",
                desc="start",
                args=[
                    OpArg(name="codec", type="string", enum=["jpeg"]),
                    OpArg(name="fps", type="int", min=1, max=30),
                    OpArg(name="max_width", type="int", min=240, max=1920, default=1280),
                ],
            )
        ],
    )
    assert _ui_start_args(device) == {"codec": "jpeg", "fps": 10, "max_width": 1920}


def test_ui_start_args_unknown_pc_defaults_to_1080p() -> None:
    device = Device(id="pc-2", type="pc")
    assert _ui_start_args(device)["max_width"] == 1920


def test_ui_start_args_phone_without_ops_stays_720() -> None:
    device = Device(id="phone-1", type="phone")
    assert _ui_start_args(device)["max_width"] == 720

"""type=agent presence 分流：agent 公告走 on_agent 回调，不进设备目录。

在线智能体 presence 设计：agent 公告是纯在场声明，无 control 端点，
不得混入设备目录。
"""

from __future__ import annotations

import asyncio

from bmahs.discover import Discovery
from bmahs.messages import PROTO, VERSION, dumps


def _announce(extra: dict[str, object]) -> bytes:
    msg: dict[str, object] = {
        "version": VERSION,
        "v": VERSION,
        "protocol": PROTO,
        "proto": PROTO,
        "kind": "announce",
        "timestamp": 12345,
        "ts": 12345,
        "id": "peer-1",
    }
    msg.update(extra)
    return dumps(msg)


def _agent_msg(agent_id: str = "agent-peer-1") -> dict[str, object]:
    return {
        "id": agent_id,
        "type": "agent",
        "name": "书房智能体",
        "app": "agent",
        "ver": "0.1.7",
        "host": "192.168.249.9",
    }


def _agent_datagram(agent_id: str = "agent-peer-1") -> bytes:
    return _announce(_agent_msg(agent_id))


def _device_datagram() -> bytes:
    return _announce({
        "id": "bt-spk-x",
        "type": "btspeaker",
        "name": "小米蓝牙",
        "control": "tcp://192.168.249.33:9604",
        "port": 9604,
    })


def _make() -> Discovery:
    return Discovery(agent_id="me", want="*", enable_bonjour=False)


def test_agent_announce_routed_to_handler_not_catalog() -> None:
    disc = _make()
    seen: list[dict] = []

    async def on_agent(msg: dict) -> None:
        seen.append(msg)

    disc.on_agent(on_agent)
    asyncio.run(disc._handle_datagram(_agent_datagram()))
    assert len(seen) == 1
    assert seen[0]["id"] == "agent-peer-1"
    assert seen[0]["type"] == "agent"
    assert seen[0]["name"] == "书房智能体"
    # 关键：presence 不进设备目录
    assert disc.catalog.list() == []


def test_agent_announce_self_ignored() -> None:
    disc = _make()
    seen: list[dict] = []

    async def on_agent(msg: dict) -> None:
        seen.append(msg)

    disc.on_agent(on_agent)
    asyncio.run(disc._handle_datagram(_agent_datagram(agent_id="me")))
    assert seen == []


def test_device_announce_does_not_fire_on_agent() -> None:
    disc = _make()
    seen: list[dict] = []

    async def on_agent(msg: dict) -> None:
        seen.append(msg)

    changed: list[str] = []

    async def on_change(device) -> None:
        changed.append(device.id)

    disc.on_agent(on_agent)
    disc.on_change(on_change)
    asyncio.run(disc._handle_datagram(_device_datagram()))
    assert seen == []
    assert changed == ["bt-spk-x"]
    assert [d.id for d in disc.catalog.list()] == ["bt-spk-x"]


def test_broadcast_without_start_is_noop() -> None:
    disc = _make()
    base = _agent_msg("whatever")
    base.update({"version": VERSION, "protocol": PROTO, "kind": "announce",
                 "timestamp": 1, "v": VERSION, "proto": PROTO, "ts": 1})
    disc.broadcast(base)  # 不应抛异常（socket 未开）

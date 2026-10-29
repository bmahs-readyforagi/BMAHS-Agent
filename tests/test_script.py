from __future__ import annotations

import asyncio

from bmahs.agent.script import MAX_CALLS, normalize_script, run_script
from bmahs.agent.tools import ToolRuntime
from bmahs.control import SessionPool
from bmahs.device import DeviceCatalog


def test_normalize_rejects_too_many_calls() -> None:
    err = normalize_script(
        {
            "repeat": MAX_CALLS,
            "steps": [
                {"device_id": "lamp", "action": "on"},
                {"device_id": "lamp", "action": "off"},
            ],
        }
    )
    assert isinstance(err, str)
    assert "最多" in err


def test_script_runs_mixed_devices_once() -> None:
    calls: list[tuple[str, str]] = []

    async def fake_call(device_id: str, action: str, args: dict) -> dict:
        calls.append((device_id, action))
        return {"ok": True, "action": action}

    result = asyncio.run(
        run_script(
            {
                "steps": [
                    {"device_id": "qqmusic-1", "action": "search", "args": {"q": "女儿"}},
                    {"device_id": "qqmusic-1", "action": "play"},
                    {"device_id": "bridge-1", "action": "route"},
                    {"device_id": "speaker-1", "action": "volume", "level": 40},
                ],
            },
            fake_call,
        )
    )
    assert result["ok"] is True
    assert result["repeat"] == 1
    assert calls == [
        ("qqmusic-1", "search"),
        ("qqmusic-1", "play"),
        ("bridge-1", "route"),
        ("speaker-1", "volume"),
    ]


def test_script_runs_each_step_through_control() -> None:
    calls: list[tuple[str, str]] = []

    async def fake_call(device_id: str, action: str, args: dict) -> dict:
        calls.append((device_id, action))
        assert args == {}
        return {"ok": True, "action": action, "lamp_on": action == "on"}

    result = asyncio.run(
        run_script(
            {
                "repeat": 3,
                "steps": [
                    {"device_id": "lamp", "action": "on"},
                    {"device_id": "lamp", "action": "off"},
                ],
            },
            fake_call,
        )
    )
    assert result["ok"] is True
    assert result["calls"] == 6
    assert calls == [("lamp", "on"), ("lamp", "off")] * 3
    assert result["last"]["lamp_on"] is False


def test_script_stops_on_control_failure() -> None:
    async def fake_call(device_id: str, action: str, args: dict) -> dict:
        if action == "off":
            return {"ok": False, "code": "busy", "error": "设备忙"}
        return {"ok": True, "action": action}

    result = asyncio.run(
        run_script(
            {
                "repeat": 5,
                "steps": [
                    {"device_id": "lamp", "action": "on"},
                    {"device_id": "lamp", "action": "off"},
                ],
            },
            fake_call,
        )
    )
    assert result["ok"] is False
    assert result["calls"] == 2
    assert result["failed_at"] == 2
    assert "忙" in result["error"]


def test_tool_script_uses_call() -> None:
    runtime = ToolRuntime(DeviceCatalog(), SessionPool(agent_id="t"), agent_id="t")
    seen: list[str] = []

    async def fake_call(device_id: str, action: str, args: dict) -> dict:
        seen.append(action)
        return {"ok": True, "action": action, "state": "online"}

    runtime._call = fake_call  # type: ignore[method-assign]
    result = asyncio.run(
        runtime.execute(
            "bmahs_script",
            {
                "repeat": 2,
                "steps": [{"device_id": "lamp", "action": "on"}],
            },
        )
    )
    assert result["ok"] is True
    assert result["calls"] == 2
    assert seen == ["on", "on"]

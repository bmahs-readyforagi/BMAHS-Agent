from __future__ import annotations

from typing import Any

import pytest

from bmahs.agent.config import LlmConfig, Settings
from bmahs.agent.llm import FailoverLlmClient, LlmError


def test_migrates_legacy_llm_block() -> None:
    settings = Settings.model_validate(
        {"llm": {"base_url": "http://x/v1", "model": "alpha", "api_key": "k"}}
    )
    assert len(settings.llms) == 1
    assert settings.llms[0].model == "alpha"
    assert settings.llm.model == "alpha"
    assert settings.model_label() == "alpha"


def test_call_order_skips_disabled() -> None:
    settings = Settings.model_validate(
        {
            "llms": [
                {"name": "one", "model": "a", "enabled": False},
                {"name": "two", "model": "b", "enabled": True},
                {"name": "three", "model": "c", "enabled": True},
            ]
        }
    )
    assert [c.model for c in settings.llm_chain()] == ["b", "c"]
    assert settings.llm.model == "b"
    assert settings.model_label() == "b → c"


class _FakeClient:
    def __init__(self, config: LlmConfig, events: list[dict[str, Any]]) -> None:
        self.config = config
        self._events = events
        self.calls = 0

    async def chat_stream(self, messages, tools=None):  # type: ignore[no-untyped-def]
        self.calls += 1
        for event in self._events:
            yield event

    async def chat(self, messages, tools=None, *, stream: bool = False):  # type: ignore[no-untyped-def]
        self.calls += 1
        for event in self._events:
            if event.get("type") == "error":
                raise LlmError(event.get("message") or "error")
            if event.get("type") == "text":
                return {"content": event["text"]}
        return {}


@pytest.mark.asyncio
async def test_failover_forwards_llm_time_before_switching() -> None:
    first = _FakeClient(
        LlmConfig(name="down", model="a"),
        [
            {"type": "llm_time", "model": "a", "total_ms": 12000, "ok": False},
            {"type": "error", "message": "boom"},
        ],
    )
    second = _FakeClient(
        LlmConfig(name="up", model="b"),
        [{"type": "text", "text": "ok"}],
    )
    client = FailoverLlmClient(clients=[first, second])  # type: ignore[arg-type]
    events = [event async for event in client.chat_stream([])]
    assert events[0]["type"] == "llm_time"
    assert events[0]["total_ms"] == 12000
    assert events[1]["type"] == "failover"
    assert events[2]["type"] == "model"
    assert events[3] == {"type": "text", "text": "ok"}
    assert second.calls == 1


@pytest.mark.asyncio
async def test_failover_uses_next_profile() -> None:
    first = _FakeClient(
        LlmConfig(name="down", model="a"),
        [{"type": "error", "message": "boom"}],
    )
    second = _FakeClient(
        LlmConfig(name="up", model="b"),
        [{"type": "text", "text": "ok"}],
    )
    client = FailoverLlmClient(clients=[first, second])  # type: ignore[arg-type]
    events = [event async for event in client.chat_stream([])]
    assert first.calls == 1
    assert second.calls == 1
    assert events[0]["type"] == "failover"
    assert events[1]["type"] == "model"
    assert events[1]["model"] == "b"
    assert events[2] == {"type": "text", "text": "ok"}
    assert client.config.model == "b"


@pytest.mark.asyncio
async def test_failover_does_not_switch_after_output() -> None:
    first = _FakeClient(
        LlmConfig(name="partial", model="a"),
        [{"type": "text", "text": "hi"}, {"type": "error", "message": "cut"}],
    )
    second = _FakeClient(LlmConfig(name="up", model="b"), [{"type": "text", "text": "nope"}])
    client = FailoverLlmClient(clients=[first, second])  # type: ignore[arg-type]
    events = [event async for event in client.chat_stream([])]
    assert second.calls == 0
    assert events == [
        {"type": "model", "model": "a", "label": "partial"},
        {"type": "text", "text": "hi"},
        {"type": "error", "message": "cut"},
    ]


@pytest.mark.asyncio
async def test_failover_configured_model_not_reported_as_missing() -> None:
    first = _FakeClient(LlmConfig(name="empty", model="GLM5.3"), [])
    client = FailoverLlmClient(clients=[first])  # type: ignore[arg-type]
    events = [event async for event in client.chat_stream([])]
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "未配置" not in events[0]["message"]
    assert "没有返回内容" in events[0]["message"]

"""General-purpose LLM agent loop with BMAHS tools."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Awaitable

from bmahs.agent.llm import FailoverLlmClient, LlmClient, LlmError
from bmahs.agent.locale import user_language_rule
from bmahs.agent.soul import (
    UNLIMITED_LEASE_CONFIRM_LABEL,
    build_system_prompt,
    tool_requests_unlimited_occupy,
)
from bmahs.agent.todo import TaskBoard
from bmahs.agent.tools import SYSTEM_PROMPT, ToolRuntime, action_from_tool, catalog_prompt
from bmahs.control import SessionPool, public_for_log
from bmahs.device import DeviceCatalog
from bmahs.discover import Discovery

log = logging.getLogger("bmahs.agent.runtime")


def _preview_args(raw_args: str | dict[str, Any], *, limit: int = 800) -> str:
    try:
        parsed: Any = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        text = json.dumps(public_for_log(parsed), ensure_ascii=False)
    except Exception:  # noqa: BLE001
        text = str(raw_args)
    return text if len(text) <= limit else text[:limit] + "…"


class AgentRuntime:
    def __init__(
        self,
        *,
        llm: LlmClient | FailoverLlmClient,
        catalog: DeviceCatalog,
        discovery: Discovery,
        pool: SessionPool,
        agent_id: str,
        auto_release: bool = True,
    ) -> None:
        self.llm = llm
        self.catalog = catalog
        self.discovery = discovery
        self.pool = pool
        self.auto_release = auto_release
        self.todo = TaskBoard()
        self.tools = ToolRuntime(
            catalog,
            pool,
            discover_cb=self._rediscover,
            agent_id=agent_id,
            todo=self.todo,
        )
        self.history: list[dict[str, Any]] = []

    async def _rediscover(self, want: str) -> None:
        await self.discovery.hard_rediscover(want, restart_bonjour=True)

    def _system_content(self) -> str:
        return (
            user_language_rule()
            + "\n"
            + build_system_prompt(SYSTEM_PROMPT)
            + "\n\n"
            + catalog_prompt(self.catalog.list())
            + "\n\n"
            + self.todo.prompt_block()
        )

    def _messages(self, user_text: str) -> list[dict[str, Any]]:
        # 把系统指令与设备目录合并成一条 system 消息并置于首位。
        # 部分推理后端（如 vLLM 部署的 Qwen 系列）严格要求 system 必须且只能
        # 位于 messages 数组第一条，出现第二条 system 会报
        # "System message must be at the beginning."
        return [
            {"role": "system", "content": self._system_content()},
            *self.history,
            {"role": "user", "content": user_text},
        ]

    def reset(self) -> None:
        self.history.clear()
        self.todo.clear()

    async def run(
        self,
        user_text: str,
        *,
        confirm: Callable[[str, str], Awaitable[bool]] | None = None,
        max_rounds: int = 8,
    ) -> AsyncIterator[dict[str, Any]]:
        self.todo.clear()
        messages = self._messages(user_text)
        self.tools.reset_turn()
        assistant_text: list[str] = []
        log.info("chat start chars=%s preview=%s", len(user_text), user_text[:200])
        try:
            round_no = 0
            continues = 0
            llm_failed = False
            while True:
                for _ in range(max_rounds):
                    round_no += 1
                    messages[0]["content"] = self._system_content()
                    log.debug(
                        "llm round %s model=%s",
                        round_no,
                        getattr(self.llm, "config", None) and self.llm.config.model,
                    )
                    streamed = False
                    tool_calls: list[dict[str, Any]] | None = None
                    text_parts: list[str] = []
                    tools = self.tools.llm_tools()
                    cfg = getattr(self.llm, "config", None)
                    yield {
                        "type": "llm_time",
                        "status": "start",
                        "round": round_no,
                        "model": getattr(cfg, "model", "") if cfg is not None else "",
                        "messages": len(messages),
                    }
                    async for event in self.llm.chat_stream(messages, tools):
                        if event["type"] == "llm_time":
                            timed = {
                                **event,
                                "status": "done",
                                "round": round_no,
                                "messages": len(messages),
                            }
                            log.info(
                                "llm time round=%s model=%s messages=%s ttft_ms=%s total_ms=%s ok=%s",
                                round_no,
                                timed.get("model"),
                                len(messages),
                                timed.get("ttft_ms"),
                                timed.get("total_ms"),
                                timed.get("ok"),
                            )
                            yield timed
                            continue
                        streamed = True
                        if event["type"] == "text":
                            text_parts.append(event["text"])
                            yield {"type": "text", "text": event["text"]}
                        elif event["type"] == "tool_calls":
                            tool_calls = event["tool_calls"]
                        elif event["type"] == "model":
                            yield event
                        elif event["type"] == "failover":
                            log.info("llm failover %s", event.get("message"))
                            yield event
                        elif event["type"] == "error":
                            log.error("llm stream error %s", event.get("message"))
                            yield event
                            llm_failed = True
                            break
                    if llm_failed:
                        break
                    if not streamed:
                        started = time.perf_counter()
                        try:
                            message = await self.llm.chat(messages, tools)
                        except LlmError as exc:
                            total_ms = max(0, int((time.perf_counter() - started) * 1000))
                            log.error("llm error %s total_ms=%s", exc, total_ms)
                            yield {
                                "type": "llm_time",
                                "status": "done",
                                "round": round_no,
                                "model": getattr(cfg, "model", "") if cfg is not None else "",
                                "messages": len(messages),
                                "total_ms": total_ms,
                                "ok": False,
                            }
                            yield {"type": "error", "message": str(exc)}
                            llm_failed = True
                            break
                        total_ms = max(0, int((time.perf_counter() - started) * 1000))
                        log.info(
                            "llm time round=%s model=%s messages=%s total_ms=%s ok=True",
                            round_no,
                            getattr(cfg, "model", "") if cfg is not None else "",
                            len(messages),
                            total_ms,
                        )
                        yield {
                            "type": "llm_time",
                            "status": "done",
                            "round": round_no,
                            "model": getattr(cfg, "model", "") if cfg is not None else "",
                            "messages": len(messages),
                            "ttft_ms": total_ms,
                            "total_ms": total_ms,
                            "ok": True,
                        }
                        cfg = getattr(self.llm, "config", None)
                        if cfg is not None:
                            yield {
                                "type": "model",
                                "model": getattr(cfg, "model", "") or "",
                                "label": cfg.label() if hasattr(cfg, "label") else "",
                            }
                        if message.get("content"):
                            yield {"type": "text", "text": message["content"]}
                            text_parts.append(message["content"])
                        tool_calls = message.get("tool_calls")
                    content = "".join(text_parts)
                    if content:
                        assistant_text.append(content)
                    if not tool_calls:
                        break
                    messages.append(
                        {
                            "role": "assistant",
                            "content": content or None,
                            "tool_calls": tool_calls,
                        }
                    )
                    for call in tool_calls:
                        fn = call.get("function") or {}
                        name = fn.get("name") or ""
                        raw_args = fn.get("arguments") or "{}"
                        log.info("tool call %s %s", name, _preview_args(raw_args))
                        yield {
                            "type": "tool",
                            "name": name,
                            "arguments": raw_args,
                            "status": "running",
                        }
                        parsed: dict[str, Any]
                        parse_failed = False
                        try:
                            parsed = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                            if not isinstance(parsed, dict):
                                parsed = {}
                                parse_failed = True
                        except json.JSONDecodeError:
                            parsed = {}
                            parse_failed = True
                        if parse_failed and name == "bmahs_todo":
                            from bmahs.agent.todo import (
                                TODO_JSON_TRUNCATED_ERROR,
                                salvage_todo_args,
                            )

                            salvaged = salvage_todo_args(
                                raw_args if isinstance(raw_args, str) else ""
                            )
                            if salvaged is not None:
                                parsed = salvaged
                                parse_failed = False
                            else:
                                result = {"ok": False, "error": TODO_JSON_TRUNCATED_ERROR}
                                yield {"type": "tool_result", "name": name, "result": result}
                                messages.append(
                                    {
                                        "role": "tool",
                                        "tool_call_id": call.get("id") or name,
                                        "content": json.dumps(result, ensure_ascii=False),
                                    }
                                )
                                continue
                        if confirm is not None:
                            target = action_from_tool(name, parsed)
                            if target is not None:
                                device_id, action = target
                                device = self.catalog.get(device_id)
                                need_confirm = bool(
                                    device
                                    and device.security
                                    and action in device.security.confirm
                                )
                                confirm_label = action
                                if (
                                    tool_requests_unlimited_occupy(action, parsed)
                                    and self.tools.pool.max_occupy_ttl >= 9999
                                ):
                                    need_confirm = True
                                    confirm_label = UNLIMITED_LEASE_CONFIRM_LABEL
                                if need_confirm:
                                    ok = await confirm(device_id, confirm_label)
                                    if not ok:
                                        result = {
                                            "ok": False,
                                            "code": "denied",
                                            "error": "用户拒绝确认",
                                        }
                                        yield {"type": "tool_result", "name": name, "result": result}
                                        messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.get("id") or name,
                                                "content": json.dumps(result, ensure_ascii=False),
                                            }
                                        )
                                        continue
                                    if name == "bmahs_call":
                                        args_obj = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
                                        args_obj = dict(args_obj)
                                        args_obj["_confirmed"] = True
                                        parsed["args"] = args_obj
                                    else:
                                        parsed["_confirmed"] = True
                                    raw_args = json.dumps(parsed, ensure_ascii=False)
                        result = await self.tools.execute(name, raw_args)
                        log.info(
                            "tool result %s %s",
                            name,
                            _preview_args(result if isinstance(result, dict) else {"value": result}),
                        )
                        yield {"type": "tool_result", "name": name, "result": result}
                        if name == "bmahs_todo" and isinstance(result, dict) and result.get("ok"):
                            yield {"type": "todo", "status": "updated", "board": self.todo.as_dict()}
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.get("id") or name,
                                "content": json.dumps(result, ensure_ascii=False),
                            }
                        )
                else:
                    # for-loop exhausted max_rounds with tools still coming
                    pass
                if llm_failed:
                    break
                if self.todo.has_open_steps():
                    continues += 1
                    nudge = self.todo.continue_prompt()
                    nxt = self.todo.next_step()
                    log.info(
                        "todo continue %s next=%s",
                        continues,
                        nxt.id if nxt is not None else "-",
                    )
                    yield {
                        "type": "todo",
                        "status": "continue",
                        "text": nudge,
                        "board": self.todo.as_dict(),
                    }
                    messages.append({"role": "user", "content": nudge})
                    continue
                break
            if not llm_failed:
                final = "".join(assistant_text).strip()
                self.history.append({"role": "user", "content": user_text})
                if final:
                    self.history.append({"role": "assistant", "content": final})
                if len(self.history) > 40:
                    self.history = self.history[-40:]
                log.info("chat done chars=%s rounds=%s continues=%s", len(final), round_no, continues)
            yield {"type": "done"}
        except asyncio.CancelledError:
            log.info("chat cancelled")
            raise
        except Exception:
            log.exception("chat failed")
            raise
        finally:
            if self.auto_release:
                await self.tools.release_turn()

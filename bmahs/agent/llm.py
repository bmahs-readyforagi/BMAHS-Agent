"""OpenAI-compatible chat client (Ollama / OpenAI / DeepSeek / 任意兼容网关)."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from bmahs.agent.config import LlmConfig

log = logging.getLogger("bmahs.agent.llm")


class LlmError(RuntimeError):
    pass


class LlmClient:
    def __init__(self, config: LlmConfig) -> None:
        self.config = config

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _llm_time(self, started: float, first_at: float | None, *, ok: bool) -> dict[str, Any]:
        now = time.perf_counter()
        event: dict[str, Any] = {
            "type": "llm_time",
            "model": self.config.model,
            "label": self.config.label(),
            "total_ms": max(0, int((now - started) * 1000)),
            "ok": ok,
        }
        if first_at is not None:
            event["ttft_ms"] = max(0, int((first_at - started) * 1000))
        return event

    def _url(self, path: str) -> str:
        return self.config.base_url.rstrip("/") + path

    async def list_models(self) -> list[str]:
        names: list[str] = []
        async with httpx.AsyncClient(timeout=8.0) as client:
            # Ollama native
            origin = self.config.base_url.rstrip("/")
            if origin.endswith("/v1"):
                origin = origin[: -len("/v1")]
            try:
                resp = await client.get(origin + "/api/tags")
                if resp.status_code == 200:
                    payload = resp.json()
                    for item in payload.get("models") or []:
                        name = item.get("name")
                        if name:
                            names.append(str(name))
            except httpx.HTTPError:
                pass
            try:
                resp = await client.get(self._url("/models"), headers=self._headers())
                if resp.status_code == 200:
                    payload = resp.json()
                    for item in payload.get("data") or []:
                        ident = item.get("id")
                        if ident and ident not in names:
                            names.append(str(ident))
            except httpx.HTTPError:
                pass
        return names

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        stream: bool = False,
    ) -> dict[str, Any]:
        if not self.config.model:
            raise LlmError("未配置模型。请在设置中填写模型名，或先启动 Ollama。")
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": stream,
        }
        if tools:
            body["tools"] = tools
            # Omit tool_choice: many OpenAI-compatible servers (vLLM without
            # --enable-auto-tool-choice) reject tool_choice="auto" with HTTP 400.
            # Servers that support tools default to auto when tools are present.
        log.info(
            "chat model=%s messages=%s tools=%s stream=%s",
            self.config.model,
            len(messages),
            bool(tools),
            stream,
        )
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(
                    self._url("/chat/completions"),
                    headers=self._headers(),
                    json=body,
                )
        except httpx.HTTPError as exc:
            log.warning("chat connect failed model=%s: %s", self.config.model, exc)
            raise LlmError(f"无法连接模型服务 {self.config.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            log.warning("chat http %s model=%s: %s", resp.status_code, self.config.model, resp.text[:200])
            raise LlmError(f"模型接口错误 {resp.status_code}: {resp.text[:400]}")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LlmError("模型返回为空")
        return choices[0].get("message") or {}

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield {type: text|tool_calls|error, ...} then stop."""
        if not self.config.model:
            yield {"type": "error", "message": "未配置模型。请在设置中填写模型名。"}
            return
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": True,
        }
        if tools:
            body["tools"] = tools
            # Omit tool_choice: many OpenAI-compatible servers (vLLM without
            # --enable-auto-tool-choice) reject tool_choice="auto" with HTTP 400.
            # Servers that support tools default to auto when tools are present.
        log.info(
            "chat_stream model=%s messages=%s tools=%s",
            self.config.model,
            len(messages),
            bool(tools),
        )
        started = time.perf_counter()
        first_at: float | None = None
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST",
                    self._url("/chat/completions"),
                    headers=self._headers(),
                    json=body,
                ) as resp:
                    if resp.status_code >= 400:
                        text = (await resp.aread()).decode("utf-8", errors="replace")
                        log.warning(
                            "chat_stream http %s model=%s: %s",
                            resp.status_code,
                            self.config.model,
                            text[:200],
                        )
                        yield self._llm_time(started, first_at, ok=False)
                        yield {"type": "error", "message": f"模型接口错误 {resp.status_code}: {text[:400]}"}
                        return
                    tool_acc: dict[int, dict[str, Any]] = {}
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        import json

                        try:
                            chunk = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        choice = (chunk.get("choices") or [{}])[0]
                        delta = choice.get("delta") or {}
                        if delta.get("content") or delta.get("tool_calls"):
                            if first_at is None:
                                first_at = time.perf_counter()
                        if delta.get("content"):
                            yield {"type": "text", "text": delta["content"]}
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index") or 0)
                            slot = tool_acc.setdefault(
                                idx,
                                {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                            )
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                cur = slot["function"]["arguments"]
                                name = slot["function"].get("name") or ""
                                chunk = fn["arguments"]
                                if name == "bmahs_todo" and len(cur) >= 1200:
                                    pass
                                elif name == "bmahs_todo" and len(cur) + len(chunk) > 1200:
                                    slot["function"]["arguments"] = cur + chunk[: max(0, 1200 - len(cur))]
                                else:
                                    slot["function"]["arguments"] += chunk
                    if tool_acc:
                        calls = [tool_acc[i] for i in sorted(tool_acc)]
                        yield {"type": "tool_calls", "tool_calls": calls}
                    yield self._llm_time(started, first_at, ok=True)
        except httpx.HTTPError as exc:
            log.warning("chat_stream connect failed model=%s: %s", self.config.model, exc)
            yield self._llm_time(started, first_at, ok=False)
            yield {"type": "error", "message": f"无法连接模型服务: {exc}"}


class FailoverLlmClient:
    """Try LLM profiles in list order; on a clean failure, use the next one."""

    def __init__(
        self,
        configs: list[LlmConfig] | None = None,
        *,
        clients: list[LlmClient] | None = None,
    ) -> None:
        if clients is not None:
            self._clients = clients or [LlmClient(LlmConfig())]
        else:
            enabled = [cfg for cfg in (configs or []) if cfg.enabled]
            self._clients = [LlmClient(cfg) for cfg in enabled] or [LlmClient(LlmConfig())]
        self.config = self._clients[0].config

    async def list_models(self) -> list[str]:
        return await self._clients[0].list_models()

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        stream: bool = False,
    ) -> dict[str, Any]:
        last_error: LlmError | None = None
        for client in self._clients:
            log.info("try llm %s", client.config.label())
            try:
                result = await client.chat(messages, tools, stream=stream)
            except LlmError as exc:
                log.warning("llm failed %s: %s", client.config.label(), exc)
                last_error = exc
                continue
            self.config = client.config
            return result
        raise last_error or _exhausted_fallback_error(self._clients)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        last_error: dict[str, Any] | None = None
        for index, client in enumerate(self._clients):
            produced = False
            async for event in client.chat_stream(messages, tools):
                if event.get("type") == "llm_time":
                    yield event
                    continue
                if event.get("type") == "error" and not produced:
                    log.warning("llm stream failed %s: %s", client.config.label(), event.get("message"))
                    last_error = event
                    break
                if not produced and index > 0:
                    log.info("llm failover to %s", client.config.label())
                    yield {
                        "type": "failover",
                        "model": client.config.model,
                        "label": client.config.label(),
                        "message": f"改用 {client.config.label()}",
                    }
                if not produced:
                    yield {
                        "type": "model",
                        "model": client.config.model,
                        "label": client.config.label(),
                    }
                produced = True
                self.config = client.config
                yield event
            else:
                if produced:
                    return
                last_error = last_error or {
                    "type": "error",
                    "message": f"{client.config.label()} 没有返回内容",
                }
                continue
            if produced:
                return
        yield last_error or _exhausted_fallback_event(self._clients)


def _has_configured_model(clients: list[LlmClient]) -> bool:
    return any((c.config.model or "").strip() for c in clients)


def _exhausted_fallback_error(clients: list[LlmClient]) -> LlmError:
    if _has_configured_model(clients):
        return LlmError("模型调用失败，请稍后重试")
    return LlmError("未配置模型。请在设置中添加模型。")


def _exhausted_fallback_event(clients: list[LlmClient]) -> dict[str, Any]:
    return {"type": "error", "message": str(_exhausted_fallback_error(clients))}

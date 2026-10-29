"""TCP control channel: hello, occupy, token, JSON-RPC 2.0 / legacy actions.

``bmahs/1.2`` devices speak JSON-RPC 2.0 (one JSON object per line). Older
1.1 / 1.0 devices keep the ``{action, ok}`` envelope. The envelope is detected
from the actual ``hello`` line on connect (§19) — never assumed from the
announced ``protocol`` string alone.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, NoReturn

from bmahs.device import Device, split_row_key
from bmahs.messages import (
    control_json_status,
    is_jsonrpc_envelope,
    jsonrpc_error_body,
    jsonrpc_request,
    jsonrpc_result_body,
    loads_json_obj,
    parse_control_uri,
)
from bmahs.protocol import (
    DEFAULT_AGENT_ID,
    DEFAULT_LEASE_SEC,
    MAX_TCP_BYTES,
    READONLY_ACTIONS,
    clamp_occupy_ttl,
)
from bmahs.token_store import load_token, save_token

log = logging.getLogger("bmahs.control")

TOKEN_KEYS = frozenset({"token"})
# Protocol fields that are Unix epoch seconds (not durations like lease_sec).
_UNIX_TS_KEYS = frozenset({"until", "ts"})


def _exc_text(exc: BaseException) -> str:
    text = str(exc).strip()
    return text if text else type(exc).__name__


def strip_secret(obj: Any) -> Any:
    """Drop occupy tokens before anything leaves the control layer."""
    if isinstance(obj, dict):
        return {k: strip_secret(v) for k, v in obj.items() if k not in TOKEN_KEYS}
    if isinstance(obj, list):
        return [strip_secret(x) for x in obj]
    return obj


def format_unix_ts(value: Any) -> Any:
    """Convert a Unix-second timestamp to local ``YYYY-MM-DD HH:MM:SS`` for logs.

    ``until=0`` means unlimited lease (protocol sentinel) — keep as 0.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value
    if value <= 0:
        return 0
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    except (OverflowError, OSError, ValueError):
        return value


def public_for_log(obj: Any, *, keep_token: bool = False) -> Any:
    """Render Unix timestamp fields as human-readable datetimes.

    Occupy tokens are stripped by default; pass ``keep_token=True`` only for
    temporary UI debugging (see ``bmahs.debug_flags.SHOW_TOKEN_IN_CHAT``).
    """
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if key in TOKEN_KEYS and not keep_token:
                continue
            if key in _UNIX_TS_KEYS:
                out[key] = format_unix_ts(value)
            else:
                out[key] = public_for_log(value, keep_token=keep_token)
        return out
    if isinstance(obj, list):
        return [public_for_log(x, keep_token=keep_token) for x in obj]
    return obj


class ControlError(RuntimeError):
    def __init__(
        self,
        message: str,
        payload: dict[str, Any] | None = None,
        *,
        identity: bool = False,
    ) -> None:
        super().__init__(message)
        self.payload = payload or {}
        # True when hello.id disagrees with the id we connected as.
        # That is a bad publish, not a transport failure.
        self.identity = identity


def is_transport_error(exc: BaseException) -> bool:
    if isinstance(exc, ControlError):
        text = str(exc).lower()
        return (
            "connect failed" in text
            or "connection reset" in text
            or "timed out" in text
            or "timeout waiting" in text
            or "first line was not hello" in text
        )
    return isinstance(
        exc,
        (ConnectionError, TimeoutError, OSError, asyncio.IncompleteReadError),
    )


class DeviceSession:
    """One TCP session to a device.

    Occupy tokens survive TCP disconnect and agent restart (persisted locally),
    so release still works when the device has no cancel-occupy UI.
    """

    def __init__(
        self,
        device: Device,
        *,
        agent_id: str = DEFAULT_AGENT_ID,
        max_occupy_ttl: int = DEFAULT_LEASE_SEC,
    ) -> None:
        self.device = device
        self.agent_id = agent_id
        self.max_occupy_ttl = int(max_occupy_ttl)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._token: str | None = load_token(agent_id, device.row_key) or load_token(
            agent_id, device.id
        )
        self._peer_host: str | None = None
        self._local_host: str | None = None
        # Envelope detected from the last successful hello: JSON-RPC 2.0 or legacy.
        self._jsonrpc: bool | None = device.uses_jsonrpc or None
        self._req_id = 0
        self._lock = asyncio.Lock()

    @property
    def occupied(self) -> bool:
        return self._token is not None

    @property
    def occupy_token(self) -> str | None:
        return self._token

    @property
    def peer_host(self) -> str | None:
        return self._peer_host

    @property
    def local_host(self) -> str | None:
        return self._local_host

    @property
    def uses_jsonrpc(self) -> bool:
        if self._jsonrpc is not None:
            return self._jsonrpc
        return self.device.uses_jsonrpc

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _remember_token(self, token: str | None) -> None:
        self._token = token if token else None
        save_token(self.agent_id, self.device.row_key, self._token)

    def reload_token(self) -> str | None:
        """Refresh in-memory token from the on-disk store (e.g. after reconnect)."""
        stored = load_token(self.agent_id, self.device.row_key) or load_token(
            self.agent_id, self.device.id
        )
        if stored:
            self._token = stored
        return self._token

    async def connect(self) -> dict[str, Any]:
        async with self._lock:
            try:
                return await self._connect_unlocked()
            except ControlError:
                raise
            except (ConnectionError, TimeoutError, OSError, asyncio.IncompleteReadError) as exc:
                await self._lost(exc)

    async def probe_hello(self, *, timeout: float = 3.0) -> dict[str, Any]:
        """Force a fresh TCP hello. Exclusive with ``call`` / ``connect``.

        Used by reachability checks so they never ``close`` a socket another
        coroutine is still reading.
        """
        async with self._lock:
            await self._close_unlocked()
            try:
                return await asyncio.wait_for(self._connect_unlocked(), timeout=timeout)
            except ControlError:
                raise
            except (ConnectionError, TimeoutError, OSError, asyncio.IncompleteReadError) as exc:
                await self._lost(exc)

    async def _connect_unlocked(self) -> dict[str, Any]:
        if self._writer is not None:
            transport = self._writer.transport
            if transport is not None and not transport.is_closing():
                return self.device.hello or {}
            await self._close_unlocked()
        control = self.device.control
        if not control:
            raise ControlError("device has no control uri")
        host, port, family = parse_control_uri(control)
        try:
            reader, writer = await self._open(host, port, family)
        except OSError as exc:
            # Dual-stack fallback: try the other address if present.
            alt = self._alt_control()
            if alt is None:
                await self._lost(exc)
            host, port, family = parse_control_uri(alt)
            try:
                reader, writer = await self._open(host, port, family)
            except OSError as exc2:
                await self._lost(exc2)
        self._reader = reader
        self._writer = writer
        self._remember_endpoints(writer, host)
        log.info("connected %s %s", self.device.id, control)
        first = await self._read_obj()
        hello, jsonrpc = self._parse_hello(first)
        if hello is None:
            payload = first if isinstance(first, dict) else None
            await self._close_unlocked()
            self.device.mark_unreachable()
            raise ControlError("first line was not hello", payload)
        self._jsonrpc = jsonrpc
        hello_id = str(hello.get("id") or "")
        if hello_id and hello_id != self.device.id:
            log.warning(
                "hello id mismatch device=%s hello=%s control=%s",
                self.device.id,
                hello_id,
                control,
            )
            await self._close_unlocked()
            raise ControlError(
                f"hello id mismatch: expected {self.device.id}, got {hello_id}",
                identity=True,
            )
        self.device.apply_hello(hello)
        return hello

    @staticmethod
    def _parse_hello(first: Any) -> tuple[dict[str, Any] | None, bool]:
        """Return ``(normalized_hello, uses_jsonrpc)`` or ``(None, False)``.

        A 1.2 device sends ``{"jsonrpc":"2.0","method":"hello","params":{...}}``
        (no ``id``); a 1.1/1.0 device sends ``{"action":"hello", ...}``.
        """
        if not isinstance(first, dict):
            return None, False
        if is_jsonrpc_envelope(first):
            if first.get("method") != "hello":
                return None, False
            params = first.get("params")
            params = dict(params) if isinstance(params, dict) else {}
            params.pop("token", None)
            body = {"ok": True, "action": "hello", **params}
            return body, True
        if first.get("action") == "hello":
            body = dict(first)
            body.pop("token", None)
            return body, False
        return None, False

    async def _open(
        self, host: str, port: int, family: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.wait_for(
            asyncio.open_connection(host, port, family=family, limit=MAX_TCP_BYTES),
            timeout=4.0,
        )

    def _alt_control(self) -> str | None:
        d = self.device
        if d.ipv6 and d.port and d.ip:
            if d.control.startswith("tcp://[") is False:
                return f"tcp://[{d.ipv6}]:{d.port}"
            return f"tcp://{d.ip}:{d.port}"
        return None

    def _remember_endpoints(self, writer: asyncio.StreamWriter, fallback_host: str) -> None:
        self._peer_host = fallback_host.split("%", 1)[0]
        self._local_host = None
        sock = writer.get_extra_info("socket")
        if sock is None:
            return
        try:
            peer = sock.getpeername()[0]
            local = sock.getsockname()[0]
        except OSError:
            return
        if isinstance(peer, str) and peer:
            self._peer_host = peer.split("%", 1)[0]
        if isinstance(local, str) and local:
            self._local_host = local.split("%", 1)[0]

    async def close(self) -> None:
        """Drop the TCP socket only — keep occupy token for reconnect / release."""
        async with self._lock:
            await self._close_unlocked()

    async def _close_unlocked(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        self._peer_host = None
        self._local_host = None
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _lost(self, exc: BaseException) -> NoReturn:
        self.device.mark_unreachable()
        await self._close_unlocked()
        log.warning("control lost %s: %s", self.device.id, _exc_text(exc))
        raise ControlError(f"connect failed: {_exc_text(exc)}") from exc

    async def call(
        self, action: str, args: dict[str, Any] | None = None, *, timeout: float = 8.0
    ) -> dict[str, Any]:
        async with self._lock:
            try:
                return await self._call(action, args, timeout=timeout)
            except ControlError:
                raise
            except (ConnectionError, TimeoutError, OSError, asyncio.IncompleteReadError) as exc:
                await self._lost(exc)

    async def _call(
        self, action: str, args: dict[str, Any] | None = None, *, timeout: float = 8.0
    ) -> dict[str, Any]:
        await self._connect_unlocked()
        fields: dict[str, Any] = {}
        if args:
            for key, value in args.items():
                if key in {"action", "agent", "token"}:
                    continue
                fields[key] = value
        # Hard ceiling: every occupy must carry an explicit capped ttl.
        # Omitting ttl lets many devices default to 9999 (unlimited).
        if action == "occupy":
            raw = fields.get("ttl")
            try:
                requested = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                requested = None
            lease = clamp_occupy_ttl(requested, cap=self.max_occupy_ttl)
            if raw is not None and requested is not None and lease != requested:
                log.info(
                    "occupy ttl clamped %s → %s (cap=%s) on %s",
                    requested,
                    lease,
                    self.max_occupy_ttl,
                    self.device.id,
                )
            elif raw is None:
                log.info(
                    "occupy ttl missing → inject %s (cap=%s) on %s",
                    lease,
                    self.max_occupy_ttl,
                    self.device.id,
                )
            fields["ttl"] = lease

        send_token = bool(
            self._token and action not in READONLY_ACTIONS and self.device.requires_occupy
        )
        if self.uses_jsonrpc:
            reply = await self._call_jsonrpc(action, fields, timeout=timeout)
        else:
            reply = await self._call_legacy(action, fields, send_token=send_token, timeout=timeout)
        log.info(
            "recv %s action=%s ok=%s code=%s body=%s",
            self.device.id,
            action,
            reply.get("ok"),
            reply.get("code"),
            public_for_log(reply),
        )
        token = reply.get("token")
        if isinstance(token, str) and token and action not in READONLY_ACTIONS:
            self._remember_token(token)
        if action == "release" and reply.get("ok") is True:
            self._remember_token(None)
        # Only drop a local token when the device rejected the token we actually sent.
        if (
            reply.get("ok") is False
            and reply.get("code") == "unauthorized"
            and send_token
        ):
            self._remember_token(None)
        return reply

    async def _call_legacy(
        self,
        action: str,
        fields: dict[str, Any],
        *,
        send_token: bool,
        timeout: float,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"action": action, "agent": self.agent_id, **fields}
        if send_token:
            payload["token"] = self._token
        await self._write_obj(payload)
        log.info("send %s %s", self.device.id, public_for_log(payload))
        reply = await self._read_obj(timeout)
        if not isinstance(reply, dict):
            raise ControlError("invalid reply")
        return reply

    async def _call_jsonrpc(
        self, action: str, fields: dict[str, Any], *, timeout: float
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"agent": self.agent_id, **fields}
        if (
            self._token
            and action not in READONLY_ACTIONS
            and self.device.requires_occupy
        ):
            params["token"] = self._token
        req_id = self._next_id()
        payload = jsonrpc_request(req_id, action, params)
        await self._write_obj(payload)
        log.info("send %s %s", self.device.id, public_for_log(payload))
        message = await self._read_reply(req_id, timeout)
        if "error" in message:
            return jsonrpc_error_body(action, message.get("error"))
        return jsonrpc_result_body(action, message.get("result"))

    async def _read_reply(self, req_id: int, timeout: float) -> dict[str, Any]:
        """Read until the response matching ``req_id``; apply notifications in between."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                await self._fail_read("timeout waiting for device reply", unreachable=True)
            message = await self._read_obj(remaining)
            if not isinstance(message, dict):
                await self._fail_read("device sent non-json")
            if is_jsonrpc_envelope(message) and "id" not in message and "method" in message:
                self._apply_notification(message)
                continue
            if message.get("id") == req_id:
                return message
            # Response for another request (stale) or unknown shape — keep waiting.
            log.debug("ignore out-of-band message on %s: %s", self.device.id, message)

    def _apply_notification(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        if method == "hello":
            hello, jsonrpc = self._parse_hello(message)
            if hello is not None:
                self._jsonrpc = jsonrpc
                self.device.apply_hello(hello)
            return
        if method == "event":
            if any(key in params for key in ("state", "busy", "holder", "until", "event")):
                self.device.apply_event(params)
            return
        log.debug("ignore unknown notification method=%s from %s", method, self.device.id)

    async def occupy(
        self, ttl: int | None = None, *, retries: int = 2, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Occupy with idempotent retry and token-loss self-heal.

        ``occupy`` 是幂等的：请求发出后设备可能已成功占用、但响应在网络层丢失
        （``_read_obj`` 超时/断线），本地拿不到 token，而设备已 holder=自己。
        两类情况会自动重试：
          * 传输类错误（连接断开/超时）——重新 occupy 可重新取回 token；
          * 返回 ``unauthorized`` 但 ``holder`` 仍等于本智能体——这正是「上次
            occupy 成功但响应丢失」的签名；再发一次无 token occupy，若设备按
            协议 §4.6 允许「同 holder 无 token 重签」即可自愈。
        真正的业务错误（被他人占用 occupied 等）立即返回、不重试。
        占用可能触发设备侧硬件初始化（如蓝牙连接），故默认超时放宽到 30s，
        降低「成功占用但响应超时丢失」的概率。
        """
        # 智能体占用时必须显式签发租约，并强制不超过本机 max_occupy_ttl。
        # 否则设备端可能用 9999（无限期），令牌丢失后无法自动恢复。
        lease = clamp_occupy_ttl(ttl, cap=self.max_occupy_ttl)
        args: dict[str, Any] = {"ttl": lease}
        for attempt in range(retries + 1):
            try:
                reply = await self.call("occupy", args, timeout=timeout)
            except ControlError as exc:
                if not is_transport_error(exc) or attempt >= retries:
                    raise
                log.info("occupy retry %s/%s after: %s", attempt + 1, retries, exc)
                await asyncio.sleep(0.3 * (attempt + 1))
                continue
            if (
                reply.get("ok") is False
                and reply.get("code") == "unauthorized"
                and reply.get("holder") == self.agent_id
                and attempt < retries
            ):
                log.info(
                    "occupy unauthorized same-holder, retry %s/%s",
                    attempt + 1,
                    retries,
                )
                await asyncio.sleep(0.3 * (attempt + 1))
                continue
            return reply
        raise ControlError("occupy failed after retries")

    async def release(self) -> dict[str, Any] | None:
        self.reload_token()
        if not self._token:
            # Never send release without a token — that clears nothing and confuses logs.
            return None
        try:
            if self._writer is None:
                await self.connect()
            return await self.call("release")
        except Exception as exc:  # noqa: BLE001
            log.debug("release failed: %s", exc)
            return None

    async def _write_obj(self, obj: dict[str, Any]) -> None:
        assert self._writer is not None
        import json

        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        self._writer.write(line.encode("utf-8"))
        try:
            await self._writer.drain()
        except OSError as exc:
            await self._lost(exc)

    async def _fail_read(self, message: str, preview: str = "", *, unreachable: bool = False) -> NoReturn:
        if preview:
            log.warning("non-json from %s: %s", self.device.id, preview[:160])
        await self.close()
        if unreachable:
            self.device.mark_unreachable()
        raise ControlError(message)

    async def _read_line(self, timeout: float) -> bytes:
        assert self._reader is not None
        try:
            return await asyncio.wait_for(self._reader.readuntil(separator=b"\n"), timeout=timeout)
        except asyncio.LimitOverrunError as exc:
            await self.close()
            raise ControlError("device line too long") from exc
        except asyncio.IncompleteReadError as exc:
            if exc.partial:
                return bytes(exc.partial)
            await self._lost(exc)
        except (ConnectionError, TimeoutError, OSError) as exc:
            await self._lost(exc)

    async def _read_obj(self, timeout: float = 8.0) -> dict[str, Any]:
        """Read until '\\n', then parse. Keep reading if JSON is pretty-printed."""
        assert self._reader is not None
        chunks: list[str] = []
        total = 0
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                await self._fail_read("timeout waiting for device reply", unreachable=True)
            raw = await self._read_line(remaining)
            if not raw:
                await self._fail_read(
                    "device sent non-json",
                    "\n".join(chunks)[:160] if chunks else "",
                    unreachable=True,
                )
            total += len(raw)
            if total > MAX_TCP_BYTES:
                await self._fail_read("device reply too large")
            try:
                piece = raw.decode("utf-8")
            except UnicodeDecodeError:
                await self._fail_read(
                    "device sent non-json",
                    raw[:160].decode("utf-8", errors="replace"),
                )
            if piece.strip():
                chunks.append(piece.rstrip("\r\n"))
            joined = "\n".join(chunks)
            status = control_json_status(joined)
            if status == "empty":
                continue
            if status == "ok":
                data = loads_json_obj(joined)
                if data is not None:
                    return data
            if status == "invalid":
                await self._fail_read("device sent non-json", joined)
            # incomplete pretty-printed object: read the next line until \n


class SessionPool:
    def __init__(
        self,
        *,
        agent_id: str = DEFAULT_AGENT_ID,
        max_occupy_ttl: int = DEFAULT_LEASE_SEC,
    ) -> None:
        self.agent_id = agent_id
        self.max_occupy_ttl = int(max_occupy_ttl)
        self._sessions: dict[str, DeviceSession] = {}

    def session_for(self, device: Device) -> DeviceSession:
        key = device.row_key or device.id
        existing = self._sessions.get(key)
        if existing is not None:
            existing.device = device
            existing.max_occupy_ttl = self.max_occupy_ttl
            return existing
        session = DeviceSession(
            device,
            agent_id=self.agent_id,
            max_occupy_ttl=self.max_occupy_ttl,
        )
        self._sessions[key] = session
        return session

    def get(self, identifier: str) -> DeviceSession | None:
        """Resolve a session by row key, or by plain id when it is unambiguous."""
        ident = str(identifier or "").strip()
        if not ident:
            return None
        session = self._sessions.get(ident)
        if session is not None:
            return session
        device_id = split_row_key(ident)[0]
        matches = [
            s for key, s in self._sessions.items() if split_row_key(key)[0] == device_id
        ]
        return matches[0] if len(matches) == 1 else None

    async def release_all(self) -> None:
        for session in list(self._sessions.values()):
            try:
                await session.release()
            except Exception:  # noqa: BLE001
                pass
            await session.close()
        self._sessions.clear()

    async def drop(self, identifier: str, *, wipe_token: bool = False) -> None:
        ident = str(identifier or "").strip()
        session = self._sessions.pop(ident, None)
        if session is None:
            device_id = split_row_key(ident)[0]
            for key in list(self._sessions):
                if split_row_key(key)[0] == device_id:
                    session = self._sessions.pop(key) or session
        if session is None:
            if wipe_token:
                save_token(self.agent_id, ident, None)
                save_token(self.agent_id, split_row_key(ident)[0], None)
            return
        try:
            await session.release()
        except Exception:  # noqa: BLE001
            pass
        await session.close()
        if wipe_token:
            # Forget must erase the local lease claim even if release failed.
            session._remember_token(None)
            # Also clear a legacy plain-id entry from older versions.
            save_token(self.agent_id, session.device.id, None)

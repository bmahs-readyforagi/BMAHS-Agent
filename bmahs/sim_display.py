"""Simulated display device with bmahs/1.2 binary UI stream."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import sys
import time
from typing import Any, Callable

from bmahs.messages import (
    dumps,
    is_jsonrpc_envelope,
    jsonrpc_error,
    jsonrpc_notification,
    jsonrpc_result,
    now_ts,
    parse_udp,
    want_matches,
)
from bmahs.net import (
    listen_datagram,
    open_ipv4_recv,
    open_ipv4_send,
    open_ipv6_recv,
    open_ipv6_send,
    pick_announce_ipv4,
    pick_announce_ipv6,
    send_v4,
    send_v6,
)
from bmahs.protocol import (
    ANNOUNCE_BURST,
    ANNOUNCE_BURST_GAP_SEC,
    ANNOUNCE_PERIOD_SEC,
    DEFAULT_LEASE_SEC,
    GOODBYE_COUNT,
    OCCUPANCY_EXCLUSIVE,
    PROTO,
    QUERY_JITTER_MAX_SEC,
    QUERY_JITTER_MIN_SEC,
    UI_AUTH_OK,
    UI_CODEC_JPEG,
    VERSION,
    lease_until,
    normalize_ttl,
)
from bmahs.sim import ERROR_TEXT, _id_from_name, _arg, _ret
from bmahs.ui_stream import UiFrame, pack_frame

log = logging.getLogger("bmahs.sim.display")

_STATE = _ret("state", "string", desc="设备在线状态", enum=["online", "offline"], example="online")
_EVENT = _ret("event", "string", desc="最近一次状态变迁", example="register")
_WIDTH = _ret("width", "int", desc="当前画面宽（像素）", example=360)
_HEIGHT = _ret("height", "int", desc="当前画面高（像素）", example=640)
_CODEC = _ret("codec", "string", desc="画面编码", enum=["jpeg"], example="jpeg")
_FPS = _ret("fps", "int", desc="实际出帧率", example=10)
_UI = _ret("ui", "string", desc="仅 ui.start 成功时返回的 UI 流地址，不要写入 UDP / hello")

DISPLAY_OPS: list[dict[str, Any]] = [
    {
        "name": "ui.start",
        "desc": "启动操作界面画面流",
        "args": [
            _arg("codec", "string", required=False, enum=["jpeg"], example="jpeg", desc="画面编码，必须 jpeg"),
            _arg("fps", "int", required=False, min=1, max=15, example=10, desc="期望帧率"),
            _arg("max_width", "int", required=False, min=160, max=720, example=360, desc="长边上限"),
        ],
        "result": "成功后回 UI 流地址与当前宽高；画面只走二进制 UI 流",
        "returns": [_STATE, _WIDTH, _HEIGHT, _CODEC, _FPS, _UI],
    },
    {
        "name": "ui.stop",
        "desc": "停止操作界面画面流",
        "args": [],
        "result": "成功时停流并作废本次 URI",
        "returns": [_STATE, _EVENT],
    },
    {
        "name": "screenshot",
        "desc": "请求下一帧静态画面；不在 JSON 里带回图像",
        "args": [],
        "result": "成功时指示到 UI 流取下一帧",
        "returns": [_WIDTH, _HEIGHT, _CODEC],
    },
    {
        "name": "tap",
        "desc": "在当前画面坐标系点击",
        "args": [
            _arg("x", "int", required=True, min=0, desc="横坐标，原点左上"),
            _arg("y", "int", required=True, min=0, desc="纵坐标，原点左上"),
        ],
        "result": "成功时回点击坐标",
        "returns": [_WIDTH, _HEIGHT, _ret("x", "int", desc="点击 x"), _ret("y", "int", desc="点击 y")],
    },
    {
        "name": "swipe",
        "desc": "在当前画面坐标系滑动",
        "args": [
            _arg("x", "int", required=True, min=0, desc="起点 x"),
            _arg("y", "int", required=True, min=0, desc="起点 y"),
            _arg("x2", "int", required=True, min=0, desc="终点 x"),
            _arg("y2", "int", required=True, min=0, desc="终点 y"),
            _arg("duration", "int", required=False, min=50, max=2000, unit="ms", example=200, desc="滑动时长"),
        ],
        "result": "成功时回滑动起止点",
        "returns": [_WIDTH, _HEIGHT],
    },
    {
        "name": "describe",
        "desc": "查询操作清单与安全边界",
        "args": [],
        "result": "回完整 ops、security 与设备身份；不含 token、不含 ui URI",
        "returns": [
            _ret("ops", "array", desc="完整操作清单"),
            _ret("security", "object", desc="完整安全边界"),
            _ret("id", "string", desc="设备 id"),
            _ret("type", "string", desc="品类", example="display"),
            _ret("svc", "string", desc="业务协议", example="display/1"),
            _ret("name", "string", desc="显示名"),
        ],
    },
    {
        "name": "info",
        "desc": "设备描述",
        "args": [],
        "result": "回身份、ops、security；不含 token、不含 ui URI",
        "returns": [
            _ret("id", "string", desc="设备 id"),
            _ret("type", "string", desc="品类"),
            _ret("svc", "string", desc="业务协议"),
            _ret("name", "string", desc="显示名"),
            _ret("ops", "array", desc="完整操作清单"),
            _ret("security", "object", desc="完整安全边界"),
        ],
    },
    {
        "name": "register",
        "desc": "兼容旧客户端的登记方法；本设备始终在线，此方法不改变状态",
        "args": [],
        "result": "成功时回 state=online，不改变占用",
        "returns": [_STATE, _EVENT],
    },
    {
        "name": "occupy",
        "desc": "独占占用本设备",
        "args": [],
        "result": "成功时返回占用令牌 token；令牌由运行时保存",
        "returns": [
            _STATE,
            _EVENT,
            _ret("holder", "string", desc="占用方 agent"),
            _ret("until", "int", desc="租约到期 Unix 秒"),
            _ret("lease_security", "int", desc="租约时长（秒）", example=60),
            _ret("token", "string", desc="占用令牌，仅运行时保存，禁止写日志/模型上下文"),
        ],
    },
    {
        "name": "release",
        "desc": "释放占用",
        "args": [],
        "result": "成功时停流，state 仍为 online",
        "returns": [_STATE, _EVENT],
    },
    {
        "name": "who",
        "desc": "查询当前占用方",
        "args": [],
        "result": "回 state / holder / until；不含 token、不含 ui URI",
        "returns": [
            _STATE,
            _ret("holder", "string", desc="占用方 agent；空闲时可省略"),
            _ret("until", "int", desc="租约到期 Unix 秒"),
            _ret("lease_security", "int", desc="租约时长（秒）", example=60),
        ],
    },
]

DISPLAY_SECURITY = {
    "scope": "lan",
    "auth": "none",
    "occupancy": OCCUPANCY_EXCLUSIVE,
    "allow": ["local-ui-stream", "local-touch-inject", "exclusive-occupy"],
    "deny": ["write-filesystem", "exec", "network-fetch", "cloud-upload"],
    "confirm": ["ui.start"],
    "notes": "整屏可见；ui.start / tap / swipe 须 occupy；画面只走二进制 UI 流",
}

CAPS = ["ui", "ui.start", "ui.stop", "screenshot", "tap", "swipe", "describe", "occupy", "release", "who"]


def render_jpeg(width: int, height: int, title: str, subtitle: str) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

    if QGuiApplication.instance() is None:
        QGuiApplication(sys.argv[:1] if sys.argv else ["bmahs-sim-ui"])
    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(QColor("#1c2430"))
    painter = QPainter(img)
    painter.setPen(QColor("#d7b56d"))
    painter.setFont(QFont("Helvetica", max(14, width // 16)))
    painter.drawText(QRect(12, height // 3, width - 24, 64), Qt.AlignmentFlag.AlignCenter, title)
    painter.setPen(QColor("#e8eadf"))
    painter.setFont(QFont("Helvetica", max(11, width // 24)))
    painter.drawText(QRect(12, height // 3 + 72, width - 24, 80), Qt.AlignmentFlag.AlignCenter, subtitle)
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "JPEG", 55)
    return bytes(buf.data())


class SimulatedDisplay:
    def __init__(
        self,
        *,
        name: str = "演示屏",
        device_id: str | None = None,
        port: int = 9530,
        width: int = 360,
        height: int = 640,
        frame_factory: Callable[[int, int, str, str], bytes] | None = None,
    ) -> None:
        self.name = name
        self.id = device_id or _id_from_name(name)
        self.type = "display"
        self.svc = "display/1"
        self.model = "BMAHS-Sim-Display"
        self.port = port
        self.ip: str | None = None
        self.ipv6: str | None = None
        self.width = width
        self.height = height
        self.fps = 10
        self.state = "online"
        self.event = "online"
        self.holder: str | None = None
        self.until: int | None = None
        self.token: str | None = None
        self.lease_sec = DEFAULT_LEASE_SEC
        self.last_tap: tuple[int, int] | None = None
        self._lock = asyncio.Lock()
        self._server: asyncio.AbstractServer | None = None
        self._ui_server: asyncio.AbstractServer | None = None
        self._ui_port: int | None = None
        self._ui_writer: asyncio.StreamWriter | None = None
        self._ui_task: asyncio.Task[None] | None = None
        self._streaming = False
        self._frame_factory = frame_factory or render_jpeg
        self._send4 = None
        self._send6 = None
        self._recv4 = None
        self._recv6 = None
        self._transports: list[Any] = []
        self._tasks: list[asyncio.Task[Any]] = []

    @property
    def control(self) -> str:
        if self.ip:
            return f"tcp://{self.ip}:{self.port}"
        return f"tcp://127.0.0.1:{self.port}"

    @property
    def ui_uri(self) -> str:
        port = self._ui_port or (self.port + 1)
        if self.ip:
            return f"tcp://{self.ip}:{port}"
        return f"tcp://127.0.0.1:{port}"

    def _snapshot(self) -> dict[str, Any]:
        busy = self.busy
        body: dict[str, Any] = {
            "state": self.state,
            "event": self.event,
            "busy": busy,
        }
        if self.holder:
            body["holder"] = self.holder
        if busy:
            body["lease_security"] = self.lease_sec
            body["until"] = int(self.until or 0)
        return body

    @property
    def busy(self) -> bool:
        """True when occupied (UI requires exclusive occupy) or a UI stream is live."""
        return self.token is not None or self._streaming

    def announce_msg(self) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "version": VERSION,
            "v": VERSION,
            "protocol": PROTO,
            "proto": PROTO,
            "kind": "announce",
            "timestamp": now_ts(),
            "ts": now_ts(),
            "id": self.id,
            "type": self.type,
            "service": self.svc,
            "svc": self.svc,
            "name": self.name,
            "summary": getattr(self, "summary", "") or f"模拟设备 {self.name}",
            "hint": getattr(self, "hint", "") or "本地 sim，用于联调",
            "model": self.model,
            "port": self.port,
            "hb": 5,
            "control": self.control,
            "capabilities": CAPS,
            "caps": CAPS,
            "security": {
                "scope": "lan",
                "auth": "none",
                "occupancy": OCCUPANCY_EXCLUSIVE,
            },
            "sec": {"scope": "lan", "auth": "none", "occupancy": OCCUPANCY_EXCLUSIVE},
            **self._snapshot(),
        }
        if self.ip:
            msg["ip"] = self.ip
        if self.ipv6:
            msg["ipv6"] = self.ipv6
        return msg

    def goodbye_msg(self) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "version": VERSION,
            "v": VERSION,
            "protocol": PROTO,
            "proto": PROTO,
            "kind": "goodbye",
            "timestamp": now_ts(),
            "ts": now_ts(),
            "id": self.id,
            "type": self.type,
            "service": self.svc,
            "svc": self.svc,
            "name": self.name,
            "port": self.port,
            "state": "offline",
            "event": "offline",
        }
        if self.ip:
            msg["ip"] = self.ip
        return msg

    def hello_params(self) -> dict[str, Any]:
        """1.2 ``hello`` notification params (no ``id``, no token, no ui URI)."""
        self._expire_if_needed()
        return {
            "protocol": PROTO,
            "proto": PROTO,
            "type": self.type,
            "service": self.svc,
            "svc": self.svc,
            "id": self.id,
            "name": self.name,
            "summary": f"模拟设备 {self.name}",
            "hint": "本地 sim，用于联调",
            "capabilities": CAPS,
            "caps": CAPS,
            "operations": DISPLAY_OPS,
            "ops": DISPLAY_OPS,
            "security": DISPLAY_SECURITY,
            "control": self.control,
            "width": self.width,
            "height": self.height,
            **self._snapshot(),
        }

    def hello_msg(self) -> dict[str, Any]:
        """JSON-RPC 2.0 notification sent as the first line on connect (§8.5)."""
        return jsonrpc_notification("hello", self.hello_params())

    def _expire_if_needed(self) -> bool:
        if (
            self.token
            and self.until
            and self.until > 0
            and now_ts() >= self.until
        ):
            self._clear_occupy()
            return True
        return False

    def _clear_occupy(self) -> None:
        self.event = "release"
        self.holder = None
        self.until = 0
        self.token = None
        self.lease_sec = DEFAULT_LEASE_SEC
        self._streaming = False

    def _refresh_lease(self) -> None:
        self.until = lease_until(self.lease_sec)

    def _send_udp(self, msg: dict[str, Any]) -> None:
        payload = dumps(msg)
        if self._send4 is not None:
            try:
                send_v4(self._send4, payload)
            except OSError:
                pass
        if self._send6 is not None:
            try:
                send_v6(self._send6, payload)
            except OSError:
                pass

    async def start(self) -> None:
        self.ip = pick_announce_ipv4() or "127.0.0.1"
        self.ipv6 = pick_announce_ipv6() or self.ipv6
        self._send4 = open_ipv4_send()
        self._send6 = open_ipv6_send()
        self._recv4 = open_ipv4_recv()
        self._recv6 = open_ipv6_recv()
        last_error: OSError | None = None
        for candidate in range(self.port, self.port + 16):
            try:
                self._server = await asyncio.start_server(self._handle_client, "0.0.0.0", candidate)
                self.port = candidate
                last_error = None
                break
            except OSError as exc:
                last_error = exc
        if self._server is None:
            raise last_error or OSError("cannot bind control port")
        self._ui_server = await asyncio.start_server(self._handle_ui, "0.0.0.0", 0)
        self._ui_port = self._ui_server.sockets[0].getsockname()[1]
        self._transports.append(await listen_datagram(self._recv4, self._on_datagram))
        if self._recv6 is not None:
            self._transports.append(await listen_datagram(self._recv6, self._on_datagram))
        self._tasks.append(asyncio.create_task(self._announce_loop()))
        log.info("sim display %s control=%s ui_port=%s", self.id, self.control, self._ui_port)
        for _ in range(ANNOUNCE_BURST):
            self._send_udp(self.announce_msg())
            await asyncio.sleep(ANNOUNCE_BURST_GAP_SEC)

    async def close(self) -> None:
        await self._stop_stream()
        self.state = "offline"
        self.event = "offline"
        for _ in range(GOODBYE_COUNT):
            self._send_udp(self.goodbye_msg())
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for transport in self._transports:
            transport.close()
        self._transports.clear()
        for server in (self._server, self._ui_server):
            if server is not None:
                server.close()
                await server.wait_closed()
        self._server = None
        self._ui_server = None
        for sock in (self._send4, self._send6):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    async def _announce_loop(self) -> None:
        while True:
            await asyncio.sleep(ANNOUNCE_PERIOD_SEC)
            if self._expire_if_needed():
                await self._stop_stream()
            self._send_udp(self.announce_msg())

    async def _on_datagram(self, data: bytes) -> None:
        msg = parse_udp(data)
        if msg is None or msg.get("kind") != "query":
            return
        if msg.get("id") == self.id:
            return
        if not want_matches(msg.get("want"), self.type):
            return
        delay = QUERY_JITTER_MIN_SEC + secrets.randbelow(
            int((QUERY_JITTER_MAX_SEC - QUERY_JITTER_MIN_SEC) * 1000) + 1
        ) / 1000.0
        await asyncio.sleep(delay)
        self._send_udp(self.announce_msg())

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hello = json.dumps(self.hello_msg(), ensure_ascii=False, separators=(",", ":")) + "\n"
            writer.write(hello.encode("utf-8"))
            await writer.drain()
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                reply = await self._rpc_reply(raw)
                if reply is None:
                    continue
                line = json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n"
                writer.write(line.encode("utf-8"))
                await writer.drain()
        except Exception:  # noqa: BLE001
            log.debug("display control handler ended", exc_info=True)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _rpc_reply(self, raw: bytes) -> dict[str, Any] | None:
        """Validate one control line and return its JSON-RPC response (§8.1)."""
        try:
            req = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return jsonrpc_error(None, "parse-error", "该行不是合法 JSON")
        if not isinstance(req, dict) or not is_jsonrpc_envelope(req):
            req_id = req.get("id") if isinstance(req, dict) else None
            return jsonrpc_error(req_id, "invalid-request", "缺少 jsonrpc:2.0")
        return await self.handle_jsonrpc(req)

    async def handle_jsonrpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """Dispatch a JSON-RPC request; returns ``None`` for notifications."""
        method = req.get("method")
        if not isinstance(method, str) or not method:
            return jsonrpc_error(req.get("id"), "invalid-request", "method 必须是非空字符串")
        params = req.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return jsonrpc_error(req.get("id"), "bad-arg", "params 必须为对象")
        if "id" not in req:
            return None
        req_id = req.get("id")
        if req_id is None:
            return jsonrpc_error(None, "invalid-request", "id 不得为 null")
        body = await self.handle_action({"action": method.lower(), **params})
        if body.get("ok"):
            result = {k: v for k, v in body.items() if k not in {"ok", "action"}}
            return jsonrpc_result(req_id, result)
        extra = {
            key: body[key]
            for key in ("holder", "until", "lease_security")
            if body.get(key) is not None
        }
        return jsonrpc_error(
            req_id,
            str(body.get("code") or "internal-error"),
            str(body.get("error") or body.get("code") or "error"),
            extra or None,
        )

    async def _handle_ui(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            header = await asyncio.wait_for(reader.readexactly(1), timeout=4.0)
            length = header[0]
            token = (await asyncio.wait_for(reader.readexactly(length), timeout=4.0)).decode("utf-8")
            if not self._streaming or token != self.token:
                writer.write(b"\x01")
                await writer.drain()
                return
            await self._replace_ui_client(writer)
            writer.write(bytes([UI_AUTH_OK]))
            await writer.drain()
            interval = 1.0 / max(1, self.fps)
            while self._streaming and self._ui_writer is writer:
                subtitle = time.strftime("%H:%M:%S")
                if self.last_tap:
                    subtitle += f"\ntap {self.last_tap[0]},{self.last_tap[1]}"
                payload = self._frame_factory(self.width, self.height, self.name, subtitle)
                frame = UiFrame(self.width, self.height, UI_CODEC_JPEG, 0x01, payload)
                writer.write(pack_frame(frame))
                await writer.drain()
                await asyncio.sleep(interval)
        except Exception:  # noqa: BLE001
            log.debug("display ui handler ended", exc_info=True)
        finally:
            if self._ui_writer is writer:
                self._ui_writer = None
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _replace_ui_client(self, writer: asyncio.StreamWriter) -> None:
        old = self._ui_writer
        self._ui_writer = writer
        if old is not None and old is not writer:
            try:
                old.close()
                await old.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _stop_stream(self) -> None:
        self._streaming = False
        writer = self._ui_writer
        self._ui_writer = None
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    def _err(self, action: str, code: str, retryable: bool, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ok": False,
            "action": action,
            "code": code,
            "error": ERROR_TEXT.get(code, code),
            "retryable": retryable,
            **self._snapshot(),
        }
        if extra:
            body.update(extra)
        return body

    def _ok(self, action: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"ok": True, "action": action, **self._snapshot()}
        if extra:
            body.update(extra)
        return body

    async def handle_action(self, req: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            self._expire_if_needed()
            action = str(req.get("action") or "").lower()
            agent = str(req.get("agent") or "anonymous")
            known = {op["name"] for op in DISPLAY_OPS}
            if action not in known:
                return self._err(action or "unknown", "unknown-action", False)
            if action == "describe":
                return self._ok(
                    action,
                    {
                        "operations": DISPLAY_OPS,
                        "ops": DISPLAY_OPS,
                        "security": DISPLAY_SECURITY,
                        "id": self.id,
                        "type": self.type,
                        "service": self.svc,
                        "svc": self.svc,
                        "name": self.name,
                        "summary": getattr(self, "summary", "") or f"模拟设备 {self.name}",
                        "hint": getattr(self, "hint", "") or "本地 sim，用于联调",
                        "occupancy": OCCUPANCY_EXCLUSIVE,
                        "width": self.width,
                        "height": self.height,
                        "streams": [],
                    },
                )
            if action == "info":
                return self._ok(
                    action,
                    {
                        "id": self.id,
                        "type": self.type,
                        "service": self.svc,
                        "svc": self.svc,
                        "name": self.name,
                        "summary": getattr(self, "summary", "") or f"模拟设备 {self.name}",
                        "model": self.model,
                        "occupancy": OCCUPANCY_EXCLUSIVE,
                        "operations": DISPLAY_OPS,
                        "ops": DISPLAY_OPS,
                        "security": DISPLAY_SECURITY,
                    },
                )
            if action == "who":
                extra: dict[str, Any] = {
                    "id": self.id,
                    "name": self.name,
                    "type": self.type,
                    "service": self.svc,
                    "occupancy": OCCUPANCY_EXCLUSIVE,
                    "streams": [],
                }
                if self.token:
                    extra["lease_security"] = self.lease_sec
                    extra["until"] = int(self.until or 0)
                return self._ok(action, extra)
            if action == "register":
                # register is not required in 1.2; keep it a no-op for old clients.
                return self._ok(action)
            if action == "occupy":
                return self._occupy(agent, req.get("token"), req.get("ttl"))
            if action == "release":
                await self._stop_stream()
                return self._release(agent, req.get("token"))

            if self.token:
                if agent != self.holder or req.get("token") != self.token:
                    if agent != self.holder:
                        return self._err(action, "occupied", True)
                    return self._err(action, "unauthorized", False)
                self._refresh_lease()
            else:
                occ = self._occupy(agent, None, None)
                if not occ.get("ok"):
                    return occ

            if action == "ui.start":
                codec = str(req.get("codec") or "jpeg")
                if codec != "jpeg":
                    return self._err(action, "bad-arg", False)
                fps = req.get("fps", self.fps)
                max_width = req.get("max_width", self.width)
                if not isinstance(fps, (int, float)) or int(fps) < 1 or int(fps) > 15:
                    return self._err(action, "bad-arg", False)
                if not isinstance(max_width, (int, float)) or int(max_width) < 160:
                    return self._err(action, "bad-arg", False)
                self.fps = int(fps)
                self.width = min(self.width, int(max_width))
                self._streaming = True
                self._send_udp(self.announce_msg())
                return self._ok(
                    action,
                    {
                        "width": self.width,
                        "height": self.height,
                        "codec": "jpeg",
                        "fps": self.fps,
                        "ui": self.ui_uri,
                        "token": self.token,
                    },
                )
            if action == "ui.stop":
                await self._stop_stream()
                self._send_udp(self.announce_msg())
                return self._ok(action)
            if action == "screenshot":
                if not self._streaming:
                    return self._err(action, "bad-state", False)
                return self._ok(action, {"width": self.width, "height": self.height, "codec": "jpeg"})
            if action == "tap":
                if not self._streaming:
                    return self._err(action, "bad-state", False)
                x, y = req.get("x"), req.get("y")
                if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                    return self._err(action, "bad-arg", False)
                if x < 0 or y < 0 or x >= self.width or y >= self.height:
                    return self._err(action, "bad-arg", False)
                self.last_tap = (int(x), int(y))
                return self._ok(action, {"x": int(x), "y": int(y), "width": self.width, "height": self.height})
            if action == "swipe":
                if not self._streaming:
                    return self._err(action, "bad-state", False)
                coords = [req.get(k) for k in ("x", "y", "x2", "y2")]
                if not all(isinstance(v, (int, float)) for v in coords):
                    return self._err(action, "bad-arg", False)
                x, y, x2, y2 = (int(v) for v in coords)  # type: ignore[union-attr]
                if min(x, y, x2, y2) < 0 or max(x, x2) >= self.width or max(y, y2) >= self.height:
                    return self._err(action, "bad-arg", False)
                self.last_tap = (x2, y2)
                return self._ok(action, {"width": self.width, "height": self.height})
            return self._err(action, "unknown-action", False)

    def _occupy(self, agent: str, token: Any, ttl: Any = None) -> dict[str, Any]:
        lease, err = normalize_ttl(ttl, default=self.lease_sec or DEFAULT_LEASE_SEC)
        if err or lease is None:
            return self._err("occupy", "bad-arg", False, {"error": err or "bad ttl"})
        if self.token:
            if agent != self.holder:
                return self._err("occupy", "occupied", True)
            if self.token and token and token != self.token:
                return self._err("occupy", "unauthorized", False)
            self.lease_sec = lease
            self._refresh_lease()
            return self._ok("occupy", {"lease_security": self.lease_sec, "token": self.token})
        self.event = "occupy"
        self.holder = agent
        self.token = secrets.token_hex(8)
        self.lease_sec = lease
        self._refresh_lease()
        self._send_udp(self.announce_msg())
        return self._ok("occupy", {"lease_security": self.lease_sec, "token": self.token})

    def _release(self, agent: str, token: Any) -> dict[str, Any]:
        if not self.token:
            return self._ok("release")
        if agent != self.holder or token != self.token:
            return self._err("release", "unauthorized", False)
        self._clear_occupy()
        self._send_udp(self.announce_msg())
        return self._ok("release")

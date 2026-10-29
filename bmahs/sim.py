"""In-process BMAHS device simulator for local testing."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import Any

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
    DEFAULT_CONTROL_PORT,
    DEFAULT_LEASE_SEC,
    GOODBYE_COUNT,
    OCCUPANCY_EXCLUSIVE,
    PROTO,
    QUERY_JITTER_MAX_SEC,
    QUERY_JITTER_MIN_SEC,
    VERSION,
    lease_until,
    normalize_ttl,
)

log = logging.getLogger("bmahs.sim")

def _arg(
    name: str,
    type: str = "string",
    *,
    required: bool = False,
    desc: str = "",
    **extra: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {"name": name, "type": type, "required": required, "desc": desc}
    item.update(extra)
    return item


def _ret(name: str, type: str = "string", *, desc: str = "", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"name": name, "type": type, "desc": desc}
    item.update(extra)
    return item


_STATE = _ret("state", "string", desc="设备在线状态", enum=["online", "offline"], example="online")
_EVENT = _ret("event", "string", desc="最近一次状态变迁", enum=["online", "offline", "occupy", "release"], example="online")
_POWER = _ret("power", "bool", desc="灯是否通电", example=True)
_LEVEL = _ret("level", "int", desc="当前亮度", min=0, max=100, unit="%", example=40)


LIGHT_OPS: list[dict[str, Any]] = [
    {
        "name": "on",
        "desc": "开灯",
        "args": [],
        "result": "成功时灯亮，回 state 与 power",
        "returns": [_STATE, _POWER, _LEVEL],
    },
    {
        "name": "off",
        "desc": "关灯",
        "args": [],
        "result": "成功时灯灭，回 state 与 power",
        "returns": [_STATE, _POWER, _LEVEL],
    },
    {
        "name": "brightness",
        "desc": "设置灯的亮度",
        "args": [
            _arg(
                "level",
                "int",
                required=True,
                min=0,
                max=100,
                unit="%",
                example=40,
                desc="亮度，0 最暗、100 最亮",
            )
        ],
        "result": "成功时回开关状态与当前亮度",
        "returns": [_STATE, _POWER, _LEVEL],
    },
    {
        "name": "describe",
        "desc": "查询操作清单与安全边界",
        "args": [],
        "result": "回完整 ops、security 与设备身份；不含 token",
        "returns": [
            _ret("ops", "array", desc="完整操作清单"),
            _ret("security", "object", desc="完整安全边界"),
            _ret("id", "string", desc="设备 id", example="keting-deng-sim"),
            _ret("type", "string", desc="品类", example="light"),
            _ret("svc", "string", desc="业务协议", example="light/1"),
            _ret("name", "string", desc="显示名", example="客厅灯"),
        ],
    },
    {
        "name": "info",
        "desc": "设备描述",
        "args": [],
        "result": "回身份、ops、security 与当前亮度；不含 token",
        "returns": [
            _ret("id", "string", desc="设备 id"),
            _ret("type", "string", desc="品类"),
            _ret("svc", "string", desc="业务协议"),
            _ret("name", "string", desc="显示名"),
            _ret("ops", "array", desc="完整操作清单"),
            _ret("security", "object", desc="完整安全边界"),
            _POWER,
            _LEVEL,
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
        "args": [
            {
                "name": "ttl",
                "type": "int",
                "required": False,
                "min": 10,
                "max": 9999,
                "unit": "s",
                "default": 60,
                "example": 60,
                "desc": "租约秒数；设备默认 60；9999=无限期；10–9998 为有限秒数；省略则用设备默认",
            }
        ],
        "result": "成功时返回占用令牌 token；令牌由运行时保存，不要写入工具参数",
        "returns": [
            _STATE,
            _EVENT,
            _ret("holder", "string", desc="占用方 agent", example="bmahs-ctl"),
            _ret("until", "int", desc="租约到期 Unix 秒；无限期为 0"),
            _ret("lease_security", "int", desc="租约时长（秒）；9999=无限期", example=60),
            _ret("token", "string", desc="占用令牌，仅运行时保存，禁止写日志/模型上下文"),
        ],
    },
    {
        "name": "release",
        "desc": "释放占用",
        "args": [],
        "result": "成功时清除占用，state 仍为 online",
        "returns": [_STATE, _EVENT],
    },
    {
        "name": "who",
        "desc": "查询当前占用方",
        "args": [],
        "result": "回 state / holder / until；不含 token",
        "returns": [
            _STATE,
            _ret("holder", "string", desc="占用方 agent；空闲时可省略"),
            _ret("until", "int", desc="租约到期 Unix 秒；无限期为 0"),
            _ret("lease_security", "int", desc="租约时长（秒）；9999=无限期", example=60),
        ],
    },
]

LIGHT_SECURITY = {
    "scope": "lan",
    "auth": "none",
    "occupancy": OCCUPANCY_EXCLUSIVE,
    "allow": ["local-light-control", "exclusive-occupy"],
    "deny": [
        "write-filesystem",
        "exec",
        "network-fetch",
        "cloud-upload",
        "camera-mic-capture",
    ],
    "confirm": [],
    "notes": "只控制本灯的开关与亮度；控制命令须带 occupy 返回的 token",
}

CAPS = [op["name"] for op in LIGHT_OPS]

# Natural-language default messages; spec §8.4 forbids echoing only the code.
ERROR_TEXT = {
    "unknown-action": "该动作不在本设备的操作清单中",
    "bad-arg": "参数缺失或超出允许范围",
    "occupied": "设备已被其它智能体占用",
    "offline": "设备已离线",
    "busy": "设备忙，暂时无法执行该动作",
    "unauthorized": "占用令牌缺失或不匹配",
    "denied": "该动作触犯安全边界",
    "bad-state": "当前状态下不能执行该动作",
    "internal-error": "设备内部错误",
}


def _id_from_name(name: str) -> str:
    chars = []
    for ch in name.lower():
        if ch.isalnum() or ch == "-":
            chars.append(ch)
        else:
            chars.append("-")
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "bmahs-device"


class SimulatedLight:
    def __init__(
        self,
        *,
        name: str = "客厅灯",
        device_id: str | None = None,
        model: str = "BMAHS-SIM-BULB",
        port: int = DEFAULT_CONTROL_PORT,
    ) -> None:
        self.name = name
        self.id = device_id or _id_from_name(name) + "-sim"
        self.model = model
        self.port = port
        self.type = "light"
        self.svc = "light/1"
        self.state = "online"
        self.event = "online"
        self.holder: str | None = None
        self.until: int | None = None
        self.lease_sec = DEFAULT_LEASE_SEC
        self.token: str | None = None
        self.power = False
        self.level = 40
        self.ip = pick_announce_ipv4()
        self.ipv6 = pick_announce_ipv6()
        self._send4 = None
        self._send6 = None
        self._recv4 = None
        self._recv6 = None
        self._transports: list[asyncio.DatagramTransport] = []
        self._server: asyncio.AbstractServer | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._lock = asyncio.Lock()

    @property
    def busy(self) -> bool:
        return self.token is not None

    @property
    def control(self) -> str:
        if self.ip:
            return f"tcp://{self.ip}:{self.port}"
        if self.ipv6:
            return f"tcp://[{self.ipv6}]:{self.port}"
        return f"tcp://127.0.0.1:{self.port}"

    def _snapshot(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "state": self.state,
            "event": self.event,
            "busy": self.busy,
        }
        if self.holder:
            data["holder"] = self.holder
        if self.busy:
            data["lease_security"] = self.lease_sec
            data["until"] = int(self.until or 0)
        return data

    def announce_msg(self) -> dict[str, Any]:
        self._expire_if_needed()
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
            "capabilities": CAPS,
            "caps": CAPS,
            "security": {
                "scope": "lan",
                "auth": "none",
                "occupancy": OCCUPANCY_EXCLUSIVE,
            },
            "sec": {"scope": "lan", "auth": "none", "occupancy": OCCUPANCY_EXCLUSIVE},
            "control": self.control,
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
        if self.ipv6:
            msg["ipv6"] = self.ipv6
        return msg

    def hello_params(self) -> dict[str, Any]:
        """1.2 ``hello`` notification params (no ``id``, no token, §8.5)."""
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
            "operations": LIGHT_OPS,
            "ops": LIGHT_OPS,
            "security": LIGHT_SECURITY,
            "control": self.control,
            **self._snapshot(),
        }

    def hello_msg(self) -> dict[str, Any]:
        """JSON-RPC 2.0 notification sent as the first line on connect (§8.5)."""
        return jsonrpc_notification("hello", self.hello_params())

    def _expire_if_needed(self) -> bool:
        # until==0 while occupied means unlimited — do not auto-release.
        if self.token and self.until and self.until > 0 and now_ts() >= self.until:
            self.event = "release"
            self.holder = None
            self.until = 0
            self.token = None
            self.lease_sec = DEFAULT_LEASE_SEC
            return True
        return False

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
        self.ip = pick_announce_ipv4() or self.ip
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

        self._transports.append(await listen_datagram(self._recv4, self._on_datagram))
        if self._recv6 is not None:
            self._transports.append(await listen_datagram(self._recv6, self._on_datagram))
        self._tasks.append(asyncio.create_task(self._announce_loop()))
        log.info("sim light %s control=%s", self.id, self.control)
        for _ in range(ANNOUNCE_BURST):
            self._send_udp(self.announce_msg())
            await asyncio.sleep(ANNOUNCE_BURST_GAP_SEC)

    async def close(self) -> None:
        self.state = "offline"
        self.event = "offline"
        for i in range(GOODBYE_COUNT):
            if i:
                await asyncio.sleep(ANNOUNCE_BURST_GAP_SEC)  # §15.3：两次间隔约 0.3s
            self._send_udp(self.goodbye_msg())
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for transport in self._transports:
            transport.close()
        self._transports.clear()
        if self._server is not None:
            self._server.close()
            try:
                # Python ≥3.12: wait_closed() also waits for open client
                # handlers; bound it so a forgotten client cannot hang stop.
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except asyncio.TimeoutError:
                log.warning("sim light %s server close timed out (client open)", self.id)
            self._server = None
        log.info("sim light %s stopped", self.id)
        for sock in (self._send4, self._send6):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    async def _announce_loop(self) -> None:
        while True:
            await asyncio.sleep(ANNOUNCE_PERIOD_SEC)
            self._expire_if_needed()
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

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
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
            log.debug("client handler ended", exc_info=True)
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
            return None  # notification: no response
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

    def _err(
        self,
        action: str,
        code: str,
        retryable: bool,
        extra: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ok": False,
            "action": action,
            "code": code,
            "error": message or ERROR_TEXT.get(code, code),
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
            return self._handle_locked(req)

    def _handle_locked(self, req: dict[str, Any]) -> dict[str, Any]:
        self._expire_if_needed()
        action = str(req.get("action") or "").lower()
        agent = str(req.get("agent") or "anonymous")
        log.info("sim action=%s agent=%s", action, agent)
        known = {op["name"] for op in LIGHT_OPS}
        if action not in known:
            return self._err(action or "unknown", "unknown-action", False)

        if action == "describe":
            return self._ok(
                action,
                {
                    "operations": LIGHT_OPS,
                    "ops": LIGHT_OPS,
                    "security": LIGHT_SECURITY,
                    "id": self.id,
                    "type": self.type,
                    "service": self.svc,
                    "svc": self.svc,
                    "name": self.name,
                    "summary": getattr(self, "summary", "") or f"模拟设备 {self.name}",
                    "hint": getattr(self, "hint", "") or "本地 sim，用于联调",
                    "occupancy": OCCUPANCY_EXCLUSIVE,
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
                    "operations": LIGHT_OPS,
                    "ops": LIGHT_OPS,
                    "security": LIGHT_SECURITY,
                    "power": self.power,
                    "level": self.level,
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
            if self.busy:
                # §10.4.2：exclusive 占用中追加租约字段；不得整包替换丢身份字段
                extra["lease_security"] = self.lease_sec
                extra["until"] = int(self.until or 0)
            return self._ok(action, extra)
        if action == "register":
            # register is not required in 1.2; keep it a no-op for old clients.
            return self._ok(action)

        if action == "occupy":
            return self._occupy(agent, req.get("token"), req.get("ttl"))
        if action == "release":
            return self._release(agent, req.get("token"))

        # Control actions: on / off / brightness
        if self.busy:
            if agent != self.holder or req.get("token") != self.token:
                if agent != self.holder:
                    return self._err(action, "occupied", True)
                return self._err(action, "unauthorized", False)
            self._refresh_lease()
        else:
            occ = self._occupy(agent, None, None)
            if not occ.get("ok"):
                return occ

        if action == "on":
            self.power = True
            return self._ok(action, {"power": True, "level": self.level, "token": self.token})
        if action == "off":
            self.power = False
            return self._ok(action, {"power": False, "level": self.level, "token": self.token})
        if action == "brightness":
            level = req.get("level")
            if not isinstance(level, (int, float)) or int(level) < 0 or int(level) > 100:
                return self._err(action, "bad-arg", False)
            self.level = int(level)
            self.power = self.level > 0
            return self._ok(
                action,
                {"level": self.level, "power": self.power, "token": self.token},
            )
        return self._err(action, "unknown-action", False)

    def _occupy(self, agent: str, token: Any, ttl: Any = None) -> dict[str, Any]:
        lease, err = normalize_ttl(ttl, default=self.lease_sec or DEFAULT_LEASE_SEC)
        if err or lease is None:
            return self._err("occupy", "bad-arg", False, {"error": err or "bad ttl"})
        if self.busy:
            if agent != self.holder:
                return self._err("occupy", "occupied", True)
            # Wrong token → reject. Missing token → re-issue for same holder.
            if self.token and token and token != self.token:
                return self._err("occupy", "unauthorized", False)
            self.lease_sec = lease
            self._refresh_lease()
            return self._ok(
                "occupy",
                {"lease_security": self.lease_sec, "token": self.token},
            )
        self.event = "occupy"
        self.holder = agent
        self.token = secrets.token_hex(8)
        self.lease_sec = lease
        self._refresh_lease()
        self._send_udp(self.announce_msg())
        return self._ok(
            "occupy",
            {"lease_security": self.lease_sec, "token": self.token},
        )

    def _release(self, agent: str, token: Any) -> dict[str, Any]:
        if not self.busy:
            return self._ok("release")
        if agent != self.holder or token != self.token:
            return self._err("release", "unauthorized", False)
        self.event = "release"
        self.holder = None
        self.until = 0
        self.token = None
        self.lease_sec = DEFAULT_LEASE_SEC
        self._send_udp(self.announce_msg())
        return self._ok("release")

    def _refresh_lease(self) -> None:
        self.until = lease_until(self.lease_sec)


async def run_sim(**kwargs: Any) -> None:
    light = SimulatedLight(**kwargs)
    await light.start()
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await light.close()

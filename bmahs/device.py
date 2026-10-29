"""Discovered BMAHS device snapshot and in-memory catalog."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from bmahs.messages import Op, Security, parse_ops
from bmahs.protocol import (
    BONJOUR_STALE_AFTER_SEC,
    OCCUPANCY_EXCLUSIVE,
    OCCUPANCY_LAST_WINS,
    normalize_device_state,
    normalize_occupancy,
    pick,
    stale_after_sec,
)


def endpoint_of(control: str) -> str:
    """``host:port`` (v6 keeps brackets) from a control URI; '' when absent."""
    text = str(control or "").strip()
    if not text:
        return ""
    rest = text.split("://", 1)[1] if "://" in text else text
    return rest.strip().rstrip("/")


def row_key(device_id: str, control: str) -> str:
    """Stable per-row identity: ``id@host:port`` when a control URI exists."""
    ident = str(device_id or "").strip()
    endpoint = endpoint_of(control)
    if ident and endpoint:
        return f"{ident}@{endpoint}"
    return ident


def split_row_key(key: str) -> tuple[str, str]:
    """Inverse of :func:`row_key` → ``(device_id, control URI or '')``.

    Only the last ``@``-separated tail containing ``:`` counts as an endpoint,
    so plain device ids (``[A-Za-z0-9-]``) never split.
    """
    text = str(key or "").strip()
    if "@" in text:
        ident, _, tail = text.rpartition("@")
        if ident and ":" in tail:
            return ident, f"tcp://{tail}"
    return text, ""


def announce_control(msg: dict[str, Any]) -> str:
    """Control URI an announce would set, without touching device state."""
    control = msg.get("control")
    if isinstance(control, str) and control:
        return control
    ip = msg.get("ip")
    port = msg.get("port")
    if isinstance(ip, str) and ip and not ip.startswith("127.") and isinstance(port, int):
        return f"tcp://{ip}:{port}"
    ipv6 = msg.get("ipv6")
    if isinstance(ipv6, str) and ipv6 and isinstance(port, int):
        return f"tcp://[{ipv6.split('%', 1)[0]}]:{port}"
    return ""


def control_host_port(control: str) -> tuple[str, str]:
    """``(host, port)`` from a control URI; brackets stripped from v6 hosts."""
    endpoint = endpoint_of(control)
    if ":" not in endpoint:
        return endpoint, ""
    host, _, port = endpoint.rpartition(":")
    return host.strip("[]"), port


def is_loopback_control(control: str) -> bool:
    host, _ = control_host_port(control)
    return host == "::1" or host.startswith("127.")


def _caps(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    if isinstance(raw, str) and raw:
        return [p.strip() for p in raw.split(",") if p.strip()]
    return []


def _sec_summary(raw: Any) -> dict[str, str]:
    """Parse announce/TXT security summary (scope, auth, occupancy).

    TXT form ``lan,none,last-wins`` (1.1) or ``lan,none`` (1.0 → exclusive).
    """
    if isinstance(raw, dict):
        return {
            "scope": str(raw.get("scope") or "lan"),
            "auth": str(raw.get("auth") or "none"),
            "occupancy": normalize_occupancy(raw.get("occupancy")),
        }
    if isinstance(raw, str) and raw.strip():
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) >= 3:
            return {
                "scope": parts[0] or "lan",
                "auth": parts[1] or "none",
                "occupancy": normalize_occupancy(parts[2]),
            }
        if len(parts) == 2:
            return {
                "scope": parts[0] or "lan",
                "auth": parts[1] or "none",
                "occupancy": OCCUPANCY_EXCLUSIVE,
            }
    return {
        "scope": "lan",
        "auth": "none",
        "occupancy": OCCUPANCY_EXCLUSIVE,
    }


@dataclass
class Device:
    id: str
    type: str = ""
    svc: str = ""
    name: str = ""
    summary: str = ""
    hint: str = ""
    model: str = ""
    ip: str | None = None
    ipv6: str | None = None
    port: int | None = None
    control: str = ""
    caps: list[str] = field(default_factory=list)
    sec: dict[str, str] = field(default_factory=dict)
    state: str = "offline"
    event: str = ""
    busy: bool = False
    holder: str | None = None
    # 占用方原始名称（展示用；KI-063：holder 是归一化 id，提示要可读）
    holder_name: str | None = None
    until: int | None = None
    hb: float | None = None
    proto: str = ""
    last_seen: float = field(default_factory=time.time)
    source: str = "udp"
    bonjour_alive: bool = False
    control_unreachable: bool = False
    ops: list[Op] = field(default_factory=list)
    security: Security | None = None
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    hello: dict[str, Any] | None = None
    seen_hello: bool = False
    # Set by DeviceCatalog.list(): another row in the catalog shares this id.
    twin: bool = False

    def stale_timeout(self) -> float:
        """Per-device no-heartbeat delete window (§4.8)."""
        return stale_after_sec(self.hb)

    def is_stale(self, now: float | None = None, timeout: float | None = None) -> bool:
        now = time.time() if now is None else now
        limit = self.stale_timeout() if timeout is None else timeout
        return (now - self.last_seen) > limit

    @property
    def display_name(self) -> str:
        return self.name or self.id

    @property
    def endpoint(self) -> str:
        return endpoint_of(self.control)

    @property
    def row_key(self) -> str:
        """Unique row identity in the catalog: ``id@host:port`` or plain id."""
        return row_key(self.id, self.control)

    @property
    def effective_id(self) -> str:
        """Model/UI facing id — endpoint-suffixed only when a twin shares the id."""
        return self.row_key if self.twin else self.id

    @property
    def occupancy(self) -> str:
        if self.security is not None:
            return normalize_occupancy(self.security.occupancy)
        return normalize_occupancy((self.sec or {}).get("occupancy"))

    @property
    def requires_occupy(self) -> bool:
        """True when control must go through exclusive occupy + token (default)."""
        return self.occupancy != OCCUPANCY_LAST_WINS

    @property
    def uses_jsonrpc(self) -> bool:
        """True when this device's control channel is JSON-RPC 2.0 (§19)."""
        from bmahs.protocol import proto_uses_jsonrpc

        return proto_uses_jsonrpc(self.proto)

    def is_held_by_other(self, agent_id: str) -> bool:
        """Exclusive device held by another agent — block non-readonly control.

        KI-063：holder 是网关归一化后的身份 id，本机 agent_id 可能是原始值
        （如中文「桌面音乐盒」）。必须两侧都过 norm_agent_id（网关
        device_id() 的镜像）再比；直接比原始值会让纯非 ASCII id 永远判定
        「他人占用」（scan/release 全被本地拦，网关侧零 deny）。
        """
        if not self.requires_occupy:
            return False
        holder = self.holder
        if not holder:
            return False
        from bmahs.protocol import norm_agent_id

        return norm_agent_id(holder) != norm_agent_id(agent_id)

    @property
    def has_ui(self) -> bool:
        caps = {str(c).lower() for c in self.caps}
        if "ui" in caps or "ui.start" in caps:
            return True
        names = {op.name for op in self.ops}
        return "ui" in names or "ui.start" in names

    def _apply_state_fields(self, msg: dict[str, Any]) -> None:
        if "state" in msg and msg.get("state") is not None:
            busy_arg = msg.get("busy") if "busy" in msg else None
            self.state, self.busy = normalize_device_state(msg.get("state"), busy=busy_arg)
        elif "busy" in msg:
            self.busy = bool(msg.get("busy"))

    def mark_unreachable(self) -> None:
        """TCP control is dead; do not keep showing the last occupy state."""
        self.control_unreachable = True
        self.state = "offline"
        self.event = "offline"
        self.busy = False
        self.holder = None
        self.holder_name = None
        self.until = None

    def apply_event(self, msg: dict[str, Any]) -> None:
        """Apply a 1.2 ``event`` notification (§8.5) without touching the hello snapshot."""
        self._apply_state_fields(msg)
        if "event" in msg:
            self.event = str(msg.get("event") or self.event)
        if "holder" in msg:
            holder = msg.get("holder")
            self.holder = str(holder) if holder else None
            self.holder_name = str(msg.get("holder_name")) if msg.get("holder_name") else None
        elif "holder_name" in msg:
            self.holder_name = str(msg.get("holder_name")) if msg.get("holder_name") else None
        if "until" in msg:
            until = msg.get("until")
            self.until = int(until) if isinstance(until, (int, float)) else None
        self.last_seen = time.time()

    def apply_announce(self, msg: dict[str, Any], *, source: str = "udp") -> None:
        proto = pick(msg, "protocol", "proto")
        if isinstance(proto, str) and proto:
            self.proto = proto
        self.type = str(msg.get("type") or self.type)
        svc = pick(msg, "service", "svc")
        if svc:
            self.svc = str(svc)
        self.name = str(msg.get("name") or self.name)
        summary = pick(msg, "summary")
        if isinstance(summary, str) and summary.strip():
            self.summary = summary.strip()
        hint = pick(msg, "hint")
        if isinstance(hint, str) and hint.strip():
            self.hint = hint.strip()
        self.model = str(msg.get("model") or self.model)
        ip = msg.get("ip")
        if isinstance(ip, str) and ip and not ip.startswith("127."):
            self.ip = ip
        ipv6 = msg.get("ipv6")
        if isinstance(ipv6, str) and ipv6:
            self.ipv6 = ipv6.split("%", 1)[0]
        port = msg.get("port")
        if isinstance(port, int):
            self.port = port
        control = msg.get("control")
        if isinstance(control, str) and control:
            self.control = control
        elif self.ip and self.port:
            self.control = f"tcp://{self.ip}:{self.port}"
        elif self.ipv6 and self.port:
            self.control = f"tcp://[{self.ipv6}]:{self.port}"
        caps = _caps(pick(msg, "capabilities", "caps"))
        if caps:
            self.caps = caps
        sec_raw = pick(msg, "security", "sec")
        if sec_raw is not None:
            self.sec = _sec_summary(sec_raw)
        hb = pick(msg, "hb")
        if isinstance(hb, (int, float)) and float(hb) > 0:
            self.hb = float(hb)
        self.last_seen = time.time()
        self.source = source
        if source == "bonjour":
            self.bonjour_alive = True
        # Announce only proves the publisher is advertising. It must not flip
        # the row to online or clear a failed control probe — that status
        # comes from a successful TCP hello (see apply_hello).
        self.event = str(msg.get("event") or self.event)

    def apply_hello(self, hello: dict[str, Any]) -> None:
        hello_id = hello.get("id")
        if isinstance(hello_id, str) and hello_id and hello_id != self.id:
            # A shared control port can answer for a different device.
            # Never retarget this catalog entry onto that id or that name.
            return
        proto = pick(hello, "protocol", "proto")
        if isinstance(proto, str) and proto:
            self.proto = proto
        self.control_unreachable = False
        self.hello = hello
        self.seen_hello = True
        self.last_seen = time.time()
        self.type = str(hello.get("type") or self.type)
        svc = pick(hello, "service", "svc")
        if svc:
            self.svc = str(svc)
        self.name = str(hello.get("name") or self.name)
        summary = pick(hello, "summary")
        if isinstance(summary, str) and summary.strip():
            self.summary = summary.strip()
        hint = pick(hello, "hint")
        if isinstance(hint, str) and hint.strip():
            self.hint = hint.strip()
        self.caps = _caps(pick(hello, "capabilities", "caps")) or self.caps
        incoming_ops = parse_ops(pick(hello, "operations", "ops"))
        if incoming_ops:
            self.ops = incoming_ops
        if hello.get("security") is not None:
            self.security = Security.from_dict(hello.get("security"))
            if self.security:
                self.sec = {
                    "scope": self.security.scope,
                    "auth": self.security.auth,
                    "occupancy": self.security.occupancy,
                }
        # Top-level occupancy (describe/who) may appear without full security.
        top_occ = hello.get("occupancy")
        if top_occ is not None:
            occ = normalize_occupancy(top_occ)
            self.sec = {**(self.sec or {}), "occupancy": occ}
            if self.security is not None:
                self.security.occupancy = occ
        endpoints = hello.get("endpoints")
        if isinstance(endpoints, list):
            self.endpoints = [dict(item) for item in endpoints if isinstance(item, dict)]
        self._apply_state_fields(hello)
        self.event = str(hello.get("event") or self.event)
        if "holder" in hello:
            holder = hello.get("holder")
            self.holder = str(holder) if holder else None
            self.holder_name = str(hello.get("holder_name")) if hello.get("holder_name") else None
        if "until" in hello:
            until = hello.get("until")
            self.until = int(until) if isinstance(until, (int, float)) else None
        control = hello.get("control")
        if isinstance(control, str) and control:
            self.control = control

    def public_dict(self) -> dict[str, Any]:
        sec = {
            "scope": (self.sec or {}).get("scope") or "lan",
            "auth": (self.sec or {}).get("auth") or "none",
            "occupancy": self.occupancy,
        }
        security_public = None
        if self.security is not None:
            security_public = {
                "scope": self.security.scope,
                "auth": self.security.auth,
                "occupancy": self.security.occupancy,
                "allow": self.security.allow,
                "deny": self.security.deny,
                "confirm": self.security.confirm,
                "confirm_timeout": self.security.confirm_timeout,
                "notes": self.security.notes,
            }
        return {
            "id": self.id,
            "key": self.row_key,
            "endpoint": self.endpoint,
            "effective_id": self.effective_id,
            "twin": self.twin,
            "type": self.type,
            "svc": self.svc,
            "service": self.svc,
            "name": self.display_name,
            "summary": self.summary,
            "hint": self.hint,
            "model": self.model,
            "ip": self.ip,
            "ipv6": self.ipv6,
            "port": self.port,
            "control": self.control,
            "caps": self.caps,
            "capabilities": self.caps,
            "sec": sec,
            "security_summary": sec,
            "occupancy": self.occupancy,
            "state": self.state,
            "event": self.event,
            "busy": self.busy,
            "holder": self.holder,
            "until": self.until,
            "hb": self.hb,
            "protocol": self.proto,
            "last_seen": self.last_seen,
            "source": self.source,
            "ops": [op.to_public_dict() for op in self.ops],
            "operations": [op.to_public_dict() for op in self.ops],
            "security": security_public,
            "endpoints": list(self.endpoints),
            "seen_hello": self.seen_hello,
            "has_ui": self.has_ui,
            "requires_occupy": self.requires_occupy,
            "uses_jsonrpc": self.uses_jsonrpc,
        }


class DeviceCatalog:
    """In-memory device rows keyed by ``(id, control)``.

    Two physical devices sharing one id (publisher misconfiguration) or one
    device reachable via several control endpoints each get their own row,
    keyed ``id@host:port``. Plain-id lookups still work: they hit the unique
    row with that id, or the deterministic best row when there are twins.
    """

    def __init__(self) -> None:
        self._devices: dict[str, Device] = {}

    def upsert_announce(self, msg: dict[str, Any], *, source: str = "udp") -> Device:
        device_id = str(msg["id"])
        control = announce_control(msg)
        key = row_key(device_id, control)
        device = self._devices.get(key)
        if device is None:
            if control:
                # Migrate a bare id-keyed entry created before any address was known.
                device = self._devices.pop(device_id, None)
            else:
                # Address-less announce reuses the single existing twin, if any.
                twins = [d for d in self._devices.values() if d.id == device_id]
                if len(twins) == 1:
                    device = twins[0]
                    key = device.row_key or device_id
        if device is None:
            device = Device(id=device_id)
        self._devices[key] = device
        device.apply_announce(msg, source=source)
        self._collapse_loopback_twin(device)
        return device

    def _collapse_loopback_twin(self, device: Device) -> None:
        """Merge one on-host service announced twice: UDP with its LAN
        address and Bonjour with a loopback address.

        Same id + same port + one loopback side is the same listener — keep
        only the non-loopback row. A loopback row survives when it has no
        non-loopback twin (mDNS resolved only loopback), and different ports
        never merge (distinct listeners).
        """
        host, port = control_host_port(device.control)
        if not port:
            return
        loop = is_loopback_control(device.control)
        for key, other in list(self._devices.items()):
            if other is device or other.id != device.id:
                continue
            _, other_port = control_host_port(other.control)
            if other_port != port:
                continue
            if loop and not is_loopback_control(other.control):
                self._devices.pop(device.row_key, None)
                return
            if not loop and is_loopback_control(other.control):
                self._devices.pop(other.row_key, None)

    def remove(self, identifier: str) -> Device | None:
        """Drop a row by row key, by (id, control), or every row with that id.

        Also removes entries whose displayed id was rewritten to this one
        (legacy pre-hello-guard catalog state), matching the old cleanup rule.
        """
        ident = str(identifier or "").strip()
        if not ident:
            return None
        device_id, control = split_row_key(ident)
        removed: Device | None = self._devices.pop(ident, None)
        for key, device in list(self._devices.items()):
            if device.id == device_id and (not control or device.control == control):
                removed = self._devices.pop(key, None) or removed
        return removed

    def get(self, identifier: str) -> Device | None:
        """Resolve a row by row key, plain id, or ``id@host:port`` string.

        With twins sharing an id the best row wins: prefer a reachable
        non-loopback endpoint, then online state, then the most recent sighting.
        """
        ident = str(identifier or "").strip()
        if not ident:
            return None
        exact = self._devices.get(ident)
        if exact is not None:
            return exact
        device_id, control = split_row_key(ident)
        if control:
            for device in self._devices.values():
                if device.id == device_id and device.control == control:
                    return device
        matches = [d for d in self._devices.values() if d.id == device_id]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            return None

        def rank(d: Device) -> tuple[int, int, int, float]:
            loopback = 1 if "127.0.0.1" in d.control or d.control.startswith("tcp://[::1]") else 0
            healthy = 0 if d.seen_hello and not d.control_unreachable else 1
            online = 0 if d.state == "online" else 1
            return (loopback, healthy, online, -d.last_seen)

        matches.sort(key=rank)
        return matches[0]

    def prune_stale(
        self,
        timeout: float | None = None,
        bonjour_timeout: float = BONJOUR_STALE_AFTER_SEC,
    ) -> list[Device]:
        """Drop devices that haven't been seen for their heartbeat window.

        UDP devices use each announce's ``hb`` (§4.8: clamp(12×hb, 60, 1800)).
        Bonjour-only devices keep a longer fallback because mDNS Removed can lag
        after hard power-off.
        """
        now = time.time()
        dropped: list[Device] = []
        for device_id, device in list(self._devices.items()):
            if device.source == "bonjour":
                threshold = bonjour_timeout
            elif timeout is not None:
                threshold = timeout
            else:
                threshold = device.stale_timeout()
            if device.is_stale(now, threshold):
                dropped.append(self._devices.pop(device_id))
        return dropped

    def bonjour_gone(self, identifier: str) -> Device | None:
        """mDNS said the service left. Drop if it had no recent UDP announce."""
        device_id, control = split_row_key(identifier)
        target_key: str | None = None
        for key, device in self._devices.items():
            if key == identifier or (
                device.id == device_id and control and device.control == control
            ):
                target_key = key
                break
        if target_key is None:
            # Older callers pass a plain id; only act on bonjour-sourced rows.
            for key, device in self._devices.items():
                if device.id == identifier and device.source == "bonjour":
                    target_key = key
                    break
        if target_key is None:
            return None
        device = self._devices[target_key]
        device.bonjour_alive = False
        if device.source == "bonjour" or device.is_stale():
            return self._devices.pop(target_key)
        return None

    def list(self) -> list[Device]:
        devices = sorted(
            self._devices.values(), key=lambda d: (d.type, d.name, d.id, d.control)
        )
        counts: dict[str, int] = {}
        for device in devices:
            counts[device.id] = counts.get(device.id, 0) + 1
        for device in devices:
            device.twin = counts[device.id] > 1
        return devices

    def public_list(self) -> list[dict[str, Any]]:
        return [d.public_dict() for d in self.list()]

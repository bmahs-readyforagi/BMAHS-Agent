"""UDP + Bonjour discovery for BMAHS devices."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from bmahs.device import Device, DeviceCatalog, announce_control, row_key
from bmahs.messages import build_query, dumps, parse_udp
from bmahs.net import (
    listen_datagram,
    open_ipv4_recv,
    open_ipv4_send,
    open_ipv6_recv,
    open_ipv6_send,
    rejoin_multicast_v4,
    rejoin_multicast_v6,
    send_v4,
    send_v6,
)
from bmahs.protocol import (
    BONJOUR_TYPE,
    DEFAULT_AGENT_ID,
    OCCUPANCY_EXCLUSIVE,
    PROTO,
    QUERY_RETRY_AFTER_SEC,
    QUERY_WAIT_SEC,
    REDISCOVER_PERIOD_SEC,
    normalize_occupancy,
)
from bmahs import sighting_store

log = logging.getLogger("bmahs.discover")

DeviceHandler = Callable[[Device], Awaitable[None] | None]
IdHandler = Callable[[str], Awaitable[None] | None]
AgentHandler = Callable[[dict[str, Any]], Awaitable[None] | None]


def ignore_entry(device_id: str, control: str) -> str:
    """Control-scoped ignore key; a plain device id hides every endpoint."""
    device_id = str(device_id or "").strip()
    control = str(control or "").strip()
    return f"{device_id}|{control}" if device_id and control else device_id


async def _maybe(result: Awaitable[None] | None) -> None:
    if asyncio.iscoroutine(result):
        await result


def _txt_to_announce(info: object, name: str) -> dict[str, Any] | None:
    properties = getattr(info, "properties", None) or {}
    txt: dict[str, str] = {}
    for key, value in properties.items():
        k = key.decode("utf-8") if isinstance(key, bytes) else str(key)
        if value is None:
            txt[k] = ""
        elif isinstance(value, bytes):
            txt[k] = value.decode("utf-8", errors="replace")
        else:
            txt[k] = str(value)
    device_id = txt.get("id") or ""
    if not device_id:
        return None
    # Prefer mDNS-resolved addresses over possibly stale TXT ip/ipv6.
    ip: str | None = None
    ipv6: str | None = None
    port = getattr(info, "port", None)
    parsed = getattr(info, "parsed_addresses", None)
    if callable(parsed):
        addrs = parsed()
        for addr in addrs or []:
            if ":" not in str(addr):
                ip = str(addr)
                break
        for addr in addrs or []:
            if ":" in str(addr):
                ipv6 = str(addr).split("%", 1)[0]
                break
    if not ip:
        ip = txt.get("ip") or None
    if not ipv6:
        ipv6 = txt.get("ipv6") or None
    control = ""
    if ip and port:
        control = f"tcp://{ip}:{port}"
    elif ipv6 and port:
        control = f"tcp://[{ipv6}]:{port}"
    elif txt.get("control"):
        control = str(txt.get("control"))
    caps_raw = txt.get("capabilities") or txt.get("caps") or ""
    if isinstance(caps_raw, list):
        caps = [str(p) for p in caps_raw if p]
    else:
        caps = [p for p in str(caps_raw).split(",") if p]
    sec_raw = txt.get("security") or txt.get("sec") or ""
    sec = {"scope": "lan", "auth": "none", "occupancy": OCCUPANCY_EXCLUSIVE}
    if isinstance(sec_raw, dict):
        sec = {
            "scope": str(sec_raw.get("scope") or "lan"),
            "auth": str(sec_raw.get("auth") or "none"),
            "occupancy": normalize_occupancy(sec_raw.get("occupancy")),
        }
    elif isinstance(sec_raw, str) and sec_raw.strip():
        parts = [p.strip() for p in sec_raw.split(",")]
        if len(parts) >= 3:
            sec = {
                "scope": parts[0] or "lan",
                "auth": parts[1] or "none",
                "occupancy": normalize_occupancy(parts[2]),
            }
        elif len(parts) == 2:
            sec = {
                "scope": parts[0] or "lan",
                "auth": parts[1] or "none",
                "occupancy": OCCUPANCY_EXCLUSIVE,
            }
    hb_raw = txt.get("hb")
    try:
        hb = float(hb_raw) if hb_raw not in (None, "") else None
    except (TypeError, ValueError):
        hb = None
    proto = txt.get("protocol") or txt.get("proto") or PROTO
    return {
        "version": 1,
        "v": 1,
        "protocol": proto,
        "proto": proto,
        "kind": "announce",
        "timestamp": 0,
        "ts": 0,
        "id": device_id,
        "type": txt.get("type") or "",
        "service": txt.get("service") or txt.get("svc") or "",
        "svc": txt.get("service") or txt.get("svc") or "",
        "name": txt.get("name") or name.split(".", 1)[0],
        "summary": txt.get("summary") or "",
        "model": txt.get("model") or "",
        "ip": ip,
        "ipv6": ipv6,
        "port": port,
        "control": control,
        "capabilities": caps,
        "caps": caps,
        "security": sec,
        "sec": sec,
        "hb": hb,
        "event": txt.get("event") or "",
        "busy": txt.get("busy") in {"1", "true", "True"},
        "holder": txt.get("holder") or None,
        "until": int(txt["until"]) if str(txt.get("until") or "").isdigit() else None,
    }


class BonjourBrowser:
    def __init__(
        self,
        on_txt: Callable[[dict[str, Any]], Awaitable[None] | None],
        on_gone: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> None:
        self._on_txt = on_txt
        self._on_gone = on_gone
        self._names: dict[str, str] = {}
        self._aiozc = None
        self._browser = None

    async def start(self) -> bool:
        try:
            from zeroconf import ServiceStateChange
            from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
        except ImportError:
            log.info("zeroconf not installed; Bonjour browse skipped")
            return False

        try:
            self._aiozc = AsyncZeroconf()
        except Exception as exc:  # noqa: BLE001
            log.warning("Bonjour browse failed: %s", exc)
            return False

        async def resolve(zc, type_: str, name: str) -> None:
            info = AsyncServiceInfo(type_, name)
            try:
                ok = await info.async_request(zc, 1500)
            except Exception as exc:  # noqa: BLE001
                log.debug("bonjour resolve failed: %s", exc)
                return
            if not ok:
                return
            msg = _txt_to_announce(info, name)
            if msg is None:
                return
            self._names[name] = row_key(str(msg["id"]), str(msg.get("control") or ""))
            await _maybe(self._on_txt(msg))

        def on_change(*args, **kwargs) -> None:  # type: ignore[no-untyped-def]
            zc = kwargs.get("zeroconf") or (args[0] if args else None)
            service_type = kwargs.get("service_type") or (args[1] if len(args) > 1 else "")
            name = kwargs.get("name") or (args[2] if len(args) > 2 else "")
            state_change = kwargs.get("state_change") or (args[3] if len(args) > 3 else None)
            if zc is None or name is None:
                return
            if state_change == ServiceStateChange.Removed:
                device_id = self._names.pop(name, None)
                if device_id and self._on_gone is not None:
                    asyncio.create_task(_maybe(self._on_gone(device_id)))
                return
            if state_change not in (ServiceStateChange.Added, ServiceStateChange.Updated):
                return
            asyncio.create_task(resolve(zc, service_type, name))

        try:
            self._browser = AsyncServiceBrowser(
                self._aiozc.zeroconf, BONJOUR_TYPE, handlers=[on_change]
            )
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("Bonjour browse failed: %s", exc)
            await self.close()
            return False

    async def close(self) -> None:
        browser = self._browser
        aiozc = self._aiozc
        self._browser = None
        self._aiozc = None
        if browser is not None:
            try:
                await asyncio.wait_for(browser.async_cancel(), timeout=1.5)
            except Exception:  # noqa: BLE001
                pass
        if aiozc is not None:
            try:
                await asyncio.wait_for(aiozc.async_close(), timeout=1.5)
            except Exception:  # noqa: BLE001
                pass


class Discovery:
    """Listen for announce/goodbye, send query, prune stale devices."""

    def __init__(
        self,
        *,
        agent_id: str = DEFAULT_AGENT_ID,
        want: str = "*",
        catalog: DeviceCatalog | None = None,
        enable_bonjour: bool = True,
    ) -> None:
        self.agent_id = agent_id
        self.want = want
        self.catalog = catalog or DeviceCatalog()
        self.enable_bonjour = enable_bonjour
        self._recv4 = None
        self._recv6 = None
        self._send4 = None
        self._send6 = None
        self._transports: list[asyncio.DatagramTransport] = []
        self._tasks: list[asyncio.Task[None]] = []
        self._bonjour: BonjourBrowser | None = None
        self._on_change: DeviceHandler | None = None
        self._on_remove: IdHandler | None = None
        self._on_agent: AgentHandler | None = None
        self._running = False
        self.ignored_ids: set[str] = set()

    def on_change(self, handler: DeviceHandler) -> None:
        self._on_change = handler

    def on_remove(self, handler: IdHandler) -> None:
        self._on_remove = handler

    def on_agent(self, handler: AgentHandler) -> None:
        """Subscribe to presence announces (``type=agent``) — peer agents, not devices.

        Presence announces are pure liveness claims without a control endpoint;
        they never enter the device catalog and never fire ``on_change``.
        """
        self._on_agent = handler

    def set_ignored(self, ids: set[str]) -> None:
        self.ignored_ids = {str(x) for x in ids if str(x).strip()}

    def is_ignored(self, device_id: str, control: str = "") -> bool:
        if device_id in self.ignored_ids:
            return True
        return bool(control) and ignore_entry(device_id, control) in self.ignored_ids

    async def start(self) -> None:
        if self._running:
            return
        self._recv4 = open_ipv4_recv()
        self._send4 = open_ipv4_send()
        self._recv6 = open_ipv6_recv()
        self._send6 = open_ipv6_send()
        self._transports.append(await listen_datagram(self._recv4, self._handle_datagram))
        if self._recv6 is not None:
            self._transports.append(await listen_datagram(self._recv6, self._handle_datagram))
        self._tasks.append(asyncio.create_task(self._prune_loop()))
        self._tasks.append(asyncio.create_task(self._rediscover_loop()))
        if self.enable_bonjour:
            self._bonjour = BonjourBrowser(self._from_bonjour, self._bonjour_gone)
            await self._bonjour.start()
        self._running = True
        log.info("discovery started agent=%s want=%s bonjour=%s", self.agent_id, self.want, self.enable_bonjour)
        await self.query()

    async def close(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for transport in self._transports:
            transport.close()
        self._transports.clear()
        for sock in (self._send4, self._send6):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self._recv4 = self._recv6 = self._send4 = self._send6 = None
        if self._bonjour is not None:
            await self._bonjour.close()
            self._bonjour = None

    async def query(self, want: str | None = None) -> None:
        target = want or self.want
        log.info("query want=%s", target)
        payload = dumps(build_query(agent_id=self.agent_id, want=target))
        self._send_raw(payload)
        await asyncio.sleep(QUERY_RETRY_AFTER_SEC)
        self._send_raw(payload)

    def broadcast(self, payload: dict[str, Any]) -> None:
        """Send a raw message on the discovery group (e.g. presence heartbeats).

        The payload must already carry the protocol envelope
        (version/protocol/kind/id/timestamp); ``build_query`` shows the shape.
        No-op before ``start()`` (no sockets yet).
        """
        self._send_raw(dumps(payload))

    async def hard_rediscover(
        self,
        want: str | None = None,
        *,
        restart_bonjour: bool = True,
    ) -> None:
        """Rejoin multicast (and optionally restart Bonjour), then query.

        Manual scan and tool ``bmahs_discover`` must use this — plain ``query``
        does not restore IGMP membership or a stuck mDNS browser, which is why
        restart-app often finds devices while scan does not.
        """
        if not self._running:
            return
        target = want or self.want
        log.info(
            "hard rediscover want=%s restart_bonjour=%s",
            target,
            restart_bonjour,
        )
        if self._recv4 is not None:
            try:
                rejoin_multicast_v4(self._recv4)
                log.info("rejoin ipv4 ok")
            except OSError as exc:
                log.warning("rejoin ipv4 failed: %s", exc)
        if self._recv6 is not None:
            try:
                rejoin_multicast_v6(self._recv6)
                log.info("rejoin ipv6 ok")
            except OSError as exc:
                log.warning("rejoin ipv6 failed: %s", exc)
        if restart_bonjour and self.enable_bonjour:
            if self._bonjour is not None:
                await self._bonjour.close()
                self._bonjour = None
            browser = BonjourBrowser(self._from_bonjour, self._bonjour_gone)
            self._bonjour = browser
            ok = await browser.start()
            log.info("bonjour restarted ok=%s", ok)
        await self.query(target)

    async def _rediscover_loop(self) -> None:
        """Periodic soft recovery: rejoin + query (Bonjour left alone to avoid churn)."""
        while True:
            await asyncio.sleep(REDISCOVER_PERIOD_SEC)
            if not self._running:
                return
            try:
                await self.hard_rediscover(restart_bonjour=False)
            except Exception as exc:  # noqa: BLE001
                log.debug("periodic rediscover failed: %s", exc)

    def _send_raw(self, payload: bytes) -> None:
        if self._send4 is not None:
            try:
                send_v4(self._send4, payload)
            except OSError as exc:
                log.debug("ipv4 query send failed: %s", exc)
        if self._send6 is not None:
            try:
                send_v6(self._send6, payload)
            except OSError as exc:
                log.debug("ipv6 query send failed: %s", exc)

    async def _handle_datagram(self, data: bytes) -> None:
        msg = parse_udp(data)
        if msg is None:
            return
        kind = msg["kind"]
        if kind == "query":
            return
        if kind == "goodbye":
            log.info("goodbye %s", msg["id"])
            removed = self.catalog.remove(msg["id"])
            if removed and self._on_remove:
                await _maybe(self._on_remove(removed.row_key))
            return
        if kind == "announce":
            if msg["id"] == self.agent_id:
                return
            if str(msg.get("type") or "") == "agent":
                log.debug("agent presence %s name=%s", msg["id"], msg.get("name"))
                if self._on_agent:
                    await _maybe(self._on_agent(msg))
                return
            if self.is_ignored(str(msg["id"]), announce_control(msg)):
                log.debug("ignore announce %s", msg["id"])
                return
            device = self.catalog.upsert_announce(msg, source="udp")
            if device.control:
                sighting_store.remember(
                    device_id=device.id,
                    control=device.control,
                    type_name=device.type,
                    name=device.name or device.id,
                    svc=device.svc,
                )
            log.info(
                "announce %s type=%s state=%s control=%s source=udp",
                device.id,
                device.type,
                device.state,
                device.control,
            )
            if self._on_change:
                await _maybe(self._on_change(device))

    async def _from_bonjour(self, msg: dict[str, Any]) -> None:
        if msg.get("id") == self.agent_id:
            return
        if str(msg.get("type") or "") == "agent":
            if self._on_agent:
                await _maybe(self._on_agent(msg))
            return
        if self.is_ignored(str(msg.get("id") or ""), str(msg.get("control") or "")):
            log.debug("ignore bonjour %s", msg.get("id"))
            return
        device = self.catalog.upsert_announce(msg, source="bonjour")
        if device.control:
            sighting_store.remember(
                device_id=device.id,
                control=device.control,
                type_name=device.type,
                name=device.name or device.id,
                svc=device.svc,
            )
        log.info(
            "announce %s type=%s state=%s control=%s source=bonjour",
            device.id,
            device.type,
            device.state,
            device.control,
        )
        if self._on_change:
            await _maybe(self._on_change(device))

    async def _bonjour_gone(self, device_id: str) -> None:
        removed = self.catalog.bonjour_gone(device_id)
        if removed is None:
            return
        log.info("bonjour drop %s", device_id)
        if self._on_remove:
            await _maybe(self._on_remove(device_id))

    async def _prune_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            dropped = self.catalog.prune_stale()
            if dropped and self._on_remove:
                for device in dropped:
                    log.info("stale drop %s", device.row_key)
                    await _maybe(self._on_remove(device.row_key))


async def discover_once(
    *,
    agent_id: str = DEFAULT_AGENT_ID,
    want: str = "*",
    wait: float = QUERY_WAIT_SEC,
    enable_bonjour: bool = True,
) -> list[Device]:
    disc = Discovery(agent_id=agent_id, want=want, enable_bonjour=enable_bonjour)
    try:
        await disc.start()
        await asyncio.sleep(wait)
        return disc.catalog.list()
    finally:
        await disc.close()

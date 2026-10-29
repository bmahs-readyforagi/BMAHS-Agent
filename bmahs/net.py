"""IPv4 / IPv6 UDP multicast sockets for BMAHS discovery."""

from __future__ import annotations

import asyncio
import socket
import struct
import sys
from collections.abc import Awaitable, Callable

from bmahs.protocol import (
    MULTICAST_TTL,
    MULTICAST_V4,
    MULTICAST_V6,
    UDP_PORT,
)

PayloadHandler = Callable[[bytes], Awaitable[None] | None]


def _set_reuse(sock: socket.socket) -> None:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass


def iface_indexes() -> list[int]:
    indexes: list[int] = []
    try:
        pairs = socket.if_nameindex()
    except OSError:
        return [0]
    for idx, name in pairs:
        lowered = name.lower()
        if lowered.startswith(("lo", "awdl", "llw", "utun", "gif", "stf", "bridge")):
            continue
        indexes.append(idx)
    return indexes or [0]


def local_ipv4_addrs() -> list[str]:
    addrs: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_DGRAM):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    # Fallback: UDP connect trick does not send packets.
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        probe.close()
        if ip and not ip.startswith("127.") and ip not in addrs:
            addrs.insert(0, ip)
    except OSError:
        pass
    return addrs


def all_iface_ipv4_addrs() -> list[str]:
    """IPv4 addresses of every non-loopback interface (best effort).

    macOS/Linux enumerate every interface via ioctl; elsewhere (e.g. Windows)
    we fall back to the hostname/default-route lookup. This is what lets us join
    the multicast group on *every* interface instead of just the default one —
    otherwise a device on a non-default NIC is invisible to IPv4 discovery.
    """
    addrs = local_ipv4_addrs()
    try:
        import fcntl  # noqa: F401  (not available on Windows)
    except ImportError:
        return addrs
    # SIOCGIFADDR: 0xc0206921 on macOS, 0x8915 on Linux.
    siocgifaddr = 0xC0206921 if sys.platform == "darwin" else 0x8915
    try:
        names = socket.if_nameindex()
    except OSError:
        return addrs
    for _idx, name in names:
        lowered = name.lower()
        if lowered.startswith(("lo", "awdl", "llw", "utun", "gif", "stf", "bridge")):
            continue
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                buf = fcntl.ioctl(
                    probe.fileno(),
                    siocgifaddr,
                    struct.pack("256s", name.encode("utf-8")[:15]),
                )
                ip = socket.inet_ntoa(buf[20:24])
            finally:
                probe.close()
        except OSError:
            continue
        if ip and ip != "0.0.0.0" and not ip.startswith("127.") and ip not in addrs:
            addrs.append(ip)
    return addrs


def local_ipv6_addrs() -> list[str]:
    addrs: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET6, socket.SOCK_DGRAM):
            ip = info[4][0]
            if not ip or ip.startswith("::1"):
                continue
            if "%" in ip:
                ip = ip.split("%", 1)[0]
            if ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    return addrs


def pick_announce_ipv4() -> str | None:
    for ip in local_ipv4_addrs():
        if not ip.startswith("127."):
            return ip
    return None


def pick_announce_ipv6() -> str | None:
    v6 = local_ipv6_addrs()
    for ip in v6:
        lowered = ip.lower()
        if lowered.startswith("fe80:") or lowered in {"::1", "fe80::1"}:
            continue
        return ip
    return None


def _join_v4(sock: socket.socket, *, rejoin: bool) -> None:
    """Join MULTICAST_V4 on every non-loopback interface (default if none).

    ``rejoin=True`` drops then re-adds each membership, which is required on
    macOS to recover a membership the kernel silently dropped after sleep/wake
    (plain re-ADD returns EADDRINUSE when the membership still exists).
    """
    group = socket.inet_aton(MULTICAST_V4)
    joined = False
    for ip in all_iface_ipv4_addrs():
        mreq = group + socket.inet_aton(ip)
        if rejoin:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_DROP_MEMBERSHIP, mreq)
            except OSError:
                pass
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            joined = True
        except OSError:
            continue
    if not joined:
        default = group + socket.inet_aton("0.0.0.0")
        if rejoin:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_DROP_MEMBERSHIP, default)
            except OSError:
                pass
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, default)
        except OSError:
            pass


def join_multicast_v4(sock: socket.socket) -> None:
    _join_v4(sock, rejoin=False)


def rejoin_multicast_v4(sock: socket.socket) -> None:
    _join_v4(sock, rejoin=True)


def _join_v6(sock: socket.socket, *, rejoin: bool) -> None:
    """Join MULTICAST_V6 on every non-loopback interface (index 0 if none)."""
    group = socket.inet_pton(socket.AF_INET6, MULTICAST_V6)
    joined = False
    for ifindex in iface_indexes():
        mreq = group + struct.pack("@I", ifindex)
        if rejoin:
            try:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_LEAVE_GROUP, mreq)
            except OSError:
                pass
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, mreq)
            joined = True
        except OSError:
            continue
    if not joined:
        default = group + struct.pack("@I", 0)
        if rejoin:
            try:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_LEAVE_GROUP, default)
            except OSError:
                pass
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, default)
        except OSError:
            pass


def join_multicast_v6(sock: socket.socket) -> None:
    _join_v6(sock, rejoin=False)


def rejoin_multicast_v6(sock: socket.socket) -> None:
    _join_v6(sock, rejoin=True)


def open_ipv4_recv() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    _set_reuse(sock)
    sock.bind(("0.0.0.0", UDP_PORT))
    join_multicast_v4(sock)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, MULTICAST_TTL)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    sock.setblocking(False)
    return sock


def open_ipv4_send() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, MULTICAST_TTL)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    sock.setblocking(False)
    return sock


def open_ipv6_recv() -> socket.socket | None:
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        _set_reuse(sock)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind(("::", UDP_PORT))
        join_multicast_v6(sock)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, MULTICAST_TTL)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 1)
        sock.setblocking(False)
        return sock
    except OSError:
        return None


def open_ipv6_send() -> socket.socket | None:
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, MULTICAST_TTL)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 1)
        sock.setblocking(False)
        return sock
    except OSError:
        return None


def send_v4(sock: socket.socket, payload: bytes) -> None:
    sock.sendto(payload, (MULTICAST_V4, UDP_PORT))


def send_v6(sock: socket.socket, payload: bytes) -> None:
    try:
        sock.sendto(payload, (MULTICAST_V6, UDP_PORT, 0, 0))
    except OSError:
        pass
    for ifindex in iface_indexes():
        try:
            sock.sendto(payload, (MULTICAST_V6, UDP_PORT, 0, ifindex))
        except OSError:
            continue


class _PayloadProtocol(asyncio.DatagramProtocol):
    def __init__(self, handler: PayloadHandler) -> None:
        self._handler = handler

    def datagram_received(self, data: bytes, _addr: tuple) -> None:
        result = self._handler(data)
        if asyncio.iscoroutine(result):
            asyncio.create_task(result)


async def listen_datagram(
    sock: socket.socket,
    handler: PayloadHandler,
) -> asyncio.DatagramTransport:
    loop = asyncio.get_running_loop()
    transport, _protocol = await loop.create_datagram_endpoint(
        lambda: _PayloadProtocol(handler),
        sock=sock,
    )
    return transport

"""Binary UI stream client (bmahs/1.2 §4.9). Frames never travel on control JSON."""

from __future__ import annotations

import asyncio
import logging
import socket
import struct
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from bmahs.messages import parse_control_uri
from bmahs.protocol import (
    MAX_TCP_BYTES,
    UI_AUTH_OK,
    UI_CODEC_JPEG,
    UI_FRAME_HEADER_BYTES,
    UI_MAX_TOKEN_BYTES,
)

log = logging.getLogger("bmahs.ui")


def _exc_text(exc: BaseException) -> str:
    text = str(exc).strip()
    return text if text else type(exc).__name__


def format_tcp_uri(host: str, port: int) -> str:
    host = host.split("%", 1)[0]
    if ":" in host:
        return f"tcp://[{host}]:{port}"
    return f"tcp://{host}:{port}"


def ui_uri_candidates(ui_uri: str, *prefer_hosts: str | None) -> list[str]:
    """Keep the UI port; try reachable control/device hosts before the advertised one.

    Phones with USB + WiFi often return a WiFi UI URI while control is already
    working on another address. Connecting that advertised host:9531 times out.
    """
    host, port, _family = parse_control_uri(ui_uri)
    ordered: list[str] = []
    seen: set[tuple[str, int]] = set()
    for item in (*prefer_hosts, host):
        if not item:
            continue
        cleaned = item.split("%", 1)[0].strip()
        if not cleaned:
            continue
        key = (cleaned.lower(), port)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(format_tcp_uri(cleaned, port))
    return ordered

FRAME_HEADER = struct.Struct("!IHHBB")
assert FRAME_HEADER.size == UI_FRAME_HEADER_BYTES


@dataclass(frozen=True)
class UiFrame:
    width: int
    height: int
    codec: int
    flags: int
    payload: bytes

    @property
    def keyframe(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def is_jpeg(self) -> bool:
        return self.codec == UI_CODEC_JPEG


class UiStreamError(RuntimeError):
    pass


def pack_auth(token: str) -> bytes:
    raw = token.encode("utf-8")
    if not raw or len(raw) > UI_MAX_TOKEN_BYTES:
        raise UiStreamError("invalid occupy token length")
    return bytes([len(raw)]) + raw


def pack_frame(frame: UiFrame) -> bytes:
    return (
        FRAME_HEADER.pack(len(frame.payload), frame.width, frame.height, frame.codec, frame.flags)
        + frame.payload
    )


def parse_frame_header(header: bytes) -> tuple[int, int, int, int, int]:
    if len(header) != UI_FRAME_HEADER_BYTES:
        raise UiStreamError("truncated frame header")
    payload_len, width, height, codec, flags = FRAME_HEADER.unpack(header)
    if payload_len > MAX_TCP_BYTES:
        raise UiStreamError("frame payload too large")
    return payload_len, width, height, codec, flags


class UiStream:
    def __init__(self, uri: str, token: str) -> None:
        self.uri = uri
        self._token = token
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self, timeout: float = 4.0, *, local_host: str | None = None) -> None:
        host, port, family = parse_control_uri(self.uri)
        kwargs: dict[str, Any] = {"family": family, "limit": MAX_TCP_BYTES}
        if local_host and (":" in local_host) == (":" in host):
            kwargs["local_addr"] = (local_host.split("%", 1)[0], 0)
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, **kwargs),
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise UiStreamError(f"timeout connecting {host}:{port}") from exc
        except OSError as exc:
            raise UiStreamError(f"connect {host}:{port}: {_exc_text(exc)}") from exc
        assert self._reader is not None and self._writer is not None
        sock = self._writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        self._writer.write(pack_auth(self._token))
        await self._writer.drain()
        try:
            ack = await asyncio.wait_for(self._reader.readexactly(1), timeout=timeout)
        except TimeoutError as exc:
            await self.close()
            raise UiStreamError(f"timeout waiting ui auth from {host}:{port}") from exc
        except asyncio.IncompleteReadError as exc:
            await self.close()
            raise UiStreamError(f"ui stream closed during auth {host}:{port}") from exc
        if ack[0] != UI_AUTH_OK:
            await self.close()
            raise UiStreamError("ui auth failed")
        log.info("ui stream connected host=%s port=%s", host, port)

    async def read_frame(self, timeout: float = 45.0) -> UiFrame:
        if self._reader is None:
            raise UiStreamError("ui stream not connected")
        try:
            header = await asyncio.wait_for(self._reader.readexactly(UI_FRAME_HEADER_BYTES), timeout=timeout)
            payload_len, width, height, codec, flags = parse_frame_header(header)
            payload = await asyncio.wait_for(self._reader.readexactly(payload_len), timeout=timeout)
        except asyncio.IncompleteReadError as exc:
            await self.close()
            raise UiStreamError("ui stream closed") from exc
        except TimeoutError as exc:
            await self.close()
            raise UiStreamError("timeout waiting for ui frame") from exc
        return UiFrame(width=width, height=height, codec=codec, flags=flags, payload=payload)

    async def frames(self) -> AsyncIterator[UiFrame]:
        while True:
            yield await self.read_frame()

    async def close(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is None:
            return
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass

"""BMAHS protocol constants and shared helpers.

Wire format prefers canonical names from the protocol docs (`version` /
`protocol` / `service` / …). Short aliases (`v` / `proto` / `svc` / …) remain
accepted for older devices.

The agent speaks ``bmahs/1.2`` in query. The 1.2 control channel is JSON-RPC
2.0 (see :mod:`bmahs.messages` / :mod:`bmahs.control`); 1.1 / 1.0 devices keep
using the legacy ``{action, ok}`` envelope and are detected per connection
(§19).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

PROTO = "bmahs/1.2"
PROTO_V11 = "bmahs/1.1"
PROTO_V10 = "bmahs/1.0"
PROTO_LEGACY = "bmahs/1"
PROTO_PREFIX = "bmahs"
VERSION = 1

# JSON-RPC 2.0 control channel (§8).
JSONRPC = "2.0"
JSONRPC_VERSION_FIELD = "jsonrpc"
# BMAHS control channel carrying JSON-RPC 2.0 starts at this minor version.
JSONRPC_MIN_PROTO = (1, 2)

# BMAHS string code -> JSON-RPC integer code → ``retryable`` (§9.1).
BM_ERRORS: dict[str, tuple[int, bool]] = {
    "unknown-action": (-32601, False),
    "bad-arg": (-32602, False),
    "parse-error": (-32700, False),
    "invalid-request": (-32600, False),
    "internal-error": (-32603, False),
    "occupied": (-32001, True),
    "offline": (-32002, True),
    "busy": (-32003, True),
    "unauthorized": (-32004, False),
    "denied": (-32005, False),
    "bad-state": (-32006, False),
}
JSONRPC_CODE_TO_BMAHS: dict[int, str] = {code: name for name, (code, _) in BM_ERRORS.items()}
RETRYABLE_CODES = frozenset(name for name, (_c, retry) in BM_ERRORS.items() if retry)

OCCUPANCY_LAST_WINS = "last-wins"
OCCUPANCY_EXCLUSIVE = "exclusive"
DEFAULT_OCCUPANCY = OCCUPANCY_EXCLUSIVE

MULTICAST_V4 = "239.255.42.42"
MULTICAST_V6 = "ff02::4242"
UDP_PORT = 5354
MULTICAST_TTL = 2
MAX_UDP_BYTES = 1400
MAX_TCP_BYTES = 1024 * 1024

BONJOUR_TYPE = "_bmahs._tcp.local."
DEFAULT_CONTROL_PORT = 9527

DEFAULT_AGENT_ID = "bmahs-ctl"


def norm_agent_id(value: object) -> str:
    """网关 ``agent_id()``/``device_id()`` 归一化的镜像（KI-063）。

    网关对每个请求的 ``agent`` 字段做 slug 归一化后作为 holder 存下并回传；
    本地所有「holder 是不是我」的比对必须用同一个结果。此前本地拿原始配置值
    （如中文 id「桌面音乐盒」）直接和归一化后的 holder 比，纯非 ASCII 名称
    slug 为空、落进通用兜底名，永远不相等——本地预检把自己的占用当成
    「他人占用」，scan/list/release 全部被拦（网关侧零 deny，极难定位）。

    与网关 ``device_id()`` 的派生规则保持逐字节一致：slug 非空用 slug；
    空名称回 ``anonymous``；非空但 slug 为空的名称按原名称 sha1 派生稳定
    唯一 id（``id-xxxxxxxx``）。
    """
    text = str(value or "").strip()
    if not text:
        return "anonymous"
    slug = re.sub(r"[^A-Za-z0-9-]+", "-", text).strip("-").lower()
    if slug:
        return slug
    return "id-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


# Occupy lease: 9999 = unlimited (until=0); ttl legal range 10–9999.
# Default 60 s. Never default to unlimited — lost tokens then cannot
# self-heal without restarting the device. Applies to ``exclusive`` only.
DEFAULT_LEASE_SEC = 60
LEASE_UNLIMITED = 9999
LEASE_TTL_MIN = 10
LEASE_TTL_MAX = 9999


def clamp_occupy_ttl(ttl: int | None, *, cap: int = DEFAULT_LEASE_SEC) -> int:
    """Force occupy lease into ``[LEASE_TTL_MIN, min(cap, LEASE_TTL_MAX)]``.

    Agent setting ``max_occupy_ttl`` is the hard ceiling for every occupy
    (including model-requested ``ttl=9999``).
    """
    limit = max(LEASE_TTL_MIN, min(int(cap), LEASE_TTL_MAX))
    lease = DEFAULT_LEASE_SEC if ttl is None else int(ttl)
    if lease < LEASE_TTL_MIN:
        lease = LEASE_TTL_MIN
    return min(lease, limit)


# Discovery heartbeat: device announce default 5 s; stale =
# clamp(12 × hb, 60, 1800). Missing hb → treat as 5 → drop after 60 s.
HB_DEFAULT_SEC = 5.0
STALE_HB_MULT = 12.0
STALE_MIN_SEC = 60.0
STALE_MAX_SEC = 1800.0
STALE_AFTER_SEC = STALE_MIN_SEC
ANNOUNCE_PERIOD_SEC = HB_DEFAULT_SEC
BONJOUR_STALE_AFTER_SEC = 900.0
QUERY_RETRY_AFTER_SEC = 0.2
QUERY_WAIT_SEC = 3.0
ANNOUNCE_BURST = 3
ANNOUNCE_BURST_GAP_SEC = 0.3
QUERY_JITTER_MIN_SEC = 0.02
QUERY_JITTER_MAX_SEC = 0.12
GOODBYE_COUNT = 2
REDISCOVER_PERIOD_SEC = 30.0

KINDS = frozenset({"announce", "query", "goodbye"})
# 1.1 canonical: offline|online. Keep 1.0 registered|managed|ui for §9 mapping.
STATES = frozenset({"offline", "online", "registered", "managed", "ui"})

UI_CODEC_JPEG = 1
UI_CODEC_H264 = 2
UI_AUTH_OK = 0x00
UI_MAX_TOKEN_BYTES = 255
UI_FRAME_HEADER_BYTES = 10

# Always-valid control actions even when ops are empty (1.1 baseline).
UNIVERSAL_OPS = (
    "describe",
    "info",
    "who",
)
# Extra universals kept for empty-ops exclusive / 1.0 devices.
UNIVERSAL_OPS_EXCLUSIVE = UNIVERSAL_OPS + (
    "register",
    "occupy",
    "release",
)

READONLY_ACTIONS = frozenset(
    {"describe", "info", "status", "who", "register", "hello"}
)


def normalize_occupancy(raw: object | None) -> str:
    """Map device occupancy; missing → exclusive (1.0-compatible default)."""
    text = str(raw or "").strip().lower().replace("_", "-")
    if text in {"last-wins", "lastwins", "last-win"}:
        return OCCUPANCY_LAST_WINS
    if text in {"exclusive", "occupy", "managed", "token"}:
        return OCCUPANCY_EXCLUSIVE
    return DEFAULT_OCCUPANCY


def normalize_device_state(
    state: object | None,
    *,
    busy: object | None = None,
) -> tuple[str, bool]:
    """Return ``(canonical_state, busy)`` with 1.0 → 1.1 mapping (§9).

    - ``registered`` → ``online`` (idle unless busy explicitly true)
    - ``managed`` / ``ui`` → ``online`` + busy true (unless busy explicitly false)
    """
    raw = str(state or "online").strip().lower() or "online"
    busy_given = busy is not None
    busy_val = bool(busy) if busy_given else False
    if raw == "registered":
        return "online", busy_val if busy_given else False
    if raw in {"managed", "ui"}:
        return "online", busy_val if busy_given else True
    if raw == "offline":
        return "offline", False
    if raw == "online":
        return "online", busy_val
    return "online", busy_val


def pick(obj: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    """Return the first present non-None value among ``keys``."""
    if not isinstance(obj, dict):
        return default
    for key in keys:
        if key in obj and obj[key] is not None:
            return obj[key]
    return default


def lease_security_of(obj: dict[str, Any] | None, default: Any = None) -> Any:
    """Canonical ``lease_security`` with transitional ``lease_sec`` alias."""
    return pick(obj, "lease_security", "lease_sec", default=default)


def stale_after_sec(hb: float | int | None = None) -> float:
    """No-heartbeat delete timeout: clamp(12 × hb, 60, 1800); missing hb → 60."""
    try:
        interval = float(hb) if hb is not None else HB_DEFAULT_SEC
    except (TypeError, ValueError):
        interval = HB_DEFAULT_SEC
    if interval <= 0:
        interval = HB_DEFAULT_SEC
    return max(STALE_MIN_SEC, min(STALE_MAX_SEC, STALE_HB_MULT * interval))


def lease_until(lease_sec: int, *, now: int | None = None) -> int:
    """Map lease_sec to until. 9999 (unlimited) → 0 (no time-based expiry)."""
    import time

    lease = int(lease_sec)
    if lease >= LEASE_UNLIMITED:
        return 0
    base = int(time.time()) if now is None else int(now)
    return base + max(LEASE_TTL_MIN, min(LEASE_TTL_MAX, lease))


def normalize_ttl(
    ttl: object | None, *, default: int = DEFAULT_LEASE_SEC
) -> tuple[int | None, str | None]:
    """Return (lease_sec, error). None ttl → default. Invalid → (None, message)."""
    if ttl is None:
        return int(default), None
    try:
        lease = int(ttl)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, f"ttl must be int {LEASE_TTL_MIN}-{LEASE_TTL_MAX}"
    if lease < LEASE_TTL_MIN or lease > LEASE_TTL_MAX:
        return None, f"ttl must be {LEASE_TTL_MIN}-{LEASE_TTL_MAX}"
    return lease, None


def proto_ok(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return value.startswith(PROTO_PREFIX)


def proto_version(value: object) -> tuple[int, int] | None:
    """Parse ``bmahs/<major>.<minor>`` (or ``bmahs/1``) into ``(major, minor)``."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text.startswith(PROTO_PREFIX):
        return None
    suffix = text[len(PROTO_PREFIX) :].lstrip("/ ").strip()
    if not suffix:
        return None
    head, _, tail = suffix.partition(".")
    try:
        major = int(head)
        minor = int(tail) if tail else 0
    except ValueError:
        return None
    return major, minor


def proto_uses_jsonrpc(value: object) -> bool:
    """True when the peer control channel is JSON-RPC 2.0 (bmahs/1.2+)."""
    parsed = proto_version(value)
    return parsed is not None and parsed >= JSONRPC_MIN_PROTO


def bmahs_error_info(bmahs_code: object, jsonrpc_code: object = None) -> tuple[str, bool]:
    """Return ``(bmahs_code, retryable)`` for an error, falling back on the code."""
    if isinstance(bmahs_code, str) and bmahs_code in BM_ERRORS:
        return bmahs_code, BM_ERRORS[bmahs_code][1]
    if isinstance(jsonrpc_code, int):
        name = JSONRPC_CODE_TO_BMAHS.get(jsonrpc_code)
        if name is not None:
            return name, BM_ERRORS[name][1]
    if isinstance(bmahs_code, str) and bmahs_code:
        return bmahs_code, False
    return "internal-error", False


def id_ok(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return all(ch.isalnum() or ch == "-" for ch in value)

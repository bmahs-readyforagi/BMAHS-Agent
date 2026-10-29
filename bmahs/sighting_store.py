"""Remember recently seen device control endpoints for TCP fallback discovery."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("bmahs.sighting_store")

STORE_DIR = Path.home() / ".bmahs-agent"
STORE_PATH = STORE_DIR / "known-devices.json"
# Keep bridges / music streams long enough to survive Wi-Fi flaps.
MAX_AGE_SEC = 14 * 24 * 3600
MAX_ENTRIES = 64

# Only these types are worth TCP seed probes (lights etc. rely on UDP/Bonjour).
SEEDABLE_TYPES = frozenset(
    {
        "bridge",
        "qqmusicstream",
        "musicstream",
        "filestream",
        "stream",
        "qqmusic",
        "localmusic",
        "player",
        "hotspot",
    }
)
# Per-round probe budget (wall-clock still bounded by timeout × concurrency).
SEED_BUDGET = 5
SEED_CONCURRENCY = 3
SEED_TIMEOUT_SEC = 1.0
# 失败计数不再清除地址记忆：「TCP 活着但 UDP 宣告停了」的设备地址是宝贵种子，
# 清掉后（UDP 又不宣告）设备将永久失联。清理交给 MAX_AGE_SEC 与手动 forget。
MAX_FAIL_BEFORE_DROP = 9999
# 探测失败冷却：首败短（快速接住「设备悄悄复活」），后续长（不打扰死端点）。
COOLDOWN_FIRST_FAIL_SEC = 300.0  # 1 次失败 → 5 分钟后再探
COOLDOWN_LATER_FAIL_SEC = 1800.0  # 2 次及以上 → 30 分钟后再探

_TYPE_PRIORITY = {
    "bridge": 0,
    "qqmusicstream": 1,
    "qqmusic": 1,
    "musicstream": 1,
    "filestream": 1,
    "stream": 1,
    "player": 2,
}


def _read() -> list[dict[str, Any]]:
    try:
        raw = STORE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        log.debug("read known devices failed: %s", exc)
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("corrupt known-devices store; ignoring")
        return []
    if isinstance(data, dict) and isinstance(data.get("devices"), list):
        return [x for x in data["devices"] if isinstance(x, dict)]
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def _write(entries: list[dict[str, Any]]) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"devices": entries}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix="known-devices.", suffix=".json", dir=STORE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, STORE_PATH)
    except Exception:  # noqa: BLE001
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _norm_type(raw: Any) -> str:
    return str(raw or "device").strip().lower()


def _fail_count(item: dict[str, Any]) -> int:
    try:
        return max(0, int(item.get("fail_count") or 0))
    except (TypeError, ValueError):
        return 0


def _float_field(item: dict[str, Any], key: str) -> float:
    raw = item.get(key)
    try:
        return float(raw) if raw is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def is_seedable_type(type_name: str) -> bool:
    return _norm_type(type_name) in SEEDABLE_TYPES


def cooldown_remaining(item: dict[str, Any], *, now: float | None = None) -> float:
    """Seconds until this entry may be probed again; 0 if eligible now."""
    now = time.time() if now is None else now
    fails = _fail_count(item)
    if fails <= 0:
        return 0.0
    cool = COOLDOWN_FIRST_FAIL_SEC if fails == 1 else COOLDOWN_LATER_FAIL_SEC
    last_fail = _float_field(item, "last_fail_at")
    if last_fail <= 0:
        return 0.0
    return max(0.0, (last_fail + cool) - now)


def load(*, max_age_sec: float = MAX_AGE_SEC) -> list[dict[str, Any]]:
    """Return remembered devices with a usable control URI, newest first."""
    now = time.time()
    out: list[dict[str, Any]] = []
    for item in _read():
        device_id = str(item.get("id") or "").strip()
        control = str(item.get("control") or "").strip()
        if not device_id or not control.startswith("tcp://"):
            continue
        seen_at = _float_field(item, "seen_at")
        if seen_at and now - seen_at > max_age_sec:
            continue
        out.append(
            {
                "id": device_id,
                "type": _norm_type(item.get("type")),
                "name": str(item.get("name") or device_id),
                "control": control,
                "svc": str(item.get("svc") or ""),
                "seen_at": seen_at,
                "fail_count": _fail_count(item),
                "last_fail_at": _float_field(item, "last_fail_at"),
            }
        )
    out.sort(key=lambda x: float(x.get("seen_at") or 0), reverse=True)
    return out


def load_seed_candidates(
    *,
    budget: int = SEED_BUDGET,
    max_age_sec: float = MAX_AGE_SEC,
) -> list[dict[str, Any]]:
    """High-value entries eligible for this round's TCP seed probes."""
    now = time.time()
    eligible: list[dict[str, Any]] = []
    for item in load(max_age_sec=max_age_sec):
        if not is_seedable_type(str(item.get("type") or "")):
            continue
        if cooldown_remaining(item, now=now) > 0:
            continue
        eligible.append(item)
    eligible.sort(
        key=lambda x: (
            _TYPE_PRIORITY.get(_norm_type(x.get("type")), 9),
            -float(x.get("seen_at") or 0),
        )
    )
    limit = max(0, int(budget))
    return eligible[:limit]


def remember(
    *,
    device_id: str,
    control: str,
    type_name: str = "device",
    name: str = "",
    svc: str = "",
) -> None:
    device_id = str(device_id or "").strip()
    control = str(control or "").strip()
    if not device_id or not control.startswith("tcp://"):
        return
    # Skip loopback-only sightings — useless after restart on another host.
    if "127.0.0.1" in control or "://[::1]" in control:
        return
    now = time.time()
    # Same id may keep several controls (twins / multi-endpoint devices);
    # only the exact (id, control) pair is replaced.
    entries = [
        x
        for x in _read()
        if not (
            str(x.get("id") or "") == device_id
            and str(x.get("control") or "").strip() == control
        )
    ]
    entries.append(
        {
            "id": device_id,
            "type": _norm_type(type_name) or "device",
            "name": str(name or device_id),
            "control": control,
            "svc": str(svc or ""),
            "seen_at": now,
            "fail_count": 0,
            "last_fail_at": 0,
        }
    )
    entries.sort(key=lambda x: float(x.get("seen_at") or 0), reverse=True)
    try:
        _write(entries[:MAX_ENTRIES])
    except OSError as exc:
        log.debug("write known devices failed: %s", exc)


def note_probe_failure(device_id: str, control: str | None = None) -> str:
    """Record a failed seed probe. Returns ``kept`` / ``dropped`` / ``missing``."""
    device_id = str(device_id or "").strip()
    if not device_id:
        return "missing"
    control = str(control or "").strip() or None
    now = time.time()
    entries = _read()
    found = None
    for item in entries:
        if str(item.get("id") or "") != device_id:
            continue
        item_control = str(item.get("control") or "").strip()
        if control is None or item_control == control:
            found = item
            break
    if found is None:
        return "missing"
    fails = _fail_count(found) + 1
    found["fail_count"] = fails
    found["last_fail_at"] = now
    if fails >= MAX_FAIL_BEFORE_DROP:
        entries = [x for x in entries if str(x.get("id") or "") != device_id]
        try:
            _write(entries[:MAX_ENTRIES])
        except OSError as exc:
            log.debug("write known devices failed: %s", exc)
        log.info("known-devices drop %s after %s probe failures", device_id, fails)
        return "dropped"
    try:
        entries.sort(key=lambda x: float(x.get("seen_at") or 0), reverse=True)
        _write(entries[:MAX_ENTRIES])
    except OSError as exc:
        log.debug("write known devices failed: %s", exc)
    cool = COOLDOWN_FIRST_FAIL_SEC if fails == 1 else COOLDOWN_LATER_FAIL_SEC
    log.info(
        "known-devices probe fail %s count=%s cooldown=%ss",
        device_id,
        fails,
        int(cool),
    )
    return "kept"


def forget(device_id: str, control: str | None = None) -> bool:
    """Drop remembered entries; with ``control`` only that endpoint is dropped."""
    device_id = str(device_id or "").strip()
    if not device_id:
        return False
    control = str(control or "").strip() or None
    entries = _read()
    next_entries = [
        x
        for x in entries
        if not (
            str(x.get("id") or "") == device_id
            and (control is None or str(x.get("control") or "").strip() == control)
        )
    ]
    if len(next_entries) == len(entries):
        return False
    try:
        _write(next_entries[:MAX_ENTRIES])
    except OSError as exc:
        log.debug("write known devices failed: %s", exc)
        return False
    return True

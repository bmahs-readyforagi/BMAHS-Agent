"""Locally ignored device ids.

A delete hides the device until the next manual scan. Scan clears this file
so a republished speaker can show up again.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger("bmahs.ignore_store")

STORE_DIR = Path.home() / ".bmahs-agent"
STORE_PATH = STORE_DIR / "ignored-devices.json"


def _read() -> set[str]:
    try:
        raw = STORE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except OSError as exc:
        log.debug("read ignored devices failed: %s", exc)
        return set()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("corrupt ignored-devices store; ignoring")
        return set()
    if isinstance(data, list):
        return {str(x) for x in data if str(x).strip()}
    if isinstance(data, dict) and isinstance(data.get("ids"), list):
        return {str(x) for x in data["ids"] if str(x).strip()}
    return set()


def _write(ids: set[str]) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"ids": sorted(ids)}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix="ignored-devices.", suffix=".json", dir=STORE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, STORE_PATH)
    except OSError as exc:
        log.debug("write ignored devices failed: %s", exc)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def load() -> set[str]:
    return _read()


def add(device_id: str) -> set[str]:
    ids = _read()
    ids.add(device_id)
    _write(ids)
    return ids


def clear() -> None:
    if STORE_PATH.exists():
        try:
            STORE_PATH.unlink()
        except OSError as exc:
            log.debug("remove ignored-devices store failed: %s", exc)

"""Persist occupy tokens so reconnect / agent restart can still release."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger("bmahs.token_store")

STORE_DIR = Path.home() / ".bmahs-agent"
STORE_PATH = STORE_DIR / "occupy-tokens.json"


def _read() -> dict[str, Any]:
    try:
        raw = STORE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        log.debug("read occupy tokens failed: %s", exc)
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("corrupt occupy token store; ignoring")
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix="occupy-tokens.", suffix=".json", dir=STORE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, STORE_PATH)
    except OSError as exc:
        log.debug("write occupy tokens failed: %s", exc)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def load_token(agent_id: str, device_id: str) -> str | None:
    agents = _read()
    bucket = agents.get(agent_id)
    if not isinstance(bucket, dict):
        return None
    token = bucket.get(device_id)
    return token if isinstance(token, str) and token else None


def save_token(agent_id: str, device_id: str, token: str | None) -> None:
    agents = _read()
    bucket = agents.get(agent_id)
    if not isinstance(bucket, dict):
        bucket = {}
    if token:
        bucket[device_id] = token
    else:
        bucket.pop(device_id, None)
    if bucket:
        agents[agent_id] = bucket
    else:
        agents.pop(agent_id, None)
    if agents:
        _write(agents)
    elif STORE_PATH.exists():
        try:
            STORE_PATH.unlink()
        except OSError as exc:
            log.debug("remove empty occupy token store failed: %s", exc)

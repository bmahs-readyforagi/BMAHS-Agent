"""UDP discovery JSON and TCP JSON-RPC 2.0 encoding for bmahs/1.2."""

from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from bmahs.protocol import (
    BM_ERRORS,
    JSONRPC,
    KINDS,
    MAX_UDP_BYTES,
    PROTO,
    VERSION,
    bmahs_error_info,
    pick,
    proto_ok,
)


def now_ts() -> int:
    return int(time.time())


def dumps(obj: dict[str, Any]) -> bytes:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return raw


def _decode_text(raw: bytes | str) -> str | None:
    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return raw


def loads_json_obj(raw: bytes | str) -> dict[str, Any] | None:
    """Parse a JSON object. No UDP size cap — used for TCP JSON-lines."""
    text = _decode_text(raw)
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


def control_json_status(text: str) -> str:
    """'ok' | 'incomplete' | 'invalid' | 'empty' for a TCP JSON-line buffer."""
    stripped = text.strip()
    if not stripped:
        return "empty"
    if stripped[0] != "{":
        return "invalid"
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return "incomplete"
    return "ok" if isinstance(data, dict) else "invalid"


def loads_obj(raw: bytes | str) -> dict[str, Any] | None:
    if isinstance(raw, bytes) and len(raw) > MAX_UDP_BYTES * 4:
        return None
    return loads_json_obj(raw)


def parse_udp(raw: bytes) -> dict[str, Any] | None:
    if len(raw) > MAX_UDP_BYTES:
        return None
    data = loads_obj(raw)
    if data is None:
        return None
    version = pick(data, "version", "v")
    if version != VERSION:
        return None
    if not proto_ok(pick(data, "protocol", "proto")):
        return None
    kind = data.get("kind")
    if kind not in KINDS:
        return None
    if not isinstance(data.get("id"), str) or not data["id"]:
        return None
    if pick(data, "timestamp", "ts") is None:
        return None
    return data


def build_query(*, agent_id: str, want: str = "*") -> dict[str, Any]:
    """Canonical 1.0 query; dual-write short aliases for older listeners."""
    ts = now_ts()
    return {
        "version": VERSION,
        "v": VERSION,
        "protocol": PROTO,
        "proto": PROTO,
        "kind": "query",
        "timestamp": ts,
        "ts": ts,
        "id": agent_id,
        "want": want or "*",
    }


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 control channel (§8). One UTF-8 JSON object per line.
# ---------------------------------------------------------------------------


def is_jsonrpc_envelope(obj: Any) -> bool:
    """True when ``obj`` carries the JSON-RPC 2.0 ``jsonrpc`` marker."""
    return isinstance(obj, dict) and obj.get("jsonrpc") == JSONRPC


def jsonrpc_request(
    req_id: int | str, method: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 request (§8.2). ``params`` is always an object."""
    return {
        "jsonrpc": JSONRPC,
        "id": req_id,
        "method": method,
        "params": dict(params or {}),
    }


def jsonrpc_notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 notification (no ``id``, no reply expected, §8.5)."""
    return {"jsonrpc": JSONRPC, "method": method, "params": dict(params or {})}


def jsonrpc_result(req_id: int | str, result: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC, "id": req_id, "result": dict(result or {})}


def jsonrpc_error(
    req_id: int | str | None,
    bmahs_code: str,
    message: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response with ``error.data.bmahs_code`` (§8.4)."""
    code, retryable = BM_ERRORS.get(bmahs_code, (-32603, False))
    data: dict[str, Any] = {"bmahs_code": bmahs_code, "retryable": retryable}
    if extra:
        data.update(extra)
    return {
        "jsonrpc": JSONRPC,
        "id": req_id,
        "error": {
            "code": code,
            "message": message or bmahs_code,
            "data": data,
        },
    }


def jsonrpc_error_body(
    method: str,
    error: Any,
    *,
    default_code: str = "internal-error",
) -> dict[str, Any]:
    """Normalize a JSON-RPC ``error`` object into the legacy ``ok/code`` shape.

    Downstream code (tools, desktop) consumes ``{"ok": False, "code": ..., ...}``;
    keep that stable while translating 1.2 errors back into it.
    """
    if not isinstance(error, dict):
        bmahs_code, retryable = default_code, BM_ERRORS.get(default_code, (0, False))[1]
        return {
            "ok": False,
            "action": method,
            "code": bmahs_code,
            "error": str(error),
            "retryable": retryable,
        }
    raw_code = error.get("code")
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    bmahs_code, retryable = bmahs_error_info(data.get("bmahs_code"), raw_code)
    body: dict[str, Any] = {
        "ok": False,
        "action": method,
        "code": bmahs_code,
        "error": str(error.get("message") or bmahs_code),
        "retryable": bool(data.get("retryable", retryable)),
    }
    jsonrpc_code = (
        raw_code if isinstance(raw_code, int) else BM_ERRORS.get(bmahs_code, (None, False))[0]
    )
    if jsonrpc_code is not None:
        body["jsonrpc_code"] = jsonrpc_code
    for key, value in data.items():
        if key in {"bmahs_code", "retryable"}:
            continue
        body[key] = value
    return body


def jsonrpc_result_body(method: str, result: Any) -> dict[str, Any]:
    """Normalize a JSON-RPC ``result`` object into the legacy ``ok`` shape.

    A malformed (non-object) ``result`` becomes an ``internal-error`` so callers
    never silently accept a garbage success.
    """
    if not isinstance(result, dict):
        return {
            "ok": False,
            "action": method,
            "code": "internal-error",
            "error": "result must be an object",
            "retryable": False,
        }
    return {"ok": True, "action": method, **result}


def parse_control_uri(control: str) -> tuple[str, int, int]:
    """Return (host, port, AF_INET or AF_INET6)."""
    if not control:
        raise ValueError("empty control uri")
    parsed = urlparse(control)
    scheme = (parsed.scheme or "tcp").lower()
    if scheme != "tcp":
        raise ValueError(f"unsupported control scheme: {scheme}")
    host = parsed.hostname
    port = parsed.port
    if not host or not port:
        raise ValueError(f"invalid control uri: {control}")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    return host, int(port), family


def normalize_fields(raw: Any, *, as_args: bool = True) -> tuple[list[OpArg], bool]:
    """Parse args/returns. String arrays (1.0) are compatible but not fully typed."""
    if not raw:
        return [], True
    if not isinstance(raw, list):
        return [], True
    out: list[OpArg] = []
    typed = True
    for item in raw:
        if isinstance(item, str):
            typed = False
            out.append(OpArg(name=item, type="string", required=False, desc=""))
        elif isinstance(item, dict) and item.get("name"):
            required = bool(item.get("required", False)) if as_args else False
            enum = item.get("enum")
            desc = pick(item, "description", "desc", default="") or ""
            out.append(
                OpArg(
                    name=str(item["name"]),
                    type=str(item.get("type") or "string"),
                    required=required,
                    desc=str(desc),
                    min=item.get("min"),
                    max=item.get("max"),
                    enum=[str(x) for x in enum] if isinstance(enum, list) else None,
                    unit=str(item["unit"]) if item.get("unit") else None,
                    example=item.get("example"),
                    default=item.get("default"),
                )
            )
        else:
            typed = False
    return out, typed


def normalize_args(args: Any) -> list[OpArg]:
    """Accept typed object args or string-name arrays."""
    fields, _ = normalize_fields(args, as_args=True)
    return fields


@dataclass
class OpArg:
    name: str
    type: str = "string"
    required: bool = False
    desc: str = ""
    min: float | int | None = None
    max: float | int | None = None
    enum: list[str] | None = None
    unit: str | None = None
    example: Any = None
    default: Any = None

    def json_schema_type(self) -> str:
        return {
            "string": "string",
            "int": "integer",
            "integer": "integer",
            "number": "number",
            "float": "number",
            "bool": "boolean",
            "boolean": "boolean",
            "object": "object",
            "array": "array",
        }.get(self.type, "string")

    def to_json_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": self.json_schema_type()}
        parts: list[str] = []
        if self.desc:
            parts.append(self.desc)
        if self.unit:
            parts.append(f"单位 {self.unit}")
        if self.example is not None:
            parts.append(f"示例 {self.example}")
        if self.default is not None:
            parts.append(f"缺省 {self.default}")
        if parts:
            schema["description"] = "；".join(parts)
        if self.min is not None:
            schema["minimum"] = self.min
        if self.max is not None:
            schema["maximum"] = self.max
        if self.enum:
            schema["enum"] = self.enum
        return schema

    def to_public_dict(self, *, include_required: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "type": self.type,
            "desc": self.desc,
            "description": self.desc,
        }
        if include_required:
            data["required"] = self.required
        if self.min is not None:
            data["min"] = self.min
        if self.max is not None:
            data["max"] = self.max
        if self.enum:
            data["enum"] = self.enum
        if self.unit:
            data["unit"] = self.unit
        if self.example is not None:
            data["example"] = self.example
        if self.default is not None:
            data["default"] = self.default
        return data


@dataclass
class Op:
    name: str
    desc: str
    args: list[OpArg] = field(default_factory=list)
    result: str = ""
    returns: list[OpArg] = field(default_factory=list)
    any_of: list[str] = field(default_factory=list)
    typed: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Op | None:
        name = data.get("name")
        if not isinstance(name, str) or not name:
            return None
        desc = pick(data, "description", "desc", default=name)
        if not isinstance(desc, str):
            desc = name
        args, args_typed = normalize_fields(data.get("args"), as_args=True)
        returns, ret_typed = normalize_fields(data.get("returns"), as_args=False)
        any_of_raw = data.get("any_of")
        any_of = [str(x) for x in any_of_raw] if isinstance(any_of_raw, list) else []
        result = data.get("result")
        return cls(
            name=name.lower(),
            desc=desc,
            args=args,
            result=str(result) if isinstance(result, str) else "",
            returns=returns,
            any_of=any_of,
            typed=args_typed and ret_typed,
        )

    def to_public_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "desc": self.desc,
            "description": self.desc,
            "args": [a.to_public_dict() for a in self.args],
            "result": self.result,
            "returns": [a.to_public_dict(include_required=False) for a in self.returns],
        }
        if self.any_of:
            data["any_of"] = self.any_of
        return data


@dataclass
class Security:
    scope: str = "lan"
    auth: str = "none"
    occupancy: str = "exclusive"
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    confirm: list[str] = field(default_factory=list)
    confirm_timeout: int = 30
    notes: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> Security:
        from bmahs.protocol import normalize_occupancy

        if not isinstance(data, dict):
            return cls()
        allow = data.get("allow") if isinstance(data.get("allow"), list) else []
        deny = data.get("deny") if isinstance(data.get("deny"), list) else []
        confirm = data.get("confirm") if isinstance(data.get("confirm"), list) else []
        raw_ct = data.get("confirm_timeout")
        if isinstance(raw_ct, (int, float)):
            confirm_timeout = max(5, min(300, int(raw_ct)))
        else:
            confirm_timeout = 30
        return cls(
            scope=str(data.get("scope") or "lan"),
            auth=str(data.get("auth") or "none"),
            occupancy=normalize_occupancy(data.get("occupancy")),
            allow=[str(x) for x in allow],
            deny=[str(x) for x in deny],
            confirm=[str(x).lower() for x in confirm],
            confirm_timeout=confirm_timeout,
            notes=str(data.get("notes") or ""),
        )


def parse_ops(raw: Any) -> list[Op]:
    if not isinstance(raw, list):
        return []
    ops: list[Op] = []
    for item in raw:
        if isinstance(item, dict):
            op = Op.from_dict(item)
            if op:
                ops.append(op)
    return ops


def want_matches(want: str | None, device_type: str) -> bool:
    if not want:
        return True
    parts = [p.strip().lower() for p in str(want).split(",") if p.strip()]
    if not parts or "*" in parts or "bmahs" in parts:
        return True
    return device_type.lower() in parts

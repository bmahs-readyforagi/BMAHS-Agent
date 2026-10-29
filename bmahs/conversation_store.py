"""Conversation memory with folder classification under ~/.bmahs-agent/conversations."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from bmahs.agent.config import CONFIG_DIR

log = logging.getLogger("bmahs.conversation_store")

ROOT = CONFIG_DIR / "conversations"
FOLDERS_PATH = ROOT / "folders.json"
INDEX_PATH = ROOT / "index.json"
META_PATH = ROOT / "meta.json"
BODY_DIR = ROOT / "c"

UNFILED = ""  # folder_id for conversations not in a folder


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _atomic_write(path: Path, payload: str) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    if path.parent != ROOT:
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=ROOT)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        log.debug("write %s failed: %s", path, exc)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _read_json(path: Path, default: Any) -> Any:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except OSError as exc:
        log.debug("read %s failed: %s", path, exc)
        return default
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("corrupt %s; using default", path)
        return default
    return data


def _write_json(path: Path, data: Any) -> None:
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@dataclass
class Folder:
    id: str
    name: str
    created_at: str = field(default_factory=_now)


@dataclass
class ConversationSummary:
    id: str
    title: str
    folder_id: str = UNFILED
    updated_at: str = field(default_factory=_now)
    preview: str = ""


@dataclass
class Conversation:
    id: str
    title: str = "新对话"
    folder_id: str = UNFILED
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    ui_entries: list[dict[str, str]] = field(default_factory=list)
    llm_history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Conversation:
        entries = data.get("ui_entries") if isinstance(data.get("ui_entries"), list) else []
        history = data.get("llm_history") if isinstance(data.get("llm_history"), list) else []
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex),
            title=str(data.get("title") or "新对话"),
            folder_id=str(data.get("folder_id") or UNFILED),
            created_at=str(data.get("created_at") or _now()),
            updated_at=str(data.get("updated_at") or _now()),
            ui_entries=[
                {
                    "kind": str(e.get("kind") or ""),
                    "text": str(e.get("text") or ""),
                    "meta": str(e.get("meta") or ""),
                }
                for e in entries
                if isinstance(e, dict)
            ],
            llm_history=[h for h in history if isinstance(h, dict)],
        )


def _body_path(conv_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "", conv_id) or "unknown"
    return BODY_DIR / f"{safe}.json"


def load_folders() -> list[Folder]:
    raw = _read_json(FOLDERS_PATH, [])
    out: list[Folder] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not fid or not name:
            continue
        out.append(Folder(id=fid, name=name, created_at=str(item.get("created_at") or _now())))
    return out


def save_folders(folders: list[Folder]) -> None:
    _write_json(FOLDERS_PATH, [asdict(f) for f in folders])


def create_folder(name: str) -> Folder:
    name = (name or "").strip() or "未命名文件夹"
    folders = load_folders()
    folder = Folder(id=uuid.uuid4().hex[:12], name=name)
    folders.append(folder)
    save_folders(folders)
    return folder


def rename_folder(folder_id: str, name: str) -> Folder | None:
    name = (name or "").strip()
    if not name:
        return None
    folders = load_folders()
    for folder in folders:
        if folder.id == folder_id:
            folder.name = name
            save_folders(folders)
            return folder
    return None


def delete_folder(folder_id: str, *, move_to: str = UNFILED) -> None:
    folders = [f for f in load_folders() if f.id != folder_id]
    save_folders(folders)
    index = load_index()
    changed = False
    for row in index:
        if row.folder_id == folder_id:
            row.folder_id = move_to
            changed = True
    if changed:
        save_index(index)
        for row in index:
            if row.folder_id == move_to:
                body = get(row.id)
                if body and body.folder_id == folder_id:
                    body.folder_id = move_to
                    _write_body(body)


def load_index() -> list[ConversationSummary]:
    raw = _read_json(INDEX_PATH, [])
    out: list[ConversationSummary] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        if not cid:
            continue
        out.append(
            ConversationSummary(
                id=cid,
                title=str(item.get("title") or "新对话"),
                folder_id=str(item.get("folder_id") or UNFILED),
                updated_at=str(item.get("updated_at") or _now()),
                preview=str(item.get("preview") or ""),
            )
        )
    out.sort(key=lambda r: r.updated_at, reverse=True)
    return out


def save_index(rows: list[ConversationSummary]) -> None:
    _write_json(INDEX_PATH, [asdict(r) for r in rows])


def load_meta() -> dict[str, str]:
    raw = _read_json(META_PATH, {})
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def save_meta(meta: dict[str, str]) -> None:
    _write_json(META_PATH, meta)


def get_active_id() -> str:
    return load_meta().get("active_id") or ""


def set_active_id(conv_id: str) -> None:
    meta = load_meta()
    meta["active_id"] = conv_id
    save_meta(meta)


def get_folder_filter() -> str:
    """Empty string = all; '__unfiled__' = no folder; else folder id."""
    return load_meta().get("folder_filter") or ""


def set_folder_filter(value: str) -> None:
    meta = load_meta()
    meta["folder_filter"] = value
    save_meta(meta)


def _write_body(conv: Conversation) -> None:
    BODY_DIR.mkdir(parents=True, exist_ok=True)
    _write_json(_body_path(conv.id), conv.to_dict())


def _upsert_index(conv: Conversation) -> None:
    preview = ""
    for entry in conv.ui_entries:
        if entry.get("kind") == "user" and entry.get("text"):
            preview = str(entry["text"]).strip().replace("\n", " ")[:80]
            break
    title = conv.title.strip() or "新对话"
    if title == "新对话" and preview:
        title = preview[:32]
        conv.title = title
    row = ConversationSummary(
        id=conv.id,
        title=title,
        folder_id=conv.folder_id or UNFILED,
        updated_at=conv.updated_at,
        preview=preview,
    )
    index = [r for r in load_index() if r.id != conv.id]
    index.insert(0, row)
    save_index(index)


def get(conv_id: str) -> Conversation | None:
    path = _body_path(conv_id)
    raw = _read_json(path, None)
    if not isinstance(raw, dict):
        return None
    return Conversation.from_dict(raw)


def create(*, folder_id: str = UNFILED, title: str = "新对话") -> Conversation:
    conv = Conversation(id=uuid.uuid4().hex, title=title or "新对话", folder_id=folder_id or UNFILED)
    _write_body(conv)
    _upsert_index(conv)
    set_active_id(conv.id)
    return conv


def save(conv: Conversation) -> Conversation:
    conv.updated_at = _now()
    if not conv.title or conv.title == "新对话":
        for entry in conv.ui_entries:
            if entry.get("kind") == "user" and (entry.get("text") or "").strip():
                conv.title = str(entry["text"]).strip().replace("\n", " ")[:32]
                break
    _write_body(conv)
    _upsert_index(conv)
    set_active_id(conv.id)
    return conv


def delete(conv_id: str) -> None:
    path = _body_path(conv_id)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.debug("delete body failed: %s", exc)
    save_index([r for r in load_index() if r.id != conv_id])
    if get_active_id() == conv_id:
        set_active_id("")


def move_to_folder(conv_id: str, folder_id: str) -> Conversation | None:
    conv = get(conv_id)
    if conv is None:
        return None
    conv.folder_id = folder_id or UNFILED
    return save(conv)


def rename(conv_id: str, title: str) -> Conversation | None:
    title = (title or "").strip()
    if not title:
        return None
    conv = get(conv_id)
    if conv is None:
        return None
    conv.title = title[:64]
    return save(conv)


def list_conversations(*, folder_filter: str | None = None) -> list[ConversationSummary]:
    """folder_filter: None/''=all, '__unfiled__'=no folder, else folder id."""
    rows = load_index()
    filt = UNFILED if folder_filter is None else folder_filter
    if filt == "" or filt is None:
        return rows
    if filt == "__unfiled__":
        return [r for r in rows if not r.folder_id]
    return [r for r in rows if r.folder_id == filt]


def ensure_active(*, folder_id: str = UNFILED) -> Conversation:
    active = get_active_id()
    if active:
        conv = get(active)
        if conv is not None:
            return conv
    return create(folder_id=folder_id)

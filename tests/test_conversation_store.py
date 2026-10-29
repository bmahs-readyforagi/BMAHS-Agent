from __future__ import annotations

from pathlib import Path

import bmahs.conversation_store as store


def test_conversation_folders_and_memory(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "FOLDERS_PATH", tmp_path / "folders.json")
    monkeypatch.setattr(store, "INDEX_PATH", tmp_path / "index.json")
    monkeypatch.setattr(store, "META_PATH", tmp_path / "meta.json")
    monkeypatch.setattr(store, "BODY_DIR", tmp_path / "c")

    folder = store.create_folder("设备联调")
    assert folder.name == "设备联调"
    assert any(f.id == folder.id for f in store.load_folders())

    conv = store.create(folder_id=folder.id, title="新对话")
    conv.ui_entries = [
        {"kind": "user", "text": "把音乐转到华为音箱", "meta": ""},
        {"kind": "assistant", "text": "好的，我来路由。", "meta": "glm"},
    ]
    conv.llm_history = [
        {"role": "user", "content": "把音乐转到华为音箱"},
        {"role": "assistant", "content": "好的，我来路由。"},
    ]
    saved = store.save(conv)
    assert saved.title.startswith("把音乐")
    assert store.get_active_id() == saved.id

    loaded = store.get(saved.id)
    assert loaded is not None
    assert len(loaded.ui_entries) == 2
    assert loaded.llm_history[0]["role"] == "user"

    rows = store.list_conversations(folder_filter=folder.id)
    assert [r.id for r in rows] == [saved.id]

    store.move_to_folder(saved.id, store.UNFILED)
    assert store.list_conversations(folder_filter="__unfiled__")[0].id == saved.id

    store.delete(saved.id)
    assert store.get(saved.id) is None
    assert store.list_conversations() == []

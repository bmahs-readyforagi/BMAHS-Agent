from __future__ import annotations

import json
import time
from pathlib import Path

import bmahs.sighting_store as store


def test_seed_candidates_filter_budget_and_priority(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "known-devices.json"
    monkeypatch.setattr(store, "STORE_PATH", path)
    monkeypatch.setattr(store, "STORE_DIR", tmp_path)
    now = time.time()
    path.write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "id": "wifi-lighting-26",
                        "type": "light",
                        "control": "tcp://192.168.3.63:9553",
                        "seen_at": now,
                    },
                    {
                        "id": "old-player",
                        "type": "player",
                        "control": "tcp://192.168.1.2:9528",
                        "seen_at": now - 100,
                    },
                    {
                        "id": "bridge-1",
                        "type": "bridge",
                        "control": "tcp://192.168.1.1:9527",
                        "seen_at": now - 50,
                    },
                    {
                        "id": "qq-1",
                        "type": "qqmusicstream",
                        "control": "tcp://192.168.1.3:9560",
                        "seen_at": now - 10,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    got = store.load_seed_candidates(budget=2)
    assert [x["id"] for x in got] == ["bridge-1", "qq-1"]


def test_probe_failure_cooldown_keeps_address(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "known-devices.json"
    monkeypatch.setattr(store, "STORE_PATH", path)
    monkeypatch.setattr(store, "STORE_DIR", tmp_path)
    store.remember(
        device_id="bridge-1",
        control="tcp://192.168.1.1:9527",
        type_name="bridge",
        name="bridge",
    )
    assert store.note_probe_failure("bridge-1") == "kept"
    items = store.load()
    assert items[0]["fail_count"] == 1
    # 首败冷却 5 分钟
    assert 0 < store.cooldown_remaining(items[0]) <= store.COOLDOWN_FIRST_FAIL_SEC
    assert store.load_seed_candidates() == []

    # 强制冷却过期后再失败两次：仍保留地址（不再 3 次失败即清除）
    for _ in range(2):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["devices"][0]["last_fail_at"] = time.time() - store.COOLDOWN_LATER_FAIL_SEC - 1
        path.write_text(json.dumps(raw), encoding="utf-8")
        assert store.note_probe_failure("bridge-1") == "kept"
    items = store.load()
    assert items[0]["fail_count"] == 3
    # 第 2 次起冷却 30 分钟
    assert 0 < store.cooldown_remaining(items[0]) <= store.COOLDOWN_LATER_FAIL_SEC
    # 地址记忆保留：冷却过期后仍会再次探测
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["devices"][0]["last_fail_at"] = time.time() - store.COOLDOWN_LATER_FAIL_SEC - 1
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert [x["id"] for x in store.load_seed_candidates()] == ["bridge-1"]

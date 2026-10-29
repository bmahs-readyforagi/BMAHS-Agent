from __future__ import annotations

import time

from bmahs.device import Device, DeviceCatalog


def _announce(device_id: str) -> dict:
    return {
        "id": device_id,
        "type": "phone",
        "control": "tcp://192.168.11.98:9530",
        "state": "registered",
    }


def test_bonjour_only_device_pruned_by_bonjour_timeout() -> None:
    """Bonjour-only 设备超过 bonjour_timeout（默认 15 min）后会被清理。

    此前实现把 bonjour_alive=True 当作「永久豁免 stale」处理，导致 Bonjour-only
    设备硬关机/离开网关后列表残留直至 30 min+ ServiceRecord TTL。修复后按
    source 选择更短阈值，超过 bonjour_timeout 即视为离线。
    """
    catalog = DeviceCatalog()
    catalog.upsert_announce(_announce("bmahs-phone-01"), source="bonjour")
    catalog.get("bmahs-phone-01").last_seen = time.time() - 1000  # > 15 min
    dropped = catalog.prune_stale()
    assert [d.id for d in dropped] == ["bmahs-phone-01"]
    assert catalog.get("bmahs-phone-01") is None


def test_bonjour_device_survives_short_window() -> None:
    """Bonjour-only 设备在 bonjour_timeout 之内不应被清理。"""
    catalog = DeviceCatalog()
    catalog.upsert_announce(_announce("bmahs-phone-01"), source="bonjour")
    catalog.get("bmahs-phone-01").last_seen = time.time() - 100  # 100 s
    assert catalog.prune_stale() == []
    assert catalog.get("bmahs-phone-01") is not None


def test_mixed_source_recently_udp_uses_udp_timeout() -> None:
    """混合设备最近一次是 UDP：按 hb/默认 60 s 窗口清理（比 Bonjour 兜底更短）。"""
    catalog = DeviceCatalog()
    catalog.upsert_announce(_announce("bmahs-phone-01"), source="bonjour")
    catalog.upsert_announce(_announce("bmahs-phone-01"), source="udp")
    catalog.get("bmahs-phone-01").last_seen = time.time() - 1000  # > 60 s UDP stale
    dropped = catalog.prune_stale()
    assert [d.id for d in dropped] == ["bmahs-phone-01"]
    assert catalog.get("bmahs-phone-01") is None


def test_udp_device_survives_within_hb_window() -> None:
    catalog = DeviceCatalog()
    device = catalog.upsert_announce({**_announce("mhs-mouse-01"), "hb": 5}, source="udp")
    device.last_seen = time.time() - 30  # within 60 s
    assert catalog.prune_stale() == []
    assert catalog.get("mhs-mouse-01") is not None


def test_bonjour_gone_drops_bonjour_only_device() -> None:
    catalog = DeviceCatalog()
    catalog.upsert_announce(_announce("bmahs-phone-01"), source="bonjour")
    dropped = catalog.bonjour_gone("bmahs-phone-01")
    assert dropped is not None
    assert catalog.get("bmahs-phone-01") is None


def test_udp_device_still_pruned() -> None:
    catalog = DeviceCatalog()
    device = catalog.upsert_announce(_announce("mhs-mouse-01"), source="udp")
    device.last_seen = time.time() - 2000  # past default stale window (60 s)
    dropped = catalog.prune_stale()
    assert [item.id for item in dropped] == ["mhs-mouse-01"]


def test_mark_unreachable_clears_managed() -> None:
    device = Device(id="bmahs-phone-01", state="online", holder="bmahs-ctl", busy=True)
    device.mark_unreachable()
    assert device.state == "offline"
    assert device.busy is False
    assert device.holder is None
    assert device.control_unreachable
    device.apply_announce(
        {
            "id": "bmahs-phone-01",
            "state": "managed",
            "holder": "bmahs-ctl",
            "busy": True,
            "control": "tcp://192.168.11.98:9530",
        }
    )
    # Announce must not copy state=online or clear a failed probe.
    assert device.control_unreachable is True
    assert device.state == "offline"
    assert device.busy is False
    assert device.holder is None
    device.apply_hello({"action": "hello", "id": "bmahs-phone-01", "state": "registered"})
    assert device.control_unreachable is False
    assert device.state == "online"
    assert device.busy is False


def test_hello_does_not_retarget_id() -> None:
    express = Device(id="airplay-192-168-3-55-7000-heguangzhong-s-airport-express")
    express.name = "heguangzhong's AirPort Express"
    express.apply_hello(
        {
            "action": "hello",
            "id": "bt-spk-2c780e6b3847",
            "name": "华为AI音箱-02569",
            "state": "online",
        }
    )
    assert express.id == "airplay-192-168-3-55-7000-heguangzhong-s-airport-express"
    assert express.name == "heguangzhong's AirPort Express"

    catalog = DeviceCatalog()
    catalog._devices[express.id] = express
    huawei = catalog.upsert_announce(
        {"id": "bt-spk-2c780e6b3847", "name": "华为AI音箱-02569", "type": "speaker"}
    )
    # Display id was not stolen, so the two rows stay distinct.
    assert express.id != huawei.id
    # A previous bad rewrite still deletes every entry showing that id.
    express.id = "bt-spk-2c780e6b3847"
    catalog.remove("bt-spk-2c780e6b3847")
    assert catalog.get("bt-spk-2c780e6b3847") is None
    assert catalog.get("airplay-192-168-3-55-7000-heguangzhong-s-airport-express") is None


def test_announce_does_not_copy_online() -> None:
    device = Device(id="airplay-192-168-3-55-7000-heguangzhong-s-airport-express")
    device.apply_announce(
        {
            "id": device.id,
            "name": "heguangzhong's Airport Express",
            "state": "online",
            "control": "tcp://127.0.0.1:9541",
        },
        source="bonjour",
    )
    assert device.state == "offline"
    assert device.control_unreachable is False
    device.mark_unreachable()
    device.apply_announce({"id": device.id, "state": "online", "control": "tcp://127.0.0.1:9541"})
    assert device.state == "offline"
    assert device.control_unreachable is True


def test_hello_parses_occupancy_and_endpoints() -> None:
    from bmahs.device import Device
    from bmahs.messages import Security

    sec = Security.from_dict({"confirm": ["power.off"], "confirm_timeout": 45, "occupancy": "last-wins"})
    assert sec.confirm_timeout == 45
    assert sec.occupancy == "last-wins"
    clamped = Security.from_dict({"confirm_timeout": 999})
    assert clamped.confirm_timeout == 300
    defaulted = Security.from_dict({})
    assert defaulted.confirm_timeout == 30
    assert defaulted.occupancy == "exclusive"

    device = Device(id="src-1")
    device.apply_hello(
        {
            "action": "hello",
            "id": "src-1",
            "state": "online",
            "security": {
                "occupancy": "last-wins",
                "confirm": ["stream.start"],
                "confirm_timeout": 12,
            },
            "endpoints": [
                {
                    "id": "audio_out",
                    "dir": "output",
                    "kind": "audio",
                    "media": ["audio/pcm"],
                    "access": "provide",
                    "description": "播放中的 PCM 输出",
                    "open": "stream.start",
                    "close": "stream.stop",
                }
            ],
        }
    )
    assert device.security is not None
    assert device.security.confirm_timeout == 12
    assert device.security.confirm == ["stream.start"]
    assert device.occupancy == "last-wins"
    assert device.requires_occupy is False
    assert len(device.endpoints) == 1
    assert device.endpoints[0]["id"] == "audio_out"
    public = device.public_dict()
    assert public["security"]["confirm_timeout"] == 12
    assert public["security"]["occupancy"] == "last-wins"
    assert public["occupancy"] == "last-wins"
    assert public["endpoints"][0]["open"] == "stream.start"


def test_same_id_two_controls_two_rows() -> None:
    """同 id 不同 control 各自成行（孪生行），list/get/remove 均按行键工作。"""
    catalog = DeviceCatalog()
    lan = catalog.upsert_announce(
        {"id": "bmahs-qqmusic-01", "type": "qqmusic", "ip": "192.168.88.102", "port": 9560}
    )
    lo = catalog.upsert_announce(
        {"id": "bmahs-qqmusic-01", "type": "qqmusic", "control": "tcp://192.168.88.47:9560"}
    )
    assert lan is not lo, "同 id 不同 control 应是两个对象"
    rows = catalog.list()
    assert len(rows) == 2, "两台同 id 设备都应展示"
    assert all(d.twin for d in rows), "两行都应标记为 twin"
    assert {d.row_key for d in rows} == {
        "bmahs-qqmusic-01@192.168.88.102:9560",
        "bmahs-qqmusic-01@192.168.88.47:9560",
    }
    # effective_id 仅在孪生时带端点后缀
    assert lan.effective_id == "bmahs-qqmusic-01@192.168.88.102:9560"
    # 行键精确解析
    assert catalog.get("bmahs-qqmusic-01@192.168.88.47:9560") is lo
    assert catalog.get("bmahs-qqmusic-01@192.168.88.102:9560") is lan
    # 纯 id 在孪生时返回确定的一行（选优排序）
    assert catalog.get("bmahs-qqmusic-01") in (lan, lo)
    # 按行键删除只删一行
    assert catalog.remove("bmahs-qqmusic-01@192.168.88.47:9560") is lo
    rows = catalog.list()
    assert len(rows) == 1 and rows[0] is lan
    assert rows[0].twin is False, "孪生离开后恢复普通 id"
    assert lan.effective_id == "bmahs-qqmusic-01"
    # 纯 id 删除清掉全部孪生
    catalog.upsert_announce(
        {"id": "bmahs-qqmusic-01", "control": "tcp://192.168.88.47:9560"}
    )
    catalog.remove("bmahs-qqmusic-01")
    assert catalog.list() == []


def test_row_key_helpers() -> None:
    from bmahs.device import endpoint_of, row_key, split_row_key

    assert endpoint_of("tcp://192.168.1.5:9560") == "192.168.1.5:9560"
    assert endpoint_of("tcp://[fe80::1]:9560") == "[fe80::1]:9560"
    assert endpoint_of("") == ""
    key = row_key("lamp-1", "tcp://192.168.1.5:9560")
    assert key == "lamp-1@192.168.1.5:9560"
    assert split_row_key(key) == ("lamp-1", "tcp://192.168.1.5:9560")
    # 普通设备 id 不被误拆
    assert split_row_key("airplay-192-168-88-7-7000-macbook") == (
        "airplay-192-168-88-7-7000-macbook",
        "",
    )
    # 无 control 时行键退化为 id
    assert row_key("lamp-1", "") == "lamp-1"


def test_announce_without_control_migrates_to_addressed_row() -> None:
    catalog = DeviceCatalog()
    bare = catalog.upsert_announce({"id": "lamp-2", "type": "light"})
    assert bare.row_key == "lamp-2"
    moved = catalog.upsert_announce(
        {"id": "lamp-2", "type": "light", "ip": "10.0.0.3", "port": 9500}
    )
    assert moved is bare, "先裸 id 后带地址：同一对象原地迁移到行键"
    assert len(catalog.list()) == 1
    assert bare.row_key == "lamp-2@10.0.0.3:9500"


def test_loopback_twin_collapses_into_lan_row() -> None:
    """同 id 同端口：回环行（Bonjour 本机解析）并入 LAN 行，只显示一行。"""
    catalog = DeviceCatalog()
    # LAN 先到，回环后到
    lan = catalog.upsert_announce(
        {"id": "bmahs-localmusic-01", "control": "tcp://192.168.20.165:9580"}
    )
    catalog.upsert_announce(
        {"id": "bmahs-localmusic-01", "control": "tcp://127.0.0.1:9580"}
    )
    assert len(catalog.list()) == 1
    assert catalog.get("bmahs-localmusic-01") is lan
    assert lan.twin is False
    assert lan.effective_id == "bmahs-localmusic-01"

    # 回环先到，LAN 后到：回环行被并入
    catalog2 = DeviceCatalog()
    catalog2.upsert_announce(
        {"id": "bmahs-localmusic-01", "control": "tcp://127.0.0.1:9580"}
    )
    lan2 = catalog2.upsert_announce(
        {"id": "bmahs-localmusic-01", "control": "tcp://192.168.20.165:9580"}
    )
    assert len(catalog2.list()) == 1
    assert catalog2.get("bmahs-localmusic-01") is lan2

    # 只有回环（mDNS 只解析出本机）时保留该行
    catalog3 = DeviceCatalog()
    catalog3.upsert_announce(
        {"id": "bmahs-localmusic-02", "control": "tcp://127.0.0.1:9580"}
    )
    assert len(catalog3.list()) == 1

    # 同 id 不同端口是两个监听者，不合并
    catalog4 = DeviceCatalog()
    catalog4.upsert_announce(
        {"id": "bmahs-localmusic-03", "control": "tcp://127.0.0.1:9580"}
    )
    catalog4.upsert_announce(
        {"id": "bmahs-localmusic-03", "control": "tcp://192.168.20.165:9581"}
    )
    assert len(catalog4.list()) == 2

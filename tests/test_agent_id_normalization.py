"""KI-063：agent id 归一化（与网关 device_id() 镜像一致）。

现场：agent 设置里 id=「桌面音乐盒」（纯中文）→ 网关把 agent 字段 slug 归一
化后塌缩成通用名 bmahs-device 存成 holder → 本地预检拿原始中文和归一化后的
holder 比，永远不等 → scan/list/release 全被本地拦成 occupied（网关侧零
deny），现象像「网关卡死、无法释放」，重启后照样复现。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from bmahs.agent.config import Settings
from bmahs.device import Device
from bmahs.protocol import norm_agent_id


def _cfg_yaml(tmp_path: Path, agent_id: str) -> Path:
    path = tmp_path / "config.yaml"
    if agent_id:
        path.write_text(f"agent:\n  id: {agent_id}\n", encoding="utf-8")
    return path


def test_norm_agent_id_mirrors_gateway():
    # 纯中文：slug 为空 → 与原名称 sha1 派生的稳定唯一 id
    expected = "id-" + hashlib.sha1("桌面音乐盒".encode("utf-8")).hexdigest()[:8]
    assert norm_agent_id("桌面音乐盒") == expected
    assert norm_agent_id("桌面音乐盒") == expected  # 稳定
    assert norm_agent_id("另一个盒子") != expected  # 唯一
    # ASCII：slug 规则与网关一致（大小写/空格 → 连字符小写）
    assert norm_agent_id("My Agent 01") == "my-agent-01"
    assert norm_agent_id("bmahs-ctl") == "bmahs-ctl"
    # 幂等（网关对收到的值再归一化，结果不变）
    assert norm_agent_id(expected) == expected
    # 空 → anonymous（网关 agent_id() 的同款兜底）
    assert norm_agent_id("") == "anonymous"
    assert norm_agent_id(None) == "anonymous"


def test_settings_load_keeps_raw_agent_id_for_wire(tmp_path):
    """KI-063（Design B）：原始 id 保留上链（网关存 holder_name 供展示），
    身份归一化发生在比对侧（is_held_by_other / _same_agent），不改上链值。"""
    settings = Settings.load(_cfg_yaml(tmp_path, "桌面音乐盒"))
    assert settings.agent.id == "桌面音乐盒"  # 原样上链
    # ASCII id 原样保留
    settings2 = Settings.load(_cfg_yaml(tmp_path, "bmahs-ctl"))
    assert settings2.agent.id == "bmahs-ctl"
    # 带空格/大写的 id 也原样保留（比对侧归一化）
    settings3 = Settings.load(_cfg_yaml(tmp_path, "BMAHS Agent 01"))
    assert settings3.agent.id == "BMAHS Agent 01"


def test_settings_load_empty_agent_id_falls_back_to_default(tmp_path):
    settings = Settings.load(_cfg_yaml(tmp_path, ""))
    assert settings.agent.id == "bmahs-ctl"
    # 无配置文件 → 默认值
    settings2 = Settings.load(tmp_path / "missing.yaml")
    assert settings2.agent.id == "bmahs-ctl"


def test_local_precheck_normalizes_both_sides():
    """修复核心：holder（网关归一化结果）与本机原始 id（中文）归一化后相等
    → 不再误判他人占用；不同身份仍拦。"""
    norm = norm_agent_id("桌面音乐盒")
    dev = Device(id="gw", sec={"occupancy": "exclusive"}, holder=norm)
    assert dev.is_held_by_other("桌面音乐盒") is False  # 原始中文 vs 归一化 holder
    assert dev.is_held_by_other(norm) is False
    assert dev.is_held_by_other("另一个盒子") is True
    # ASCII 大小写/空格差异也归一化后比较
    dev2 = Device(id="gw", sec={"occupancy": "exclusive"}, holder="bmahs-agent-01")
    assert dev2.is_held_by_other("BMAHS Agent 01") is False
    # 无占用
    dev3 = Device(id="gw", sec={"occupancy": "exclusive"}, holder=None)
    assert dev3.is_held_by_other("桌面音乐盒") is False
    # last-wins 设备不拦
    dev4 = Device(id="gw", sec={"occupancy": "last-wins"}, holder="x")
    assert dev4.is_held_by_other("桌面音乐盒") is False


def test_device_applies_holder_name_from_snapshot():
    """提示可读性：网关视图里的 holder_name（原始中文）落到 Device，供本地 occupied 提示用。"""
    norm = norm_agent_id("桌面音乐盒")
    dev = Device(id="gw", sec={"occupancy": "exclusive"})
    dev.apply_event({"holder": norm, "holder_name": "桌面音乐盒", "busy": True})
    assert dev.holder == norm
    assert dev.holder_name == "桌面音乐盒"
    # 网关 release 后 holder 清空，holder_name 一并清
    dev.apply_event({"holder": "", "busy": False})
    assert dev.holder is None
    assert dev.holder_name is None
    # 不可达清空
    dev.apply_event({"holder": norm, "holder_name": "桌面音乐盒", "busy": True})
    dev.mark_unreachable()
    assert dev.holder is None and dev.holder_name is None

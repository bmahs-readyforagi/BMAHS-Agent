from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from bmahs.agent.locale import normalize_ui_language
from bmahs.protocol import DEFAULT_AGENT_ID

CONFIG_DIR = Path.home() / ".bmahs-agent"
CONFIG_PATH = CONFIG_DIR / "config.yaml"

log = logging.getLogger("bmahs.agent.config")


class LlmConfig(BaseModel):
    name: str = "GLM5.3"
    base_url: str = "https://open.bigmodel.cn/api/coding/paas/v4"
    # 密钥不入库：优先读环境变量（BMAHS_API_KEY/OPENAI_API_KEY），
    # 或写在 ~/.bmahs-agent/config.yaml（已被 gitignore）
    api_key: str = ""
    model: str = "GLM5.3"
    temperature: float = 0.4
    max_tokens: int = 2048
    enabled: bool = True

    def label(self) -> str:
        return (self.name or self.model or self.base_url or "未命名").strip()


class AgentConfig(BaseModel):
    id: str = "bmahs-ctl"
    want: str = "*"
    enable_bonjour: bool = True
    auto_release: bool = True
    # Hard ceiling for every occupy lease (seconds). Default 60.
    max_occupy_ttl: int = 60


class AppConfig(BaseModel):
    model_config = {"extra": "ignore"}
    theme: str = "night"
    voice_language: str = "zh-CN"
    # Interface language and the language the agent uses with the user: zh | en
    ui_language: str = "zh"
    whisper_model: str = "small"
    # Mirror pane: left | middle | right | float
    mirror_placement: str = "right"
    # Device list sidebar in the main window
    sidebar_visible: bool = True
    # full = chat; simple = walkie-talkie
    ui_mode: str = "simple"
    # toggle = tap to talk; hold = press and hold
    simple_mic: str = "toggle"
    # Bottom execution log in simple mode
    simple_log_visible: bool = True
    # File/console diagnostic logging (~/.bmahs-agent/logs)
    log_enabled: bool = True
    # debug | info | warning | error
    log_level: str = "info"
    # Manual test-op dialog: last submitted args, keyed as "action.arg"
    # (e.g. play.track_id / play.q / volume.level)
    last_test_args: dict[str, Any] = Field(default_factory=dict)


class Settings(BaseModel):
    model_config = {"extra": "ignore"}
    llms: list[LlmConfig] = Field(default_factory=lambda: [LlmConfig()])
    agent: AgentConfig = Field(default_factory=AgentConfig)
    app: AppConfig = Field(default_factory=AppConfig)

    @model_validator(mode="before")
    @classmethod
    def _migrate_llm(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        llms = data.get("llms")
        llm = data.get("llm")
        if not (isinstance(llms, list) and llms) and isinstance(llm, dict):
            data["llms"] = [llm]
        data.pop("llm", None)
        return data

    @model_validator(mode="after")
    def _ensure_llms(self) -> Settings:
        if not self.llms:
            self.llms = [LlmConfig()]
        if self.app.whisper_model in ("", "whisper-1"):
            self.app.whisper_model = "small"
        self.app.ui_mode = "full" if self.app.ui_mode == "full" else "simple"
        self.app.ui_language = normalize_ui_language(self.app.ui_language)
        self.app.simple_mic = "hold" if self.app.simple_mic == "hold" else "toggle"
        self.app.simple_log_visible = bool(self.app.simple_log_visible)
        self.app.log_enabled = bool(self.app.log_enabled)
        level = (self.app.log_level or "info").strip().lower()
        self.app.log_level = level if level in {"debug", "info", "warning", "error"} else "info"
        # Occupy TTL ceiling: protocol range 10–9999; default 60.
        try:
            cap = int(self.agent.max_occupy_ttl)
        except (TypeError, ValueError):
            cap = 60
        self.agent.max_occupy_ttl = max(10, min(cap, 9999))
        # KI-063：原始 id 保留原样上链——网关把它归一化后存成 holder（身份），
        # 同时存原始名 holder_name（展示，中文提示可读）。身份比较在本地用
        # norm_agent_id 归一化两侧完成（见 device.is_held_by_other / tools），
        # 而不是改上链值。这里只兜底空 id：空 id 上链会被网关归成 anonymous，
        # 全员塌缩成同一身份。
        raw_id = str(self.agent.id or "").strip()
        if not raw_id:
            self.agent.id = DEFAULT_AGENT_ID
        return self

    @property
    def llm(self) -> LlmConfig:
        for cfg in self.llms:
            if cfg.enabled:
                return cfg
        return self.llms[0]

    def llm_chain(self) -> list[LlmConfig]:
        return [cfg for cfg in self.llms if cfg.enabled]

    def model_label(self) -> str:
        names = [(cfg.model or cfg.name).strip() for cfg in self.llm_chain()]
        return " → ".join(name for name in names if name)

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        target = path or CONFIG_PATH
        data: dict[str, Any] = {}
        if target.exists():
            loaded = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
        settings = cls.model_validate(data)
        log.debug("loaded config %s exists=%s", target, target.exists())
        target_cfg = settings.llm
        target_cfg.api_key = (
            os.environ.get("BMAHS_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or target_cfg.api_key
        )
        if os.environ.get("BMAHS_BASE_URL"):
            target_cfg.base_url = os.environ["BMAHS_BASE_URL"]
        if os.environ.get("BMAHS_MODEL"):
            target_cfg.model = os.environ["BMAHS_MODEL"]
        return settings

    def save(self, path: Path | None = None) -> None:
        target = path or CONFIG_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.model_dump()
        payload["llm"] = self.llm.model_dump()
        target.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        log.info("saved config %s", target)

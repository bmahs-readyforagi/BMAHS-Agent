from __future__ import annotations

import logging
from pathlib import Path

from bmahs.agent.runtime import _preview_args
from bmahs.logutil import reset_logging, setup_logging


def _flush() -> None:
    for name in ("bmahs", "httpx"):
        for handler in logging.getLogger(name).handlers:
            handler.flush()


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_logs_split_by_category(tmp_path: Path) -> None:
    reset_logging()
    try:
        setup_logging(console=False, log_dir=tmp_path)
        logging.getLogger("bmahs.desktop").info("ui-event")
        logging.getLogger("bmahs.discover").info("disc-event")
        logging.getLogger("bmahs.control").info("ctl-event")
        logging.getLogger("bmahs.agent.runtime").info("agent-event")
        logging.getLogger("bmahs.desktop.voice").info("voice-event")
        logging.getLogger("bmahs.stt").info("stt-event")
        logging.getLogger("bmahs.sim").info("sim-event")
        logging.getLogger("httpx").info("http-event")
        _flush()

        all_log = _text(tmp_path / "all.log")
        app_log = _text(tmp_path / "app.log")
        discover_log = _text(tmp_path / "discover.log")
        control_log = _text(tmp_path / "control.log")
        agent_log = _text(tmp_path / "agent.log")
        voice_log = _text(tmp_path / "voice.log")
        sim_log = _text(tmp_path / "sim.log")

        assert "ui-event" in all_log and "ui-event" in app_log
        assert "disc-event" in all_log and "disc-event" in discover_log
        assert "disc-event" not in app_log
        assert "ctl-event" in control_log and "ctl-event" not in app_log
        assert "agent-event" in agent_log and "agent-event" not in app_log
        assert "voice-event" in voice_log and "voice-event" not in app_log
        assert "stt-event" in voice_log
        assert "sim-event" in sim_log and "sim-event" not in app_log
        assert "http-event" in all_log and "http-event" in agent_log
        assert "http-event" not in discover_log
    finally:
        reset_logging()


def test_setup_logging_is_idempotent(tmp_path: Path) -> None:
    reset_logging()
    try:
        first = setup_logging(console=False, log_dir=tmp_path)
        n_handlers = len(logging.getLogger("bmahs").handlers)
        second = setup_logging(console=False, log_dir=tmp_path / "other")
        assert first == tmp_path
        assert second == tmp_path
        assert len(logging.getLogger("bmahs").handlers) == n_handlers
    finally:
        reset_logging()


def test_apply_log_settings_disable_and_level(tmp_path: Path) -> None:
    from bmahs.logutil import apply_log_settings

    reset_logging()
    try:
        setup_logging(console=False, log_dir=tmp_path, enabled=True, level="info")
        logging.getLogger("bmahs.agent.tools").info("before-off")
        _flush()
        assert "before-off" in _text(tmp_path / "agent.log")

        apply_log_settings(enabled=False, level="info")
        logging.getLogger("bmahs.agent.tools").info("while-off")
        _flush()
        assert "while-off" not in _text(tmp_path / "agent.log")

        apply_log_settings(enabled=True, level="warning")
        logging.getLogger("bmahs.agent.tools").info("info-filtered")
        logging.getLogger("bmahs.agent.tools").warning("warn-kept")
        _flush()
        body = _text(tmp_path / "agent.log")
        assert "info-filtered" not in body
        assert "warn-kept" in body
    finally:
        reset_logging()


def test_preview_args_strips_token() -> None:
    text = _preview_args('{"token": "secret-token", "action": "on"}')
    assert "secret-token" not in text
    assert "on" in text

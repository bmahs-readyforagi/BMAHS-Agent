from __future__ import annotations

import sys
import types

from bmahs.agent.config import Settings
from bmahs.agent.stt import (
    local_whisper_repo,
    pcm16_to_wav,
    prefers_simplified,
    to_simplified_zh,
    transcribe_local,
    whisper_language,
)


def test_wav_header_roundtrip() -> None:
    pcm = b"\x00\x00" * 160
    wav = pcm16_to_wav(pcm, sample_rate=16000)
    assert wav.startswith(b"RIFF")
    assert b"WAVE" in wav[:16]
    assert len(wav) > len(pcm)


def test_whisper_language_and_local_repo() -> None:
    assert whisper_language("zh-CN") == "zh"
    assert whisper_language("en-US") == "en"
    assert local_whisper_repo("small") == "mlx-community/whisper-small-mlx"
    assert local_whisper_repo("whisper-1") == "mlx-community/whisper-small-mlx"
    assert local_whisper_repo("turbo") == "mlx-community/whisper-large-v3-turbo"
    assert local_whisper_repo("mlx-community/custom") == "mlx-community/custom"
    assert prefers_simplified("zh-CN")
    assert prefers_simplified("zh")
    assert not prefers_simplified("zh-TW")
    assert not prefers_simplified("en-US")


def test_legacy_whisper_model_migrates() -> None:
    settings = Settings.model_validate({"app": {"whisper_model": "whisper-1"}})
    assert settings.app.whisper_model == "small"


def test_to_simplified_zh() -> None:
    assert to_simplified_zh("開啟客廳燈") == "开启客厅灯"
    assert to_simplified_zh("打开客厅灯") == "打开客厅灯"


def test_transcribe_local_uses_mlx(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[dict[str, object]] = []

    def _fake_transcribe(path, **kwargs):  # type: ignore[no-untyped-def]
        calls.append({"path": path, **kwargs})
        return {"text": "開啟客廳燈"}

    mod = types.ModuleType("mlx_whisper")
    mod.transcribe = _fake_transcribe  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_whisper", mod)
    monkeypatch.setattr("bmahs.agent.stt._ensure_whisper_model", lambda _repo: None)
    settings = Settings.model_validate({"app": {"whisper_model": "tiny", "voice_language": "zh-CN"}})
    text = transcribe_local(pcm16_to_wav(b"\x00\x00" * 320), settings)
    assert text == "开启客厅灯"
    assert calls[0]["path_or_hf_repo"] == "mlx-community/whisper-tiny-mlx"
    assert calls[0]["language"] == "zh"
    assert "简体" in str(calls[0].get("initial_prompt") or "")

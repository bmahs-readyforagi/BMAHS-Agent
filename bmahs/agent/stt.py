"""Speech-to-text: local Whisper (mlx-whisper on Apple Silicon)."""

from __future__ import annotations

import io
import logging
import tempfile
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bmahs.agent.config import CONFIG_DIR, Settings

SAMPLE_RATE = 16000
log = logging.getLogger("bmahs.stt")

LOCAL_WHISPER = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "turbo": "mlx-community/whisper-large-v3-turbo",
}

_lock = threading.Lock()
# MLX 的 GPU stream 只属于创建它的那条线程。预热和识别必须共用这一条。
_mlx_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bmahs-mlx")
_mlx_bound_ident: int | None = None


def mlx_executor() -> ThreadPoolExecutor:
    return _mlx_executor


def _bind_mlx_stream() -> None:
    """给当前线程建一条默认 GPU stream。换线程再用旧 stream 会报 Stream(gpu, 1)。"""
    global _mlx_bound_ident
    ident = threading.get_ident()
    if _mlx_bound_ident == ident:
        return
    import mlx.core as mx

    mx.set_default_stream(mx.new_stream(mx.default_device()))
    _mlx_bound_ident = ident
    log.info("mlx stream bound thread=%s", ident)


class SttError(RuntimeError):
    pass


def pcm16_to_wav(pcm: bytes, *, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def whisper_language(locale: str) -> str:
    lowered = (locale or "").replace("_", "-").lower()
    if lowered.startswith("zh"):
        return "zh"
    if lowered.startswith("en"):
        return "en"
    return lowered.split("-")[0] or "zh"


def prefers_simplified(locale: str) -> bool:
    """True for zh-CN / zh / zh-Hans; False for zh-TW / zh-HK / zh-Hant."""
    lowered = (locale or "").replace("_", "-").lower()
    if not lowered.startswith("zh"):
        return False
    if lowered.startswith(("zh-tw", "zh-hk", "zh-mo")) or "hant" in lowered:
        return False
    return True


# Bias Whisper decode toward Simplified Chinese (model otherwise often emits 繁体).
_SIMPLIFIED_PROMPT = "以下是普通话的简体中文句子。"


def to_simplified_zh(text: str) -> str:
    """Convert Traditional Chinese characters to Simplified."""
    try:
        import zhconv
    except ImportError:
        return text
    return zhconv.convert(text, "zh-cn")


def local_whisper_repo(name: str | None) -> str:
    key = (name or "small").strip()
    if key in ("whisper-1", ""):
        key = "small"
    lowered = key.lower()
    if lowered in LOCAL_WHISPER:
        return LOCAL_WHISPER[lowered]
    if "/" in key:
        return key
    return LOCAL_WHISPER["small"]


def _mx_float16():
    import mlx.core as mx

    return mx.float16


def _ensure_whisper_model(repo: str):
    """Load into ModelHolder with float16 — matches mlx_whisper.transcribe(fp16=True).

    ModelHolder only keys by path, so a float32 warmup would poison later decode.
    """
    from mlx_whisper.transcribe import ModelHolder

    dtype = _mx_float16()
    cached = ModelHolder.model
    same_path = cached is not None and ModelHolder.model_path == repo
    wrong_dtype = False
    if same_path and cached is not None:
        try:
            emb = cached.encoder._positional_embedding
            wrong_dtype = emb.dtype != dtype
        except Exception:  # noqa: BLE001
            wrong_dtype = True
    if cached is None or not same_path or wrong_dtype:
        if wrong_dtype:
            log.info("whisper reload dtype mismatch → float16")
        ModelHolder.model = None
        ModelHolder.model_path = None
        ModelHolder.get_model(repo, dtype)
    return ModelHolder.model


def _missing_whisper_error(exc: BaseException) -> SttError:
    import sys

    if getattr(sys, "frozen", False):
        err = SttError("打包应用缺少本地语音识别组件，请重新打包（需包含 mlx-whisper）。")
    else:
        err = SttError(
            "未安装本地语音识别。请执行: uv pip install mlx-whisper --python .venv/bin/python"
        )
    err.__cause__ = exc
    return err


def warmup_local(settings: Settings) -> None:
    """Load Whisper weights into process memory (HF cache on disk is reused)."""
    try:
        import mlx_whisper  # noqa: F401
    except ImportError as exc:
        raise _missing_whisper_error(exc) from exc
    repo = local_whisper_repo(settings.app.whisper_model)
    log.info("whisper warmup start repo=%s dtype=float16", repo)
    _bind_mlx_stream()
    with _lock:
        _ensure_whisper_model(repo)
    log.info("whisper warmup done repo=%s", repo)


def transcribe_local(
    wav: bytes,
    settings: Settings,
    *,
    language: str | None = None,
) -> str:
    try:
        import mlx_whisper
    except ImportError as exc:
        raise _missing_whisper_error(exc) from exc
    _bind_mlx_stream()
    locale = language or settings.app.voice_language or "zh-CN"
    lang = whisper_language(locale)
    repo = local_whisper_repo(settings.app.whisper_model)
    simplified = prefers_simplified(locale)
    log.info(
        "transcribe start repo=%s lang=%s simplified=%s wav_bytes=%s",
        repo,
        lang,
        simplified,
        len(wav),
    )
    cache = CONFIG_DIR / "whisper"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=cache) as tmp:
        tmp.write(wav)
        path = tmp.name
    try:
        with _lock:
            _ensure_whisper_model(repo)
            kwargs: dict[str, object] = {
                "path_or_hf_repo": repo,
                "language": lang,
                "verbose": False,
                "fp16": True,
            }
            if simplified:
                kwargs["initial_prompt"] = _SIMPLIFIED_PROMPT
            result = mlx_whisper.transcribe(path, **kwargs)
    except Exception as exc:  # noqa: BLE001
        log.exception("local whisper failed")
        raise SttError(f"本地语音识别失败: {exc}") from exc
    finally:
        Path(path).unlink(missing_ok=True)
    text = ""
    if isinstance(result, dict):
        text = str(result.get("text") or "").strip()
    if not text:
        raise SttError("没有识别出文字。")
    if simplified:
        text = to_simplified_zh(text)
    log.info("transcribe done chars=%s", len(text))
    return text

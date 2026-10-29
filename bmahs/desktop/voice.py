"""Microphone capture for voice input."""

from __future__ import annotations

import logging
import sys
import threading
import time

from bmahs.agent.config import Settings
from bmahs.agent.stt import (
    SAMPLE_RATE,
    SttError,
    mlx_executor,
    pcm16_to_wav,
    transcribe_local,
    warmup_local,
)

log = logging.getLogger("bmahs.desktop.voice")

_MIC_USAGE = "用于语音输入，把说话内容转成文字发给智能体。"


def _permission_help() -> str:
    return (
        "开发方式启动时，设置里通常不会出现「巴马斯智能体」，"
        "请打开「终端」「iTerm」「Cursor」或「Python」的麦克风开关；"
        "若用打包的 BMAHS-Agent.app，列表里会出现应用名。"
        "也请确认系统声音输入选的是本机麦克风。"
    )


def _mic_error_hint(exc: BaseException) -> str:
    text = str(exc)
    code = ""
    marker = "[PaErrorCode"
    if marker in text:
        start = text.find(marker)
        end = text.find("]", start)
        code = text[start : end + 1] if end > start else text[start:]
    elif "PaErrorCode" in text:
        start = text.find("PaErrorCode")
        end = text.find("]", start)
        code = text[start : end + 1] if end > start else text[start:]
    lower = text.lower()
    if (
        "-9986" in text
        or "-9985" in text
        or "-9999" in text
        or "internal portaudio" in lower
        or "device unavailable" in lower
        or "unanticipated host" in lower
        or "denied" in lower
        or "权限" in text
    ):
        suffix = f"（{code}）" if code else ""
        return f"无法打开麦克风{suffix}。{_permission_help()}"
    return f"无法使用麦克风: {exc}"


def ensure_microphone_permission() -> None:
    """Ask macOS for mic access before PortAudio. Call on the UI thread."""
    if sys.platform != "darwin":
        return
    try:
        from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
        from Foundation import NSBundle, NSDate, NSDefaultRunLoopMode, NSRunLoop
    except ImportError:
        return

    info = NSBundle.mainBundle().infoDictionary()
    if info is not None:
        info["NSMicrophoneUsageDescription"] = _MIC_USAGE
        info["NSAudioCaptureUsageDescription"] = "用于语音输入录音。"

    # 0 notDetermined, 1 restricted, 2 denied, 3 authorized
    status = int(AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio))
    if status == 3:
        return
    if status in (1, 2):
        raise RuntimeError(f"麦克风权限未开启。{_permission_help()}")

    granted = [False]
    done = threading.Event()

    def _handler(ok: bool) -> None:
        granted[0] = bool(ok)
        done.set()

    AVCaptureDevice.requestAccessForMediaType_completionHandler_(AVMediaTypeAudio, _handler)
    deadline = time.time() + 90.0
    while not done.is_set() and time.time() < deadline:
        NSRunLoop.currentRunLoop().runMode_beforeDate_(
            NSDefaultRunLoopMode,
            NSDate.dateWithTimeIntervalSinceNow_(0.05),
        )
    if not done.is_set():
        raise RuntimeError(f"等待麦克风授权超时。{_permission_help()}")
    if not granted[0]:
        raise RuntimeError(f"未允许使用麦克风。{_permission_help()}")
    log.info("microphone permission granted")


def _input_device_candidates() -> list[int | None]:
    """Default first, then other inputs (skip obvious virtual loops when possible)."""
    import sounddevice as sd

    order: list[int | None] = [None]
    try:
        default = sd.default.device
        if isinstance(default, (list, tuple)) and default:
            order = [int(default[0])]
        elif isinstance(default, int) and default >= 0:
            order = [default]
    except Exception:  # noqa: BLE001
        order = [None]

    virtual_markers = ("oray", "ideashare", "blackhole", "soundflower", "virtual", "aggregate")
    physical: list[int] = []
    others: list[int] = []
    try:
        for index, info in enumerate(sd.query_devices()):
            if int(info.get("max_input_channels") or 0) <= 0:
                continue
            if index in order:
                continue
            name = str(info.get("name") or "").lower()
            if any(marker in name for marker in virtual_markers):
                others.append(index)
            else:
                physical.append(index)
    except Exception:  # noqa: BLE001
        return order
    return order + physical + others


class Recorder:
    """Capture 16 kHz mono PCM on a worker thread (no PortAudio callback into Qt)."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._recording = False

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def failed(self) -> BaseException | None:
        return self._error

    def start(self) -> None:
        try:
            import sounddevice as sd  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("未安装录音依赖。请执行: pip install sounddevice numpy") from exc
        ensure_microphone_permission()
        if self._recording:
            return
        self._error = None
        self._stop.clear()
        with self._lock:
            self._chunks = []
        self._recording = True
        log.info("microphone capture start")
        self._thread = threading.Thread(target=self._capture, name="bmahs-mic", daemon=True)
        self._thread.start()

    def _capture(self) -> None:
        try:
            import sounddevice as sd

            last_exc: BaseException | None = None
            for device in _input_device_candidates():
                try:
                    log.info("microphone open device=%s rate=%s", device, SAMPLE_RATE)
                    with sd.RawInputStream(
                        device=device,
                        samplerate=SAMPLE_RATE,
                        channels=1,
                        dtype="int16",
                        blocksize=2048,
                    ) as stream:
                        while not self._stop.is_set():
                            data, _overflowed = stream.read(2048)
                            with self._lock:
                                self._chunks.append(bytes(data))
                    return
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    log.warning("microphone open failed device=%s: %s", device, exc)
                    if self._stop.is_set():
                        break
                    continue
            if last_exc is not None:
                raise RuntimeError(_mic_error_hint(last_exc)) from last_exc
        except Exception as exc:  # noqa: BLE001
            log.exception("microphone capture failed")
            self._error = exc

    def stop(self) -> bytes:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=4)
        self._recording = False
        if self._error is not None:
            msg = str(self._error)
            if not msg.startswith("无法") and "麦克风" not in msg:
                msg = _mic_error_hint(self._error)
            raise RuntimeError(msg) from self._error
        with self._lock:
            pcm = b"".join(self._chunks)
            self._chunks = []
        if len(pcm) < SAMPLE_RATE * 2 * 0.25:
            raise SttError("录音太短，请再说一遍。")
        log.info("microphone capture stop pcm_bytes=%s", len(pcm))
        return pcm16_to_wav(pcm)


async def recognize(wav: bytes, settings: Settings) -> str:
    import asyncio

    locale = settings.app.voice_language or "zh-CN"
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        mlx_executor(), lambda: transcribe_local(wav, settings, language=locale)
    )


async def warmup_voice(settings: Settings) -> None:
    """Background-load Whisper into process memory."""
    import asyncio

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(mlx_executor(), lambda: warmup_local(settings))

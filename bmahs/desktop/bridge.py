"""Stdlib asyncio on a worker thread; Qt UI talks via signals."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from PySide6.QtCore import QObject, Signal

from bmahs.agent.config import Settings
from bmahs.agent.llm import LlmClient
from bmahs.agent.stt import local_whisper_repo
from bmahs.desktop.session import DesktopSession
from bmahs.desktop.voice import recognize, warmup_voice

log = logging.getLogger("bmahs.desktop.bridge")


class AsyncBridge(QObject):
    devices_changed = Signal(object)
    chat_event = Signal(object)
    chat_done = Signal()
    status = Signal(str)
    confirm_needed = Signal(str, str)
    ops_ready = Signal(str, object)
    op_tested = Signal(str, str, object)
    mirror_frame = Signal(str, int, int, object)
    mirror_status = Signal(object, str)
    settings_applied = Signal(str)
    voice_text = Signal(str)
    voice_error = Signal(str)
    conversations_changed = Signal()
    voice_ready = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.session = DesktopSession()
        self.session.on_devices(self._forward_devices)
        self.session.on_frame(self._forward_frame)
        self.session.on_mirror(self._forward_mirror)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._confirm: asyncio.Future[bool] | None = None
        self._chat_fut: Any = None
        self._ready = threading.Event()
        self._warmed_repo: str | None = None

    def _forward_devices(self, devices: list[dict[str, Any]]) -> None:
        self.devices_changed.emit([dict(d) for d in devices])

    def _forward_frame(self, device_id: str, width: int, height: int, payload: bytes) -> None:
        self.mirror_frame.emit(device_id, width, height, payload)

    def _forward_mirror(self, device_id: str | None, message: str) -> None:
        self.mirror_status.emit(device_id, message)

    def start(self) -> None:
        log.info("async bridge starting")
        self._thread = threading.Thread(target=self._thread_main, name="bmahs-aio", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=8)

    def warmup_stt(self, *, force: bool = False) -> None:
        """Load local Whisper in the background so the first mic use is not cold."""
        try:
            self.submit(self._warmup_stt(force=force))
        except RuntimeError:
            log.debug("whisper warmup skipped: bridge not ready")

    async def _warmup_stt(self, *, force: bool = False) -> None:
        repo = local_whisper_repo(self.session.settings.app.whisper_model)
        if not force and self._warmed_repo == repo:
            return
        log.info("scheduling whisper warmup repo=%s", repo)
        try:
            await warmup_voice(self.session.settings)
            self._warmed_repo = repo
            self.voice_ready.emit()
        except Exception as exc:  # noqa: BLE001
            log.warning("whisper warmup failed: %s", exc)

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.session.start())
        except Exception:
            log.exception("discovery failed to start")
        self._ready.set()
        loop.create_task(self._warmup_stt())
        loop.run_forever()
        loop.close()

    def submit(self, coro):  # type: ignore[no-untyped-def]
        if self._loop is None:
            raise RuntimeError("async bridge not started")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def scan(self) -> None:
        self.status.emit("正在扫描局域网…")

        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                fut.result()
                devices = [dict(d) for d in self.session.catalog.public_list()]
                self.devices_changed.emit(devices)
                self.status.emit(f"扫描完成 · {len(devices)} 台设备")
            except Exception as exc:  # noqa: BLE001
                log.exception("scan failed")
                self.status.emit(f"扫描失败: {exc}")

        self.submit(self.session.scan()).add_done_callback(_done)

    def forget_device(self, device_id: str) -> None:
        name = device_id

        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                fut.result()
                devices = [dict(d) for d in self.session.catalog.public_list()]
                self.devices_changed.emit(devices)
                self.status.emit(f"已删除 {name}（本地会话与令牌已清除；扫描可重新发现）")
            except Exception as exc:  # noqa: BLE001
                log.exception("forget device failed")
                self.status.emit(f"删除失败: {exc}")

        self.submit(self.session.forget_device(device_id)).add_done_callback(_done)

    def load_ops(self, device_id: str) -> None:
        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                ops = fut.result()
                self.ops_ready.emit(device_id, ops)
            except Exception as exc:  # noqa: BLE001
                log.exception("load ops failed")
                self.status.emit(f"读取操作失败: {exc}")

        self.submit(self.session.load_ops(device_id)).add_done_callback(_done)

    def test_op(
        self,
        device_id: str,
        action: str,
        args: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
    ) -> None:
        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                result = fut.result()
                self.op_tested.emit(device_id, action, result)
            except Exception as exc:  # noqa: BLE001
                log.exception("test op failed")
                self.op_tested.emit(device_id, action, {"ok": False, "error": str(exc)})

        self.submit(
            self.session.test_op(device_id, action, args, confirmed=confirmed)
        ).add_done_callback(_done)

    def adjust_speaker_volume(self, device_id: str, percent: int, *, release: bool = False) -> None:
        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                result = fut.result()
            except Exception as exc:  # noqa: BLE001
                log.exception("speaker volume failed")
                self.status.emit(f"调音量失败: {exc}")
                return
            if isinstance(result, dict) and result.get("ok") is False:
                err = str(result.get("error") or result.get("code") or "调音量失败")
                self.status.emit(err)

        self.submit(
            self.session.adjust_speaker_volume(device_id, percent, release=release)
        ).add_done_callback(_done)

    def start_mirror(self, device_id: str, *, confirmed: bool = False) -> None:
        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                result = fut.result()
                self.op_tested.emit(device_id, "ui.start", result)
            except Exception as exc:  # noqa: BLE001
                log.exception("start mirror failed")
                self.op_tested.emit(device_id, "ui.start", {"ok": False, "error": str(exc)})

        self.status.emit(f"正在连接 {device_id} 的画面…")
        self.submit(self.session.start_mirror(device_id, confirmed=confirmed)).add_done_callback(_done)

    def stop_mirror(self) -> None:
        self.submit(self.session.stop_mirror(release=True, send_stop=True))

    def tap_mirror(self, x: int, y: int) -> None:
        def _done(fut) -> None:  # type: ignore[no-untyped-def]
            try:
                result = fut.result()
                if isinstance(result, dict) and result.get("ok") is False:
                    self.status.emit(f"点击失败: {result.get('error') or result.get('code')}")
            except Exception as exc:  # noqa: BLE001
                log.exception("tap failed")
                self.status.emit(f"点击失败: {exc}")

        self.submit(self.session.tap_mirror(x, y)).add_done_callback(_done)

    def send_chat(self, text: str) -> None:
        if self._chat_fut is not None and not self._chat_fut.done():
            log.info("send_chat ignored: previous chat still running")
            return
        fut = self.submit(self._chat(text))
        self._chat_fut = fut

        def _done(f: Any) -> None:
            loop = self._loop
            if loop is None:
                return

            def finish() -> None:
                # Normal path clears `_chat_fut` in `_chat` finally first.
                # Cancel-before-start never enters `_chat`, so unlock here.
                if self._chat_fut is not f:
                    return
                self._chat_fut = None
                if f.cancelled():
                    self.chat_event.emit({"type": "error", "message": "已停止"})
                self.chat_done.emit()

            loop.call_soon_threadsafe(finish)

        fut.add_done_callback(_done)

    def stop_chat(self) -> bool:
        """Cancel the in-flight chat (LLM stream, tools, confirm wait)."""
        self.answer_confirm(False)
        fut = self._chat_fut
        if fut is None or fut.done():
            return False
        log.info("bridge stop chat")
        return bool(fut.cancel())

    async def _chat(self, text: str) -> None:
        log.info("bridge chat chars=%s", len(text))
        try:
            async for event in self.session.chat(text, self._confirm_from_ui):
                self.chat_event.emit(event)
        except asyncio.CancelledError:
            log.info("chat cancelled by user")
            self.chat_event.emit({"type": "error", "message": "已停止"})
        except Exception as exc:  # noqa: BLE001
            log.exception("chat failed")
            self.chat_event.emit({"type": "error", "message": str(exc)})
        finally:
            owned = self._chat_fut
            self._chat_fut = None
            # Emit done when we actually ran; cancel-before-start uses the Future callback.
            if owned is not None:
                self.chat_done.emit()

    async def _confirm_from_ui(self, device_id: str, action: str) -> bool:
        loop = asyncio.get_running_loop()
        self._confirm = loop.create_future()
        self.confirm_needed.emit(device_id, action)
        try:
            return await asyncio.wait_for(self._confirm, timeout=60)
        except TimeoutError:
            return False
        finally:
            self._confirm = None

    def answer_confirm(self, ok: bool) -> None:
        loop = self._loop
        fut = self._confirm
        if loop is None or fut is None:
            return
        loop.call_soon_threadsafe(lambda: fut.set_result(ok) if not fut.done() else None)

    def apply_settings(self, settings: Settings) -> None:
        self.submit(self._apply(settings))

    async def _apply(self, settings: Settings) -> None:
        await self.session.stop_mirror(release=True, send_stop=True)
        self.session.apply_settings(settings)
        self.settings_applied.emit(self.session.settings.model_label())
        await self._warmup_stt()

    def reset_chat(self) -> None:
        self.session.new_conversation()
        self.conversations_changed.emit()

    def save_current_chat(self, ui_entries: list[dict[str, str]] | None = None) -> None:
        try:
            self.session.save_conversation(ui_entries)
            self.conversations_changed.emit()
        except Exception:  # noqa: BLE001
            log.exception("save conversation failed")

    def open_chat(self, conv_id: str) -> object | None:
        try:
            conv = self.session.open_conversation(conv_id)
            self.conversations_changed.emit()
            return conv
        except Exception:  # noqa: BLE001
            log.exception("open conversation failed")
            return None

    def delete_chat(self, conv_id: str) -> object | None:
        try:
            nxt = self.session.delete_conversation(conv_id)
            self.conversations_changed.emit()
            return nxt
        except Exception:  # noqa: BLE001
            log.exception("delete conversation failed")
            return None

    async def list_models(self, base_url: str, api_key: str | None) -> list[str]:
        from bmahs.agent.config import LlmConfig

        cfg = LlmConfig(base_url=base_url or self.session.settings.llm.base_url)
        if api_key:
            cfg.api_key = api_key
        elif self.session.settings.llm.api_key:
            cfg.api_key = self.session.settings.llm.api_key
        return await LlmClient(cfg).list_models()

    def transcribe(self, wav: bytes) -> None:
        self.submit(self._transcribe(wav))

    async def _transcribe(self, wav: bytes) -> None:
        try:
            text = await recognize(wav, self.session.settings)
            self.voice_text.emit(text)
        except Exception as exc:  # noqa: BLE001
            log.exception("voice transcribe failed")
            self.voice_error.emit(str(exc))

    def stop(self) -> None:
        log.info("async bridge stopping")
        loop = self._loop
        if loop is None:
            return
        try:
            self.submit(self.session.stop()).result(timeout=4)
        except Exception:  # noqa: BLE001
            log.debug("stop session failed", exc_info=True)
        loop.call_soon_threadsafe(loop.stop)
        if self._thread:
            self._thread.join(timeout=3)
        self._loop = None

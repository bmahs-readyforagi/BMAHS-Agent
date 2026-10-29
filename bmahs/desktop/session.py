"""Shared discovery + agent session for the desktop client."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from bmahs.agent.config import Settings
from bmahs.agent.llm import FailoverLlmClient
from bmahs.agent.runtime import AgentRuntime
from bmahs.control import ControlError, DeviceSession, SessionPool, _exc_text, strip_secret
from bmahs.debug_flags import SHOW_TOKEN_IN_CHAT
from bmahs import conversation_store as conv_store
from bmahs import ignore_store
from bmahs import sighting_store
from bmahs.device import Device, DeviceCatalog, row_key, split_row_key
from bmahs.discover import Discovery, ignore_entry
from bmahs.messages import parse_control_uri
from bmahs.protocol import QUERY_WAIT_SEC
from bmahs.ui_stream import UiStream, UiStreamError, ui_uri_candidates

log = logging.getLogger("bmahs.desktop")

ConfirmFn = Callable[[str, str], Awaitable[bool]]
DevicesFn = Callable[[list[dict[str, Any]]], None]
FrameFn = Callable[[str, int, int, bytes], None]
MirrorStatusFn = Callable[[str | None, str], None]


_PC_TYPES = frozenset({"pc", "computer", "desktop", "mac"})

# 周期 TCP seed 轮询间隔：接住「设备 UDP 宣告停了但 TCP 还活着」的盲区。
SEED_PERIODIC_SEC = 60.0


def _preferred_max_width(device: Device) -> int:
    """Ask for the highest long-edge the device declared; PC defaults to 1080p."""
    op = next((item for item in device.ops if item.name == "ui.start"), None)
    arg = next((item for item in (op.args if op else []) if item.name == "max_width"), None)
    if arg is not None and arg.max is not None:
        return int(arg.max)
    if (device.type or "").lower() in _PC_TYPES:
        return 1920
    return 720


def _ui_start_args(device: Device) -> dict[str, Any]:
    op = next((item for item in device.ops if item.name == "ui.start"), None)
    wanted: dict[str, Any] = {
        "codec": "jpeg",
        "fps": 10,
        "max_width": _preferred_max_width(device),
    }
    if op is None:
        return wanted
    out: dict[str, Any] = {}
    for arg in op.args:
        if arg.name not in wanted:
            continue
        value = wanted[arg.name]
        if arg.enum and str(value) not in arg.enum:
            value = arg.enum[0]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if arg.max is not None and value > arg.max:
                value = type(value)(arg.max)
            if arg.min is not None and value < arg.min:
                value = type(value)(arg.min)
        out[arg.name] = value
    return out

log = logging.getLogger("bmahs.desktop")

ConfirmFn = Callable[[str, str], Awaitable[bool]]
DevicesFn = Callable[[list[dict[str, Any]]], None]

_VOLUME_ACTIONS = {"volume", "set_volume", "setvolume", "vol"}
_VOLUME_ARG_NAMES = ("level", "volume", "value", "vol", "percent")
_VOLUME_NUMERIC = {"int", "integer", "number", "float"}


def speaker_volume_payload(device: Device, percent: int) -> tuple[str, dict[str, Any]] | None:
    """Map a 0–100 swipe to the speaker's declared volume op, or None."""
    op = next((item for item in device.ops if item.name in _VOLUME_ACTIONS), None)
    if op is None:
        op = next(
            (
                item
                for item in device.ops
                if "volume" in item.name and "get" not in item.name
            ),
            None,
        )
    if op is None:
        return None
    arg = next((item for item in op.args if item.name in _VOLUME_ARG_NAMES), None)
    if arg is None:
        arg = next(
            (item for item in op.args if (item.type or "").lower() in _VOLUME_NUMERIC),
            None,
        )
    lo = float(arg.min) if arg is not None and arg.min is not None else 0.0
    hi = float(arg.max) if arg is not None and arg.max is not None else 100.0
    if hi <= lo:
        hi = lo + 100.0
    kind = (arg.type if arg is not None else "int").lower()
    integer = arg is None or kind in {"int", "integer"}
    pct = max(0, min(100, int(percent)))
    value = lo + (hi - lo) * (pct / 100.0)
    sent: Any = int(round(value)) if integer else round(value, 3)
    return op.name, {arg.name if arg is not None else "level": sent}


class DesktopSession:
    def __init__(self) -> None:
        self.settings = Settings.load()
        self.catalog = DeviceCatalog()
        self.pool = SessionPool(
            agent_id=self.settings.agent.id,
            max_occupy_ttl=int(self.settings.agent.max_occupy_ttl),
        )
        self.discovery = Discovery(
            agent_id=self.settings.agent.id,
            want=self.settings.agent.want,
            catalog=self.catalog,
            enable_bonjour=self.settings.agent.enable_bonjour,
        )
        self.discovery.set_ignored(ignore_store.load())
        self.runtime: AgentRuntime | None = None
        self._speaker_volume_lock = asyncio.Lock()
        self._on_devices: DevicesFn | None = None
        self._on_frame: FrameFn | None = None
        self._on_mirror: MirrorStatusFn | None = None
        self._last_snapshot: tuple[Any, ...] | None = None
        self._mirror_id: str | None = None
        self._ui_stream: UiStream | None = None
        self._mirror_task: asyncio.Task[None] | None = None
        self._lease_task: asyncio.Task[None] | None = None
        self._seed_task: asyncio.Task[None] | None = None
        self._seed_loop_task: asyncio.Task[None] | None = None
        self._seed_lock = asyncio.Lock()
        self._verify_tasks: dict[str, asyncio.Task[None]] = {}
        self._verify_at: dict[str, float] = {}
        self._verify_sem: asyncio.Semaphore | None = None
        # id -> control that answered as a different device. Same publish is dropped.
        self._bad_publish: dict[str, str] = {}
        self.conversation_id: str = ""
        # True while a chat turn is running. Manual ops must not release that turn's occupy.
        self._chat_active = False

    def on_devices(self, handler: DevicesFn) -> None:
        self._on_devices = handler

    def on_frame(self, handler: FrameFn) -> None:
        self._on_frame = handler

    def on_mirror(self, handler: MirrorStatusFn) -> None:
        self._on_mirror = handler

    @property
    def mirror_device_id(self) -> str | None:
        return self._mirror_id

    def on_devices(self, handler: DevicesFn) -> None:
        self._on_devices = handler

    def _emit_devices(self, *, force: bool = False) -> None:
        if not self._on_devices:
            return
        devices = [dict(d) for d in self.catalog.public_list()]
        snapshot = tuple(
            (d.get("id"), d.get("state"), d.get("holder"), d.get("control"), d.get("name"))
            for d in devices
        )
        if not force and snapshot == self._last_snapshot:
            return
        self._last_snapshot = snapshot
        self._on_devices(devices)

    def rebuild_runtime(self) -> AgentRuntime:
        history = list(self.runtime.history) if self.runtime is not None else []
        self.pool = SessionPool(
            agent_id=self.settings.agent.id,
            max_occupy_ttl=int(self.settings.agent.max_occupy_ttl),
        )
        self.runtime = AgentRuntime(
            llm=FailoverLlmClient(self.settings.llm_chain()),
            catalog=self.catalog,
            discovery=self.discovery,
            pool=self.pool,
            agent_id=self.settings.agent.id,
            auto_release=self.settings.agent.auto_release,
        )
        self.runtime.history = history
        self.runtime.tools.on_ui_start = self._attach_from_tool
        self.runtime.tools.on_ui_stop = self._stop_from_tool
        self.runtime.tools.on_catalog_change = lambda: self._emit_devices(force=True)
        return self.runtime

    async def start(self) -> None:
        log.info("session start agent=%s want=%s", self.settings.agent.id, self.settings.agent.want)
        self.rebuild_runtime()

        async def changed(device) -> None:  # type: ignore[no-untyped-def]
            device_id = str(getattr(device, "id", "") or "")
            control = str(getattr(device, "control", "") or "")
            if self._same_bad_publish(device_id, control):
                # Only the offending (id, control) twin is blocked; a healthy
                # twin on another endpoint keeps its row.
                self.catalog.remove(row_key(device_id, control))
                self._emit_devices(force=True)
                return
            self._emit_devices()
            self._schedule_verify(device.row_key)

        async def removed(identifier: str) -> None:
            # identifier is a row key (id@host:port) from discovery callbacks.
            self._verify_at.pop(identifier, None)
            task = self._verify_tasks.pop(identifier, None)
            if task is not None and not task.done():
                task.cancel()
            if identifier == self._mirror_id:
                await self.stop_mirror(release=False, send_stop=False)
            # §4.8-7: drop local occupy token when the device leaves the catalog.
            await self.pool.drop(identifier, wipe_token=True)
            self._emit_devices(force=True)

        self.discovery.on_change(changed)
        self.discovery.on_remove(removed)
        try:
            await self.discovery.start()
        except OSError as exc:
            log.warning("discovery socket failed: %s", exc)
        # Network first: paint whatever UDP/Bonjour already has (more arrive via on_change).
        # known-devices TCP seed is deferred background work — never blocks startup.
        self._emit_devices(force=True)
        self._schedule_seed_remembered(delay_sec=QUERY_WAIT_SEC)
        self._start_seed_loop()

    async def stop(self) -> None:
        log.info("session stop")
        await self._cancel_seed_loop()
        await self._cancel_seed_task()
        for task in list(self._verify_tasks.values()):
            if not task.done():
                task.cancel()
        self._verify_tasks.clear()
        await self.stop_mirror(release=True, send_stop=True)
        await self.pool.release_all()
        await self.discovery.close()

    async def scan(self, wait: float | None = None) -> None:
        """Hard rediscover, then refresh control reachability without dropping discovery.

        发现与控制分离：
          1. 清掉本地遗忘名单。删除只影响当前列表；再点扫描必须能看到网关刚发布的设备
          2. hard rediscover：组播 DROP+ADD、重启 Bonjour、再发 query（**主路径**）
          3. 对**当前清单里已发现**的设备 TCP hello 刷新状态
          4. known-devices 记忆库仅作**延后后台**回填（有预算）；不挡扫描完成
        真正移除仍只走 goodbye / hb-stale。遗忘名单不跨过这次扫描。
        """
        log.info("scan hard rediscover")
        ignore_store.clear()
        self.discovery.set_ignored(set())
        await self.discovery.hard_rediscover(restart_bonjour=True)
        await asyncio.sleep(QUERY_WAIT_SEC if wait is None else wait)
        alive_ids = [d.row_key for d in self.catalog.list() if d.control]
        if alive_ids:
            await self.ping_devices(alive_ids)
        self._emit_devices(force=True)
        # Memory-file seed after network path finished — slow background only.
        self._schedule_seed_remembered(delay_sec=0.5)
        log.info("scan done devices=%s (seed continues in background)", len(self.catalog.list()))

    async def _cancel_seed_task(self) -> None:
        task = self._seed_task
        self._seed_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            log.debug("seed task cancel wait failed", exc_info=True)

    def _schedule_seed_remembered(self, *, delay_sec: float = 0.0) -> None:
        """Kick TCP seed without blocking startup / scan completion.

        ``delay_sec`` lets multicast/Bonjour settle first so memory probes do not
        race the primary network discovery path.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _runner() -> None:
            try:
                if delay_sec > 0:
                    await asyncio.sleep(delay_sec)
                await self._seed_remembered_controls()
                self._emit_devices(force=True)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("background seed failed")

        prev = self._seed_task
        if prev is not None and not prev.done():
            prev.cancel()
        self._seed_task = loop.create_task(_runner(), name="bmahs-seed-remembered")

    def _start_seed_loop(self) -> None:
        """Periodically re-seed remembered controls so a device that stops
        announcing over UDP but stays reachable over TCP is revived without
        a full app restart or manual scan (see known-devices incident 10-09).
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._seed_loop_task is not None and not self._seed_loop_task.done():
            return

        async def _runner() -> None:
            while True:
                try:
                    await asyncio.sleep(SEED_PERIODIC_SEC)
                    await self._seed_remembered_controls()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    log.exception("periodic seed failed")

        self._seed_loop_task = loop.create_task(_runner(), name="bmahs-seed-periodic")

    async def _cancel_seed_loop(self) -> None:
        task = self._seed_loop_task
        self._seed_loop_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            log.debug("seed loop cancel wait failed", exc_info=True)

    async def _seed_remembered_controls(self) -> None:
        """Serialized entry: startup/scan-kicked rounds and the periodic round
        never overlap (a double probe would double-count failures).
        """
        async with self._seed_lock:
            await self._seed_remembered_locked()

    async def _seed_remembered_locked(self) -> None:
        """Revive a small budget of high-value remembered controls via TCP hello.

        Probe off-catalog first; only successful hellos enter DeviceCatalog.
        Lights and other noisy types are excluded; failures back off / drop.
        """
        candidates = sighting_store.load_seed_candidates()
        if not candidates:
            return
        log.info(
            "seed probe budget=%s candidates=%s",
            len(candidates),
            ",".join(str(c.get("id") or "") for c in candidates),
        )
        sem = asyncio.Semaphore(sighting_store.SEED_CONCURRENCY)
        seeded = 0

        async def _one(entry: dict[str, Any]) -> bool:
            device_id = str(entry.get("id") or "")
            control = str(entry.get("control") or "")
            if not device_id or not control:
                return False
            if self.discovery.is_ignored(device_id):
                return False
            existing = self.catalog.get(row_key(device_id, control))
            if (
                existing is not None
                and existing.control == control
                and existing.control_unreachable is False
            ):
                return False
            announce = {
                "id": device_id,
                "type": entry.get("type") or "device",
                "name": entry.get("name") or device_id,
                "service": entry.get("svc") or "",
                "control": control,
                "state": "online",
            }
            async with sem:
                ok = await self._probe_remembered_control(device_id, announce)
            # 孪生行（同 id 多 control）下必须按行键精确操作：用纯 id 会误删/
            # 误记健康孪生行（10-09 事故：旧地址 seed 失败清掉了新地址活行）。
            key = row_key(device_id, control)
            if ok:
                device = self.catalog.get(key)
                if device is not None and device.control:
                    sighting_store.remember(
                        device_id=device.id,
                        control=device.control,
                        type_name=device.type,
                        name=device.name or device.id,
                        svc=device.svc,
                    )
                log.info("seeded from remembered control %s %s", device_id, control)
                return True
            prior = self.catalog.get(key)
            if prior is not None and prior.source == "seed":
                self.catalog.remove(key)
                await self.pool.drop(key, wipe_token=False)
            outcome = sighting_store.note_probe_failure(device_id, control)
            log.info(
                "remembered control unreachable %s %s (%s)",
                device_id,
                control,
                outcome,
            )
            return False

        results = await asyncio.gather(*(_one(entry) for entry in candidates))
        seeded = sum(1 for ok in results if ok)
        if seeded:
            log.info("seeded %s device(s) via TCP fallback", seeded)

    async def _probe_remembered_control(
        self, device_id: str, announce: dict[str, Any]
    ) -> bool:
        """TCP-hello probe for a remembered control URI without listing failures.

        On success the device is upserted into the catalog (with hello applied).
        On failure the catalog is left unchanged (aside from cleaning a prior
        ``source=seed`` ghost). Seed probes use a short single-shot timeout.
        """
        probe = Device(id=device_id)
        probe.apply_announce(announce, source="seed")
        session = self.pool.session_for(probe)
        try:
            await session.probe_hello(timeout=sighting_store.SEED_TIMEOUT_SEC)
            device = self.catalog.upsert_announce(announce, source="seed")
            if probe.hello:
                device.apply_hello(probe.hello)
            else:
                device.control_unreachable = False
                device.seen_hello = True
            self.pool.session_for(device)
            return True
        except (asyncio.TimeoutError, ControlError, OSError) as exc:
            if isinstance(exc, ControlError) and exc.identity:
                await self._drop_inconsistent(
                    device_id, str(announce.get("control") or "")
                )
                return False
            log.debug(
                "remembered probe %s failed: %s",
                device_id,
                _exc_text(exc),
            )
            await self.pool.drop(device_id, wipe_token=False)
            return False

    def _schedule_verify(self, identifier: str) -> None:
        """Confirm the control hello matches this id before the row may say online."""
        device = self.catalog.get(identifier)
        if device is None or not device.control:
            return
        device_id = device.row_key
        now = time.monotonic()
        gap = 60.0 if device.state == "online" and not device.control_unreachable else 15.0
        if now - self._verify_at.get(device_id, 0.0) < gap:
            return
        running = self._verify_tasks.get(device_id)
        if running is not None and not running.done():
            return
        self._verify_at[device_id] = now
        if self._verify_sem is None:
            self._verify_sem = asyncio.Semaphore(4)

        async def _run() -> None:
            assert self._verify_sem is not None
            try:
                async with self._verify_sem:
                    await self._ping_device(device_id, retries=1, timeout=2.0)
            except Exception:  # noqa: BLE001
                log.debug("verify %s failed", device_id, exc_info=True)
            self._emit_devices(force=True)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._verify_tasks[device_id] = loop.create_task(_run(), name=f"bmahs-verify-{device_id}")

    def _same_bad_publish(self, device_id: str, control: str) -> bool:
        if not control:
            return False
        recorded = self._bad_publish.get(f"{device_id}|{control}")
        return bool(recorded) and recorded == control

    async def _drop_inconsistent(self, device_id: str, control: str) -> None:
        """Gateway hello id does not match this announce. Drop the row.

        The same (id, control) pair is not listed again. A later announce on a
        different control is accepted, so a corrected publish — or a healthy
        twin on another endpoint — can still show up.
        """
        device_id = str(device_id or "").strip()
        control = str(control or "").strip()
        if not device_id:
            return
        key = row_key(device_id, control) if control else device_id
        if control:
            self._bad_publish[f"{device_id}|{control}"] = control
        log.warning("drop inconsistent publish id=%s control=%s", device_id, control)
        self.catalog.remove(key)
        sighting_store.forget(device_id, control=control or None)
        await self.pool.drop(key, wipe_token=False)
        self._verify_at.pop(key, None)
        task = self._verify_tasks.pop(key, None)
        current = asyncio.current_task()
        if task is not None and task is not current and not task.done():
            task.cancel()

    async def _ping_device(
        self,
        device_id: str,
        *,
        retries: int = 3,
        timeout: float = 3.0,
    ) -> bool:
        """通过「重连 + 读 hello」验证单个设备的可达性。

        ``hello`` 是设备→智能体的 TCP 首行消息（BMAHS §6.2）。每次重试都先
        ``close`` 旧 socket 再 ``connect``（强制真实重连，不走缓存快速路径），
        成功 = 收到 ``action=hello`` 的有效 JSON 响应。
          - 1 次成功 → True（``apply_hello`` 已由 ``connect`` 调用刷新设备状态）
          - 最多 ``retries`` 次（含首次）全部失败 → False（设备被标记 unreachable，
            但仍保留在发现目录中）
        """
        device = self.catalog.get(device_id)
        if device is None or not device.control:
            return False
        session = self.pool.session_for(device)
        last_exc: BaseException | None = None
        for attempt in range(1, retries + 1):
            try:
                await session.probe_hello(timeout=timeout)
                return True
            except (asyncio.TimeoutError, ControlError, OSError) as exc:
                if isinstance(exc, ControlError) and exc.identity:
                    await self._drop_inconsistent(device_id, device.control)
                    return False
                last_exc = exc
                log.debug(
                    "ping %s attempt %s/%s failed: %s",
                    device.id,
                    attempt,
                    retries,
                    _exc_text(exc),
                )
                if attempt < retries:
                    await asyncio.sleep(0.3)
        if last_exc is not None:
            device.mark_unreachable()
            log.info("ping unreachable %s: %s", device.id, _exc_text(last_exc))
        return False

    async def ping_devices(
        self,
        ids: list[str],
        *,
        retries: int = 3,
        concurrency: int = 8,
    ) -> list[str]:
        """并发 ping 一组设备（重连+读 hello）。失败只标 offline，不删目录。

        返回被标为不可达的设备 id 列表。
        """
        sem = asyncio.Semaphore(concurrency)
        unreachable: list[str] = []

        async def one(device_id: str) -> None:
            async with sem:
                try:
                    alive = await self._ping_device(device_id, retries=retries)
                except Exception as exc:  # noqa: BLE001
                    log.debug("ping %s unexpected: %s", device_id, exc)
                    alive = False
                if not alive:
                    device = self.catalog.get(device_id)
                    if device is not None:
                        device.mark_unreachable()
                        log.info("ping mark unreachable %s", device_id)
                        unreachable.append(device_id)

        await asyncio.gather(*(one(d) for d in ids))
        return unreachable

    async def forget_device(self, identifier: str) -> None:
        """Remove a device row: mirror, session, token, catalog, ignore list.

        ``identifier`` is a row key (``id@host:port``) from the UI. Forgetting
        one twin row only hides that endpoint; the plain-id form hides the id.
        """
        ident = str(identifier or "").strip()
        if not ident:
            return
        device = self.catalog.get(ident)
        device_id = device.id if device is not None else split_row_key(ident)[0]
        control = device.control if device is not None else split_row_key(ident)[1]
        key = device.row_key if device is not None else ident
        log.info("forget device %s", key)
        if key == self._mirror_id:
            await self.stop_mirror(release=False, send_stop=False)
        await self.pool.drop(key, wipe_token=True)
        self.catalog.remove(key)
        # Persist ignore across scan, and drop the TCP seed so refresh cannot
        # revive this endpoint.
        sighting_store.forget(device_id, control=control or None)
        self.discovery.set_ignored(ignore_store.add(ignore_entry(device_id, control)))
        if self.runtime is not None:
            for token in (key, device_id):
                self.runtime.tools._used.discard(token)
                self.runtime.tools.keep_occupied.discard(token)
        self._emit_devices(force=True)

    def apply_settings(self, settings: Settings) -> None:
        log.info(
            "apply settings agent=%s theme=%s models=%s",
            settings.agent.id,
            settings.app.theme,
            settings.model_label(),
        )
        self.settings = settings
        self.settings.save()
        from bmahs.agent.locale import set_ui_language

        set_ui_language(settings.app.ui_language)
        self.discovery.agent_id = settings.agent.id
        self.discovery.want = settings.agent.want
        self.rebuild_runtime()

    def _folder_for_new(self) -> str:
        filt = conv_store.get_folder_filter()
        if filt and filt not in {"", "__unfiled__", "__all__"}:
            return filt
        return conv_store.UNFILED

    def ensure_conversation(self) -> conv_store.Conversation:
        if self.conversation_id:
            existing = conv_store.get(self.conversation_id)
            if existing is not None:
                return existing
        conv = conv_store.ensure_active(folder_id=self._folder_for_new())
        self.conversation_id = conv.id
        if self.runtime is not None and not self.runtime.history and conv.llm_history:
            self.runtime.history = list(conv.llm_history)
        return conv

    def save_conversation(self, ui_entries: list[dict[str, str]] | None = None) -> conv_store.Conversation:
        conv = self.ensure_conversation()
        if ui_entries is not None:
            conv.ui_entries = list(ui_entries)
        if self.runtime is not None:
            conv.llm_history = list(self.runtime.history)
        saved = conv_store.save(conv)
        self.conversation_id = saved.id
        return saved

    def new_conversation(self, *, folder_id: str | None = None) -> conv_store.Conversation:
        if self.runtime is not None:
            self.runtime.reset()
        fid = self._folder_for_new() if folder_id is None else (folder_id or conv_store.UNFILED)
        conv = conv_store.create(folder_id=fid)
        self.conversation_id = conv.id
        return conv

    def open_conversation(self, conv_id: str) -> conv_store.Conversation | None:
        conv = conv_store.get(conv_id)
        if conv is None:
            return None
        self.conversation_id = conv.id
        conv_store.set_active_id(conv.id)
        if self.runtime is None:
            self.rebuild_runtime()
        assert self.runtime is not None
        self.runtime.history = list(conv.llm_history)
        return conv

    def delete_conversation(self, conv_id: str) -> conv_store.Conversation | None:
        """Delete a conversation.

        If the deleted one was current, switch to the newest remaining chat
        (by updated time). Only create a blank conversation when none remain.
        Returns the conversation that should now be shown, if any.
        """
        active = self.conversation_id or conv_store.get_active_id()
        was_current = bool(conv_id) and conv_id == active
        conv_store.delete(conv_id)
        if not was_current:
            if self.conversation_id:
                return conv_store.get(self.conversation_id)
            return None

        self.conversation_id = ""
        if self.runtime is not None:
            self.runtime.reset()

        filt = conv_store.get_folder_filter()
        rows = conv_store.list_conversations(folder_filter=filt or "")
        if rows:
            return self.open_conversation(rows[0].id)
        return self.new_conversation()

    async def adjust_speaker_volume(
        self,
        device_id: str,
        percent: int,
        *,
        release: bool = False,
    ) -> dict[str, Any]:
        """Set a speaker's volume from a 0–100 swipe. Does not write the chat log."""
        async with self._speaker_volume_lock:
            device = self.catalog.get(device_id)
            if device is None:
                return {"ok": False, "error": f"未发现设备 {device_id}"}
            tools = self._tools()
            if not device.ops:
                await tools.execute("bmahs_describe", {"device_id": device_id})
                device = self.catalog.get(device_id)
                if device is None:
                    return {"ok": False, "error": f"未发现设备 {device_id}"}
            payload = speaker_volume_payload(device, percent)
            if payload is None:
                return {"ok": False, "code": "no-volume", "error": "该音箱未声明音量操作"}
            action, args = payload
            result = await tools.execute(
                "bmahs_call",
                {"device_id": device_id, "action": action, "args": args},
            )
            if release and not self._chat_active:
                await tools.release_turn()
            return result

    async def chat(self, text: str, confirm: ConfirmFn):
        if self.runtime is None:
            self.rebuild_runtime()
        assert self.runtime is not None
        self.ensure_conversation()
        self._chat_active = True
        try:
            async for event in self.runtime.run(text, confirm=confirm):
                yield event
        finally:
            self._chat_active = False

    def _tools(self):
        if self.runtime is None:
            self.rebuild_runtime()
        assert self.runtime is not None
        return self.runtime.tools

    async def load_ops(self, device_id: str) -> list[dict[str, Any]]:
        result = await self._tools().execute("bmahs_describe", {"device_id": device_id})
        device = self.catalog.get(device_id)
        ops = [op.to_public_dict() for op in device.ops] if device else []
        self._emit_devices(force=True)
        if result.get("ok") is False and not ops:
            raise RuntimeError(str(result.get("error") or "无法读取操作清单"))
        log.info("load ops %s count=%s", device_id, len(ops))
        return ops

    async def test_op(
        self,
        device_id: str,
        action: str,
        args: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        tools = self._tools()
        payload = dict(args or {})
        if confirmed:
            payload["_confirmed"] = True
        log.info("test op %s %s", device_id, action)
        if action == "ui.start":
            return await self.start_mirror(device_id, confirmed=confirmed)
        if action == "ui.stop":
            await self.stop_mirror(release=True, send_stop=True)
            self._emit_devices(force=True)
            return {"ok": True, "action": "ui.stop"}
        result = await tools.execute(
            "bmahs_call",
            {"device_id": device_id, "action": action, "args": payload},
        )
        # Capture before release_turn wipes the local occupy token.
        debug_token: str | None = None
        if SHOW_TOKEN_IN_CHAT:
            device = self.catalog.get(device_id)
            if device is not None:
                held = self.pool.session_for(device).occupy_token
                if isinstance(held, str) and held:
                    debug_token = held
        # During a chat turn, the runtime releases occupy when the turn ends.
        # Releasing here would drop the model's lease on the same device.
        if action != "occupy" and not self._chat_active:
            await tools.release_turn()
        if debug_token and isinstance(result, dict) and "token" not in result:
            result = {**result, "token": debug_token}
        self._emit_devices(force=True)
        return result

    def _emit_mirror(self, device_id: str | None, message: str) -> None:
        if self._on_mirror:
            self._on_mirror(device_id, message)

    async def start_mirror(self, device_id: str, *, confirmed: bool = False) -> dict[str, Any]:
        device = self.catalog.get(device_id)
        if device is None:
            return {"ok": False, "error": f"未发现设备 {device_id}"}
        device_id = device.row_key
        if self._mirror_id == device_id and self._ui_stream is not None:
            return {"ok": True, "action": "ui.start", "already": True}
        await self.stop_mirror(release=True, send_stop=True)
        try:
            session = self.pool.session_for(device)
            await session.connect()
        except ControlError as exc:
            return {"ok": False, "error": str(exc)}
        if not device.ops:
            await self._tools()._describe(device_id)
        if not device.has_ui or not any(op.name == "ui.start" for op in device.ops):
            return {"ok": False, "error": "设备未声明 ui，不能镜像画面"}
        if device.security and "ui.start" in device.security.confirm and not confirmed:
            return {
                "ok": False,
                "code": "confirm-required",
                "error": "动作 ui.start 需要用户确认",
                "action": "ui.start",
                "device_id": device_id,
            }
        if not session.occupied:
            occ = await session.occupy()
            if occ.get("ok") is False:
                return strip_secret(occ)
        self._emit_mirror(device_id, f"正在连接 {device.display_name}…")
        reply = await session.call("ui.start", _ui_start_args(device))
        public = strip_secret(reply)
        if reply.get("ok") is False:
            self._emit_mirror(None, str(public.get("error") or "ui.start 失败"))
            return public
        uri = reply.get("ui")
        token = session.occupy_token
        if not isinstance(uri, str) or not uri or not token:
            self._emit_mirror(None, "ui.start 未返回可用画面通道")
            return {"ok": False, "error": "ui.start 未返回可用画面通道"}
        try:
            await self._connect_ui_stream(device, session, uri, token)
        except (UiStreamError, ControlError, OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            err = str(exc).strip() or type(exc).__name__
            log.warning("ui stream failed: %s", err)
            try:
                await session.call("ui.stop")
            except Exception:  # noqa: BLE001
                pass
            self._emit_mirror(None, f"镜像失败: {err}")
            return {"ok": False, "error": err}
        self._nudge_first_frame(device_id)
        self._emit_devices(force=True)
        self._emit_mirror(device_id, f"正在镜像 {device.display_name} · 等待第一帧")
        return public

    async def _attach_from_tool(self, device_id: str, result: dict[str, Any]) -> None:
        uri = result.get("ui")
        device = self.catalog.get(device_id)
        key = device.row_key if device is not None else str(device_id or "")
        session = self.pool.get(key)
        token = session.occupy_token if session is not None else None
        if not isinstance(uri, str) or not token:
            return
        if self._mirror_id == key and self._ui_stream is not None:
            return
        if device is None or session is None:
            return
        try:
            if self._mirror_id and self._mirror_id != key:
                await self.stop_mirror(release=True, send_stop=True)
            await self._connect_ui_stream(device, session, uri, token)
            self._nudge_first_frame(key)
            self._emit_mirror(key, f"正在镜像 {key} · 等待第一帧")
            self._emit_devices(force=True)
        except Exception as exc:  # noqa: BLE001
            err = str(exc).strip() or type(exc).__name__
            log.warning("attach ui from tool failed: %s", err)
            self._emit_mirror(None, f"镜像失败: {err}")

    async def _connect_ui_stream(
        self, device: Device, session: DeviceSession, uri: str, token: str
    ) -> None:
        candidates = ui_uri_candidates(uri, session.peer_host, device.ip, device.ipv6)
        last: BaseException | None = None
        for cand in candidates:
            host, _port, _family = parse_control_uri(cand)
            local_host = session.local_host if host == session.peer_host else None
            try:
                await self._open_stream(device.id, cand, token, local_host=local_host)
                return
            except (UiStreamError, OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
                last = exc
                log.warning("ui stream candidate failed uri=%s err=%s", cand, exc)
        if last is not None:
            raise last
        raise UiStreamError("ui.start 未返回可用画面通道")

    async def _stop_from_tool(self, device_id: str) -> None:
        if device_id == self._mirror_id:
            # release already done by the tool; only tear down the UI stream
            await self.stop_mirror(release=False, send_stop=False)
        else:
            if self.runtime:
                self.runtime.tools.keep_occupied.discard(device_id)
            self._emit_devices(force=True)

    async def _open_stream(
        self, device_id: str, uri: str, token: str, *, local_host: str | None = None
    ) -> None:
        stream = UiStream(uri, token)
        await stream.connect(local_host=local_host)
        self._mirror_id = device_id
        self._ui_stream = stream
        tools = self.runtime.tools if self.runtime else None
        if tools is not None:
            tools.keep_occupied.add(device_id)
        if self._mirror_task is not None:
            self._mirror_task.cancel()
        self._mirror_task = asyncio.create_task(self._pump_frames(device_id, stream), name="bmahs-ui")
        if self._lease_task is not None:
            self._lease_task.cancel()
        self._lease_task = asyncio.create_task(self._lease_keepalive(device_id), name="bmahs-ui-lease")

    def _nudge_first_frame(self, device_id: str) -> None:
        asyncio.create_task(self._call_screenshot(device_id), name="bmahs-ui-nudge")

    async def _call_screenshot(self, device_id: str) -> None:
        device = self.catalog.get(device_id)
        session = self.pool.get(device_id)
        if device is None or session is None or not session.occupied:
            return
        if not any(op.name == "screenshot" for op in device.ops):
            return
        try:
            reply = await session.call("screenshot")
            log.info("ui screenshot nudge %s ok=%s", device_id, reply.get("ok"))
        except Exception as exc:  # noqa: BLE001
            log.info("ui screenshot nudge failed: %s", exc)

    async def _lease_keepalive(self, device_id: str, interval: float = 30.0) -> None:
        """Refresh the occupy lease while a mirror session is active.

        Devices renew the lease on every authenticated command (protocol §4.8 rule 3).
        Stop immediately if the local token is gone — otherwise a post-release
        keepalive can auto-manage the device again without giving us the new token.
        """
        try:
            while self._mirror_id == device_id:
                await asyncio.sleep(interval)
                if self._mirror_id != device_id:
                    break
                session = self.pool.get(device_id)
                if session is None or not session.occupied:
                    log.info("lease keepalive stop %s: no local token", device_id)
                    break
                await self._call_screenshot(device_id)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            log.debug("lease keepalive ended for %s: %s", device_id, exc)

    async def _pump_frames(self, device_id: str, stream: UiStream) -> None:
        first = True
        try:
            while True:
                timeout = 45.0 if first else 12.0
                frame = await stream.read_frame(timeout=timeout)
                if device_id != self._mirror_id:
                    break
                if not frame.is_jpeg or not self._on_frame:
                    continue
                if first:
                    first = False
                    self._emit_mirror(device_id, f"正在镜像 {device_id}")
                self._on_frame(device_id, frame.width, frame.height, frame.payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("ui stream ended: %s", exc)
            if device_id == self._mirror_id:
                dead = self._ui_stream
                self._ui_stream = None
                self._mirror_task = None
                if dead is not None:
                    await dead.close()
                self._emit_mirror(device_id, f"画面未到: {exc}")

    async def stop_mirror(self, *, release: bool = True, send_stop: bool = True) -> None:
        device_id = self._mirror_id
        stream = self._ui_stream
        task = self._mirror_task
        lease = self._lease_task
        self._mirror_id = None
        self._ui_stream = None
        self._mirror_task = None
        self._lease_task = None
        for pending in (task, lease):
            if pending is not None:
                pending.cancel()
                try:
                    await pending
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        if stream is not None:
            await stream.close()
        if device_id and self.runtime:
            self.runtime.tools.keep_occupied.discard(device_id)
            session = self.pool.get(device_id)
            if session is not None:
                if send_stop and session.occupied:
                    try:
                        await session.call("ui.stop")
                    except Exception:  # noqa: BLE001
                        log.debug("ui.stop failed", exc_info=True)
                if release and device_id not in self.runtime.tools._used:
                    try:
                        await session.release()
                    except Exception:  # noqa: BLE001
                        log.debug("release after mirror failed", exc_info=True)
        if device_id:
            self._emit_mirror(None, "已停止镜像")
            self._emit_devices(force=True)

    async def tap_mirror(self, x: int, y: int) -> dict[str, Any]:
        device_id = self._mirror_id
        if not device_id:
            return {"ok": False, "error": "当前没有镜像"}
        device = self.catalog.get(device_id)
        session = self.pool.get(device_id)
        if device is None or session is None:
            return {"ok": False, "error": "镜像设备已离线"}
        if not session.occupied:
            await self.stop_mirror(release=False, send_stop=False)
            return {"ok": False, "error": "占用已失效，请重新启动镜像"}
        if not any(op.name == "tap" for op in device.ops):
            return {"ok": False, "error": "设备未声明 tap"}
        reply = await session.call("tap", {"x": int(x), "y": int(y)})
        if reply.get("ok") is False and reply.get("code") == "unauthorized":
            await self.stop_mirror(release=False, send_stop=False)
        return strip_secret(reply)

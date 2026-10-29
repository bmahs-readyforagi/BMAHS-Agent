"""File logging: split by category under ~/.bmahs-agent/logs."""

from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
from pathlib import Path

from bmahs.agent.config import CONFIG_DIR

LOG_DIR = CONFIG_DIR / "logs"
LOG_FORMAT = "%(asctime)s %(levelname)-5s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Disabled = above CRITICAL so nothing emits.
_DISABLED_LEVEL = logging.CRITICAL + 1

_LEVEL_NAMES = ("debug", "info", "warning", "error")

_configured = False
_active_dir: Path | None = None
_prev_excepthook = None
_prev_thread_hook = None
_console_handler: logging.Handler | None = None
_file_handlers: list[logging.Handler] = []
_enabled = True
_level_name = "info"


class _PrefixFilter(logging.Filter):
    def __init__(self, include: tuple[str, ...], exclude: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.include = include
        self.exclude = exclude

    def filter(self, record: logging.LogRecord) -> bool:
        name = record.name
        if any(name == p or name.startswith(p + ".") for p in self.exclude):
            return False
        return any(name == p or name.startswith(p + ".") for p in self.include)


_CATEGORIES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # filename: (include prefixes, exclude prefixes)
    "app": (("bmahs", "bmahs.desktop"), ("bmahs.discover", "bmahs.control", "bmahs.agent", "bmahs.stt", "bmahs.sim", "bmahs.desktop.voice")),
    "discover": (("bmahs.discover",), ()),
    "control": (("bmahs.control",), ()),
    "agent": (("bmahs.agent", "httpx"), ()),
    "voice": (("bmahs.desktop.voice", "bmahs.stt"), ()),
    "sim": (("bmahs.sim",), ()),
}


def normalize_log_level(name: str | None) -> str:
    key = (name or "info").strip().lower()
    return key if key in _LEVEL_NAMES else "info"


def resolve_log_level(name: str | None, *, enabled: bool = True) -> int:
    if not enabled:
        return _DISABLED_LEVEL
    return getattr(logging, normalize_log_level(name).upper())


def _handler(path: Path, level: int) -> logging.Handler:
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        path,
        maxBytes=4 * 1024 * 1024,
        backupCount=8,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    return handler


def reset_logging() -> None:
    """Remove handlers installed by setup_logging. For tests."""
    global _configured, _prev_excepthook, _prev_thread_hook, _active_dir
    global _console_handler, _file_handlers, _enabled, _level_name
    _configured = False
    _active_dir = None
    _console_handler = None
    _file_handlers = []
    _enabled = True
    _level_name = "info"
    for name in ("bmahs", "httpx"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001
                pass
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
    if _prev_excepthook is not None:
        sys.excepthook = _prev_excepthook
        _prev_excepthook = None
    if _prev_thread_hook is not None:
        threading.excepthook = _prev_thread_hook
        _prev_thread_hook = None


def apply_log_settings(*, enabled: bool = True, level: str | None = "info") -> None:
    """Update logger/handler levels after setup_logging. Safe before setup (no-op)."""
    global _enabled, _level_name
    if not _configured:
        return
    _enabled = bool(enabled)
    _level_name = normalize_log_level(level)
    resolved = resolve_log_level(_level_name, enabled=_enabled)

    root_bmahs = logging.getLogger("bmahs")
    root_bmahs.setLevel(resolved)
    for handler in _file_handlers:
        handler.setLevel(resolved)

    if _console_handler is not None:
        # Console stays at least INFO when logging is on, unless level is higher.
        if not _enabled:
            _console_handler.setLevel(_DISABLED_LEVEL)
        else:
            _console_handler.setLevel(max(resolved, logging.INFO))

    httpx_log = logging.getLogger("httpx")
    if not _enabled:
        httpx_log.setLevel(_DISABLED_LEVEL)
    else:
        # Keep httpx quieter than DEBUG unless user asked for debug.
        httpx_log.setLevel(resolved if resolved > logging.DEBUG else logging.INFO)


def setup_logging(
    *,
    console: bool = True,
    log_dir: Path | None = None,
    enabled: bool = True,
    level: str | None = "info",
) -> Path:
    """Install rotating file logs. Safe to call more than once."""
    global _configured, _prev_excepthook, _prev_thread_hook, _active_dir
    global _console_handler, _file_handlers
    if _configured:
        apply_log_settings(enabled=enabled, level=level)
        return _active_dir or LOG_DIR
    directory = Path(log_dir) if log_dir is not None else LOG_DIR
    _configured = True
    _active_dir = directory
    directory.mkdir(parents=True, exist_ok=True)

    resolved = resolve_log_level(level, enabled=enabled)

    root_bmahs = logging.getLogger("bmahs")
    root_bmahs.setLevel(resolved)
    root_bmahs.propagate = False

    all_handler = _handler(directory / "all.log", resolved)
    root_bmahs.addHandler(all_handler)
    _file_handlers.append(all_handler)

    httpx_log = logging.getLogger("httpx")
    httpx_log.setLevel(logging.INFO if enabled else _DISABLED_LEVEL)
    httpx_log.propagate = False
    httpx_log.addHandler(all_handler)

    for filename, (include, exclude) in _CATEGORIES.items():
        handler = _handler(directory / f"{filename}.log", resolved)
        handler.addFilter(_PrefixFilter(include, exclude))
        root_bmahs.addHandler(handler)
        _file_handlers.append(handler)
        if "httpx" in include:
            httpx_log.addHandler(handler)

    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setLevel(
            _DISABLED_LEVEL if not enabled else max(resolved, logging.INFO)
        )
        stream.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
        root_bmahs.addHandler(stream)
        _console_handler = stream

    def _excepthook(exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        logging.getLogger("bmahs").critical("uncaught exception", exc_info=(exc_type, exc, tb))
        if _prev_excepthook is not None:
            _prev_excepthook(exc_type, exc, tb)
        else:
            sys.__excepthook__(exc_type, exc, tb)

    _prev_excepthook = sys.excepthook
    sys.excepthook = _excepthook

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        logging.getLogger("bmahs").critical(
            "uncaught thread exception in %s",
            args.thread.name if args.thread else "?",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if _prev_thread_hook is not None:
            _prev_thread_hook(args)

    _prev_thread_hook = threading.excepthook
    threading.excepthook = _thread_hook

    apply_log_settings(enabled=enabled, level=level)
    if enabled:
        logging.getLogger("bmahs").info(
            "logging to %s level=%s", directory, normalize_log_level(level)
        )
    return directory


def install_qt_logging() -> None:
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:
        return

    qt_log = logging.getLogger("bmahs.desktop.qt")

    def _handler(mode, context, message) -> None:  # type: ignore[no-untyped-def]
        text = str(message)
        if mode == QtMsgType.QtFatalMsg:
            qt_log.critical("%s", text)
        elif mode == QtMsgType.QtCriticalMsg:
            qt_log.error("%s", text)
        elif mode == QtMsgType.QtWarningMsg:
            qt_log.warning("%s", text)
        else:
            qt_log.debug("%s", text)

    qInstallMessageHandler(_handler)

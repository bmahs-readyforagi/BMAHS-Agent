"""Native desktop window (Qt), not a browser."""

from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QPoint, QRect, QSize, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygon,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from bmahs import __version__
from bmahs.agent.config import LlmConfig, Settings
from bmahs.agent.tools import op_for_manual_test, parse_op_tool_name
from bmahs.control import public_for_log
from bmahs.debug_flags import SHOW_TOKEN_IN_CHAT
from bmahs import conversation_store as conv_store
from bmahs.desktop.bridge import AsyncBridge
from bmahs.desktop.mirror import fit_inside, map_mirror_tap
from bmahs.desktop.names import APP_MENU_NAME, APP_NAME
from bmahs.desktop.i18n import tr
from bmahs.desktop.simple_mode import SimpleModePane
from bmahs.desktop.theme import DAY, NIGHT, apply_to_app, chat_colors, normalize
from bmahs.desktop.voice import Recorder
from bmahs.messages import Op, OpArg

log = logging.getLogger("bmahs.desktop")

MIRROR_PLACEMENTS = ("left", "middle", "right", "float")


def mirror_place_label(key: str) -> str:
    return {
        "left": tr("左侧", "Left"),
        "middle": tr("中间", "Middle"),
        "right": tr("右侧", "Right"),
        "float": tr("悬浮", "Float"),
    }.get(key, key)


def normalize_mirror_placement(value: str | None) -> str:
    raw = (value or "right").strip().lower()
    aliases = {
        "center": "middle",
        "centre": "middle",
        "mid": "middle",
        "中": "middle",
        "中间": "middle",
        "左": "left",
        "左边": "left",
        "左侧": "left",
        "右": "right",
        "右边": "right",
        "右侧": "right",
        "悬浮": "float",
        "浮动": "float",
        "window": "float",
    }
    raw = aliases.get(raw, raw)
    return raw if raw in MIRROR_PLACEMENTS else "right"


def _rounded_app_icon(pix: QPixmap) -> QPixmap:
    """Mask a full-bleed square icon to the usual app-icon rounded rect."""
    size = min(pix.width(), pix.height())
    if size <= 0:
        return pix
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    # Match iOS / macOS icon corner (~22.37% of side).
    radius = size * 0.2237
    path = QPainterPath()
    path.addRoundedRect(0, 0, float(size), float(size), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, size, size, pix)
    painter.end()
    return out


def make_icon() -> QIcon:
    """App icon shared with iOS (blue chevron on black), rounded for desktop."""
    from importlib import resources

    try:
        asset = resources.files("bmahs.desktop").joinpath("assets/app_icon.png")
        with resources.as_file(asset) as path:
            pix = QPixmap(str(path))
    except (FileNotFoundError, OSError, TypeError, AttributeError):
        pix = QPixmap()
    if pix.isNull():
        # Dev / unpackaged fallback next to this module.
        local = Path(__file__).resolve().parent / "assets" / "app_icon.png"
        if local.is_file():
            pix = QPixmap(str(local))
    if not pix.isNull():
        return QIcon(_rounded_app_icon(pix))
    # Last resort: solid mark so the window still has an icon.
    fallback = QPixmap(256, 256)
    fallback.fill(QColor("#000000"))
    painter = QPainter(fallback)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#4A7DFF"))
    painter.drawRoundedRect(48, 48, 160, 160, 24, 24)
    painter.end()
    return QIcon(_rounded_app_icon(fallback))


def conversation_icon(*, size: int = 18) -> QIcon:
    """Small chat-bubble glyph for conversation list rows."""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    m = size / 18.0
    accent = QColor("#41f2a0")
    ink = QColor("#0a100e")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(accent)
    p.drawRoundedRect(
        QRect(int(1 * m), int(1 * m), int(16 * m), int(11 * m)),
        int(2 * m),
        int(2 * m),
    )
    p.drawPolygon(
        QPolygon(
            [
                QPoint(int(5 * m), int(11 * m)),
                QPoint(int(9 * m), int(11 * m)),
                QPoint(int(4 * m), int(16 * m)),
            ]
        )
    )
    p.setBrush(ink)
    for x in (4.5, 8.5, 12.5):
        p.drawEllipse(QRect(int(x * m), int(5 * m), int(2 * m), int(2 * m)))
    p.end()
    return QIcon(pix)


def speaker_transport(data: dict[str, Any] | None = None, *, device_type: str | None = None) -> str | None:
    """Classify a speaker as ``ble`` / ``wifi``, or None if not speaker-like.

    Bridge-published Bluetooth boxes often use id ``bt-spk-…`` while still
    advertising ``type=speaker``. Plain LAN speakers without BT marks → wifi.
    """
    data = data or {}
    type_ = str(device_type if device_type is not None else data.get("type") or "").strip().lower()
    device_id = str(data.get("id") or "").strip().lower()
    svc = str(data.get("svc") or data.get("service") or "").strip().lower()
    caps = data.get("caps") or data.get("capabilities") or []
    if isinstance(caps, str):
        caps_s = caps.lower()
    else:
        caps_s = " ".join(str(c).lower() for c in caps)
    blob = " ".join(
        [
            type_,
            device_id,
            svc,
            str(data.get("model") or "").lower(),
            str(data.get("summary") or "").lower(),
            str(data.get("hint") or "").lower(),
            caps_s,
        ]
    )
    ble_type = type_ in {
        "btspeaker",
        "bt_speaker",
        "bt-speaker",
        "ble-speaker",
        "blespeaker",
        "a2dp",
        "bluetooth-speaker",
    }
    wifi_type = type_ in {
        "wifispeaker",
        "wifi_speaker",
        "wifi-speaker",
        "wlan-speaker",
    }
    speakerish = (
        ble_type
        or wifi_type
        or type_ in {"speaker", "headset", "headphones", "earphone"}
        or "speaker" in type_
        or device_id.startswith("bt-spk")
        or device_id.startswith("bt-")
    )
    if not speakerish:
        return None
    ble_marks = (
        "bt-spk",
        "bluetooth",
        "ble",
        "a2dp",
        "bt_speaker",
        "btspeaker",
        "ble-speaker",
        "bt-speaker",
    )
    wifi_marks = ("wifi", "wi-fi", "wlan", "wifi-speaker", "wifispeaker")
    if ble_type or any(m in blob for m in ble_marks) or device_id.startswith("bt-"):
        return "ble"
    if wifi_type or any(m in blob for m in wifi_marks):
        return "wifi"
    return "wifi"


def device_list_icon_kind(data: dict[str, Any] | None = None, *, device_type: str | None = None) -> str:
    """Resolve the glyph key used by ``device_type_icon`` for a device row."""
    data = data or {}
    transport = speaker_transport(data, device_type=device_type)
    if transport == "ble":
        return "speaker-ble"
    if transport == "wifi":
        return "speaker-wifi"
    kind = str(device_type if device_type is not None else data.get("type") or "").strip().lower()
    aliases = {
        "musicstream": "qqmusicstream",
        "filestream": "qqmusicstream",
        "headset": "speaker",
        "headphones": "speaker",
        "earphone": "speaker",
        "computer": "pc",
        "desktop": "pc",
        "mac": "pc",
        "laptop": "pc",
        "display": "screen",
        "monitor": "screen",
        "lamp": "light",
        "bulb": "light",
        "btspeaker": "speaker-ble",
        "bt_speaker": "speaker-ble",
        "bt-speaker": "speaker-ble",
        "ble-speaker": "speaker-ble",
        "blespeaker": "speaker-ble",
        "a2dp": "speaker-ble",
        "wifispeaker": "speaker-wifi",
        "wifi_speaker": "speaker-wifi",
        "wifi-speaker": "speaker-wifi",
    }
    return aliases.get(kind, kind)


def device_type_icon(
    device_type: str | None,
    *,
    size: int = 28,
    data: dict[str, Any] | None = None,
) -> QIcon:
    """Small glyph for a BMAHS device type (drawn, not emoji).

    Pass ``data`` (public device dict) so ``type=speaker`` can still split
    BLE vs Wi‑Fi by id / caps / summary.
    """
    kind = device_list_icon_kind(data, device_type=device_type)

    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)

    # soft plate
    p.setBrush(QColor("#12201a"))
    p.drawRoundedRect(0, 0, size, size, 3, 3)

    accent = QColor("#41f2a0")
    ink = QColor("#c8e6d4")
    muted = QColor("#5a7a68")
    m = size / 28.0

    def r(x: float, y: float, w: float, h: float) -> QRect:
        return QRect(int(x * m), int(y * m), int(w * m), int(h * m))

    def draw_speaker_body() -> None:
        p.setBrush(accent)
        p.drawRoundedRect(r(4, 6, 9, 16), 2, 2)
        p.setBrush(ink)
        p.drawEllipse(r(5.5, 8, 5, 5))
        p.drawEllipse(r(6.5, 15, 3.5, 3.5))

    if kind == "bridge":
        p.setBrush(accent)
        p.drawEllipse(r(10, 5, 8, 8))
        p.drawEllipse(r(4, 16, 8, 8))
        p.drawEllipse(r(16, 16, 8, 8))
        p.setPen(QColor("#41f2a0"))
        p.drawLine(int(14 * m), int(13 * m), int(8 * m), int(16 * m))
        p.drawLine(int(14 * m), int(13 * m), int(20 * m), int(16 * m))
    elif kind in {"speaker-ble", "speaker-wifi", "speaker"}:
        draw_speaker_body()
        pen = QPen(accent)
        pen.setWidth(max(2, int(2 * m)))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "speaker-ble":
            # Bluetooth rune (stylized B / runic mark)
            cx, cy = 18 * m, 14 * m
            p.drawLine(int(cx), int(cy - 7 * m), int(cx), int(cy + 7 * m))
            p.drawLine(int(cx), int(cy - 7 * m), int(cx + 5 * m), int(cy - 2 * m))
            p.drawLine(int(cx + 5 * m), int(cy - 2 * m), int(cx), int(cy))
            p.drawLine(int(cx), int(cy), int(cx + 5 * m), int(cy + 2 * m))
            p.drawLine(int(cx + 5 * m), int(cy + 2 * m), int(cx), int(cy + 7 * m))
            p.drawLine(int(cx - 4 * m), int(cy - 4 * m), int(cx + 4 * m), int(cy + 4 * m))
            p.drawLine(int(cx - 4 * m), int(cy + 4 * m), int(cx + 4 * m), int(cy - 4 * m))
        elif kind == "speaker-wifi":
            # Wi‑Fi fan on the right
            p.drawArc(r(12, 8, 12, 12), -50 * 16, 100 * 16)
            p.drawArc(r(14, 10, 10, 10), -45 * 16, 90 * 16)
            p.drawArc(r(16, 12, 7, 7), -40 * 16, 80 * 16)
            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(r(18.5, 16, 3, 3))
        else:
            p.drawArc(r(14, 8, 10, 12), -60 * 16, 120 * 16)
    elif kind in {"qqmusicstream", "stream"}:
        p.setBrush(accent)
        p.drawEllipse(r(5, 14, 8, 8))
        p.drawEllipse(r(15, 12, 8, 8))
        p.setPen(QColor("#41f2a0"))
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(accent)
        pen.setWidth(max(2, int(2 * m)))
        p.setPen(pen)
        p.drawLine(int(12 * m), int(8 * m), int(12 * m), int(18 * m))
        p.drawLine(int(22 * m), int(6 * m), int(22 * m), int(16 * m))
        p.drawLine(int(12 * m), int(8 * m), int(22 * m), int(6 * m))
    elif kind == "pc":
        p.setBrush(accent)
        p.drawRoundedRect(r(4, 5, 20, 13), 2, 2)
        p.setBrush(QColor("#070b09"))
        p.drawRect(r(6, 7, 16, 9))
        p.setBrush(muted)
        p.drawRect(r(11, 18, 6, 2))
        p.drawRect(r(8, 20, 12, 2))
    elif kind == "phone":
        p.setBrush(accent)
        p.drawRoundedRect(r(8, 3, 12, 22), 3, 3)
        p.setBrush(QColor("#070b09"))
        p.drawRect(r(10, 6, 8, 14))
        p.setBrush(ink)
        p.drawEllipse(r(12, 21, 4, 2))
    elif kind == "light":
        p.setBrush(accent)
        p.drawEllipse(r(7, 4, 14, 14))
        p.setBrush(muted)
        p.drawRect(r(11, 17, 6, 4))
        p.drawRect(r(10, 21, 8, 3))
    elif kind == "mouse":
        p.setBrush(accent)
        p.drawRoundedRect(r(8, 3, 12, 22), 5, 5)
        p.setBrush(QColor("#070b09"))
        p.drawRect(r(13, 5, 2, 6))
    elif kind == "screen":
        p.setBrush(accent)
        p.drawRoundedRect(r(3, 5, 22, 14), 2, 2)
        p.setBrush(QColor("#070b09"))
        p.drawRect(r(5, 7, 18, 10))
        p.setBrush(muted)
        p.drawRect(r(12, 19, 4, 2))
        p.drawRect(r(8, 21, 12, 2))
    else:
        p.setBrush(accent)
        p.drawEllipse(r(6, 6, 16, 16))
        p.setBrush(ink)
        p.drawEllipse(r(11, 11, 6, 6))

    p.end()
    return QIcon(pix)


def _settings_form(parent: QWidget | None = None) -> QFormLayout:
    form = QFormLayout(parent)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    form.setVerticalSpacing(14)
    form.setHorizontalSpacing(16)
    form.setContentsMargins(14, 16, 14, 14)
    return form


def _fixed_row_widget(widget: QWidget, *, min_h: int = 30) -> QWidget:
    """Prevent settings controls from being vertically crushed."""
    widget.setMinimumHeight(min_h)
    widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return widget


class SettingsDialog(QDialog):
    def __init__(
        self,
        settings: Settings,
        parent: QWidget | None = None,
        *,
        fetch_models=None,  # type: ignore[no-untyped-def]
        on_theme=None,  # type: ignore[no-untyped-def]
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("设置", "Settings"))
        self.setMinimumSize(640, 560)
        self.resize(760, 720)
        self._settings = settings
        self._fetch_models_cb = fetch_models
        self._on_theme = on_theme
        self._original_theme = normalize(settings.app.theme)
        self._profiles = [cfg.model_dump() for cfg in settings.llms] or [LlmConfig().model_dump()]
        self._row = 0
        self._loading = False

        self.plist = QListWidget()
        self.plist.setObjectName("profiles")
        self.plist.setMinimumHeight(140)
        self.plist.setMaximumHeight(200)
        self.plist.currentRowChanged.connect(self._row_changed)
        up = QPushButton(tr("上移", "Up"))
        down = QPushButton(tr("下移", "Down"))
        add = QPushButton(tr("添加", "Add"))
        remove = QPushButton(tr("删除", "Remove"))
        up.clicked.connect(self._move_up)
        down.clicked.connect(self._move_down)
        add.clicked.connect(self._add_profile)
        remove.clicked.connect(self._remove_profile)
        order_btns = QVBoxLayout()
        order_btns.setSpacing(8)
        order_btns.addWidget(up)
        order_btns.addWidget(down)
        order_btns.addWidget(add)
        order_btns.addWidget(remove)
        order_btns.addStretch()
        list_row = QHBoxLayout()
        list_row.setSpacing(10)
        list_row.addWidget(self.plist, 1)
        list_row.addLayout(order_btns)

        self.name = QLineEdit()
        self.base = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.model = QLineEdit()
        self.enabled = QCheckBox(tr("启用（失败时按列表顺序尝试下一份）", "Enabled (on failure, try the next profile)"))
        self.name.textChanged.connect(self._touch_label)
        self.model.textChanged.connect(self._touch_label)
        self.enabled.stateChanged.connect(self._touch_label)
        for w in (self.name, self.base, self.key, self.model):
            _fixed_row_widget(w)
        _fixed_row_widget(self.enabled, min_h=28)

        model_row = QWidget()
        model_l = QHBoxLayout(model_row)
        model_l.setContentsMargins(0, 0, 0, 0)
        model_l.setSpacing(8)
        model_l.addWidget(self.model, 1)
        fetch = QPushButton(tr("读取模型列表", "Load models"))
        fetch.clicked.connect(self._fetch_models)
        model_l.addWidget(fetch)
        _fixed_row_widget(model_row)

        models_box = QGroupBox(tr("模型", "Models"))
        models_layout = QVBoxLayout(models_box)
        models_layout.setSpacing(10)
        models_layout.setContentsMargins(14, 16, 14, 14)
        models_hint = QLabel(
            tr(
                "可添加多份模型配置。列表从上到下为调用顺序，上一份连不上或报错时自动改用下一份。",
                "Add several model profiles. They are tried from top to bottom when one fails.",
            )
        )
        models_hint.setObjectName("muted")
        models_hint.setWordWrap(True)
        models_layout.addWidget(models_hint)
        models_layout.addLayout(list_row)
        detail = _settings_form()
        detail.setContentsMargins(0, 4, 0, 0)
        detail.addRow(tr("名称", "Name"), self.name)
        detail.addRow(tr("接口地址", "API base"), self.base)
        detail.addRow(tr("接口密钥", "API key"), self.key)
        detail.addRow(tr("模型", "Model"), model_row)
        detail.addRow(self.enabled)
        models_layout.addLayout(detail)

        self.agent = QLineEdit(settings.agent.id)
        self.max_occupy_ttl = QSpinBox()
        self.max_occupy_ttl.setRange(10, 9999)
        self.max_occupy_ttl.setSuffix(tr(" 秒", " s"))
        self.max_occupy_ttl.setValue(int(getattr(settings.agent, "max_occupy_ttl", 60) or 60))
        self.max_occupy_ttl.setToolTip(
            tr(
                "所有设备占用租约的硬上限。本智能体签发的 occupy ttl 不会超过该值（默认 60）。",
                "Hard cap for every occupy lease. The agent never requests a longer ttl (default 60).",
            )
        )
        self.theme = QComboBox()
        self.theme.addItem(tr("控制台 · 夜", "Console · Night"), NIGHT)
        self.theme.addItem(tr("日光 · 日", "Daylight · Day"), DAY)
        idx = self.theme.findData(self._original_theme)
        self.theme.setCurrentIndex(max(0, idx))
        self.theme.currentIndexChanged.connect(self._preview_theme)
        self.ui_language = QComboBox()
        self.ui_language.addItem("中文", "zh")
        self.ui_language.addItem("English", "en")
        lang_idx = self.ui_language.findData(
            "en" if str(settings.app.ui_language).lower().startswith("en") else "zh"
        )
        self.ui_language.setCurrentIndex(max(0, lang_idx))
        self.ui_mode = QComboBox()
        self.ui_mode.addItem(tr("简洁 · 对讲机", "Simple · Walkie-talkie"), "simple")
        self.ui_mode.addItem(tr("完整 · 聊天", "Full · Chat"), "full")
        u_idx = self.ui_mode.findData(
            "full" if settings.app.ui_mode == "full" else "simple"
        )
        self.ui_mode.setCurrentIndex(max(0, u_idx))
        self.simple_mic = QComboBox()
        self.simple_mic.addItem(tr("点按说话", "Tap to talk"), "toggle")
        self.simple_mic.addItem(tr("按住说话", "Hold to talk"), "hold")
        sm_idx = self.simple_mic.findData(
            "hold" if settings.app.simple_mic == "hold" else "toggle"
        )
        self.simple_mic.setCurrentIndex(max(0, sm_idx))
        self.simple_log = QCheckBox(tr("显示底部执行日志", "Show the execution log"))
        self.simple_log.setChecked(bool(settings.app.simple_log_visible))
        self.mirror_place = QComboBox()
        for key in MIRROR_PLACEMENTS:
            self.mirror_place.addItem(mirror_place_label(key), key)
        m_idx = self.mirror_place.findData(
            normalize_mirror_placement(settings.app.mirror_placement)
        )
        self.mirror_place.setCurrentIndex(max(0, m_idx))
        for w in (
            self.agent,
            self.max_occupy_ttl,
            self.ui_language,
            self.theme,
            self.ui_mode,
            self.simple_mic,
            self.mirror_place,
            self.simple_log,
        ):
            _fixed_row_widget(w, min_h=28 if isinstance(w, QCheckBox) else 30)

        agent_box = QGroupBox(tr("智能体与界面", "Agent and interface"))
        agent_form = _settings_form(agent_box)
        agent_form.addRow(tr("界面语言", "Interface language"), self.ui_language)
        agent_form.addRow(tr("智能体标识", "Agent id"), self.agent)
        agent_form.addRow(tr("最大占用时长", "Max occupy time"), self.max_occupy_ttl)
        agent_form.addRow(tr("外观", "Appearance"), self.theme)
        agent_form.addRow(tr("界面模式", "Layout"), self.ui_mode)
        agent_form.addRow(tr("简洁模式麦克风", "Simple-mode mic"), self.simple_mic)
        agent_form.addRow(self.simple_log)
        agent_form.addRow(tr("镜像位置", "Mirror position"), self.mirror_place)

        self.voice_lang = QComboBox()
        self.voice_lang.addItem("中文", "zh-CN")
        self.voice_lang.addItem("英文", "en-US")
        l_idx = self.voice_lang.findData(settings.app.voice_language or "zh-CN")
        if l_idx < 0:
            l_idx = 0
        self.voice_lang.setCurrentIndex(l_idx)
        self.whisper_model = QComboBox()
        self.whisper_model.addItem(tr("极快", "Tiny"), "tiny")
        self.whisper_model.addItem(tr("均衡", "Base"), "base")
        self.whisper_model.addItem(tr("推荐", "Small"), "small")
        self.whisper_model.addItem(tr("更准", "Turbo"), "turbo")
        w_idx = self.whisper_model.findData(settings.app.whisper_model or "small")
        self.whisper_model.setCurrentIndex(max(0, w_idx))
        _fixed_row_widget(self.voice_lang)
        _fixed_row_widget(self.whisper_model)
        voice_box = QGroupBox(tr("语音", "Voice"))
        voice_form = _settings_form(voice_box)
        voice_form.addRow(tr("听写语言", "Dictation language"), self.voice_lang)
        voice_form.addRow(tr("本地语音模型", "Local speech model"), self.whisper_model)
        voice_hint = QLabel(
            tr(
                "语音在本机识别。启动后会在后台加载模型。中文识别结果使用简体。",
                "Speech is recognized on this machine. The model loads in the background after startup. Chinese is written as Simplified Chinese.",
            )
        )
        voice_hint.setObjectName("muted")
        voice_hint.setWordWrap(True)
        voice_form.addRow(voice_hint)

        self.log_enabled = QCheckBox(tr("写入诊断日志文件", "Write diagnostic logs"))
        self.log_enabled.setChecked(bool(getattr(settings.app, "log_enabled", True)))
        self.log_level = QComboBox()
        self.log_level.addItem(tr("调试", "Debug"), "debug")
        self.log_level.addItem(tr("信息（含全部智能体操作）", "Info (all agent actions)"), "info")
        self.log_level.addItem(tr("警告", "Warning"), "warning")
        self.log_level.addItem(tr("错误", "Error"), "error")
        ll_idx = self.log_level.findData(
            (settings.app.log_level or "info").strip().lower()
        )
        self.log_level.setCurrentIndex(max(0, ll_idx))
        self.log_enabled.toggled.connect(self.log_level.setEnabled)
        self.log_level.setEnabled(self.log_enabled.isChecked())
        _fixed_row_widget(self.log_enabled, min_h=28)
        _fixed_row_widget(self.log_level)
        log_box = QGroupBox(tr("诊断日志", "Diagnostics"))
        log_form = _settings_form(log_box)
        log_form.addRow(self.log_enabled)
        log_form.addRow(tr("日志等级", "Log level"), self.log_level)
        log_hint = QLabel(
            tr(
                "日志目录：~/.bmahs-agent/logs。默认「信息」会记下智能体的全部工具与设备操作。",
                "Directory: ~/.bmahs-agent/logs. INFO records every agent tool and device action.",
            )
        )
        log_hint.setObjectName("muted")
        log_hint.setWordWrap(True)
        log_form.addRow(log_hint)

        about_box = QGroupBox(tr("关于", "About"))
        about_layout = QVBoxLayout(about_box)
        about_layout.setContentsMargins(14, 16, 14, 14)
        about = QLabel(f"{APP_NAME}  {__version__}")
        about.setObjectName("muted")
        about.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(about)

        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        body = QVBoxLayout(content)
        body.setContentsMargins(4, 4, 12, 4)
        body.setSpacing(14)
        body.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        body.addWidget(models_box)
        body.addWidget(agent_box)
        body.addWidget(voice_box)
        body.addWidget(log_box)
        body.addWidget(about_box)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons, 0)
        self._rebuild_list(0)


    def _profile_label(self, index: int, data: dict[str, Any]) -> str:
        cfg = LlmConfig.model_validate(data)
        flag = "" if cfg.enabled else " · 停用"
        return f"{index + 1}. {cfg.label()}{flag}"

    def _rebuild_list(self, select: int) -> None:
        self._loading = True
        self.plist.clear()
        for i, data in enumerate(self._profiles):
            self.plist.addItem(self._profile_label(i, data))
        row = max(0, min(select, len(self._profiles) - 1))
        self.plist.setCurrentRow(row)
        self._loading = False
        self._load_row(row)

    def _flush(self) -> None:
        if self._row < 0 or self._row >= len(self._profiles):
            return
        data = self._profiles[self._row]
        data["name"] = self.name.text().strip()
        data["base_url"] = self.base.text().strip()
        data["model"] = self.model.text().strip()
        data["enabled"] = self.enabled.isChecked()
        key = self.key.text().strip()
        if key:
            data["api_key"] = key
        item = self.plist.item(self._row)
        if item is not None:
            item.setText(self._profile_label(self._row, data))

    def _load_row(self, row: int) -> None:
        self._row = row
        data = self._profiles[row]
        self._loading = True
        self.name.setText(str(data.get("name") or ""))
        self.base.setText(str(data.get("base_url") or ""))
        self.model.setText(str(data.get("model") or ""))
        self.key.clear()
        self.key.setPlaceholderText(
            "已保存则留空不改" if data.get("api_key") else "Ollama 可填 ollama"
        )
        self.enabled.setChecked(bool(data.get("enabled", True)))
        self._loading = False

    def _row_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        self._flush()
        self._load_row(row)

    def _touch_label(self) -> None:
        if not self._loading:
            self._flush()

    def _move_up(self) -> None:
        self._flush()
        i = self.plist.currentRow()
        if i <= 0:
            return
        self._profiles[i - 1], self._profiles[i] = self._profiles[i], self._profiles[i - 1]
        self._rebuild_list(i - 1)

    def _move_down(self) -> None:
        self._flush()
        i = self.plist.currentRow()
        if i < 0 or i >= len(self._profiles) - 1:
            return
        self._profiles[i + 1], self._profiles[i] = self._profiles[i], self._profiles[i + 1]
        self._rebuild_list(i + 1)

    def _add_profile(self) -> None:
        self._flush()
        n = len(self._profiles) + 1
        self._profiles.append(LlmConfig(name=f"模型 {n}").model_dump())
        self._rebuild_list(len(self._profiles) - 1)

    def _remove_profile(self) -> None:
        if len(self._profiles) <= 1:
            QMessageBox.information(self, "模型", "至少保留一份模型配置。")
            return
        i = self.plist.currentRow()
        if i < 0:
            return
        del self._profiles[i]
        self._rebuild_list(min(i, len(self._profiles) - 1))

    def _preview_theme(self) -> None:
        if self._on_theme is not None:
            self._on_theme(self.theme.currentData())

    def reject(self) -> None:
        if self._on_theme is not None:
            self._on_theme(self._original_theme)
        super().reject()

    def _fetch_models(self) -> None:
        if self._fetch_models_cb is None:
            return
        self._flush()
        key = self.key.text().strip() or str(self._profiles[self._row].get("api_key") or "")
        names = self._fetch_models_cb(self.base.text().strip(), key)
        if not names:
            QMessageBox.information(self, "模型列表", "没有读到模型。请确认接口地址和本机服务。")
            return
        current = self.model.text().strip()
        chosen, ok = _pick(self, names, current)
        if ok:
            self.model.setText(chosen)
            self._flush()

    def result_settings(self) -> Settings:
        self._flush()
        data = self._settings.model_dump()
        data["llms"] = self._profiles
        data["agent"]["id"] = self.agent.text().strip() or "bmahs-ctl"
        data["agent"]["max_occupy_ttl"] = int(self.max_occupy_ttl.value())
        data.setdefault("app", {})["theme"] = self.theme.currentData()
        data["app"]["ui_language"] = self.ui_language.currentData() or "zh"
        data["app"]["voice_language"] = self.voice_lang.currentData()
        data["app"]["whisper_model"] = self.whisper_model.currentData() or "small"
        data["app"]["ui_mode"] = "full" if self.ui_mode.currentData() == "full" else "simple"
        data["app"]["simple_mic"] = "hold" if self.simple_mic.currentData() == "hold" else "toggle"
        data["app"]["simple_log_visible"] = self.simple_log.isChecked()
        data["app"]["log_enabled"] = self.log_enabled.isChecked()
        data["app"]["log_level"] = self.log_level.currentData() or "info"
        data["app"]["mirror_placement"] = normalize_mirror_placement(
            str(self.mirror_place.currentData() or "right")
        )
        return Settings.model_validate(data)


def _pick(parent: QWidget, names: list[str], current: str) -> tuple[str, bool]:
    from PySide6.QtWidgets import QInputDialog

    idx = names.index(current) if current in names else 0
    item, ok = QInputDialog.getItem(parent, "选择模型", "可用模型", names, idx, False)
    return item, ok


_MISSING = object()


class DeviceRowWidget(QWidget):
    """Device list row. Speakers keep a volume slider at the bottom."""

    delete_clicked = Signal(str)
    activated = Signal(str)
    volume_changed = Signal(str, int, bool)

    def __init__(self, data: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data = dict(data)
        # Row key (id@host:port) uniquely identifies a row; falls back to the
        # plain id for rows built before a control endpoint was known.
        self._device_id = str(data.get("key") or data.get("id") or "")
        self._revealed = False
        transport = speaker_transport(data)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setTextFormat(Qt.TextFormat.RichText)
        self._apply_text(data)

        icon = QLabel()
        icon.setPixmap(device_type_icon(str(data.get("type") or ""), data=data).pixmap(28, 28))
        icon.setFixedSize(28, 28)
        tip = (
            tr("蓝牙音箱", "Bluetooth speaker")
            if transport == "ble"
            else tr("无线音箱", "Wi-Fi speaker")
            if transport == "wifi"
            else str(data.get("type") or tr("设备", "device"))
        )
        icon.setToolTip(tip)

        self.delete_btn = QPushButton("删除")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.setFixedWidth(64)
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.hide()
        self.delete_btn.clicked.connect(lambda: self.delete_clicked.emit(self._device_id))

        self.volume_label = QLabel("")
        self.volume_label.setMinimumWidth(40)
        self.volume_slider: QSlider | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self._text, 1)
        row.addWidget(self.delete_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(row)
        if transport is not None:
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 100)
            slider.setEnabled(True)
            slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            slider.setValue(50)
            self.volume_slider = slider
            self.volume_label.setText("50%")
            slider.valueChanged.connect(self._on_slider_moved)
            slider.sliderReleased.connect(self._on_slider_released)
            bar = QHBoxLayout()
            bar.setSpacing(8)
            bar.addWidget(slider, 1)
            bar.addWidget(self.volume_label)
            outer.addLayout(bar)

    @property
    def device_id(self) -> str:
        return self._device_id

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    def refresh(self, data: dict[str, Any]) -> None:
        """Update labels without recreating the volume slider."""
        self._data = dict(data)
        self._apply_text(data)

    def _apply_text(self, data: dict[str, Any]) -> None:
        title = data.get("name") or data.get("id") or ""
        type_label = str(data.get("type") or "")
        transport = speaker_transport(data)
        if transport == "ble":
            type_label = tr("蓝牙音箱", "Bluetooth speaker")
        elif transport == "wifi":
            type_label = tr("无线音箱", "Wi-Fi speaker")
        meta = f"{data.get('id')}  ·  {type_label}  {data.get('state')}"
        control = str(data.get("control") or "")
        self._text.setText(
            f"<b style='letter-spacing:0.3px'>{title}</b><br/>"
            f"<span style='font-size:11px;font-family:Menlo,monospace;opacity:0.75'>"
            f"{meta}<br/>{control}</span>"
        )

    def set_revealed(self, revealed: bool) -> None:
        self._revealed = bool(revealed)
        self.delete_btn.setVisible(self._revealed)

    def set_volume_percent(self, percent: int, *, quiet: bool = True) -> None:
        slider = self.volume_slider
        if slider is None:
            return
        value = max(0, min(100, int(percent)))
        if quiet:
            slider.blockSignals(True)
        slider.setValue(value)
        if quiet:
            slider.blockSignals(False)
        self.volume_label.setText(f"{value}%")

    def _on_slider_moved(self, value: int) -> None:
        self.volume_label.setText(f"{int(value)}%")
        self.volume_changed.emit(self._device_id, int(value), False)

    def _on_slider_released(self) -> None:
        slider = self.volume_slider
        if slider is None:
            return
        self.volume_changed.emit(self._device_id, int(slider.value()), True)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and not self._revealed:
            self.activated.emit(self._device_id)
        super().mouseReleaseEvent(event)


class DeviceListSwipeFilter(QObject):
    """Swipe left to reveal delete. On a speaker, hold then slide to change volume."""

    def __init__(self, list_widget: QListWidget, on_reveal, on_volume=None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(list_widget)
        self._list = list_widget
        self._on_reveal = on_reveal
        self._on_volume = on_volume
        self._press_pos: QPoint | None = None
        self._press_at = 0.0
        self._item: QListWidgetItem | None = None
        self._swiped = False
        self._volume = False
        self._last_dx = 0
        self._alive = True
        list_widget.viewport().installEventFilter(self)

    def uninstall(self) -> None:
        """Detach before Qt tears down the list (avoids atexit shiboken noise)."""
        self._alive = False
        self._press_pos = None
        self._item = None
        self._volume = False
        lst = self._list
        self._list = None  # type: ignore[assignment]
        try:
            from shiboken6 import isValid

            if lst is not None and isValid(lst):
                vp = lst.viewport()
                if isValid(vp):
                    vp.removeEventFilter(self)
        except Exception:  # noqa: BLE001
            pass

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if not self._alive:
            return False
        try:
            from shiboken6 import isValid

            lst = self._list
            if lst is None or not isValid(lst):
                return False
            viewport = lst.viewport()
            if not isValid(viewport) or watched is not viewport:
                return False
        except RuntimeError:
            return False
        et = event.type()
        if et == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            if self._over_slider(event.position().toPoint()):
                return False
            self._press_pos = event.position().toPoint()
            self._press_at = time.monotonic()
            self._item = self._list.itemAt(self._press_pos)
            self._swiped = False
            self._volume = False
            self._last_dx = 0
            return False
        if et == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
            if self._press_pos is None or self._item is None:
                return False
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                return False
            dx = event.position().toPoint().x() - self._press_pos.x()
            dy = abs(event.position().toPoint().y() - self._press_pos.y())
            self._last_dx = dx
            device_id = self._device_id(self._item)
            speaker = speaker_transport(self._item_data(self._item)) is not None
            held = time.monotonic() - self._press_at >= 0.28
            if speaker and (self._volume or (held and abs(dx) >= 8 and dy < 48)):
                self._volume = True
                self._swiped = True
                if device_id and self._on_volume is not None:
                    self._on_volume(device_id, dx, False)
                return True
            if dy >= 36:
                return False
            if dx <= -56:
                self._swiped = True
                self._press_pos = None
                self._item = None
                if device_id:
                    self._on_reveal(device_id, True)
                return True
            if dx >= 56:
                self._swiped = True
                self._press_pos = None
                self._item = None
                if device_id:
                    self._on_reveal(device_id, False)
                return True
            return False
        if et == QEvent.Type.MouseButtonRelease:
            if self._volume and self._item is not None:
                device_id = self._device_id(self._item)
                dx = self._last_dx
                self._press_pos = None
                self._item = None
                self._swiped = False
                self._volume = False
                if device_id and self._on_volume is not None:
                    self._on_volume(device_id, dx, True)
                return True
            suppress = self._swiped
            self._press_pos = None
            self._item = None
            self._swiped = False
            self._volume = False
            return suppress
        return False

    @staticmethod
    def _item_data(item: QListWidgetItem) -> dict[str, Any]:
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _device_id(item: QListWidgetItem) -> str:
        data = DeviceListSwipeFilter._item_data(item)
        return str(data.get("key") or data.get("id") or "")

    def _over_slider(self, pos: QPoint) -> bool:
        lst = self._list
        if lst is None:
            return False
        widget = lst.viewport().childAt(pos)
        while widget is not None and widget is not lst.viewport():
            if isinstance(widget, QSlider):
                return True
            widget = widget.parentWidget()
        return False


def _test_arg_key(action: str, arg_name: str) -> str:
    return f"{action}.{arg_name}"


_PLAY_SONG_ARG_NAMES = ("track_id", "q", "file", "uri", "song", "title", "url", "media")


def _clamp_seed(arg: OpArg, value: Any) -> Any:
    """Keep a remembered numeric seed inside the arg's declared range."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value
    num = float(value)
    if arg.min is not None:
        num = max(num, float(arg.min))
    if arg.max is not None:
        num = min(num, float(arg.max))
    if arg.json_schema_type() == "integer":
        return int(num)
    return num


def _persistable_arg_value(value: Any) -> bool:
    if isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, (dict, list)):
        try:
            json.dumps(value)
            return True
        except (TypeError, ValueError):
            return False
    return False


class OpArgsDialog(QDialog):
    """Collect ops.args for a manual device test."""

    def __init__(
        self,
        op: Op,
        parent: QWidget | None = None,
        *,
        remembered: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"测试 {op.name}")
        self.setMinimumWidth(420)
        self._op = op
        self._remembered = dict(remembered or {})
        self._any_of_seed_name = self._resolve_any_of_seed_name()
        self._widgets: dict[str, QWidget] = {}
        form = QFormLayout()
        if op.desc:
            desc = QLabel(op.desc)
            desc.setObjectName("muted")
            desc.setWordWrap(True)
            form.addRow(desc)
        if op.any_of:
            any_hint = QLabel("至少填写其一：" + "、".join(op.any_of))
            any_hint.setWordWrap(True)
            form.addRow(any_hint)
        for arg in op.args:
            label = arg.name + (" *" if arg.required else "")
            if arg.unit:
                label += f" ({arg.unit})"
            widget = self._make_widget(arg)
            self._widgets[arg.name] = widget
            if arg.desc:
                cell = QWidget()
                box = QVBoxLayout(cell)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(4)
                box.addWidget(widget)
                hint = QLabel(arg.desc)
                hint.setObjectName("muted")
                hint.setWordWrap(True)
                box.addWidget(hint)
                form.addRow(label, cell)
            else:
                form.addRow(label, widget)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _resolve_any_of_seed_name(self) -> str | None:
        """For any_of groups (e.g. play), prefill only one field: last song, else default/example."""
        names = list(self._op.any_of or [])
        if not names:
            return None
        args_by_name = {arg.name: arg for arg in self._op.args}
        preferred = [n for n in _PLAY_SONG_ARG_NAMES if n in names] + [
            n for n in names if n not in _PLAY_SONG_ARG_NAMES
        ]
        for name in preferred:
            if _test_arg_key(self._op.name, name) in self._remembered:
                return name
        for name in preferred:
            arg = args_by_name.get(name)
            if arg is not None and arg.default is not None:
                return name
        for name in preferred:
            arg = args_by_name.get(name)
            if arg is not None and arg.example is not None:
                return name
        return preferred[0] if preferred else None

    def _seed(self, arg: OpArg) -> Any:
        key = _test_arg_key(self._op.name, arg.name)
        in_any_of = bool(self._op.any_of and arg.name in self._op.any_of)
        if in_any_of and self._any_of_seed_name is not None and arg.name != self._any_of_seed_name:
            # Leave competing any_of fields empty so only the remembered/default song is sent.
            return None
        if key in self._remembered:
            return _clamp_seed(arg, self._remembered[key])
        if arg.default is not None:
            return arg.default
        if arg.example is not None:
            return arg.example
        # Bridge route schema often omits object examples; seed editable samples.
        if self._op.name == "route" and arg.name == "source":
            return {
                "device": "bmahs-musicstream-01",
                "endpoint": "audio_out",
                "stream": "tcp://192.168.11.183:9551",
                "stream_token": "<musicstream 开流返回的 token>",
            }
        if self._op.name == "route" and arg.name == "sink":
            return {"output_device": "heguangzhong’s AirPods"}
        return None

    def _use_spin(self, arg: OpArg, kind: str) -> bool:
        """Spin boxes always emit a value; optional any_of numbers stay blankable line edits."""
        if kind not in {"integer", "number"}:
            return False
        if arg.required:
            return True
        if self._op.any_of and arg.name in self._op.any_of:
            return False
        return arg.min is not None or arg.max is not None

    def _make_widget(self, arg: OpArg) -> QWidget:
        kind = arg.json_schema_type()
        seed = self._seed(arg)
        if arg.enum:
            box = QComboBox()
            if not arg.required:
                box.addItem("（不填）", None)
            for item in arg.enum:
                box.addItem(item, item)
            if seed is not None:
                idx = box.findData(str(seed))
                if idx >= 0:
                    box.setCurrentIndex(idx)
            return box
        if kind == "boolean":
            box = QCheckBox()
            box.setChecked(bool(seed) if seed is not None else False)
            return box
        if kind == "integer" and self._use_spin(arg, kind):
            spin = QSpinBox()
            lo = int(arg.min) if arg.min is not None else -1_000_000
            hi = int(arg.max) if arg.max is not None else 1_000_000
            spin.setRange(lo, hi)
            if isinstance(seed, bool):
                spin.setValue(int(seed))
            elif isinstance(seed, (int, float)):
                spin.setValue(int(seed))
            elif arg.min is not None:
                spin.setValue(int(arg.min))
            return spin
        if kind == "number" and self._use_spin(arg, kind):
            spin = QDoubleSpinBox()
            lo = float(arg.min) if arg.min is not None else -1_000_000.0
            hi = float(arg.max) if arg.max is not None else 1_000_000.0
            spin.setRange(lo, hi)
            spin.setDecimals(3)
            if isinstance(seed, (int, float)) and not isinstance(seed, bool):
                spin.setValue(float(seed))
            elif arg.min is not None:
                spin.setValue(float(arg.min))
            return spin
        if kind in {"object", "array"}:
            edit = QPlainTextEdit()
            edit.setPlaceholderText("JSON")
            edit.setMaximumHeight(120)
            if seed is not None:
                edit.setPlainText(json.dumps(seed, ensure_ascii=False, indent=2))
            return edit
        edit = QLineEdit()
        if seed is not None:
            edit.setText(str(seed))
        elif kind in {"integer", "number"}:
            edit.setPlaceholderText("可选" if not arg.required else "")
        return edit

    def _read(self, arg: OpArg, widget: QWidget) -> Any:
        kind = arg.json_schema_type()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QSpinBox):
            return widget.value()
        if isinstance(widget, QDoubleSpinBox):
            return widget.value()
        if isinstance(widget, QPlainTextEdit):
            text = widget.toPlainText().strip()
            if not text:
                return _MISSING
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"参数 {arg.name} 不是合法 JSON") from exc
        text = widget.text().strip() if isinstance(widget, QLineEdit) else ""
        if not text:
            return _MISSING
        if kind == "integer":
            try:
                return int(text)
            except ValueError as exc:
                raise ValueError(f"参数 {arg.name} 应为整数") from exc
        if kind == "number":
            try:
                return float(text)
            except ValueError as exc:
                raise ValueError(f"参数 {arg.name} 应为数字") from exc
        return text

    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for arg in self._op.args:
            value = self._read(arg, self._widgets[arg.name])
            if value is _MISSING or value is None:
                if arg.required:
                    raise ValueError(f"缺少必填参数 {arg.name}")
                continue
            out[arg.name] = value
        if self._op.any_of and not any(name in out for name in self._op.any_of):
            raise ValueError("至少填写其一：" + "、".join(self._op.any_of))
        return out

    def accept(self) -> None:  # type: ignore[override]
        try:
            self._values = self.values()
        except ValueError as exc:
            QMessageBox.warning(self, "测试操作", str(exc))
            return
        super().accept()

    def result_args(self) -> dict[str, Any]:
        return getattr(self, "_values", {})


class ChatView(QTextEdit):
    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFont(QFont("SF Pro Text", 13))
        self._theme = NIGHT
        # (kind, text, meta) — assistant: model name; tool: "1"=expanded else collapsed
        self._entries: list[tuple[str, str, str]] = []
        self._stream_open = False
        self._stream_buf = ""
        self._stream_pos = 0
        self._stream_model = ""

    def set_theme(self, theme: str) -> None:
        self._theme = normalize(theme)
        self._redraw()

    def _colors(self) -> dict[str, str]:
        return chat_colors(self._theme)

    def _flush_stream(self) -> None:
        if self._stream_open and self._stream_buf:
            self._entries.append(("assistant", self._stream_buf, self._stream_model))
        self._stream_open = False
        self._stream_buf = ""
        self._stream_model = ""

    def add_user(self, text: str) -> None:
        self._flush_stream()
        self._entries.append(("user", text, ""))
        self._insert_html(self._user_html(text))
        self._stick()

    def add_tool(self, text: str, *, expanded: bool = False) -> None:
        """Append a tool row. Details after the first line stay collapsed unless expanded=True."""
        self._flush_stream()
        self._entries.append(("tool", text, "1" if expanded else "0"))
        self._paint_tool(len(self._entries) - 1, text, expanded=bool(expanded))
        self._stick()

    def finish_tool(self, title: str, detail: str = "") -> bool:
        """Update the latest open「调用 …」row into a result row (always collapsed)."""
        self._flush_stream()
        title = (title or "").strip() or "工具"
        detail = (detail or "").strip()
        text = title if not detail else f"{title}\n{detail}"
        for i in range(len(self._entries) - 1, -1, -1):
            kind, prev, _meta = self._entries[i]
            if kind == "tool" and str(prev).startswith("调用 "):
                self._entries[i] = ("tool", text, "0")
                self._redraw(stick=True)
                return True
        return False

    def finish_llm_time(self, text: str) -> bool:
        """Replace the latest「调用模型」row with the measured duration."""
        self._flush_stream()
        text = (text or "").strip() or "模型"
        for i in range(len(self._entries) - 1, -1, -1):
            kind, prev, _meta = self._entries[i]
            if kind == "tool" and str(prev).startswith("调用模型"):
                self._entries[i] = ("tool", text, "0")
                self._redraw(stick=True)
                return True
        return False

    def add_error(self, text: str) -> None:
        self._flush_stream()
        self._entries.append(("error", text, ""))
        self._paint_error(text)
        self._stick()

    def set_reply_model(self, model: str) -> None:
        """Attach the LLM name to the current / next assistant bubble."""
        name = (model or "").strip()
        if not name:
            return
        self._stream_model = name
        if not self._stream_open:
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(self._stream_pos)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertHtml(self._assistant_html(self._stream_buf, name))
        self.setTextCursor(cursor)
        self._stick()

    def start_assistant(self) -> None:
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._stream_pos = cursor.position()
        self._stream_open = True
        self._stream_buf = ""

    def append_assistant(self, chunk: str) -> None:
        if not self._stream_open:
            self.start_assistant()
        self._stream_buf += chunk
        cursor = QTextCursor(self.document())
        cursor.setPosition(self._stream_pos)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertHtml(self._assistant_html(self._stream_buf, self._stream_model))
        self.setTextCursor(cursor)
        self._stick()

    def end_assistant(self) -> None:
        if self._stream_buf:
            self._entries.append(("assistant", self._stream_buf, self._stream_model))
        self._stream_open = False
        self._stream_buf = ""
        self._stream_model = ""
        self._stick()

    def show_welcome(self) -> None:
        self._entries.clear()
        self._stream_open = False
        self._stream_buf = ""
        self._stream_pos = 0
        self._stream_model = ""
        self._paint_welcome()

    def snapshot(self) -> list[dict[str, str]]:
        """Serializable UI bubbles (flush any in-flight assistant stream first)."""
        self._flush_stream()
        return [{"kind": kind, "text": text, "meta": meta} for kind, text, meta in self._entries]

    def load_entries(self, entries: list[dict[str, str]] | None) -> None:
        self._stream_open = False
        self._stream_buf = ""
        self._stream_pos = 0
        self._stream_model = ""
        self._entries = []
        for item in entries or []:
            kind = str(item.get("kind") or "")
            text = str(item.get("text") or "")
            meta = str(item.get("meta") or "")
            if kind in {"user", "assistant", "tool", "error"} and text:
                self._entries.append((kind, text, meta))
        if not self._entries:
            self._paint_welcome()
            return
        self._redraw()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            anchor = self.anchorAt(event.position().toPoint())
            if anchor.startswith("bmahs-tool:"):
                try:
                    index = int(anchor.split(":", 1)[1])
                except ValueError:
                    index = -1
                if self._toggle_tool(index):
                    return
        super().mousePressEvent(event)

    def _toggle_tool(self, index: int) -> bool:
        if index < 0 or index >= len(self._entries):
            return False
        kind, text, meta = self._entries[index]
        if kind != "tool":
            return False
        _title, detail = self._tool_parts(text)
        if not detail:
            return False
        self._entries[index] = (kind, text, "0" if meta == "1" else "1")
        # Keep viewport: full redraw used to _stick() to the end and yank the eye away.
        bar = self.verticalScrollBar()
        keep = bar.value()
        self._redraw(stick=False)
        bar = self.verticalScrollBar()
        bar.setValue(min(keep, bar.maximum()))
        return True

    def _redraw(self, *, stick: bool = True) -> None:
        streaming = self._stream_buf
        stream_model = self._stream_model
        was_stream = self._stream_open
        entries = list(self._entries)
        self.clear()
        self._stream_open = False
        if not entries and not streaming:
            self._paint_welcome()
            return
        for index, (kind, text, meta) in enumerate(entries):
            if kind == "user":
                self._paint_user(text)
            elif kind == "tool":
                self._paint_tool(index, text, expanded=(meta == "1"))
            elif kind == "error":
                self._paint_error(text)
            elif kind == "assistant":
                self._paint_assistant(text, meta)
        if streaming:
            self.start_assistant()
            self._stream_buf = streaming
            self._stream_model = stream_model
            cursor = QTextCursor(self.document())
            cursor.setPosition(self._stream_pos)
            cursor.insertHtml(self._assistant_html(streaming, stream_model))
            self.setTextCursor(cursor)
            self._stream_open = was_stream
        if stick:
            self._stick()

    def _paint_welcome(self) -> None:
        c = self._colors()
        mono = "JetBrains Mono, SF Mono, Menlo, monospace"
        self.clear()
        self.append(
            f"<div style='font-family:{mono};margin:24px 8px;'>"
            f"<p style='margin:0;color:{c['muted']};font-size:11px;letter-spacing:2px;'>{tr('巴马斯 / 局域网', 'BMAHS / LAN')}</p>"
            f"<h2 style='margin:6px 0 12px 0;color:{c['title']};letter-spacing:1px;'>{tr(APP_NAME, 'BMAHS Agent')}</h2>"
            f"<p style='margin:0;color:{c['muted']};font-size:12px;line-height:1.6;'>"
            f"{tr('发现局域网上的设备，占用、释放，并调用工具。', 'Discover LAN devices, occupy and release them, and call tools.')}<br/>"
            f"{tr('左侧选中设备后右键可试操作；在下方输入即可对话或控制硬件。', 'Right-click a device to try an action. Type below to chat or control hardware.')}</p>"
            f"<p style='margin:16px 0 0 0;color:{c['tool']};font-size:11px;'>"
            f"&gt; {tr('就绪', 'ready')}</p></div>"
        )

    def refresh_welcome(self) -> None:
        if self._entries or self._stream_open:
            return
        self._paint_welcome()

    def _insert_html(self, html: str) -> None:
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertHtml(html)
        self.setTextCursor(cursor)

    def _user_html(self, text: str) -> str:
        c = self._colors()
        return (
            f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:10px 0 6px 0;">'
            f'<tr><td width="22%"></td><td width="78%" align="right" style="vertical-align:top;">'
            f'<p style="margin:0 6px 4px 0;color:{c["user_label"]};font-size:11px;'
            f'font-family:JetBrains Mono,SF Mono,Menlo,monospace;letter-spacing:1px;">{tr("你", "You")}</p>'
            f'<table cellspacing="0" cellpadding="10" align="right">'
            f'<tr><td bgcolor="{c["user_bg"]}" style="background-color:{c["user_bg"]};'
            f'color:{c["user_fg"]};border:1px solid {c["user_border"]};border-radius:2px;">{_esc(text)}</td></tr>'
            f"</table></td></tr></table>"
        )

    def _assistant_html(self, text: str, model: str = "") -> str:
        c = self._colors()
        body = _esc(text) if text else ""
        label = tr("智能体", "Agent")
        name = (model or "").strip()
        if name:
            label = f"{tr('智能体', 'Agent')} · {_esc(name)}"
        return (
            f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:10px 0 6px 0;">'
            f'<tr><td width="78%" style="vertical-align:top;">'
            f'<p style="margin:0 0 4px 6px;color:{c["assistant_label"]};font-size:11px;'
            f'font-family:JetBrains Mono,SF Mono,Menlo,monospace;letter-spacing:1px;">{label}</p>'
            f'<table cellspacing="0" cellpadding="10">'
            f'<tr><td bgcolor="{c["assistant_bg"]}" style="background-color:{c["assistant_bg"]};'
            f'color:{c["assistant_fg"]};border:1px solid {c["assistant_border"]};border-radius:2px;">{body}</td></tr>'
            f"</table></td><td width=\"22%\"></td></tr></table>"
        )

    def _paint_user(self, text: str) -> None:
        self._insert_html(self._user_html(text))

    @staticmethod
    def _tool_parts(text: str) -> tuple[str, str]:
        raw = (text or "").strip()
        if not raw:
            return "命令", ""
        lines = raw.splitlines()
        title = lines[0].strip() or "命令"
        if len(title) > 88:
            title = title[:85] + "…"
        detail = "\n".join(lines[1:]).strip()
        return title, detail

    def _paint_tool(self, index: int, text: str, *, expanded: bool) -> None:
        c = self._colors()
        title, detail = self._tool_parts(text)
        has_detail = bool(detail)
        mark = ("▼" if expanded else "▶") if has_detail else "·"
        hint = ""
        if has_detail:
            hint = (
                f'<span style="color:{c["muted"]};font-size:11px;"> · '
                f'{"收起" if expanded else "展开"}</span>'
            )
        if has_detail:
            header = (
                f'<a href="bmahs-tool:{index}" style="color:{c["tool"]};text-decoration:none;">'
                f"{mark} {_esc(title)}</a>{hint}"
            )
        else:
            header = f'<span style="color:{c["tool"]};">{mark} {_esc(title)}</span>'
        body = ""
        if expanded and has_detail:
            body = (
                f'<div style="margin:2px 0 0 14px;color:{c["tool"]};'
                f'font-family:JetBrains Mono,SF Mono,Menlo,monospace;font-size:12px;">{_esc(detail)}</div>'
            )
        self.append(
            f'<div style="margin:4px 0;border-left:2px solid {c["tool_border"]};'
            f'padding-left:8px;font-family:JetBrains Mono,SF Mono,Menlo,monospace;font-size:12px;">'
            f"{header}{body}</div>"
        )

    def _paint_error(self, text: str) -> None:
        c = self._colors()
        self.append(f'<p style="color:{c["error"]};">{_esc(text)}</p>')

    def _paint_assistant(self, text: str, model: str = "") -> None:
        self._insert_html(self._assistant_html(text, model))

    def _stick(self) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br>")
    )


def _fmt_duration_ms(value: object) -> str:
    try:
        ms = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if ms < 1000:
        return f"{ms} ms"
    return f"{ms / 1000:.1f} s"


def _format_llm_time(event: dict[str, Any]) -> str:
    """One chat-log line for a local/remote model round."""
    rnd = event.get("round")
    round_bit = f"第{rnd}轮" if isinstance(rnd, int) and rnd > 0 else ""
    if str(event.get("status") or "") == "start":
        return " · ".join(bit for bit in ("调用模型", round_bit) if bit)
    model = str(event.get("model") or event.get("label") or "模型").strip() or "模型"
    bits = [f"模型 {model}"]
    if round_bit:
        bits.append(round_bit)
    messages = event.get("messages")
    if isinstance(messages, int):
        bits.append(f"消息 {messages}")
    if event.get("ok") is False:
        bits.append("失败")
    ttft = _fmt_duration_ms(event.get("ttft_ms"))
    total = _fmt_duration_ms(event.get("total_ms"))
    if ttft:
        bits.append(f"首字 {ttft}")
    if total:
        bits.append(f"共 {total}")
    return " · ".join(bits)


def _format_todo_board(board: Any) -> str:
    """Human-readable task board for chat detail (collapsed by default)."""
    if not isinstance(board, dict):
        return ""
    goal = str(board.get("goal") or "").strip() or "（未写）"
    steps = board.get("steps")
    lines = [f"goal={goal}"]
    if not isinstance(steps, list) or not steps:
        lines.append("（无步骤）")
        return "\n".join(lines)
    for step in steps:
        if not isinstance(step, dict):
            continue
        status = str(step.get("status") or "pending")
        mark = {"done": "[x]", "blocked": "[!]", "running": "[~]"}.get(status, "[ ]")
        sid = str(step.get("id") or "").strip() or "?"
        title = str(step.get("title") or sid).strip() or sid
        note = str(step.get("note") or "").strip()
        extra = f" — {note}" if note else ""
        lines.append(f"{mark} {sid}: {title} ({status}){extra}")
    return "\n".join(lines)


class MirrorView(QWidget):
    tapped = Signal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self._pix: QPixmap | None = None
        self._hint = ""
        self._fw = 0
        self._fh = 0
        self._header_w = 0
        self._header_h = 0
        self.setMinimumSize(180, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip("单击发送 tap（设备声明了 tap 时）")

    def set_frame(self, jpeg: bytes, width: int, height: int) -> None:
        image = QImage.fromData(jpeg, "JPEG")
        if image.isNull():
            return
        # Tap space is the pixels on screen. Frame headers sometimes repeat a
        # stale ui.start size (e.g. 720×1440) while the JPEG is shorter; using
        # the header then stretches Y and clicks land too low.
        jpeg_w, jpeg_h = image.width(), image.height()
        if (
            width
            and height
            and (width, height) != (jpeg_w, jpeg_h)
            and (self._header_w, self._header_h) != (width, height)
        ):
            log.info(
                "ui frame size jpeg=%sx%s header=%sx%s; tap uses jpeg pixels",
                jpeg_w,
                jpeg_h,
                width,
                height,
            )
        self._header_w = width
        self._header_h = height
        self._fw = jpeg_w
        self._fh = jpeg_h
        pix = QPixmap.fromImage(image)
        pix.setDevicePixelRatio(1.0)
        self._pix = pix
        self._hint = ""
        self.update()

    def set_hint(self, text: str) -> None:
        self._hint = text
        self.update()

    def clear_frame(self) -> None:
        self._pix = None
        self._hint = ""
        self._fw = 0
        self._fh = 0
        self._header_w = 0
        self._header_h = 0
        self.update()

    def _dest_tuple(self) -> tuple[int, int, int, int]:
        if self._pix is None or self._pix.isNull() or self._fw <= 0 or self._fh <= 0:
            return 0, 0, 0, 0
        box = self.contentsRect()
        return fit_inside(self._fw, self._fh, box.x(), box.y(), box.width(), box.height())

    def _dest_rect(self) -> QRect:
        x, y, w, h = self._dest_tuple()
        return QRect(x, y, w, h)

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0f1217"))
        dest = self._dest_rect()
        if self._pix is not None and not dest.isEmpty():
            painter.drawPixmap(dest, self._pix)
        elif self._hint:
            painter.setPen(QColor("#9aa4b2"))
            painter.drawText(
                self.rect().adjusted(16, 16, -16, -16),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                self._hint,
            )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        dest = self._dest_tuple()
        pos = event.position()
        mapped = map_mirror_tap(pos.x(), pos.y(), dest, self._fw, self._fh)
        if mapped is None:
            return
        log.info("mirror tap jpeg=%sx%s -> %s,%s", self._fw, self._fh, mapped[0], mapped[1])
        self.tapped.emit(mapped[0], mapped[1])


class Composer(QPlainTextEdit):
    """Chat input with Enter-to-send and ↑/↓ input history (like a shell)."""

    _HISTORY_LIMIT = 100

    def __init__(self, on_send) -> None:  # type: ignore[no-untyped-def]
        super().__init__()
        self._on_send = on_send
        self._history: list[str] = []
        self._hist_idx: int = -1
        self._draft: str = ""
        self.setPlaceholderText("随便问，或点「语音」说话。Enter 发送；↑↓ 翻历史。")
        self.setFixedHeight(88)

    def remember(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if not self._history or self._history[-1] != text:
            self._history.append(text)
            if len(self._history) > self._HISTORY_LIMIT:
                self._history = self._history[-self._HISTORY_LIMIT :]
        self._hist_idx = -1
        self._draft = ""

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._on_send()
            return
        if event.key() == Qt.Key.Key_Up and self._on_first_line():
            if self._history_step(-1):
                return
        if event.key() == Qt.Key.Key_Down and self._on_last_line():
            if self._history_step(1):
                return
        super().keyPressEvent(event)

    def _on_first_line(self) -> bool:
        return self.textCursor().blockNumber() == 0

    def _on_last_line(self) -> bool:
        return self.textCursor().blockNumber() == self.document().blockCount() - 1

    def _history_step(self, delta: int) -> bool:
        if not self._history:
            return False
        if self._hist_idx < 0:
            if delta > 0:
                return False
            self._draft = self.toPlainText()
            self._hist_idx = len(self._history) - 1
        else:
            nxt = self._hist_idx + delta
            if nxt < 0:
                return True
            if nxt >= len(self._history):
                self._hist_idx = -1
                self._set_text(self._draft)
                return True
            self._hist_idx = nxt
        self._set_text(self._history[self._hist_idx])
        return True

    def _set_text(self, text: str) -> None:
        self.setPlainText(text)
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.setTextCursor(cursor)


class MirrorFloatWindow(QMainWindow):
    """Detached mirror host; closing it re-docks the pane into the main window."""

    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("设备画面")
        self.setWindowIcon(make_icon())
        self.resize(420, 780)
        self.setMinimumSize(280, 360)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.closed.emit()
        event.ignore()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.bridge = AsyncBridge()
        self._busy = False
        self._recorder = Recorder()
        self._voice_busy = False
        self._voice_auto_send = False
        self._pending_ops_device: str | None = None
        self._pending_ops_pos: QPoint | None = None
        self._mirror_device: str | None = None
        self._mirror_shown = False
        self._placing_mirror = False
        self._float_mirror: MirrorFloatWindow | None = None
        placement = normalize_mirror_placement(self.bridge.session.settings.app.mirror_placement)
        self._mirror_placement = placement
        self._mirror_dock_placement = placement if placement != "float" else "right"
        self._sidebar_visible = bool(self.bridge.session.settings.app.sidebar_visible)
        self._toggling_sidebar = False
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_icon())
        self.resize(1280, 760)
        self._build()
        self._set_theme(self.bridge.session.settings.app.theme, persist=False)
        self.bridge.devices_changed.connect(self._render_devices, Qt.ConnectionType.QueuedConnection)
        self.bridge.chat_event.connect(self._on_chat_event, Qt.ConnectionType.QueuedConnection)
        self.bridge.chat_done.connect(self._on_chat_done, Qt.ConnectionType.QueuedConnection)
        self.bridge.status.connect(self._on_status, Qt.ConnectionType.QueuedConnection)
        self.bridge.confirm_needed.connect(self._on_confirm, Qt.ConnectionType.QueuedConnection)
        self.bridge.ops_ready.connect(self._on_ops_ready, Qt.ConnectionType.QueuedConnection)
        self.bridge.op_tested.connect(self._on_op_tested, Qt.ConnectionType.QueuedConnection)
        self.bridge.mirror_frame.connect(self._on_mirror_frame, Qt.ConnectionType.QueuedConnection)
        self.bridge.mirror_status.connect(self._on_mirror_status, Qt.ConnectionType.QueuedConnection)
        self.bridge.settings_applied.connect(self._on_settings_applied, Qt.ConnectionType.QueuedConnection)
        self.bridge.voice_text.connect(self._on_voice_text, Qt.ConnectionType.QueuedConnection)
        self.bridge.voice_error.connect(self._on_voice_error, Qt.ConnectionType.QueuedConnection)
        self.bridge.voice_ready.connect(self._on_voice_ready, Qt.ConnectionType.QueuedConnection)
        self.bridge.conversations_changed.connect(
            self._refresh_conversations, Qt.ConnectionType.QueuedConnection
        )
        self._voice_timer = QTimer(self)
        self._voice_timer.setSingleShot(True)
        self._voice_timer.timeout.connect(self._stop_voice)
        self._refreshing_folders = False
        self._refreshing_convs = False

    def start_bridge(self) -> None:
        log.info("ui ready, starting async bridge")
        self.bridge.start()
        self._refresh_model_label()
        self._restore_conversation()
        self._refresh_conversations()

    def _build(self) -> None:
        scan = QAction(self)
        self.scan_act = scan
        scan.setShortcut(QKeySequence("Ctrl+R"))
        scan.triggered.connect(self._scan)
        new_chat = QAction(self)
        self.new_chat_act = new_chat
        new_chat.setShortcut(QKeySequence.StandardKey.New)
        new_chat.triggered.connect(self._reset_chat)
        settings = QAction(self)
        self.settings_act = settings
        settings.setMenuRole(QAction.MenuRole.PreferencesRole)
        settings.setShortcut(QKeySequence.StandardKey.Preferences)
        settings.triggered.connect(self._open_settings)
        quit_act = QAction(self)
        self.quit_act = quit_act
        quit_act.setMenuRole(QAction.MenuRole.QuitRole)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        menu = self.menuBar()
        self.app_menu = menu.addMenu(APP_MENU_NAME)
        self.app_menu.addAction(settings)
        self.app_menu.addSeparator()
        self.app_menu.addAction(quit_act)
        self.conv_menu = menu.addMenu("")
        self.conv_menu.addAction(new_chat)
        self.conv_menu.addAction(scan)
        voice_act = QAction(self)
        self.voice_act = voice_act
        voice_act.setShortcut(QKeySequence("Ctrl+Shift+Space"))
        voice_act.triggered.connect(lambda: self._toggle_voice())
        self.conv_menu.addAction(voice_act)
        self.view_menu = menu.addMenu("")
        self.simple_act = QAction(self)
        self.simple_act.setCheckable(True)
        self.simple_act.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.simple_act.triggered.connect(self._on_simple_menu)
        self.view_menu.addAction(self.simple_act)
        self.view_menu.addSeparator()
        self.sidebar_act = QAction(self)
        self.sidebar_act.setCheckable(True)
        self.sidebar_act.setChecked(self._sidebar_visible)
        self.sidebar_act.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.sidebar_act.triggered.connect(self._on_sidebar_menu)
        self.view_menu.addAction(self.sidebar_act)
        self.view_menu.addSeparator()
        self.place_menu = self.view_menu.addMenu("")
        self._mirror_place_actions: dict[str, QAction] = {}
        for key in MIRROR_PLACEMENTS:
            act = QAction(mirror_place_label(key), self)
            act.setCheckable(True)
            act.setChecked(key == self._mirror_placement)
            act.triggered.connect(
                lambda _=False, place=key: self._set_mirror_placement(place, persist=True)
            )
            self.place_menu.addAction(act)
            self._mirror_place_actions[key] = act
        split = QSplitter(Qt.Orientation.Horizontal)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setMinimumWidth(280)
        side_l = QVBoxLayout(side)

        conv_head = QLabel("// SESSIONS")
        self.conv_head = conv_head
        conv_head.setObjectName("brand")
        conv_top = QHBoxLayout()
        conv_top.addWidget(conv_head)
        conv_top.addStretch()
        self.folder_combo = QComboBox()
        self.folder_combo.currentIndexChanged.connect(self._on_folder_filter_changed)
        self.folder_add_btn = QPushButton("+ DIR")
        self.folder_add_btn.clicked.connect(self._create_folder)
        conv_top.addWidget(self.folder_combo, 1)
        conv_top.addWidget(self.folder_add_btn)
        self.conv_list = QListWidget()
        self.conv_list.setMaximumHeight(180)
        self.conv_list.setIconSize(QSize(18, 18))
        self.conv_list.setToolTip("单击切换对话；右键可重命名、移动或删除")
        self.conv_list.itemClicked.connect(self._conversation_clicked)
        self.conv_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.conv_list.customContextMenuRequested.connect(self._conversation_context_menu)
        conv_hint = QLabel()
        self.conv_hint = conv_hint
        conv_hint.setObjectName("muted")
        conv_hint.setWordWrap(True)
        side_l.addLayout(conv_top)
        side_l.addWidget(conv_hint)
        side_l.addWidget(self.conv_list)

        head = QLabel("// DEVICES")
        self.devices_head = head
        head.setObjectName("brand")
        self.count_label = QLabel("0")
        self.count_label.setObjectName("muted")
        top = QHBoxLayout()
        top.addWidget(head)
        top.addStretch()
        top.addWidget(self.count_label)
        self.scan_btn = QPushButton("SCAN")
        self.scan_btn.clicked.connect(self._scan)
        top.addWidget(self.scan_btn)
        self.sidebar_hide_btn = QPushButton("HIDE")
        self.sidebar_hide_btn.clicked.connect(lambda: self._set_sidebar_visible(False, persist=True))
        top.addWidget(self.sidebar_hide_btn)
        self.device_list = QListWidget()
        self.device_list.itemClicked.connect(self._device_clicked)
        self.device_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.device_list.customContextMenuRequested.connect(self._device_context_menu)
        self._revealed_device_id: str | None = None
        self._speaker_volume_origin: dict[str, int] = {}
        self._speaker_volume_level: dict[str, int] = {}
        self._speaker_volume_sent: dict[str, int] = {}
        self._speaker_volume_at = 0.0
        self._device_swipe = DeviceListSwipeFilter(
            self.device_list,
            self._reveal_device_delete,
            on_volume=self._on_speaker_volume,
        )
        side_l.addLayout(top)
        side_l.addWidget(self.device_list, 1)

        chat_col = QWidget()
        chat_l = QVBoxLayout(chat_col)
        chat_l.setContentsMargins(12, 8, 12, 12)
        self.chat = ChatView()
        self.chat.show_welcome()
        self.composer = Composer(self._send)
        send = QPushButton("SEND ▶")
        send.setObjectName("primary")
        send.clicked.connect(self._on_send_or_stop)
        self.send_btn = send
        self.voice_btn = QPushButton("MIC")
        self.voice_btn.clicked.connect(lambda: self._toggle_voice())
        self.simple_btn = QPushButton()
        self.simple_btn.clicked.connect(lambda: self._set_ui_mode("simple", persist=True))
        row = QHBoxLayout()
        row.addStretch()
        reset_btn = QPushButton()
        self.reset_btn = reset_btn
        reset_btn.clicked.connect(self._reset_chat)
        row.addWidget(reset_btn)
        row.addWidget(self.simple_btn)
        row.addWidget(self.voice_btn)
        row.addWidget(send)
        chat_l.addWidget(self.chat, 1)
        chat_l.addWidget(self.composer)
        chat_l.addLayout(row)

        self.simple_pane = SimpleModePane()
        self.simple_pane.switch_to_full.connect(lambda: self._set_ui_mode("full", persist=True))
        self.simple_pane.open_settings.connect(self._open_settings)
        self.simple_pane.toggle_log.connect(self._toggle_simple_log)
        self.simple_pane.new_chat.connect(self._reset_chat)
        self.simple_pane.ptt_click.connect(self._simple_ptt_click)
        self.simple_pane.ptt_down.connect(self._simple_ptt_down)
        self.simple_pane.ptt_up.connect(self._simple_ptt_up)

        mode_stack = QStackedWidget()
        mode_stack.addWidget(chat_col)
        mode_stack.addWidget(self.simple_pane)

        mirror = QFrame()
        mirror.setObjectName("sidebar")
        mirror.setMinimumWidth(0)
        mirror_l = QVBoxLayout(mirror)
        mirror_head = QHBoxLayout()
        self.mirror_title = QLabel("// MIRROR")
        self.mirror_title.setObjectName("brand")
        self.mirror_place = QComboBox()
        for key in MIRROR_PLACEMENTS:
            self.mirror_place.addItem(mirror_place_label(key), key)
        place_idx = self.mirror_place.findData(self._mirror_placement)
        self.mirror_place.setCurrentIndex(max(0, place_idx))
        self.mirror_place.setToolTip("")
        self.mirror_place.currentIndexChanged.connect(self._on_mirror_place_combo)
        self.mirror_stop = QPushButton("STOP")
        self.mirror_stop.clicked.connect(self._stop_mirror)
        mirror_head.addWidget(self.mirror_title, 1)
        mirror_head.addWidget(self.mirror_place)
        mirror_head.addWidget(self.mirror_stop)
        self.mirror_view = MirrorView()
        self.mirror_view.tapped.connect(self._on_mirror_tap)
        mirror_hint = QLabel()
        self.mirror_hint = mirror_hint
        mirror_hint.setObjectName("muted")
        mirror_hint.setWordWrap(True)
        mirror_l.addLayout(mirror_head)
        mirror_l.addWidget(self.mirror_view, 1)
        mirror_l.addWidget(mirror_hint)
        self.mirror_pane = mirror
        self.side_pane = side
        self.chat_col = mode_stack
        self.mode_stack = mode_stack
        self.full_page = chat_col
        self.split = split
        self.setCentralWidget(split)
        self._apply_mirror_layout(show=False)
        self._apply_sidebar_visibility()
        self._set_ui_mode(self.bridge.session.settings.app.ui_mode, persist=False)

        status = QStatusBar()
        self.proto_status = QLabel("proto bmahs/1.2")
        self.model_status = QLabel("model: —")
        status.addWidget(self.proto_status)
        status.addPermanentWidget(self.model_status)
        self.setStatusBar(status)
        self._refresh_model_label()
        self.simple_pane.set_theme(self.bridge.session.settings.app.theme)
        self.simple_pane.set_status(self.proto_status.text())
        self._apply_ui_language()

    def _apply_ui_language(self) -> None:
        """Refresh chrome that was built once. Dialogs pick up tr() when opened."""
        self.setWindowTitle(tr(APP_NAME, "BMAHS Agent"))
        self.scan_act.setText(tr("扫描设备", "Scan devices"))
        self.new_chat_act.setText(tr("新对话", "New chat"))
        self.settings_act.setText(tr("首选项…", "Preferences…"))
        self.quit_act.setText(tr("退出", "Quit"))
        self.app_menu.setTitle(tr("巴马斯智能体", "BMAHS Agent"))
        self.conv_menu.setTitle(tr("对话", "Chat"))
        self.voice_act.setText(tr("语音输入", "Voice input"))
        self.view_menu.setTitle(tr("视图", "View"))
        self.simple_act.setText(tr("简洁模式", "Simple mode"))
        self.sidebar_act.setText(tr("设备", "Devices"))
        self.place_menu.setTitle(tr("镜像位置", "Mirror position"))
        for key, act in self._mirror_place_actions.items():
            act.setText(mirror_place_label(key))
        self.folder_combo.setToolTip(tr("按文件夹筛选对话", "Filter chats by folder"))
        self.folder_add_btn.setText(tr("+ 分类", "+ Folder"))
        self.folder_add_btn.setToolTip(tr("新建分类文件夹", "New folder"))
        self.conv_head.setText(tr("// 会话", "// Sessions"))
        self.devices_head.setText(tr("// 设备", "// Devices"))
        if self.scan_btn.text() not in ("扫描中…", "Scanning…"):
            self.scan_btn.setText(tr("扫描", "Scan"))
        self.sidebar_hide_btn.setText(tr("隐藏", "Hide"))
        self.sidebar_hide_btn.setToolTip(tr("隐藏设备列表", "Hide the device list"))
        self.conv_list.setToolTip(tr("单击切换对话；右键可重命名、移动或删除", "Click to switch. Right-click to rename, move, or delete."))
        self.conv_hint.setText(tr("会话与模型记忆保存在本机，可用文件夹分类", "Chats stay on this machine. Group them in folders."))
        self.composer.setPlaceholderText(
            tr(
                "随便问，或点「语音」说话。回车发送；↑↓ 翻看刚才输入过的内容。",
                "Ask anything, or use the mic. Enter sends; ↑↓ walks history.",
            )
        )
        self.voice_btn.setText(tr("语音", "Mic"))
        self.voice_btn.setToolTip(tr("语音输入（⌃⇧空格）", "Voice input (⌃⇧Space)"))
        self.simple_btn.setText(tr("简洁", "Simple"))
        self.simple_btn.setToolTip(tr("切换到简洁对讲模式", "Switch to walkie-talkie mode"))
        self.reset_btn.setText(tr("新对话", "New chat"))
        self.reset_btn.setToolTip(tr("清除当前对话，开始新对话", "Clear this chat and start a new one"))
        self.mirror_place.blockSignals(True)
        for i in range(self.mirror_place.count()):
            key = str(self.mirror_place.itemData(i) or "")
            self.mirror_place.setItemText(i, mirror_place_label(key))
        self.mirror_place.blockSignals(False)
        self.mirror_title.setText(tr("// 镜像", "// Mirror"))
        self.mirror_stop.setText(tr("停止", "Stop"))
        self.mirror_place.setToolTip(tr("镜像位置：左侧、中间、右侧或悬浮", "Mirror placement: left, middle, right, or floating"))
        self.mirror_hint.setText(tr("画面流 · 单击即可点按", "Picture stream · click to tap"))
        if not self._busy:
            self.send_btn.setText(tr("发送 ▶", "Send ▶"))
            self.send_btn.setToolTip("")
        else:
            self.send_btn.setText(tr("停止", "Stop"))
            self.send_btn.setToolTip(tr("停止当前对话", "Stop this reply"))
        if self.chat._entries or self.chat._stream_open:
            self.chat._redraw(stick=False)
        else:
            self.chat.refresh_welcome()
        self.simple_pane.retranslate()
        proto = self.proto_status.text()
        if proto.startswith("proto ") or proto.startswith("protocol "):
            self.proto_status.setText(tr("协议 bmahs/1.2", "protocol bmahs/1.2"))
        self._refresh_model_label()
        self.simple_pane.set_status(self.proto_status.text())

    def _on_sidebar_menu(self, checked: bool = False) -> None:
        if self._toggling_sidebar:
            return
        # Prefer the sender's checked state when available.
        sender = self.sender()
        if isinstance(sender, QAction) and sender.isCheckable():
            checked = sender.isChecked()
        self._set_sidebar_visible(bool(checked), persist=True)

    def _sync_sidebar_ui(self) -> None:
        self._toggling_sidebar = True
        try:
            self.sidebar_act.setChecked(self._sidebar_visible)
            self.sidebar_hide_btn.setEnabled(self._sidebar_visible)
        finally:
            self._toggling_sidebar = False

    def _set_sidebar_visible(self, visible: bool, *, persist: bool = False) -> None:
        visible = bool(visible)
        if visible == self._sidebar_visible:
            self._sync_sidebar_ui()
            self._apply_sidebar_visibility()
            return
        self._sidebar_visible = visible
        self._sync_sidebar_ui()
        self._apply_sidebar_visibility()
        if persist:
            settings = self.bridge.session.settings
            if settings.app.sidebar_visible != visible:
                settings.app.sidebar_visible = visible
                settings.save()
        log.info("sidebar visible=%s", visible)

    def _with_sidebar_sizes(
        self, order: tuple[QWidget, ...], sizes: list[int]
    ) -> list[int]:
        if self._sidebar_visible:
            return list(sizes)
        out = list(sizes)
        side_idx = next((i for i, w in enumerate(order) if w is self.side_pane), -1)
        chat_idx = next((i for i, w in enumerate(order) if w is self.chat_col), -1)
        if side_idx < 0:
            return out
        freed = out[side_idx]
        out[side_idx] = 0
        if chat_idx >= 0:
            out[chat_idx] += freed
        return out

    def _apply_sidebar_visibility(self) -> None:
        show_mirror = self._mirror_shown or bool(self._mirror_device)
        self._apply_mirror_layout(show=show_mirror)

    def _set_theme(self, theme: str, persist: bool = True) -> None:
        name = normalize(theme)
        apply_to_app(name)
        self.chat.set_theme(name)
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_theme(name)
        settings = self.bridge.session.settings
        if settings.app.theme != name:
            settings.app.theme = name
        if persist:
            settings.save()

    def _is_simple_mode(self) -> bool:
        return self.bridge.session.settings.app.ui_mode != "full"

    def _on_simple_menu(self, checked: bool = False) -> None:
        self._set_ui_mode("simple" if checked else "full", persist=True)

    def _set_ui_mode(self, mode: str, *, persist: bool = False) -> None:
        normalized = "full" if mode == "full" else "simple"
        settings = self.bridge.session.settings
        if settings.app.ui_mode != normalized:
            settings.app.ui_mode = normalized
            if persist:
                settings.save()
        elif persist:
            # still save other toggles if needed later
            pass
        if hasattr(self, "mode_stack"):
            self.mode_stack.setCurrentIndex(0 if normalized == "full" else 1)
        if hasattr(self, "simple_act"):
            self.simple_act.setChecked(normalized != "full")
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_hold_mode(settings.app.simple_mic == "hold")
            self.simple_pane.set_log_visible(bool(settings.app.simple_log_visible))
            self.simple_pane.set_busy(self._busy)
            self.simple_pane.set_recording(self._recorder.recording)
        log.info("ui mode=%s", normalized)

    def _toggle_simple_log(self) -> None:
        settings = self.bridge.session.settings
        settings.app.simple_log_visible = not bool(settings.app.simple_log_visible)
        settings.save()
        self.simple_pane.set_log_visible(settings.app.simple_log_visible)

    def _simple_ptt_click(self) -> None:
        if self._busy:
            self._stop_chat()
            return
        self._toggle_voice(auto_send=True)

    def _simple_ptt_down(self) -> None:
        if self._busy:
            self._stop_chat()
            return
        if self._recorder.recording or self._voice_busy:
            return
        self._start_voice(auto_send=True)

    def _simple_ptt_up(self) -> None:
        if self._recorder.recording:
            self._stop_voice()

    def _on_mirror_place_combo(self) -> None:
        if self._placing_mirror:
            return
        data = self.mirror_place.currentData()
        self._set_mirror_placement(str(data or "right"), persist=True)

    def _sync_mirror_place_ui(self) -> None:
        self._placing_mirror = True
        try:
            idx = self.mirror_place.findData(self._mirror_placement)
            if idx >= 0:
                self.mirror_place.setCurrentIndex(idx)
            for key, act in self._mirror_place_actions.items():
                act.setChecked(key == self._mirror_placement)
        finally:
            self._placing_mirror = False

    def _set_mirror_placement(self, placement: str, *, persist: bool = False) -> None:
        placement = normalize_mirror_placement(placement)
        show = self._mirror_shown or bool(self._mirror_device)
        self._mirror_placement = placement
        if placement != "float":
            self._mirror_dock_placement = placement
        self._sync_mirror_place_ui()
        self._apply_mirror_layout(show=show)
        if persist:
            settings = self.bridge.session.settings
            if settings.app.mirror_placement != placement:
                settings.app.mirror_placement = placement
                settings.save()
        log.info("mirror placement=%s show=%s", placement, show)

    def _ensure_float_mirror(self) -> MirrorFloatWindow:
        if self._float_mirror is None:
            win = MirrorFloatWindow(self)
            win.closed.connect(self._on_float_mirror_closed)
            self._float_mirror = win
        return self._float_mirror

    def _on_float_mirror_closed(self) -> None:
        if self._mirror_placement != "float":
            return
        dock = self._mirror_dock_placement or "right"
        self._set_mirror_placement(dock, persist=True)

    def _detach_splitter_widgets(self) -> None:
        while self.split.count():
            widget = self.split.widget(0)
            widget.setParent(None)

    def _apply_mirror_layout(self, *, show: bool) -> None:
        self.mirror_pane.setParent(None)
        if self._float_mirror is not None:
            # Avoid destroying the pane when float still holds it as central widget.
            if self._float_mirror.centralWidget() is self.mirror_pane:
                self._float_mirror.takeCentralWidget()
            self._float_mirror.hide()
        self._detach_splitter_widgets()

        place = self._mirror_placement
        if place == "float":
            order = (self.side_pane, self.chat_col)
            self.split.addWidget(self.side_pane)
            self.split.addWidget(self.chat_col)
            self.split.setStretchFactor(0, 0)
            self.split.setStretchFactor(1, 1)
            sizes = self._with_sidebar_sizes(order, [320, 960])
            self.split.setSizes(sizes)
            float_win = self._ensure_float_mirror()
            float_win.setCentralWidget(self.mirror_pane)
            if show:
                self.mirror_pane.show()
                float_win.show()
                float_win.raise_()
                float_win.activateWindow()
            else:
                self.mirror_pane.hide()
                float_win.hide()
            self._mirror_shown = show
            self._finish_sidebar_in_splitter()
            return

        if place == "left":
            order = (self.mirror_pane, self.side_pane, self.chat_col)
            stretches = (0, 0, 1)
            sizes_show = [380, 280, 620]
            sizes_hide = [0, 320, 780]
        elif place == "middle":
            order = (self.side_pane, self.mirror_pane, self.chat_col)
            stretches = (0, 0, 1)
            sizes_show = [280, 380, 620]
            sizes_hide = [320, 0, 780]
        else:
            order = (self.side_pane, self.chat_col, self.mirror_pane)
            stretches = (0, 1, 0)
            sizes_show = [280, 620, 380]
            sizes_hide = [320, 780, 0]

        for index, widget in enumerate(order):
            self.split.addWidget(widget)
            self.split.setStretchFactor(index, stretches[index])
        if show:
            self.mirror_pane.show()
            sizes = self._with_sidebar_sizes(order, sizes_show)
        else:
            self.mirror_pane.hide()
            sizes = self._with_sidebar_sizes(order, sizes_hide)
        self.split.setSizes(sizes)
        self._mirror_shown = show
        self._finish_sidebar_in_splitter()

    def _finish_sidebar_in_splitter(self) -> None:
        if self._sidebar_visible:
            self.side_pane.setMinimumWidth(280)
            self.side_pane.show()
        else:
            self.side_pane.setMinimumWidth(0)
            self.side_pane.hide()
        self._sync_sidebar_ui()

    def _show_mirror_pane(self) -> None:
        if self._mirror_shown:
            if self._mirror_placement == "float" and self._float_mirror is not None:
                self.mirror_pane.show()
                self._float_mirror.show()
            elif not self.mirror_pane.isVisible():
                self.mirror_pane.show()
            return
        self._apply_mirror_layout(show=True)

    def _hide_mirror_pane(self) -> None:
        self._apply_mirror_layout(show=False)

    def _scan(self) -> None:
        log.info("ui scan")
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText(tr("扫描中…", "Scanning…"))
        self.bridge.scan()

    def _on_status(self, text: str) -> None:
        self.proto_status.setText(text)
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_status(text)
        if text.startswith("扫描完成") or text.startswith("扫描失败"):
            self.scan_btn.setEnabled(True)
            self.scan_btn.setText(tr("扫描", "Scan"))
            rows = [dict(d) for d in self.bridge.session.catalog.public_list()]
            self._render_devices(rows)
            self.proto_status.setText(text)
            if hasattr(self, "simple_pane"):
                self.simple_pane.set_status(text)
        if text.startswith("读取操作失败"):
            self._pending_ops_device = None
            self._pending_ops_pos = None
            QMessageBox.warning(self, "测试操作", text)

    def _refresh_model_label(self, model: str | None = None) -> None:
        name = model if model is not None else self.bridge.session.settings.model_label()
        name = (name or "").strip()
        self.model_status.setText(tr(f"模型 {name}", f"Model {name}") if name else tr("未配置模型", "No model"))

    def _on_settings_applied(self, model: str) -> None:
        self._refresh_model_label(model)
        placement = normalize_mirror_placement(self.bridge.session.settings.app.mirror_placement)
        if placement != self._mirror_placement:
            self._set_mirror_placement(placement, persist=False)
        visible = bool(self.bridge.session.settings.app.sidebar_visible)
        if visible != self._sidebar_visible:
            self._set_sidebar_visible(visible, persist=False)

    def _render_devices(self, devices: object) -> None:
        selected_id = None
        current = self.device_list.currentItem()
        if current is not None:
            data = current.data(Qt.ItemDataRole.UserRole) or {}
            if isinstance(data, dict):
                selected_id = data.get("key") or data.get("id")
        if isinstance(devices, dict):
            rows = [devices]
        elif isinstance(devices, (list, tuple)):
            rows = [d for d in devices if isinstance(d, dict)]
        else:
            rows = []
        self.count_label.setText(str(len(rows)))
        if self._same_device_rows(rows):
            for i, d in enumerate(rows):
                item = self.device_list.item(i)
                widget = self.device_list.itemWidget(item) if item is not None else None
                if item is not None:
                    item.setData(Qt.ItemDataRole.UserRole, d)
                if isinstance(widget, DeviceRowWidget):
                    widget.refresh(d)
            if self.scan_btn.isEnabled():
                self.proto_status.setText(f"协议 bmahs/1.2 · {len(rows)} 台设备")
            return
        self.device_list.clear()
        self.count_label.setText(str(len(rows)))
        visible_ids = {str(d.get("key") or d.get("id") or "") for d in rows}
        if self._revealed_device_id not in visible_ids:
            self._revealed_device_id = None
        for d in rows:
            title = d.get("name") or d.get("id")
            device_key = str(d.get("key") or d.get("id") or "")
            flags = []
            if device_key == self._mirror_device:
                flags.append("镜像中")
            elif d.get("has_ui"):
                flags.append("可镜像")
            row_data = dict(d)
            if flags:
                row_data = {**d, "name": f"{title}  ·  {' '.join(flags)}"}
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, d)
            speaker = speaker_transport(d) is not None
            item.setSizeHint(QSize(0, 108 if speaker else 72))
            self.device_list.addItem(item)
            row = DeviceRowWidget(row_data, self.device_list)
            row.delete_clicked.connect(self._forget_device)
            row.activated.connect(self._device_activated)
            row.set_revealed(device_key == self._revealed_device_id)
            if speaker:
                row.set_volume_percent(self._speaker_volume_level.get(device_key, 50))
                row.volume_changed.connect(self._on_speaker_slider)
            self.device_list.setItemWidget(item, row)
            if selected_id and device_key == selected_id:
                self.device_list.setCurrentItem(item)
        if self.scan_btn.isEnabled():
            self.proto_status.setText(f"协议 bmahs/1.2 · {len(rows)} 台设备")
        log.info("ui devices=%s", len(rows))

    def _same_device_rows(self, rows: list[dict[str, Any]]) -> bool:
        if self.device_list.count() != len(rows):
            return False
        for i, data in enumerate(rows):
            item = self.device_list.item(i)
            widget = self.device_list.itemWidget(item) if item is not None else None
            if not isinstance(widget, DeviceRowWidget):
                return False
            if widget.device_id != str(data.get("key") or data.get("id") or ""):
                return False
            want_slider = speaker_transport(data) is not None or widget.volume_slider is not None
            if want_slider and widget.volume_slider is None:
                return False
        return True

    def _reveal_device_delete(self, device_id: str, reveal: bool) -> None:
        device_id = str(device_id or "").strip()
        self._revealed_device_id = device_id if reveal else None
        for i in range(self.device_list.count()):
            item = self.device_list.item(i)
            if item is None:
                continue
            widget = self.device_list.itemWidget(item)
            if isinstance(widget, DeviceRowWidget):
                widget.set_revealed(widget.device_id == self._revealed_device_id)

    def _on_speaker_volume(self, device_id: str, dx: int, final: bool) -> None:
        if device_id not in self._speaker_volume_origin:
            self._speaker_volume_origin[device_id] = self._speaker_volume_level.get(device_id, 50)
        origin = self._speaker_volume_origin[device_id]
        level = max(0, min(100, origin + int(dx / 8)))
        self._set_volume_percent(device_id, level)
        if final:
            self._speaker_volume_origin.pop(device_id, None)
            if abs(dx) < 8:
                return
            self._speaker_volume_level[device_id] = level
            self._send_speaker_volume(device_id, level, release=True)
            return
        if abs(dx) < 8 or self._speaker_volume_sent.get(device_id) == level:
            return
        now = time.monotonic()
        if now - self._speaker_volume_at < 0.16:
            return
        self._speaker_volume_at = now
        self._speaker_volume_sent[device_id] = level
        self._speaker_volume_level[device_id] = level
        self._send_speaker_volume(device_id, level, release=False)

    def _set_volume_percent(self, device_id: str, percent: int) -> None:
        for i in range(self.device_list.count()):
            item = self.device_list.item(i)
            if item is None:
                continue
            widget = self.device_list.itemWidget(item)
            if isinstance(widget, DeviceRowWidget) and widget.device_id == device_id:
                widget.set_volume_percent(percent)
                return

    def _on_speaker_slider(self, device_id: str, percent: int, release: bool) -> None:
        level = max(0, min(100, int(percent)))
        self._speaker_volume_level[device_id] = level
        if not release and self._speaker_volume_sent.get(device_id) == level:
            return
        now = time.monotonic()
        if not release and now - self._speaker_volume_at < 0.16:
            return
        self._speaker_volume_at = now
        self._speaker_volume_sent[device_id] = level
        self._send_speaker_volume(device_id, level, release=release)

    def _send_speaker_volume(self, device_id: str, percent: int, *, release: bool) -> None:
        self.bridge.adjust_speaker_volume(device_id, percent, release=release)

    def _device_activated(self, device_id: str) -> None:
        if self._revealed_device_id and self._revealed_device_id != device_id:
            self._reveal_device_delete(self._revealed_device_id, False)
        device = self.bridge.session.catalog.get(device_id)
        name = device.display_name if device else device_id
        self.composer.setPlainText(f"请描述设备 {device_id}（{name}）能做什么，并告诉我当前状态。")
        self.composer.setFocus()

    def _device_clicked(self, item: QListWidgetItem) -> None:
        d = item.data(Qt.ItemDataRole.UserRole) or {}
        device_id = str(d.get("key") or d.get("id") or "")
        if device_id:
            self._device_activated(device_id)

    def _forget_device(self, device_id: str) -> None:
        device_id = str(device_id or "").strip()
        if not device_id:
            return
        device = self.bridge.session.catalog.get(device_id)
        title = (device.display_name if device else None) or device_id
        reply = QMessageBox.question(
            self,
            "删除设备",
            f"从智能体中删除「{title}」？\n只从当前列表和本机记忆里去掉。设备重新上线后会再次出现。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        log.info("ui forget device %s", device_id)
        if self._pending_ops_device == device_id:
            self._pending_ops_device = None
            self._pending_ops_pos = None
        self._revealed_device_id = None
        self.bridge.forget_device(device_id)

    def _device_context_menu(self, pos: QPoint) -> None:
        item = self.device_list.itemAt(pos)
        if item is None:
            return
        d = item.data(Qt.ItemDataRole.UserRole) or {}
        device_id = str(d.get("key") or d.get("id") or "")
        if not device_id:
            return
        self.device_list.setCurrentItem(item)
        global_pos = self.device_list.mapToGlobal(pos)
        device = self.bridge.session.catalog.get(device_id)
        if device is not None and (device.ops or device.has_ui):
            self._popup_ops_menu(
                device_id,
                [op.to_public_dict() for op in device.ops],
                global_pos,
            )
            return
        menu = QMenu(self)
        forget = menu.addAction(tr("删除设备（清除本地信息）", "Remove device"))
        forget.triggered.connect(lambda: self._forget_device(device_id))
        menu.addSeparator()
        load = menu.addAction("读取操作清单…")
        load.triggered.connect(lambda: self._fetch_ops_menu(device_id, global_pos))
        menu.exec(global_pos)

    def _fetch_ops_menu(self, device_id: str, global_pos: QPoint) -> None:
        self._pending_ops_device = device_id
        self._pending_ops_pos = global_pos
        self.proto_status.setText(f"正在读取 {device_id} 的操作清单…")
        self.bridge.load_ops(device_id)

    def _on_ops_ready(self, device_id: str, ops: object) -> None:
        if device_id != self._pending_ops_device:
            return
        pos = self._pending_ops_pos or self.device_list.mapToGlobal(QPoint(12, 12))
        self._pending_ops_device = None
        self._pending_ops_pos = None
        rows = [op for op in (ops or []) if isinstance(op, dict)] if isinstance(ops, list) else []
        self.proto_status.setText(f"已读取 {device_id} · {len(rows)} 个操作")
        self._popup_ops_menu(device_id, rows, pos)

    def _popup_ops_menu(self, device_id: str, ops: list[dict[str, Any]], global_pos: QPoint) -> None:
        menu = QMenu(self)
        forget = menu.addAction(tr("删除设备（清除本地信息）", "Remove device"))
        forget.triggered.connect(lambda: self._forget_device(device_id))
        menu.addSeparator()
        self._fill_ops_menu(menu, device_id, ops, global_pos)
        menu.exec(global_pos)

    def _fill_ops_menu(
        self,
        menu: QMenu,
        device_id: str,
        ops: list[dict[str, Any]],
        global_pos: QPoint,
    ) -> None:
        device = self.bridge.session.catalog.get(device_id)
        has_ui = bool(device and device.has_ui) or any(
            str(op.get("name") or "") in {"ui", "ui.start"} for op in ops
        )
        if has_ui:
            if self._mirror_device == device_id:
                stop = menu.addAction(tr("停止显示镜像", "Stop mirror"))
                stop.triggered.connect(self._stop_mirror)
            else:
                start = menu.addAction(tr("开始显示镜像", "Start mirror"))
                start.triggered.connect(lambda _=False, did=device_id: self._start_mirror(did))
        refresh = menu.addAction(tr("重新读取操作清单", "Reload actions"))
        refresh.triggered.connect(lambda: self._fetch_ops_menu(device_id, global_pos))
        menu.addSeparator()
        if not ops:
            empty = menu.addAction(tr("设备未声明可测操作", "No testable actions"))
            empty.setEnabled(False)
        for op in ops:
            name = str(op.get("name") or "")
            if not name or name in {"ui.start", "ui.stop"}:
                continue
            desc = str(op.get("desc") or "").strip()
            label = f"{name}  —  {desc}" if desc else name
            action = menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False, device=device_id, act=name: self._run_test_op(device, act)
            )

    def _run_test_op(self, device_id: str, action: str) -> None:
        device = self.bridge.session.catalog.get(device_id)
        if device is None:
            QMessageBox.warning(self, "测试操作", f"设备 {device_id} 已离线")
            return
        op = next((item for item in device.ops if item.name == action), None)
        if op is None:
            QMessageBox.warning(self, "测试操作", f"动作 {action} 不在设备 ops 中，请先重新读取操作清单。")
            return
        confirmed = False
        if device.security and action in device.security.confirm:
            box = QMessageBox(self)
            box.setWindowTitle("需要确认")
            box.setText(f"设备 {device_id} 的动作 {action} 需要确认后才能执行。")
            box.setStandardButtons(
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
            )
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if box.exec() != QMessageBox.StandardButton.Ok:
                return
            confirmed = True
        args: dict[str, Any] = {}
        # token / agent are injected by the runtime — never prompt for them.
        # When release only listed those, this skips the dialog entirely.
        visible = op_for_manual_test(op)
        if visible.args:
            settings = self.bridge.session.settings
            dlg = OpArgsDialog(visible, self, remembered=settings.app.last_test_args)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            args = dlg.result_args()
            changed = False
            # For play any_of, keep only the song fields actually submitted this time.
            if action == "play":
                for name in list(getattr(visible, "any_of", None) or []):
                    key = _test_arg_key(action, name)
                    if name not in args and key in settings.app.last_test_args:
                        del settings.app.last_test_args[key]
                        changed = True
            for name, value in args.items():
                if not _persistable_arg_value(value):
                    continue
                key = _test_arg_key(action, name)
                if settings.app.last_test_args.get(key) != value:
                    settings.app.last_test_args[key] = value
                    changed = True
            if changed:
                settings.save()
        log.info("ui test op %s %s args=%s", device_id, action, args)
        args_shown = public_for_log(args, keep_token=SHOW_TOKEN_IN_CHAT) if args else {}
        detail = json.dumps(args_shown, ensure_ascii=False, indent=2) if args_shown else ""
        title = f"调用 {device_id}.{action}"
        self.chat.add_tool(f"{title}\n{detail}" if detail else title, expanded=False)
        self.proto_status.setText(f"测试 {device_id} · {action}…")
        self.bridge.test_op(device_id, action, args, confirmed=confirmed)

    def _start_mirror(self, device_id: str, *, confirmed: bool = False) -> None:
        if self._mirror_device and self._mirror_device != device_id:
            box = QMessageBox(self)
            box.setWindowTitle("显示镜像")
            box.setText(f"当前正在镜像 {self._mirror_device}。改为镜像 {device_id}？")
            box.setStandardButtons(
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
            )
            if box.exec() != QMessageBox.StandardButton.Ok:
                return
        log.info("ui start mirror %s", device_id)
        self.bridge.start_mirror(device_id, confirmed=confirmed)

    def _stop_mirror(self) -> None:
        log.info("ui stop mirror")
        self.bridge.stop_mirror()

    def _on_mirror_frame(self, device_id: str, width: int, height: int, payload: object) -> None:
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            return
        self._mirror_device = device_id
        self._show_mirror_pane()
        self.mirror_view.set_frame(bytes(payload), width, height)

    def _on_mirror_status(self, device_id: object, message: str) -> None:
        text = message or ""
        if device_id:
            self._mirror_device = str(device_id)
            self.mirror_title.setText(text or f"镜像 {device_id}")
            self._show_mirror_pane()
            waiting = any(token in text for token in ("等待", "连接", "未到", "失败"))
            if waiting:
                hint = text if "未到" in text or "失败" in text else "等待手机出画面\n若弹出录屏授权，请在手机上点允许"
                self.mirror_view.set_hint(hint)
        else:
            self._mirror_device = None
            self.mirror_view.clear_frame()
            self._hide_mirror_pane()
        if text:
            self.proto_status.setText(text)

    def _on_mirror_tap(self, x: int, y: int) -> None:
        self.bridge.tap_mirror(x, y)

    def _on_op_tested(self, device_id: str, action: str, result: object) -> None:
        payload = result if isinstance(result, dict) else {"ok": False, "error": str(result)}
        if action == "ui.start" and payload.get("code") == "confirm-required":
            box = QMessageBox(self)
            box.setWindowTitle("需要确认")
            box.setText(f"设备 {device_id} 的画面镜像需要确认后才能开始。")
            box.setStandardButtons(
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
            )
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if box.exec() == QMessageBox.StandardButton.Ok:
                self._start_mirror(device_id, confirmed=True)
            return
        public = {k: v for k, v in payload.items() if k != "ui"}
        if SHOW_TOKEN_IN_CHAT and "token" not in public:
            device = self.bridge.session.catalog.get(device_id)
            if device is not None:
                held = self.bridge.session.pool.session_for(device).occupy_token
                if isinstance(held, str) and held:
                    public = {**public, "token": held}
        shown = public_for_log(public, keep_token=SHOW_TOKEN_IN_CHAT)
        body = json.dumps(shown, ensure_ascii=False, indent=2)
        ok = payload.get("ok")
        mark = "失败" if ok is False else "完成"
        title = f"{device_id}.{action} → {mark}"
        if not self.chat.finish_tool(title, body):
            self.chat.add_tool(f"{title}\n{body}", expanded=False)
        if ok is False:
            self.proto_status.setText(f"测试失败 · {payload.get('error') or payload.get('code') or action}")
        else:
            self.proto_status.setText(f"测试完成 · {device_id}.{action}")
        try:
            self.bridge.save_current_chat(self.chat.snapshot())
        except Exception:  # noqa: BLE001
            log.exception("save conversation after test op failed")
        self._refresh_conversations()

    def _reset_chat(self) -> None:
        if self._busy:
            QMessageBox.information(self, tr("新对话", "New chat"), tr("请等当前回复结束后再开新对话。", "Wait until this reply finishes."))
            return
        if self.chat.snapshot():
            self.bridge.save_current_chat(self.chat.snapshot())
        log.info("ui reset chat")
        self.bridge.reset_chat()
        self.chat.show_welcome()
        if hasattr(self, "simple_pane"):
            self.simple_pane.clear_log()
        self._refresh_conversations()

    def _restore_conversation(self) -> None:
        conv = self.bridge.session.ensure_conversation()
        self.bridge.session.conversation_id = conv.id
        if conv.ui_entries:
            self.chat.load_entries(conv.ui_entries)
            if self.bridge.session.runtime is None:
                self.bridge.session.rebuild_runtime()
            if self.bridge.session.runtime is not None:
                self.bridge.session.runtime.history = list(conv.llm_history)
        else:
            self.chat.show_welcome()

    def _refresh_conversations(self) -> None:
        self._refresh_folder_combo()
        filt = conv_store.get_folder_filter()
        rows = conv_store.list_conversations(folder_filter=filt or "")
        active = self.bridge.session.conversation_id or conv_store.get_active_id()
        self._refreshing_convs = True
        try:
            self.conv_list.clear()
            for row in rows:
                item = QListWidgetItem(conversation_icon(), row.title or "新对话")
                tip = row.preview or row.updated_at
                if tip:
                    item.setToolTip(f"{tip}\n{row.updated_at}")
                item.setData(Qt.ItemDataRole.UserRole, row.id)
                self.conv_list.addItem(item)
                if row.id == active:
                    item.setSelected(True)
                    self.conv_list.setCurrentItem(item)
        finally:
            self._refreshing_convs = False

    def _refresh_folder_combo(self) -> None:
        current = conv_store.get_folder_filter()
        self._refreshing_folders = True
        try:
            self.folder_combo.clear()
            self.folder_combo.addItem("全部对话", "")
            self.folder_combo.addItem("未分类", "__unfiled__")
            for folder in conv_store.load_folders():
                self.folder_combo.addItem(folder.name, folder.id)
            idx = self.folder_combo.findData(current)
            self.folder_combo.setCurrentIndex(max(0, idx))
        finally:
            self._refreshing_folders = False

    def _on_folder_filter_changed(self) -> None:
        if self._refreshing_folders:
            return
        data = self.folder_combo.currentData()
        conv_store.set_folder_filter("" if data is None else str(data))
        self._refresh_conversations()

    def _create_folder(self) -> None:
        name, ok = QInputDialog.getText(self, "新建文件夹", "文件夹名称：")
        if not ok:
            return
        name = (name or "").strip()
        if not name:
            return
        folder = conv_store.create_folder(name)
        conv_store.set_folder_filter(folder.id)
        self._refresh_conversations()
        self.proto_status.setText(f"已创建文件夹 · {folder.name}")

    def _conversation_clicked(self, item: QListWidgetItem) -> None:
        if self._refreshing_convs or self._busy:
            if self._busy:
                QMessageBox.information(self, tr("切换对话", "Switch chat"), tr("请等当前回复结束后再切换。", "Wait until this reply finishes."))
                self._refresh_conversations()
            return
        conv_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not conv_id or conv_id == self.bridge.session.conversation_id:
            return
        if self.chat.snapshot():
            self.bridge.save_current_chat(self.chat.snapshot())
        conv = self.bridge.open_chat(conv_id)
        if conv is None:
            QMessageBox.warning(self, "对话记忆", "无法打开该对话。")
            self._refresh_conversations()
            return
        self.chat.load_entries(getattr(conv, "ui_entries", None))
        self.proto_status.setText(f"已打开对话 · {getattr(conv, 'title', '') or conv_id}")
        self._refresh_conversations()

    def _conversation_context_menu(self, pos: QPoint) -> None:
        item = self.conv_list.itemAt(pos)
        if item is None:
            return
        conv_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not conv_id:
            return
        menu = QMenu(self)
        rename_act = menu.addAction("重命名…")
        move_menu = menu.addMenu("移动到文件夹")
        unfiled = move_menu.addAction("未分类")
        unfiled.setData("")
        for folder in conv_store.load_folders():
            act = move_menu.addAction(folder.name)
            act.setData(folder.id)
        delete_act = menu.addAction("删除对话")
        chosen = menu.exec(self.conv_list.mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is rename_act:
            title, ok = QInputDialog.getText(self, "重命名对话", "标题：", text=item.text())
            if ok and title.strip():
                conv_store.rename(conv_id, title.strip())
                self._refresh_conversations()
            return
        if chosen is delete_act:
            box = QMessageBox(self)
            box.setWindowTitle("删除对话")
            box.setText(f"删除「{item.text()}」？此操作不可恢复。")
            box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
            if box.exec() != QMessageBox.StandardButton.Ok:
                return
            active = self.bridge.session.conversation_id or conv_store.get_active_id()
            was_current = conv_id == active
            if was_current and self._busy:
                QMessageBox.information(self, tr("删除对话", "Delete chat"), tr("请等当前回复结束后再删除当前对话。", "Wait until this reply finishes."))
                return
            nxt = self.bridge.delete_chat(conv_id)
            if was_current:
                entries = getattr(nxt, "ui_entries", None) if nxt is not None else None
                if entries:
                    self.chat.load_entries(entries)
                else:
                    self.chat.show_welcome()
                if hasattr(self, "simple_pane"):
                    self.simple_pane.clear_log()
                title = (getattr(nxt, "title", None) or "").strip() if nxt is not None else ""
                self.proto_status.setText(
                    f"已切换到 · {title}" if title else "对话已删除"
                )
            self._refresh_conversations()
            return
        if chosen.parent() is move_menu:
            folder_id = str(chosen.data() or "")
            conv_store.move_to_folder(conv_id, folder_id)
            self._refresh_conversations()

    def _fetch_models(self, base_url: str, api_key: str) -> list[str]:
        fut = self.bridge.submit(
            self.bridge.list_models(base_url or self.bridge.session.settings.llm.base_url, api_key or None)
        )
        while not fut.done():
            QApplication.processEvents()
        try:
            return list(fut.result(timeout=1))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "模型列表", str(exc))
            return []

    def _open_settings(self) -> None:
        dlg = SettingsDialog(
            self.bridge.session.settings,
            self,
            fetch_models=self._fetch_models,
            on_theme=lambda t: self._set_theme(t, persist=False),
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new = dlg.result_settings()
        from bmahs.agent.locale import set_ui_language

        set_ui_language(new.app.ui_language)
        self._apply_ui_language()
        log.info(
            "ui settings applied theme=%s agent=%s models=%s",
            new.app.theme,
            new.agent.id,
            new.model_label(),
        )
        self._set_theme(new.app.theme, persist=False)
        self._refresh_model_label(new.model_label())
        self.bridge.apply_settings(new)
        self._set_ui_mode(new.app.ui_mode, persist=False)
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_hold_mode(new.app.simple_mic == "hold")
            self.simple_pane.set_log_visible(bool(new.app.simple_log_visible))
        from bmahs.logutil import apply_log_settings

        apply_log_settings(enabled=new.app.log_enabled, level=new.app.log_level)

    def _on_send_or_stop(self) -> None:
        if self._busy:
            self._stop_chat()
        else:
            self._send()

    def _set_chat_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self.send_btn.setText(tr("停止", "Stop"))
            self.send_btn.setToolTip(tr("停止当前对话", "Stop this reply"))
            self.send_btn.setEnabled(True)
        else:
            self.send_btn.setText(tr("发送 ▶", "Send ▶"))
            self.send_btn.setToolTip("")
            self.send_btn.setEnabled(True)
        self.send_btn.style().unpolish(self.send_btn)
        self.send_btn.style().polish(self.send_btn)
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_busy(busy)

    def _stop_chat(self) -> None:
        if not self._busy:
            return
        log.info("ui stop chat")
        self.proto_status.setText("正在停止…")
        if hasattr(self, "simple_pane"):
            self.simple_pane.append_log("system", "正在停止…")
        self.bridge.stop_chat()

    def _send(self) -> None:
        if self._busy or self._recorder.recording or self._voice_busy:
            return
        text = self.composer.toPlainText().strip()
        if not text:
            return
        self.composer.remember(text)
        self.composer.clear()
        self.chat.add_user(text)
        log.info("ui send chat chars=%s", len(text))
        self._set_chat_busy(True)
        self.bridge.send_chat(text)

    def _toggle_voice(self, *, auto_send: bool | None = None) -> None:
        if self._voice_busy:
            return
        if self._recorder.recording:
            self._stop_voice()
            return
        self._start_voice(auto_send=self._is_simple_mode() if auto_send is None else auto_send)

    def _start_voice(self, *, auto_send: bool = False) -> None:
        if self._recorder.recording or self._voice_busy:
            return
        self._voice_auto_send = bool(auto_send)
        try:
            self._recorder.start()
        except Exception as exc:  # noqa: BLE001
            log.warning("voice start failed: %s", exc)
            self._on_voice_error(str(exc))
            return
        log.info("voice recording started auto_send=%s", self._voice_auto_send)
        self.voice_btn.setText(tr("停止", "Stop"))
        self.voice_btn.setObjectName("recording")
        self.voice_btn.style().unpolish(self.voice_btn)
        self.voice_btn.style().polish(self.voice_btn)
        self.proto_status.setText("正在录音…再点一次结束")
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_recording(True)
            self.simple_pane.set_status("正在录音…")
            if self._voice_auto_send:
                self.simple_pane.append_log("voice", "正在听…")
        self._voice_timer.start(60_000)
        QTimer.singleShot(400, self._voice_watchdog)

    def _voice_watchdog(self) -> None:
        if self._voice_busy or self.voice_btn.text() != "停止":
            return
        err = self._recorder.failed
        if err is None:
            return
        self._set_voice_idle()
        try:
            self._recorder.stop()
        except Exception as exc:  # noqa: BLE001
            self._on_voice_error(str(exc))
            return
        self._on_voice_error(str(err) if str(err).startswith("无法") else f"无法使用麦克风: {err}")

    def _stop_voice(self) -> None:
        self._voice_timer.stop()
        if not self._recorder.recording:
            self._set_voice_idle()
            return
        try:
            wav = self._recorder.stop()
        except Exception as exc:  # noqa: BLE001
            self._set_voice_idle()
            log.warning("voice stop failed: %s", exc)
            self._on_voice_error(str(exc))
            return
        self._voice_busy = True
        log.info("voice recording stopped, transcribing bytes=%s", len(wav))
        self.voice_btn.setEnabled(False)
        self.voice_btn.setText(tr("识别中…", "Transcribing…"))
        self.voice_btn.setObjectName("")
        self.voice_btn.style().unpolish(self.voice_btn)
        self.voice_btn.style().polish(self.voice_btn)
        self.proto_status.setText("正在本地识别…")
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_recording(False)
            self.simple_pane.set_status("识别中…")
            if self._voice_auto_send:
                self.simple_pane.append_log("voice", "识别中…")
        self.bridge.transcribe(wav)

    def _set_voice_idle(self) -> None:
        self._voice_busy = False
        self._voice_timer.stop()
        self.voice_btn.setEnabled(True)
        self.voice_btn.setText(tr("语音", "Mic"))
        self.voice_btn.setObjectName("")
        self.voice_btn.style().unpolish(self.voice_btn)
        self.voice_btn.style().polish(self.voice_btn)
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_recording(False)

    def _on_voice_text(self, text: str) -> None:
        auto_send = self._voice_auto_send
        self._voice_auto_send = False
        self._set_voice_idle()
        spoken = (text or "").strip()
        if not spoken:
            self._on_voice_error("没有识别出文字。")
            return
        log.info("voice text chars=%s auto_send=%s", len(spoken), auto_send)
        if auto_send:
            if hasattr(self, "simple_pane"):
                self.simple_pane.append_log("user", spoken)
            if self._busy:
                if hasattr(self, "simple_pane"):
                    self.simple_pane.append_log("voice", "上一轮仍在执行，请稍后再试")
                self.proto_status.setText("上一轮仍在执行")
                return
            self.chat.add_user(spoken)
            self._set_chat_busy(True)
            self.proto_status.setText("已发送语音命令")
            self.bridge.send_chat(spoken)
            return
        current = self.composer.toPlainText().strip()
        self.composer.setPlainText(f"{current} {spoken}".strip() if current else spoken)
        self.composer.setFocus()
        self.proto_status.setText("语音已填入输入框，确认后发送")

    def _on_voice_error(self, message: str) -> None:
        log.warning("voice error: %s", message)
        self._voice_auto_send = False
        self._set_voice_idle()
        if self._recorder.recording:
            try:
                self._recorder.stop()
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self, "simple_pane") and self._is_simple_mode():
            self.simple_pane.append_log("error", message or "识别失败")
            self.simple_pane.set_status(message or "识别失败")
            return
        QMessageBox.warning(self, "语音输入", message or "识别失败")

    def _on_voice_ready(self) -> None:
        log.info("local whisper ready")
        self.proto_status.setText("语音模型已就绪")
        if hasattr(self, "simple_pane"):
            self.simple_pane.set_status("语音模型已就绪")

    def _on_chat_event(self, event: object) -> None:
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "model":
            name = str(event.get("model") or event.get("label") or "").strip()
            if name:
                self.chat.set_reply_model(name)
        elif kind == "llm_time":
            line = _format_llm_time(event)
            if str(event.get("status") or "") == "start":
                self.chat.add_tool(line, expanded=False)
            elif not self.chat.finish_llm_time(line):
                self.chat.add_tool(line, expanded=False)
            if hasattr(self, "simple_pane"):
                if str(event.get("status") or "") != "start":
                    self.simple_pane.append_log("tool", line)
        elif kind == "text":
            self.chat.append_assistant(event.get("text") or "")
            if hasattr(self, "simple_pane"):
                self.simple_pane.append_assistant_chunk(str(event.get("text") or ""))
        elif kind == "tool":
            name = str(event.get("name") or "")
            args = str(event.get("arguments") or "").strip()
            title = f"调用 {name}"
            line = f"{title}\n{args}" if args else title
            self.chat.add_tool(line, expanded=False)
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()
                self.simple_pane.append_log("tool", title)
        elif kind == "failover":
            msg = event.get("message") or "切换模型"
            self.chat.add_tool(str(msg), expanded=False)
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()
                self.simple_pane.append_log("tool", str(msg))
        elif kind == "tool_result":
            result = event.get("result")
            if SHOW_TOKEN_IN_CHAT and isinstance(result, dict) and "token" not in result:
                device_id = str(result.get("device_id") or "")
                if not device_id:
                    parsed = parse_op_tool_name(str(event.get("name") or ""))
                    if parsed is not None:
                        device_id = parsed[0]
                    elif str(event.get("name") or "") == "bmahs_call":
                        device_id = str(result.get("id") or "")
                device = self.bridge.session.catalog.get(device_id) if device_id else None
                if device is not None:
                    held = self.bridge.session.pool.session_for(device).occupy_token
                    if isinstance(held, str) and held:
                        result = {**result, "token": held}
            shown = (
                public_for_log(result, keep_token=SHOW_TOKEN_IN_CHAT)
                if isinstance(result, (dict, list))
                else result
            )
            name = str(event.get("name") or "")
            if isinstance(result, dict) and result.get("ok") is False:
                mark = str(result.get("code") or result.get("error") or "失败")
            elif isinstance(result, dict) and result.get("ok") is True:
                mark = "成功"
            else:
                mark = "完成"
            detail = json.dumps(shown, ensure_ascii=False, indent=2)
            title = f"{name} → {mark}"
            if not self.chat.finish_tool(title, detail):
                self.chat.add_tool(f"{title}\n{detail}", expanded=False)
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()
                self.simple_pane.append_log("tool", title)
        elif kind == "todo":
            status = str(event.get("status") or "")
            if status == "continue":
                title = "任务未完成，继续执行清单"
            elif status == "incomplete":
                title = "任务清单仍有未完成步骤"
            else:
                title = "已更新任务清单"
            detail = _format_todo_board(event.get("board"))
            nudge = str(event.get("text") or "").strip()
            if nudge:
                detail = f"{detail}\n{nudge}".strip() if detail else nudge
            self.chat.add_tool(f"{title}\n{detail}" if detail else title, expanded=False)
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()
                self.simple_pane.append_log("tool", title)
        elif kind == "error":
            msg = event.get("message") or "出错了"
            self.chat.add_error(msg)
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()
                self.simple_pane.append_log("error", str(msg))
        elif kind == "done":
            self.chat.end_assistant()
            if hasattr(self, "simple_pane"):
                self.simple_pane.end_assistant_stream()

    def _on_chat_done(self) -> None:
        self.chat.end_assistant()
        was_busy = self._busy
        self._set_chat_busy(False)
        if hasattr(self, "simple_pane"):
            self.simple_pane.end_assistant_stream()
        if was_busy and self.proto_status.text() == "正在停止…":
            self.proto_status.setText("已停止")
        try:
            self.bridge.save_current_chat(self.chat.snapshot())
        except Exception:  # noqa: BLE001
            log.exception("auto-save conversation failed")
        self._refresh_conversations()

    def _on_confirm(self, device_id: str, action: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("需要确认")
        if "永久租约" in action or "9999" in action:
            box.setText(
                f"设备 {device_id} 请求无限期占用（ttl=9999）。\n"
                "同意后设备不会因超时自动释放；若本地丢失令牌，可能须重启该设备才能恢复。\n"
                "是否授权永久租约？"
            )
        else:
            box.setText(f"设备 {device_id} 的动作 {action} 需要确认后才能执行。")
        box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        ok = box.exec() == QMessageBox.StandardButton.Ok
        log.info("user confirm device=%s action=%s ok=%s", device_id, action, ok)
        self.bridge.answer_confirm(ok)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        log.info("window closing")
        try:
            if self.chat.snapshot():
                self.bridge.save_current_chat(self.chat.snapshot())
        except Exception:  # noqa: BLE001
            log.exception("save conversation on close failed")
        self._voice_timer.stop()
        swipe = getattr(self, "_device_swipe", None)
        if swipe is not None:
            swipe.uninstall()
        if self._recorder.recording:
            try:
                self._recorder.stop()
            except Exception:  # noqa: BLE001
                pass
        self.bridge.stop()
        event.accept()

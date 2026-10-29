"""Walkie-talkie simple mode for the desktop agent."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QRadialGradient, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from bmahs.desktop.i18n import tr
from bmahs.desktop.theme import NIGHT, simple_palette


class MicGrilleWidget(QWidget):
    """10 horizontal grille bars; scrolling light band while recording."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recording = False
        self._phase = 0.0
        self._palette = simple_palette(NIGHT)
        self.setFixedSize(120, 160)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_palette(self, palette: dict[str, str]) -> None:
        self._palette = palette
        self.update()

    def set_recording(self, on: bool) -> None:
        on = bool(on)
        if on == self._recording:
            return
        self._recording = on
        if on:
            self._phase = 0.0
            self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.033 / 1.1) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        lines = 10
        gap = h / (lines + 1)
        left = w * 0.12
        right = w * 0.88
        span = float(lines + 1)
        head = self._phase * span if self._recording else -1.0
        grille = QColor(self._palette["grille"])
        brand = QColor(self._palette["brand"])
        for i in range(1, lines + 1):
            y = gap * i
            glow = 0.0
            if self._recording:
                d = min(abs(i - head), abs(i - head + span), abs(i - head - span))
                raw = max(0.0, 1.0 - d / 2.2)
                glow = raw * raw
            color = grille
            if glow > 0.01:
                t = 0.35 + 0.65 * glow
                color = QColor(
                    int(grille.red() + (brand.red() - grille.red()) * t),
                    int(grille.green() + (brand.green() - grille.green()) * t),
                    int(grille.blue() + (brand.blue() - grille.blue()) * t),
                )
            pen = QPen(color)
            pen.setWidthF(7.0 + 2.0 * glow)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(int(left), int(y), int(right), int(y))
            if glow > 0.15:
                mid = left + (right - left) * ((self._phase + i * 0.07) % 1.0)
                half = (right - left) * (0.08 + 0.1 * glow)
                hi = QColor(255, 255, 255, int(255 * (0.15 + 0.55 * glow)))
                pen2 = QPen(hi)
                pen2.setWidthF(7.0 + 2.5 * glow)
                pen2.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen2)
                p.drawLine(int(max(left, mid - half)), int(y), int(min(right, mid + half)), int(y))


class PttButton(QWidget):
    """Large circular push-to-talk control."""

    clicked = Signal()
    pressed = Signal()
    released = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = simple_palette(NIGHT)
        self._recording = False
        self._busy = False
        self._hold = False
        self._holding = False
        self.setFixedSize(200, 200)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_palette(self, palette: dict[str, str]) -> None:
        self._palette = palette
        self.update()

    def set_hold_mode(self, hold: bool) -> None:
        self._hold = bool(hold)

    def set_recording(self, on: bool) -> None:
        self._recording = bool(on)
        self.update()

    def set_busy(self, on: bool) -> None:
        self._busy = bool(on)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._hold:
            self._holding = True
            self.pressed.emit()
        else:
            self.clicked.emit()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._hold and self._holding:
            self._holding = False
            self.released.emit()

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._palette
        if self._recording:
            c0, c1 = QColor(pal["ptt_active"]), QColor(pal["ptt_active_ring"])
            ring = QColor(pal["brand"])
            icon = QColor("#ffffff")
        elif self._busy:
            c0, c1 = QColor(pal["ptt_busy"]), QColor(pal["ptt_idle"])
            ring = QColor(pal["ring"])
            icon = QColor("#e8c4c0")
        else:
            c0, c1 = QColor(pal["ptt_face"]), QColor(pal["ptt_idle"])
            ring = QColor(pal["ring"])
            icon = QColor(pal["mic_icon"])
        r = min(self.width(), self.height()) / 2
        center = QPoint(self.width() // 2, self.height() // 2)
        grad = QRadialGradient(center, r)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(1.0, c1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(center, int(r), int(r))
        pen = QPen(ring)
        pen.setWidth(6)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, int(r - 3), int(r - 3))
        # mic or stop glyph
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(icon)
        cx, cy = center.x(), center.y()
        if self._busy and not self._recording:
            p.drawRoundedRect(cx - 18, cy - 18, 36, 36, 4, 4)
        else:
            p.drawRoundedRect(cx - 14, cy - 28, 28, 40, 12, 12)
            p.drawRect(cx - 4, cy + 14, 8, 14)
            p.drawRoundedRect(cx - 18, cy + 26, 36, 6, 2, 2)
            arc_pen = QPen(icon)
            arc_pen.setWidth(4)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(cx - 22, cy - 8, 44, 36, -40 * 16, -100 * 16)


class SimpleModePane(QWidget):
    """Simple-mode walkie UI: grille + PTT + optional bottom log."""

    switch_to_full = Signal()
    open_settings = Signal()
    toggle_log = Signal()
    new_chat = Signal()
    ptt_click = Signal()
    ptt_down = Signal()
    ptt_up = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = simple_palette(NIGHT)
        self._log_visible = True
        self._hold = False
        self._follow_bottom = True
        self._asst_streaming = False
        self._asst_buf = ""
        self._asst_body_start = -1
        self._asst_prefix = "智能体 › "

        self.brand = QLabel("BMAHS")
        self.brand.setObjectName("brand")
        font = QFont(self.brand.font())
        font.setBold(True)
        font.setPointSize(16)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2)
        self.brand.setFont(font)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(False)

        self.log_btn = QPushButton()
        self.log_btn.clicked.connect(self.toggle_log.emit)
        self.new_chat_btn = QPushButton()
        self.new_chat_btn.clicked.connect(self.new_chat.emit)
        self.full_btn = QPushButton()
        self.full_btn.clicked.connect(self.switch_to_full.emit)
        self.settings_btn = QPushButton()
        self.settings_btn.clicked.connect(self.open_settings.emit)

        top = QHBoxLayout()
        top.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.addWidget(self.brand)
        title_col.addWidget(self.status)
        top.addLayout(title_col, 1)
        top.addWidget(self.new_chat_btn)
        top.addWidget(self.log_btn)
        top.addWidget(self.full_btn)
        top.addWidget(self.settings_btn)

        self.grille = MicGrilleWidget()
        self.ptt = PttButton()
        self.ptt.clicked.connect(self.ptt_click.emit)
        self.ptt.pressed.connect(self.ptt_down.emit)
        self.ptt.released.connect(self.ptt_up.emit)
        self.hint = QLabel()
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)

        walkie = QVBoxLayout()
        walkie.setAlignment(Qt.AlignmentFlag.AlignCenter)
        walkie.setSpacing(18)
        walkie.addWidget(self.grille, 0, Qt.AlignmentFlag.AlignHCenter)
        walkie.addWidget(self.ptt, 0, Qt.AlignmentFlag.AlignHCenter)
        walkie.addWidget(self.hint)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setPlaceholderText("")
        self.log.setMinimumHeight(140)
        self.log.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.log.verticalScrollBar().valueChanged.connect(self._on_log_scroll)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 12)
        root.setSpacing(8)
        root.addLayout(top)
        root.addStretch(1)
        root.addLayout(walkie)
        root.addStretch(1)
        root.addWidget(self.log)
        self._apply_palette()
        self.retranslate()

    def retranslate(self) -> None:
        self.new_chat_btn.setText(tr("新会话", "New chat"))
        self.new_chat_btn.setToolTip(tr("清除当前对话，开始新会话", "Clear this chat and start a new one"))
        self.full_btn.setText(tr("完整", "Full"))
        self.full_btn.setToolTip(tr("切换到完整聊天模式", "Switch to the full chat"))
        self.settings_btn.setText(tr("设置", "Settings"))
        self.log_btn.setToolTip(tr("显示或隐藏执行日志", "Show or hide the log"))
        self.log.setPlaceholderText(tr("执行过程会显示在这里…", "Steps show up here…"))
        self.brand.setText(tr("巴马斯", "BMAHS"))
        self._asst_prefix = tr("智能体 › ", "Agent › ")
        self.set_log_visible(self._log_visible)
        self._refresh_hint(recording=self.grille._recording, busy=self.ptt._busy)

    def set_theme(self, theme: str | None) -> None:
        self._palette = simple_palette(theme)
        self._apply_palette()

    def _apply_palette(self) -> None:
        pal = self._palette
        self.setStyleSheet(
            f"""
            SimpleModePane {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 {pal['bg_top']}, stop:0.45 {pal['bg_mid']}, stop:1 {pal['bg_bottom']});
            }}
            SimpleModePane QLabel#brand {{ color: {pal['brand']}; }}
            SimpleModePane QLabel#muted {{ color: {pal['muted']}; }}
            SimpleModePane QPlainTextEdit {{
                background: {pal['log_bg']};
                color: {pal['log_fg']};
                border: 1px solid {pal['grille']};
                border-radius: 8px;
                padding: 8px;
                font-size: 12px;
            }}
            """
        )
        self.brand.setStyleSheet(f"color: {pal['brand']};")
        self.status.setStyleSheet(f"color: {pal['muted']};")
        self.hint.setStyleSheet(f"color: {pal['muted']}; font-size: 15px; font-weight: 500;")
        self.grille.set_palette(pal)
        self.ptt.set_palette(pal)

    def set_hold_mode(self, hold: bool) -> None:
        self._hold = bool(hold)
        self.ptt.set_hold_mode(self._hold)
        self._refresh_hint(recording=self.grille._recording, busy=self.ptt._busy)

    def set_log_visible(self, visible: bool) -> None:
        self._log_visible = bool(visible)
        self.log.setVisible(self._log_visible)
        self.log_btn.setText(tr("隐藏日志", "Hide log") if self._log_visible else tr("显示日志", "Show log"))

    def set_status(self, text: str) -> None:
        self.status.setText(text or "")

    def set_recording(self, on: bool) -> None:
        self.grille.set_recording(on)
        self.ptt.set_recording(on)
        self._refresh_hint(recording=on, busy=self.ptt._busy)

    def set_busy(self, on: bool) -> None:
        self.ptt.set_busy(on)
        self._refresh_hint(recording=self.grille._recording, busy=on)

    def _refresh_hint(self, *, recording: bool, busy: bool) -> None:
        pal = self._palette
        if busy and self._hold:
            text = tr("按下停止", "Press to stop")
        elif busy:
            text = tr("点按停止", "Tap to stop")
        elif recording and self._hold:
            text = tr("松开结束", "Release to finish")
        elif recording:
            text = tr("再点一次结束", "Tap again to finish")
        elif self._hold:
            text = tr("按住说话", "Hold to talk")
        else:
            text = tr("点击说话", "Tap to talk")
        self.hint.setText(text)
        color = pal["brand"] if recording else pal["muted"]
        self.hint.setStyleSheet(f"color: {color}; font-size: 15px; font-weight: 500;")

    def append_log(self, kind: str, text: str) -> None:
        if kind != "assistant":
            self.end_assistant_stream()
        line = (text or "").strip()
        if not line:
            return
        prefix = {
            "user": "你 › ",
            "assistant": "智能体 › ",
            "error": "错误 › ",
            "tool": "工具 › ",
            "voice": "语音 › ",
        }.get(kind, "")
        # Collapse whitespace so one event stays one log row.
        compact = " ".join(line.split())
        if len(compact) > 400:
            compact = compact[:397] + "…"
        self.log.appendPlainText(f"{prefix}{compact}")
        if self._follow_bottom:
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

    def append_assistant_chunk(self, chunk: str) -> None:
        """Merge streaming LLM tokens into a single log line."""
        piece = chunk or ""
        if not piece:
            return
        if not self._asst_streaming:
            self._asst_streaming = True
            self._asst_buf = ""
            cursor = self.log.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if self.log.toPlainText() and not self.log.toPlainText().endswith("\n"):
                cursor.insertText("\n")
            cursor.insertText(self._asst_prefix)
            self._asst_body_start = cursor.position()
            self.log.setTextCursor(cursor)
        self._asst_buf += piece
        self._rewrite_assistant_body()

    def end_assistant_stream(self) -> None:
        if not self._asst_streaming:
            return
        self._rewrite_assistant_body()
        self._asst_streaming = False
        self._asst_buf = ""
        self._asst_body_start = -1
        if self._follow_bottom:
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _rewrite_assistant_body(self) -> None:
        if self._asst_body_start < 0:
            return
        compact = " ".join((self._asst_buf or "").split())
        if len(compact) > 800:
            compact = compact[:797] + "…"
        cursor = self.log.textCursor()
        cursor.setPosition(self._asst_body_start)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(compact)
        if self._follow_bottom:
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

    def clear_log(self) -> None:
        self.end_assistant_stream()
        self.log.clear()

    def _on_log_scroll(self, value: int) -> None:
        bar = self.log.verticalScrollBar()
        self._follow_bottom = value >= bar.maximum() - 4

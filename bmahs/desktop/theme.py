"""Day / night stylesheets and chat colors — LAN ops console look."""

from __future__ import annotations

NIGHT = "night"
DAY = "day"

# Phosphor mint + cool cyan on near-black; day is cool paper + deep teal.
CHAT = {
    NIGHT: {
        "title": "#41f2a0",
        "muted": "#5a7a68",
        "user_bg": "#102018",
        "user_fg": "#d4f5e4",
        "user_label": "#41f2a0",
        "user_border": "#2a5a40",
        "assistant_bg": "#0e1820",
        "assistant_fg": "#d0e8f0",
        "assistant_label": "#5ad4e8",
        "assistant_border": "#1e3a48",
        "tool": "#7ab89a",
        "tool_border": "#41f2a0",
        "error": "#ff6b6b",
        "assistant": "#d0e8f0",
    },
    DAY: {
        "title": "#0a6b4a",
        "muted": "#5a6e66",
        "user_bg": "#d4efe4",
        "user_fg": "#0e1a14",
        "user_label": "#0a6b4a",
        "user_border": "#7ab89a",
        "assistant_bg": "#e4eef2",
        "assistant_fg": "#0e1a14",
        "assistant_label": "#1a6a7a",
        "assistant_border": "#a8c4d0",
        "tool": "#3a5a4e",
        "tool_border": "#0a6b4a",
        "error": "#c43030",
        "assistant": "#0e1a14",
    },
}

_FONT = '"JetBrains Mono", "SF Mono", "Menlo", "PingFang SC", "Hiragino Sans GB", monospace'
# Form controls must lead with CJK fonts — monospace-first breaks glyphs like 日/侧/中 in Qt.
_UI_FONT = '"PingFang SC", "Hiragino Sans GB", "SF Pro Text", "IBM Plex Sans", sans-serif'
_STATUS_FONT = '"PingFang SC", "Hiragino Sans GB", "SF Mono", "Menlo", monospace'

_NIGHT_QSS = f"""
* {{ font-family: {_UI_FONT}; }}
QMainWindow, QDialog, QWidget {{
    background: #070b09;
    color: #c8e6d4;
}}
QMenuBar {{
    background: #0a100e;
    color: #c8e6d4;
    border-bottom: 1px solid #1a2e24;
    padding: 2px 0;
}}
QMenuBar::item {{ padding: 4px 10px; }}
QMenuBar::item:selected {{ background: #12201a; color: #41f2a0; }}
QMenu {{
    background: #0c1210;
    color: #c8e6d4;
    border: 1px solid #1e3328;
    padding: 4px;
}}
QMenu::item {{ padding: 6px 18px; }}
QMenu::item:selected {{ background: #143028; color: #41f2a0; }}
QMenu::separator {{ height: 1px; background: #1a2e24; margin: 4px 8px; }}
QToolBar {{
    background: #0a100e;
    border-bottom: 1px solid #1a2e24;
    spacing: 10px;
    padding: 8px 12px;
}}
QStatusBar {{
    background: #0a100e;
    color: #5a7a68;
    border-top: 1px solid #1a2e24;
    font-family: {_STATUS_FONT};
    font-size: 11px;
}}
QStatusBar QLabel {{ color: #5a7a68; font-family: {_STATUS_FONT}; font-size: 11px; }}
QSplitter::handle {{ background: #1a2e24; width: 1px; height: 1px; }}
QListWidget {{
    background: #0c1210;
    border: 1px solid #1a2e24;
    outline: none;
    color: #c8e6d4;
    border-radius: 2px;
    font-family: {_UI_FONT};
}}
QListWidget::item {{
    padding: 8px 10px;
    border-bottom: 1px solid #121a16;
}}
QListWidget::item:hover {{ background: #0f1a14; }}
QListWidget::item:selected {{
    background: #143028;
    color: #41f2a0;
    border-left: 2px solid #41f2a0;
}}
QPlainTextEdit, QTextEdit {{
    background: #050806;
    color: #c8e6d4;
    border: 1px solid #1e3328;
    border-radius: 2px;
    padding: 8px 10px;
    selection-background-color: #1a3d2e;
    selection-color: #41f2a0;
    font-family: {_UI_FONT};
    font-size: 13px;
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: #050806;
    color: #c8e6d4;
    border: 1px solid #1e3328;
    border-radius: 2px;
    padding: 3px 8px;
    min-height: 26px;
    selection-background-color: #1a3d2e;
    selection-color: #41f2a0;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QComboBox:hover, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: #41f2a0;
}}
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: #41f2a0;
}}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: #0c1210;
    color: #c8e6d4;
    selection-background-color: #143028;
    selection-color: #41f2a0;
    border: 1px solid #1e3328;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QPushButton {{
    background: #121a16;
    color: #c8e6d4;
    border: 1px solid #2a4034;
    border-radius: 2px;
    padding: 4px 12px;
    font-weight: 500;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QPushButton:hover {{
    border-color: #41f2a0;
    color: #41f2a0;
    background: #143028;
}}
QPushButton:pressed {{ background: #0a1812; }}
QPushButton#primary {{
    background: #41f2a0;
    color: #041008;
    border: 1px solid #41f2a0;
    font-weight: 700;
    letter-spacing: 0.5px;
}}
QPushButton#primary:hover {{ background: #6affb8; border-color: #6affb8; color: #041008; }}
QPushButton#primary:disabled {{ background: #1e3328; color: #3a5a4a; border-color: #1e3328; }}
QPushButton#danger {{
    background: #2a1010;
    color: #ff8a8a;
    border: 1px solid #6a3030;
    font-weight: 600;
}}
QPushButton#danger:hover {{ background: #3a1818; border-color: #ff6b6b; color: #ff6b6b; }}
QPushButton#recording {{
    background: #3a1010;
    color: #ff8a8a;
    border: 1px solid #ff6b6b;
}}
QLabel#brand {{
    color: #41f2a0;
    font-weight: 700;
    font-size: 12px;
    font-family: {_STATUS_FONT};
    letter-spacing: 0.3px;
}}
QLabel#muted {{
    color: #5a7a68;
    font-size: 11px;
    font-family: {_UI_FONT};
}}
QDialog QLabel {{
    font-size: 12px;
}}
QDialog QCheckBox {{
    font-size: 12px;
}}
QGroupBox {{
    font-size: 13px;
    font-weight: 600;
    margin-top: 10px;
    padding-top: 10px;
    border: 1px solid #1e3328;
    border-radius: 4px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}}
QToolTip {{
    background: #0c1210;
    color: #41f2a0;
    border: 1px solid #1e3328;
    padding: 4px 8px;
    font-family: {_UI_FONT};
}}
"""

_DAY_QSS = f"""
* {{ font-family: {_UI_FONT}; }}
QMainWindow, QDialog, QWidget {{
    background: #e6ecea;
    color: #0e1a14;
}}
QMenuBar {{
    background: #d8e2de;
    color: #0e1a14;
    border-bottom: 1px solid #b8c8c0;
}}
QMenuBar::item {{ padding: 4px 10px; }}
QMenuBar::item:selected {{ background: #c4d8ce; color: #0a6b4a; }}
QMenu {{
    background: #eef4f1;
    color: #0e1a14;
    border: 1px solid #b8c8c0;
    padding: 4px;
}}
QMenu::item {{ padding: 6px 18px; }}
QMenu::item:selected {{ background: #c4d8ce; color: #0a6b4a; }}
QMenu::separator {{ height: 1px; background: #b8c8c0; margin: 4px 8px; }}
QToolBar {{
    background: #d8e2de;
    border-bottom: 1px solid #b8c8c0;
    spacing: 10px;
    padding: 8px 12px;
}}
QStatusBar {{
    background: #d8e2de;
    color: #5a6e66;
    border-top: 1px solid #b8c8c0;
    font-family: {_STATUS_FONT};
    font-size: 11px;
}}
QStatusBar QLabel {{ color: #5a6e66; font-family: {_STATUS_FONT}; font-size: 11px; }}
QSplitter::handle {{ background: #b8c8c0; width: 1px; height: 1px; }}
QListWidget {{
    background: #eef4f1;
    border: 1px solid #b8c8c0;
    outline: none;
    color: #0e1a14;
    border-radius: 2px;
    font-family: {_UI_FONT};
}}
QListWidget::item {{
    padding: 8px 10px;
    border-bottom: 1px solid #d4e0da;
}}
QListWidget::item:hover {{ background: #e0ebe6; }}
QListWidget::item:selected {{
    background: #c4d8ce;
    color: #0a6b4a;
    border-left: 2px solid #0a6b4a;
}}
QPlainTextEdit, QTextEdit {{
    background: #f7faf8;
    color: #0e1a14;
    border: 1px solid #b8c8c0;
    border-radius: 2px;
    padding: 8px 10px;
    selection-background-color: #c4d8ce;
    selection-color: #0a6b4a;
    font-family: {_UI_FONT};
    font-size: 13px;
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: #f7faf8;
    color: #0e1a14;
    border: 1px solid #b8c8c0;
    border-radius: 2px;
    padding: 3px 8px;
    min-height: 26px;
    selection-background-color: #c4d8ce;
    selection-color: #0a6b4a;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QComboBox:hover, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: #0a6b4a;
}}
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: #0a6b4a;
}}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: #eef4f1;
    color: #0e1a14;
    selection-background-color: #c4d8ce;
    selection-color: #0a6b4a;
    border: 1px solid #b8c8c0;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QPushButton {{
    background: #e0ebe6;
    color: #0e1a14;
    border: 1px solid #a8bcb4;
    border-radius: 2px;
    padding: 4px 12px;
    font-weight: 500;
    font-family: {_UI_FONT};
    font-size: 12px;
}}
QPushButton:hover {{
    border-color: #0a6b4a;
    color: #0a6b4a;
    background: #d0e4da;
}}
QPushButton#primary {{
    background: #0a6b4a;
    color: #f0faf6;
    border: 1px solid #0a6b4a;
    font-weight: 700;
    letter-spacing: 0.5px;
}}
QPushButton#primary:hover {{ background: #0c8258; }}
QPushButton#primary:disabled {{ background: #b8c8c0; color: #7a8e86; border-color: #b8c8c0; }}
QPushButton#danger {{
    background: #f0d8d8;
    color: #a02020;
    border: 1px solid #d09090;
    font-weight: 600;
}}
QPushButton#danger:hover {{ background: #e8c0c0; border-color: #c43030; }}
QPushButton#recording {{
    background: #e8c0c0;
    color: #a02020;
    border: 1px solid #c43030;
}}
QLabel#brand {{
    color: #0a6b4a;
    font-weight: 700;
    font-size: 12px;
    font-family: {_STATUS_FONT};
    letter-spacing: 0.3px;
}}
QLabel#muted {{
    color: #5a6e66;
    font-size: 11px;
    font-family: {_UI_FONT};
}}
QDialog QLabel {{
    font-size: 12px;
}}
QDialog QCheckBox {{
    font-size: 12px;
}}
QGroupBox {{
    font-size: 13px;
    font-weight: 600;
    margin-top: 10px;
    padding-top: 10px;
    border: 1px solid #b8c8c0;
    border-radius: 4px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}}
QFrame#sidebar {{
    background: #dce6e2;
    border-right: 1px solid #b8c8c0;
}}
QCheckBox {{ color: #0e1a14; spacing: 8px; }}
QCheckBox::indicator {{
    width: 14px; height: 14px;
    border: 1px solid #a8bcb4;
    background: #f7faf8;
    border-radius: 2px;
}}
QCheckBox::indicator:checked {{
    background: #0a6b4a;
    border-color: #0a6b4a;
}}
QListWidget#profiles {{
    background: #f7faf8;
    border: 1px solid #b8c8c0;
    border-radius: 2px;
}}
QScrollBar:vertical {{
    background: #e6ecea;
    width: 8px;
}}
QScrollBar::handle:vertical {{
    background: #b8c8c0;
    min-height: 24px;
    border-radius: 2px;
}}
QScrollBar::handle:vertical:hover {{ background: #8aa498; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{
    background: #e6ecea;
    height: 8px;
}}
QScrollBar::handle:horizontal {{
    background: #b8c8c0;
    min-width: 24px;
    border-radius: 2px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QToolTip {{
    background: #eef4f1;
    color: #0a6b4a;
    border: 1px solid #b8c8c0;
    padding: 4px 8px;
    font-family: {_UI_FONT};
}}
"""

_SHEETS = {NIGHT: _NIGHT_QSS, DAY: _DAY_QSS}


def normalize(theme: str | None) -> str:
    return DAY if theme == DAY else NIGHT


def stylesheet(theme: str | None) -> str:
    return _SHEETS[normalize(theme)]


def chat_colors(theme: str | None) -> dict[str, str]:
    return CHAT[normalize(theme)]


def apply_to_app(theme: str | None) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(stylesheet(theme))


def simple_palette(theme: str | None) -> dict[str, str]:
    """Colors for the walkie / simple-mode pane (aligned with mobile)."""
    if normalize(theme) == DAY:
        return {
            "bg_top": "#e6ecea",
            "bg_mid": "#d8e2de",
            "bg_bottom": "#eef4f1",
            "brand": "#0a6b4a",
            "muted": "#5a6e66",
            "grille": "#a8bcb4",
            "ring": "#8aa498",
            "ptt_face": "#c4d8ce",
            "ptt_idle": "#b0c8bc",
            "ptt_active": "#0c8258",
            "ptt_active_ring": "#0a6b4a",
            "ptt_busy": "#a8b8b0",
            "mic_icon": "#0e1a14",
            "log_bg": "#ccf2f6f4",
            "log_fg": "#0e1a14",
        }
    return {
        "bg_top": "#0a100e",
        "bg_mid": "#121a16",
        "bg_bottom": "#070b09",
        "brand": "#41f2a0",
        "muted": "#5a7a68",
        "grille": "#1e3328",
        "ring": "#2a4034",
        "ptt_face": "#1a2e24",
        "ptt_idle": "#0c1210",
        "ptt_active": "#0c8258",
        "ptt_active_ring": "#064028",
        "ptt_busy": "#243028",
        "mic_icon": "#c8e6d4",
        "log_bg": "#cc050806",
        "log_fg": "#c8e6d4",
    }

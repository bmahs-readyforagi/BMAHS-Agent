# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the macOS desktop app (Qt + local Whisper)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parents[1]
ENTRY = str(SPEC_DIR / "entry.py")
ICON = SPEC_DIR / "app.icns"

datas = []
binaries = []
hiddenimports = [
    "bmahs",
    "bmahs.desktop",
    "bmahs.desktop.app",
    "bmahs.desktop.window",
    "bmahs.desktop.bridge",
    "bmahs.desktop.session",
    "bmahs.desktop.voice",
    "bmahs.desktop.mirror",
    "bmahs.desktop.theme",
    "bmahs.desktop.names",
    "bmahs.desktop.i18n",
    "bmahs.desktop.simple_mode",
    "bmahs.agent",
    "bmahs.agent.stt",
    "bmahs.agent.config",
    "bmahs.agent.llm",
    "bmahs.agent.runtime",
    "bmahs.agent.tools",
    "bmahs.agent.locale",
    "bmahs.agent.script",
    "bmahs.agent.soul",
    "zeroconf",
    "sounddevice",
    "yaml",
    "httpx",
    "pydantic",
    "pydantic_settings",
    "AppKit",
    "Foundation",
    "AVFoundation",
    # Local speech (Apple Silicon)
    "mlx",
    "mlx.core",
    "mlx.nn",
    "mlx.utils",
    "mlx_whisper",
    "mlx_whisper.transcribe",
    "mlx_whisper.audio",
    "mlx_whisper.load_models",
    "mlx_whisper.decoding",
    "mlx_whisper.tokenizer",
    "mlx_whisper.timing",
    "mlx_whisper.whisper",
    "numba",
    "llvmlite",
    "tiktoken",
    "huggingface_hub",
    "scipy",
    "scipy.signal",
    "tqdm",
    "more_itertools",
]
# Pull every bmahs.* submodule so a single bad analysis pass cannot drop stt/etc.
try:
    hiddenimports += collect_submodules("bmahs")
except Exception:
    pass

try:
    datas += collect_data_files("zeroconf")
except Exception:
    pass

try:
    datas += collect_data_files("mlx_whisper")
except Exception:
    pass

try:
    binaries += collect_dynamic_libs("mlx")
except Exception:
    pass

# MLX Metal shader archive (not always picked up as a binary).
try:
    import importlib.util

    _mlx_spec = importlib.util.find_spec("mlx")
    _mlx_roots = list(_mlx_spec.submodule_search_locations or []) if _mlx_spec else []
    for _root in _mlx_roots:
        _mlx_lib = Path(_root) / "lib"
        _metallib = _mlx_lib / "mlx.metallib"
        if _metallib.is_file():
            datas.append((str(_metallib), "mlx/lib"))
        for name in ("libmlx.dylib", "libjaccl.dylib"):
            path = _mlx_lib / name
            if path.is_file() and not any(str(path) == str(src) for src, _dest in binaries):
                binaries.append((str(path), "mlx/lib"))
except Exception:
    pass

# Shared app icon used by make_icon() at runtime.
icon_png = ROOT / "bmahs" / "desktop" / "assets" / "app_icon.png"
if icon_png.is_file():
    datas.append((str(icon_png), "bmahs/desktop/assets"))

soul_md = ROOT / "bmahs" / "agent" / "bmahs.md"
if soul_md.is_file():
    datas.append((str(soul_md), "bmahs/agent"))

# Keep torch out (huge); mlx-whisper's MLX path does not need it.
# Drop unused Qt modules.
excludes = [
    "torch",
    "torchvision",
    "torchaudio",
    "mlx_whisper.torch_whisper",
    "tensorflow",
    "tensorboard",
    "matplotlib",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "pandas",
    "cv2",
    "sklearn",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtWebView",
    "PySide6.QtXml",
    "PySide6.scripts",
]

a = Analysis(
    [ENTRY],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="bmahs",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=True,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="bmahs",
)

# 版本号以 bmahs/__init__.py 为单一来源，避免打包版与源码脱节。
import re as _re

_APP_VERSION = _re.search(
    r'__version__\s*=\s*["\']([^"\']+)["\']',
    (ROOT / "bmahs" / "__init__.py").read_text(encoding="utf-8"),
).group(1)

app = BUNDLE(
    coll,
    name="BMAHS-Agent.app",
    icon=str(ICON) if ICON.exists() else None,
    bundle_identifier="local.bmahs.agent",
    version=_APP_VERSION,
    info_plist={
        "CFBundleDisplayName": "基于大模型的硬件控制智能体",
        "CFBundleName": "BMAHS智能体",
        "CFBundleShortVersionString": _APP_VERSION,
        "CFBundleVersion": _APP_VERSION,
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "用于语音输入，把说话内容转成文字发给智能体。",
        "NSSpeechRecognitionUsageDescription": "用于在本机把语音识别成文字。",
        "NSAudioCaptureUsageDescription": "用于语音输入录音。",
        "NSPrincipalClass": "NSApplication",
    },
)

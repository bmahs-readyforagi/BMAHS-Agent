#!/usr/bin/env python3
"""Build app.icns from the shared desktop app icon PNG."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "bmahs" / "desktop" / "assets" / "app_icon.png"
OUT = Path(__file__).resolve().parent / "app.icns"
SIZES = (16, 32, 64, 128, 256, 512, 1024)


def _rounded(source: QImage, size: int) -> QImage:
    scaled = source.scaled(
        size,
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    out = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    radius = size * 0.2237
    path = QPainterPath()
    path.addRoundedRect(0, 0, float(size), float(size), radius, radius)
    painter.setClipPath(path)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return out


def main() -> int:
    if not SRC.is_file():
        print(f"missing icon source: {SRC}", file=sys.stderr)
        return 1
    source = QImage(str(SRC))
    if source.isNull():
        print(f"failed to read icon: {SRC}", file=sys.stderr)
        return 1
    work = Path(tempfile.mkdtemp(prefix="bmahs-icon-"))
    try:
        iconset = work / "AppIcon.iconset"
        iconset.mkdir()
        for size in SIZES:
            _rounded(source, size).save(str(iconset / f"icon_{size}x{size}.png"))
            if size <= 512:
                _rounded(source, size * 2).save(str(iconset / f"icon_{size}x{size}@2x.png"))
        OUT.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset), "-o", str(OUT)],
            check=True,
        )
        print(f"wrote {OUT}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication(sys.argv[:1])
    raise SystemExit(main())

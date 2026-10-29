"""PyInstaller entry: launch the desktop app."""

from __future__ import annotations

import sys


def main() -> int:
    from bmahs.desktop.app import run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())

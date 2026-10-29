from __future__ import annotations

from bmahs.desktop.window import normalize_mirror_placement


def test_normalize_mirror_placement() -> None:
    assert normalize_mirror_placement(None) == "right"
    assert normalize_mirror_placement("LEFT") == "left"
    assert normalize_mirror_placement("中间") == "middle"
    assert normalize_mirror_placement("center") == "middle"
    assert normalize_mirror_placement("悬浮") == "float"
    assert normalize_mirror_placement("nope") == "right"

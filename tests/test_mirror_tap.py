from bmahs.desktop.mirror import fit_inside, map_mirror_tap


def test_fit_letterbox_top_and_bottom() -> None:
    # 720×1440 image in a taller pane: fill width, pad Y.
    x, y, w, h = fit_inside(720, 1440, 0, 0, 360, 900)
    assert (x, w, h) == (0, 360, 720)
    assert y == (900 - 720) // 2


def test_map_center() -> None:
    dest = (0, 0, 360, 720)
    assert map_mirror_tap(180, 360, dest, 720, 1440) == (360, 720)


def test_map_uses_letterbox_origin() -> None:
    dest = fit_inside(720, 1440, 0, 0, 360, 900)
    # Top pixel of the drawn image, not the widget.
    assert map_mirror_tap(180, dest[1], dest, 720, 1440) == (360, 0)
    assert map_mirror_tap(180, dest[1] - 1, dest, 720, 1440) is None


def test_stale_header_must_not_stretch_y() -> None:
    """Device sent a 720×360 JPEG but labeled the frame 720×1440."""
    dest = fit_inside(720, 360, 0, 0, 360, 900)
    mapped = map_mirror_tap(180, dest[1] + dest[3] - 1, dest, 720, 360)
    assert mapped is not None
    assert mapped[1] >= 350
    # Old code multiplied by header height 1440 and landed near the bottom
    # of a 1440-tall space — far below the tap the user saw.
    stretched = map_mirror_tap(180, dest[1] + dest[3] - 1, dest, 720, 1440)
    assert stretched is not None
    assert stretched[1] >= 1400

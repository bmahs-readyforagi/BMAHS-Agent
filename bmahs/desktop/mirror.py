"""Map mirror clicks onto the current JPEG frame (bmahs/1.2 §4.9.5)."""

from __future__ import annotations


def fit_inside(
    src_w: int,
    src_h: int,
    box_x: int,
    box_y: int,
    box_w: int,
    box_h: int,
) -> tuple[int, int, int, int]:
    """Letterbox `src` into `box`; returns dest (x, y, w, h)."""
    if src_w <= 0 or src_h <= 0 or box_w <= 0 or box_h <= 0:
        return 0, 0, 0, 0
    scale = min(box_w / src_w, box_h / src_h)
    width = max(1, int(src_w * scale))
    height = max(1, int(src_h * scale))
    x = box_x + (box_w - width) // 2
    y = box_y + (box_h - height) // 2
    return x, y, width, height


def map_mirror_tap(
    px: float,
    py: float,
    dest: tuple[int, int, int, int],
    frame_w: int,
    frame_h: int,
) -> tuple[int, int] | None:
    """Widget click → pixel in the current frame. Origin top-left.

    `frame_w` / `frame_h` must be the decoded JPEG size (what is drawn),
    not a stale ui.start header. Devices that put 720×1440 in every frame
    header while sending a shorter JPEG would otherwise stretch Y downward.
    """
    dx, dy, dw, dh = dest
    if dw <= 0 or dh <= 0 or frame_w <= 0 or frame_h <= 0:
        return None
    if px < dx or py < dy or px >= dx + dw or py >= dy + dh:
        return None
    x = int((px - dx) * frame_w / dw)
    y = int((py - dy) * frame_h / dh)
    x = min(frame_w - 1, max(0, x))
    y = min(frame_h - 1, max(0, y))
    return x, y

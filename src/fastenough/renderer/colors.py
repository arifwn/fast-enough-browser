"""The colour reductions terminal output needs, from RGB to xterm palettes.

Loads no part of the engine (ADR 0043).
"""

from __future__ import annotations

__all__ = ["DEPTHS", "nearest_16", "nearest_256"]

DEPTHS = ("truecolor", "256", "16", "none")

# Standard xterm 16-color palette: (SGR_fg, SGR_bg, (r, g, b))
_XTERM_16: tuple[tuple[int, int, tuple[int, int, int]], ...] = (
    (30, 40, (0, 0, 0)),
    (31, 41, (205, 0, 0)),
    (32, 42, (0, 205, 0)),
    (33, 43, (205, 205, 0)),
    (34, 44, (0, 0, 238)),
    (35, 45, (205, 0, 205)),
    (36, 46, (0, 205, 205)),
    (37, 47, (229, 229, 229)),
    (90, 100, (127, 127, 127)),
    (91, 101, (255, 0, 0)),
    (92, 102, (0, 255, 0)),
    (93, 103, (255, 255, 0)),
    (94, 104, (92, 92, 255)),
    (95, 105, (255, 0, 255)),
    (96, 106, (0, 255, 255)),
    (97, 107, (255, 255, 255)),
)

_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)


def _build_256_palette() -> tuple[tuple[int, tuple[int, int, int]], ...]:
    entries: list[tuple[int, tuple[int, int, int]]] = []
    idx = 16
    for r in _CUBE_LEVELS:
        for g in _CUBE_LEVELS:
            for b in _CUBE_LEVELS:
                entries.append((idx, (r, g, b)))
                idx += 1
    for i in range(24):
        v = 8 + 10 * i
        entries.append((232 + i, (v, v, v)))
    return tuple(entries)


_XTERM_256 = _build_256_palette()


def nearest_256(rgb: tuple[int, int, int]) -> int:
    """Return the nearest xterm-256 index (16..255) by squared RGB distance."""
    r, g, b = rgb
    best_idx = 16
    best_dist = 1 << 30
    for idx, (pr, pg, pb) in _XTERM_256:
        dr = r - pr
        dg = g - pg
        db = b - pb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best_idx = idx
            if dist == 0:
                break
    return best_idx


def nearest_16(rgb: tuple[int, int, int]) -> tuple[int, int]:
    """Return ``(sgr_fg, sgr_bg)`` for the nearest xterm 16-color palette entry."""
    r, g, b = rgb
    best_fg = 30
    best_bg = 40
    best_dist = 1 << 30
    for fg_code, bg_code, (pr, pg, pb) in _XTERM_16:
        dr = r - pr
        dg = g - pg
        db = b - pb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best_fg = fg_code
            best_bg = bg_code
            if dist == 0:
                break
    return best_fg, best_bg

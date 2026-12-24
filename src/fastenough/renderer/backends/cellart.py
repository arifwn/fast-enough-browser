"""Images as character-cell art (step 1c, ADR 0012).

Resamples a decoded :class:`~fastenough.renderer.images.Image` to a cell
grid's sample resolution using a deterministic integer box filter and renders
it as styled :class:`~fastenough.renderer.backends.text.Cell` rows using one
of five art methods:

- ``"halfblocks"``: ``▀`` / ``▄`` (1x2 samples per cell, fg + bg RGB).
- ``"quadrants"``: Unicode Block Elements U+2580..U+259F (2x2 samples per cell).
- ``"sextants"``: Symbols for Legacy Computing U+1FB00..U+1FB3B plus
  ``" "``, ``"▌"``, ``"▐"``, ``"█"`` (2x3 samples per cell).
- ``"braille"``: Braille Patterns U+2800..U+28FF with 4x4 ordered Bayer
  dithering (2x4 dots per cell, dark samples set dots).
- ``"ascii"``: 10-level brightness ramp ``" .:-=+*#%@"`` (dark characters
  for dark samples on a light page; transparent samples stay ``" "``).

Samples with alpha ``< 128`` are treated as transparent and preserve
``background`` instead of painting black.
"""

from __future__ import annotations

from collections.abc import Callable

from ..grid import Cell
from ..images import Image

__all__ = [
    "VALID_IMAGE_METHODS",
    "render_image_cells",
]

VALID_IMAGE_METHODS: frozenset[str] = frozenset(
    {
        "halfblocks",
        "quadrants",
        "sextants",
        "braille",
        "ascii",
        "alt",
        "none",
    }
)

_ASCII_RAMP = " .:-=+*#%@"

_QUADRANT_CHARS: tuple[str, ...] = (
    " ",
    "\u2598",  # 1: TL
    "\u259d",  # 2: TR
    "\u2580",  # 3: TL+TR
    "\u2596",  # 4: BL
    "\u258c",  # 5: TL+BL
    "\u259e",  # 6: TR+BL
    "\u259b",  # 7: TL+TR+BL
    "\u2597",  # 8: BR
    "\u259a",  # 9: TL+BR
    "\u2590",  # 10: TR+BR
    "\u259c",  # 11: TL+TR+BR
    "\u2584",  # 12: BL+BR
    "\u2599",  # 13: TL+BL+BR
    "\u259f",  # 14: TR+BL+BR
    "\u2588",  # 15: all
)


# 6-bit mask in row-major order:
#   bit 0 (1):  (0,0)  bit 1 (2):  (1,0)
#   bit 2 (4):  (0,1)  bit 3 (8):  (1,1)
#   bit 4 (16): (0,2)  bit 5 (32): (1,2)
# Masks 0 (" "), 21 ("▌"), 42 ("▐"), 63 ("█") live outside U+1FB00..U+1FB3B.
def _build_sextant_table() -> tuple[str, ...]:
    table: list[str] = [""] * 64
    table[0] = " "
    table[21] = "\u258c"
    table[42] = "\u2590"
    table[63] = "\u2588"
    cp = 0x1FB00
    for mask in range(1, 63):
        if mask in (21, 42):
            continue
        table[mask] = chr(cp)
        cp += 1
    return tuple(table)


_SEXTANT_CHARS: tuple[str, ...] = _build_sextant_table()

_BRAILLE_BITS: tuple[tuple[int, int], ...] = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

_BAYER_4X4: tuple[tuple[int, int, int, int], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def _sample_grid(
    image: Image,
    sw: int,
    sh: int,
    ox: int = 0,
    oy: int = 0,
    w: int | None = None,
    h: int | None = None,
    tick: Callable[[], object] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Resample ``image`` to ``sw x sh`` using an integer premultiplied box filter.

    Only the ``w x h`` window at sample ``(ox, oy)`` is computed and
    returned (row-major), so the cost follows the window, never the full
    sample grid: an image scaled to ``1e9px`` costs what its visible cells
    cost.
    """
    iw = image.width
    ih = image.height
    rgba = image.rgba
    src_stride = iw * 4
    if w is None:
        w = sw - ox
    if h is None:
        h = sh - oy

    x_ranges: list[tuple[int, int]] = []
    for sx in range(ox, ox + w):
        x0 = (sx * iw) // sw
        x1 = ((sx + 1) * iw + sw - 1) // sw
        if x1 <= x0:
            x1 = x0 + 1
        x1 = min(x1, iw)
        x_ranges.append((x0, x1))

    y_ranges: list[tuple[int, int]] = []
    for sy in range(oy, oy + h):
        y0 = (sy * ih) // sh
        y1 = ((sy + 1) * ih + sh - 1) // sh
        if y1 <= y0:
            y1 = y0 + 1
        y1 = min(y1, ih)
        y_ranges.append((y0, y1))

    samples: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (w * h)
    for sy, (y0, y1) in enumerate(y_ranges):
        if tick is not None:
            tick()
        row_out = sy * w
        for sx, (x0, x1) in enumerate(x_ranges):
            cnt = (y1 - y0) * (x1 - x0)
            r_acc = g_acc = b_acc = a_acc = 0
            for iy in range(y0, y1):
                base = iy * src_stride
                for ix in range(x0, x1):
                    p = base + ix * 4
                    a = rgba[p + 3]
                    if a:
                        r_acc += rgba[p] * a
                        g_acc += rgba[p + 1] * a
                        b_acc += rgba[p + 2] * a
                        a_acc += a
            if a_acc == 0:
                continue
            out_a = (a_acc + (cnt >> 1)) // cnt
            half_a = a_acc >> 1
            r = min(255, (r_acc + half_a) // a_acc)
            g = min(255, (g_acc + half_a) // a_acc)
            b = min(255, (b_acc + half_a) // a_acc)
            samples[row_out + sx] = (r, g, b, min(255, out_a))
    return samples


def _split_block_cell(
    block_samples: list[tuple[int, int, int, int]],
    chars: tuple[str, ...],
    background: tuple[int, int, int] | None,
    color: bool,
    link: str | None,
) -> Cell:
    """Split a 2x2 or 2x3 sample block into foreground/background groups."""
    opaque_indices = [i for i, s in enumerate(block_samples) if s[3] >= 128]
    if not opaque_indices:
        return Cell(" ", None, background, link=link)

    n_samples = len(block_samples)
    if len(opaque_indices) < n_samples:
        mask = 0
        r_sum = g_sum = b_sum = 0
        for i in opaque_indices:
            mask |= 1 << i
            r, g, b, _ = block_samples[i]
            r_sum += r
            g_sum += g
            b_sum += b
        cnt = len(opaque_indices)
        fg = (r_sum // cnt, g_sum // cnt, b_sum // cnt) if color else None
        return Cell(chars[mask], fg, background, link=link)

    lums = [(299 * r + 587 * g + 114 * b) // 1000 for r, g, b, _ in block_samples]
    mean_lum = sum(lums) // n_samples
    mask = 0
    fg_r = fg_g = fg_b = fg_cnt = 0
    bg_r = bg_g = bg_b = bg_cnt = 0
    for i, (r, g, b, _) in enumerate(block_samples):
        if lums[i] >= mean_lum:
            mask |= 1 << i
            fg_r += r
            fg_g += g
            fg_b += b
            fg_cnt += 1
        else:
            bg_r += r
            bg_g += g
            bg_b += b
            bg_cnt += 1

    all_mask = (1 << n_samples) - 1
    if mask == 0:
        bg = (bg_r // bg_cnt, bg_g // bg_cnt, bg_b // bg_cnt) if color else background
        return Cell(" ", None, bg, link=link)
    if mask == all_mask:
        fg = (fg_r // fg_cnt, fg_g // fg_cnt, fg_b // fg_cnt) if color else None
        return Cell(chars[all_mask], fg, background, link=link)
    fg = (fg_r // fg_cnt, fg_g // fg_cnt, fg_b // fg_cnt) if color else None
    bg = (bg_r // bg_cnt, bg_g // bg_cnt, bg_b // bg_cnt) if color else background
    return Cell(chars[mask], fg, bg, link=link)


def render_image_cells(
    image: Image,
    columns: int,
    rows: int,
    *,
    method: str = "halfblocks",
    background: tuple[int, int, int] | None = None,
    color: bool = True,
    link: str | None = None,
    window: tuple[int, int, int, int] | None = None,
    tick: Callable[[], object] | None = None,
) -> list[list[Cell]]:
    """Render ``image`` into a ``rows x columns`` grid of styled :class:`Cell`s.

    ``window`` is ``(column, row, columns, rows)``: render only that part of
    the full ``rows x columns`` cell box (the visible part of a clipped
    image), at the same scale and with the same dithering phase as the whole
    image. The result then has the window's size.

    ``tick`` is called for each row of samples taken from ``image``.
    """
    if method not in VALID_IMAGE_METHODS:
        raise ValueError(f"Unknown image method: {method!r}")
    if (
        columns <= 0
        or rows <= 0
        or image.width <= 0
        or image.height <= 0
        or method in ("alt", "none")
    ):
        return []
    full_columns, full_rows = columns, rows
    wc, wr = 0, 0
    if window is not None:
        wc, wr, columns, rows = window
        if (
            wc < 0
            or wr < 0
            or columns <= 0
            or rows <= 0
            or wc + columns > full_columns
            or wr + rows > full_rows
        ):
            raise ValueError(f"window {window!r} is outside {full_columns}x{full_rows}")

    if method == "halfblocks":
        samples = _sample_grid(
            image, full_columns, full_rows * 2, wc, wr * 2, columns, rows * 2, tick=tick
        )
        grid: list[list[Cell]] = []
        for r in range(rows):
            top_off = (r * 2) * columns
            bot_off = top_off + columns
            row_cells: list[Cell] = []
            for c in range(columns):
                r0, g0, b0, a0 = samples[top_off + c]
                r1, g1, b1, a1 = samples[bot_off + c]
                t_ok = a0 >= 128
                b_ok = a1 >= 128
                if not t_ok and not b_ok:
                    row_cells.append(Cell(" ", None, background, link=link))
                elif t_ok and not b_ok:
                    row_cells.append(
                        Cell(
                            "\u2580",
                            (r0, g0, b0) if color else None,
                            background,
                            link=link,
                        )
                    )
                elif not t_ok and b_ok:
                    row_cells.append(
                        Cell(
                            "\u2584",
                            (r1, g1, b1) if color else None,
                            background,
                            link=link,
                        )
                    )
                else:
                    row_cells.append(
                        Cell(
                            "\u2580",
                            (r0, g0, b0) if color else None,
                            (r1, g1, b1) if color else background,
                            link=link,
                        )
                    )
            grid.append(row_cells)
        return grid

    if method == "quadrants":
        sw = columns * 2
        samples = _sample_grid(
            image,
            full_columns * 2,
            full_rows * 2,
            wc * 2,
            wr * 2,
            sw,
            rows * 2,
            tick=tick,
        )
        grid = []
        for r in range(rows):
            y0 = r * 2
            row_cells = []
            for c in range(columns):
                x0 = c * 2
                blk = [
                    samples[y0 * sw + x0],
                    samples[y0 * sw + x0 + 1],
                    samples[(y0 + 1) * sw + x0],
                    samples[(y0 + 1) * sw + x0 + 1],
                ]
                row_cells.append(
                    _split_block_cell(blk, _QUADRANT_CHARS, background, color, link)
                )
            grid.append(row_cells)
        return grid

    if method == "sextants":
        sw = columns * 2
        samples = _sample_grid(
            image,
            full_columns * 2,
            full_rows * 3,
            wc * 2,
            wr * 3,
            sw,
            rows * 3,
            tick=tick,
        )
        grid = []
        for r in range(rows):
            y0 = r * 3
            row_cells = []
            for c in range(columns):
                x0 = c * 2
                blk = [
                    samples[y0 * sw + x0],
                    samples[y0 * sw + x0 + 1],
                    samples[(y0 + 1) * sw + x0],
                    samples[(y0 + 1) * sw + x0 + 1],
                    samples[(y0 + 2) * sw + x0],
                    samples[(y0 + 2) * sw + x0 + 1],
                ]
                row_cells.append(
                    _split_block_cell(blk, _SEXTANT_CHARS, background, color, link)
                )
            grid.append(row_cells)
        return grid

    if method == "braille":
        sw = columns * 2
        samples = _sample_grid(
            image,
            full_columns * 2,
            full_rows * 4,
            wc * 2,
            wr * 4,
            sw,
            rows * 4,
            tick=tick,
        )
        grid = []
        for r in range(rows):
            y0 = r * 4
            row_cells = []
            for c in range(columns):
                x0 = c * 2
                mask = 0
                r_sum = g_sum = b_sum = cnt = 0
                for dy in range(4):
                    sy = y0 + dy
                    bayer_row = _BAYER_4X4[(sy + wr * 4) & 3]
                    row_off = sy * sw
                    bits = _BRAILLE_BITS[dy]
                    for dx in range(2):
                        sx = x0 + dx
                        sr, sg, sb, sa = samples[row_off + sx]
                        if sa >= 128:
                            lum = (299 * sr + 587 * sg + 114 * sb) // 1000
                            thresh = bayer_row[(sx + wc * 2) & 3] * 16 + 8
                            if lum < thresh:
                                mask |= bits[dx]
                                r_sum += sr
                                g_sum += sg
                                b_sum += sb
                                cnt += 1
                if mask == 0:
                    row_cells.append(Cell(" ", None, background, link=link))
                else:
                    fg = (r_sum // cnt, g_sum // cnt, b_sum // cnt) if color else None
                    row_cells.append(
                        Cell(chr(0x2800 | mask), fg, background, link=link)
                    )
            grid.append(row_cells)
        return grid

    # method == "ascii"
    samples = _sample_grid(
        image, full_columns, full_rows, wc, wr, columns, rows, tick=tick
    )
    grid = []
    for r in range(rows):
        row_off = r * columns
        row_cells = []
        for c in range(columns):
            sr, sg, sb, sa = samples[row_off + c]
            if sa < 128:
                row_cells.append(Cell(" ", None, background, link=link))
            else:
                lum = (299 * sr + 587 * sg + 114 * sb) // 1000
                idx = ((255 - lum) * 9 + 127) // 255
                row_cells.append(
                    Cell(
                        _ASCII_RAMP[idx],
                        (sr, sg, sb) if color else None,
                        background,
                        link=link,
                    )
                )
        grid.append(row_cells)
    return grid

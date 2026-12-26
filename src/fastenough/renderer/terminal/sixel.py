"""Sixel graphics encoder (step 1d, ADR 0017).

Palette quantization via deterministic median cut (with an exact-palette fast
path when the image already has at most ``colors`` distinct opaque colors) and
optional 4x4 ordered Bayer dithering, followed by 6-pixel band encoding with
``!n`` run-length encoding. Supported by foot, xterm (VT340 mode), Windows
Terminal 1.22+, Konsole and mlterm.
"""

from __future__ import annotations

import re
import sys
from collections import Counter

from ..geometry import Rect
from ..images import Image, scale_image

__all__ = ["DEFAULT_MAX_PIXELS", "encode_sixel"]

DEFAULT_MAX_PIXELS = 16_000_000

# Maps sixel bitmasks 0..63 -> ASCII '?'..'~' (63..126); bytes >= 64 are unused.
_SIXEL_TRANS = bytes(range(63, 127)) + bytes(192)
_RLE_RE = re.compile(rb"(.)\1{3,}")

# Standard 4x4 Bayer matrix values (0..15).
_BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def _rle_sub(match: re.Match[bytes]) -> bytes:
    span = match.end() - match.start()
    return b"!" + str(span).encode("ascii") + match.group(1)


class _KDNode:
    __slots__ = ("axis", "color", "index", "left", "right", "split")

    def __init__(
        self,
        axis: int,
        split: int,
        color: tuple[int, int, int],
        index: int,
        left: _KDNode | None,
        right: _KDNode | None,
    ) -> None:
        self.axis = axis
        self.split = split
        self.color = color
        self.index = index
        self.left = left
        self.right = right


def _build_kd_tree(
    items: list[tuple[tuple[int, int, int], int]], depth: int = 0
) -> _KDNode | None:
    if not items:
        return None
    axis = depth % 3
    items.sort(key=lambda item: (item[0][axis], item[1]))
    mid = len(items) >> 1
    color, idx = items[mid]
    return _KDNode(
        axis=axis,
        split=color[axis],
        color=color,
        index=idx,
        left=_build_kd_tree(items[:mid], depth + 1),
        right=_build_kd_tree(items[mid + 1 :], depth + 1),
    )


def _kd_nearest(root: _KDNode, r: int, g: int, b: int) -> int:
    best_idx = root.index
    best_dist = 1 << 30
    target = (r, g, b)
    stack: list[_KDNode] = [root]
    while stack:
        node = stack.pop()
        cr, cg, cb = node.color
        dr = r - cr
        dg = g - cg
        db = b - cb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist or (dist == best_dist and node.index < best_idx):
            best_dist = dist
            best_idx = node.index
            if dist == 0:
                break
        diff = target[node.axis] - node.split
        near, far = (node.left, node.right) if diff <= 0 else (node.right, node.left)
        if far is not None and diff * diff <= best_dist:
            stack.append(far)
        if near is not None:
            stack.append(near)
    return best_idx


def _median_cut_palette(
    hist: dict[int, list[int]], max_colors: int
) -> list[tuple[int, int, int]]:
    # Each entry: (key, count, sr, sg, sb, r8, g8, b8)
    bins: list[tuple[int, int, int, int, int, int, int, int]] = []
    for key in sorted(hist):
        cnt, sr, sg, sb = hist[key]
        bins.append(
            (
                key,
                cnt,
                sr,
                sg,
                sb,
                ((key >> 10) & 31) << 3,
                ((key >> 5) & 31) << 3,
                (key & 31) << 3,
            )
        )

    def _box_stats(
        box_bins: list[tuple[int, int, int, int, int, int, int, int]],
    ) -> tuple[int, int, int, list[tuple[int, int, int, int, int, int, int, int]]]:
        min_r = min_g = min_b = 255
        max_r = max_g = max_b = 0
        total = 0
        for _, cnt, _, _, _, r8, g8, b8 in box_bins:
            total += cnt
            min_r = min(min_r, r8)
            max_r = max(max_r, r8)
            min_g = min(min_g, g8)
            max_g = max(max_g, g8)
            min_b = min(min_b, b8)
            max_b = max(max_b, b8)
        rr = max_r - min_r
        rg = max_g - min_g
        rb = max_b - min_b
        if rr >= rg and rr >= rb:
            axis = 5
            span = rr
        elif rg >= rb:
            axis = 6
            span = rg
        else:
            axis = 7
            span = rb
        return span, total, axis, box_bins

    boxes = [_box_stats(bins)]
    while len(boxes) < max_colors:
        best_i = -1
        best_key = (-1, -1)
        for i, (span, total, _, box_bins) in enumerate(boxes):
            if len(box_bins) > 1:
                k = (span, total)
                if k > best_key:
                    best_key = k
                    best_i = i
        if best_i < 0:
            break

        _, total, axis, box_bins = boxes.pop(best_i)
        box_bins.sort(key=lambda b: (b[axis], b[0]))
        half = total >> 1
        acc = 0
        split_at = 1
        for i in range(len(box_bins) - 1):
            acc += box_bins[i][1]
            if acc >= half:
                split_at = i + 1
                break
        else:
            split_at = len(box_bins) - 1

        boxes.append(_box_stats(box_bins[:split_at]))
        boxes.append(_box_stats(box_bins[split_at:]))

    palette_set: set[tuple[int, int, int]] = set()
    for _, total, _, box_bins in boxes:
        sr = sg = sb = 0
        for _, _, br, bg, bb, _, _, _ in box_bins:
            sr += br
            sg += bg
            sb += bb
        half = total >> 1
        palette_set.add(
            ((sr + half) // total, (sg + half) // total, (sb + half) // total)
        )
    return sorted(palette_set)


def _rgb(word: int) -> int:
    """``0xRRGGBB`` of a pixel read as a native 32 bit word."""
    r, g, b, _ = word.to_bytes(4, sys.byteorder)
    return (r << 16) | (g << 8) | b


def _dithered(plane: bytes, width: int, height: int, spread: int) -> bytes:
    """``plane`` with the Bayer offset of each pixel added, clamped."""
    out = bytearray(plane)
    for y, row in enumerate(_BAYER_4X4):
        for x, value in enumerate(row):
            offset = round(((value + 0.5) / 16.0 - 0.5) * spread)
            table = bytes(max(0, min(255, v + offset)) for v in range(256))
            for start in range(y * width + x, height * width, 4 * width):
                stop = start - x + width
                out[start:stop:4] = plane[start:stop:4].translate(table)
    return bytes(out)


# Parts of a 15 bit key: the high byte holds red and the top of green.
_HIGH_R = bytes((v >> 3) << 2 for v in range(256))
_HIGH_G = bytes(v >> 6 for v in range(256))
_LOW_G = bytes(((v >> 3) & 7) << 5 for v in range(256))
_LOW_B = bytes(v >> 3 for v in range(256))


def _keys(r: bytes, g: bytes, b: bytes) -> memoryview:
    """``(r >> 3) << 10 | (g >> 3) << 5 | b >> 3`` of each pixel."""
    count = len(r)

    def joined(first: bytes, second: bytes) -> bytes:
        both = int.from_bytes(first, "big") | int.from_bytes(second, "big")
        return both.to_bytes(count, "big")

    out = bytearray(2 * count)
    low = 0 if sys.byteorder == "little" else 1
    out[low::2] = joined(g.translate(_LOW_G), b.translate(_LOW_B))
    out[1 - low :: 2] = joined(r.translate(_HIGH_R), g.translate(_HIGH_G))
    return memoryview(out).cast("H")


def _quantize_pixels(
    rgba: bytes,
    width: int,
    height: int,
    colors: int,
    dither: bool,
) -> tuple[list[tuple[int, int, int]], list[int]]:
    n_pixels = width * height
    r_plane = rgba[0::4]
    g_plane = rgba[1::4]
    b_plane = rgba[2::4]
    a_plane = rgba[3::4]
    all_opaque = min(a_plane) >= 128

    # The loops over pixels are the slow part of a full screen: an opaque image
    # is counted and looked up a row of bytes at a time.
    counted: Counter[int] = Counter()
    unique: set[int] = set()
    if all_opaque:
        counted = Counter(memoryview(rgba).cast("I"))
        unique = {_rgb(word) for word in counted}
    else:
        for i in range(n_pixels):
            if a_plane[i] >= 128:
                unique.add((r_plane[i] << 16) | (g_plane[i] << 8) | b_plane[i])
                if len(unique) > colors:
                    break

    if len(unique) <= colors:
        if not unique:
            return [], [-1] * n_pixels
        palette = sorted((c >> 16, (c >> 8) & 0xFF, c & 0xFF) for c in unique)
        color_to_idx = {
            (r << 16) | (g << 8) | b: idx for idx, (r, g, b) in enumerate(palette)
        }
        if all_opaque:
            by_word = {word: color_to_idx[_rgb(word)] for word in counted}
            indices = list(map(by_word.__getitem__, memoryview(rgba).cast("I")))
        else:
            indices = [
                color_to_idx[(r_plane[i] << 16) | (g_plane[i] << 8) | b_plane[i]]
                if a_plane[i] >= 128
                else -1
                for i in range(n_pixels)
            ]
        return palette, indices

    hist: dict[int, list[int]] = {}
    if all_opaque:
        for word, count in counted.items():
            color = _rgb(word)
            r, g, b = color >> 16, (color >> 8) & 0xFF, color & 0xFF
            key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
            entry = hist.get(key)
            if entry is None:
                hist[key] = [count, r * count, g * count, b * count]
            else:
                entry[0] += count
                entry[1] += r * count
                entry[2] += g * count
                entry[3] += b * count
    else:
        for i in range(n_pixels):
            if a_plane[i] >= 128:
                r = r_plane[i]
                g = g_plane[i]
                b = b_plane[i]
                key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
                entry = hist.get(key)
                if entry is None:
                    hist[key] = [1, r, g, b]
                else:
                    entry[0] += 1
                    entry[1] += r
                    entry[2] += g
                    entry[3] += b

    palette = _median_cut_palette(hist, colors)
    kd_root = _build_kd_tree([(c, i) for i, c in enumerate(palette)])
    assert kd_root is not None
    nearest_cache: dict[int, int] = {}

    def _lookup_15bit(key: int) -> int:
        cached = nearest_cache.get(key)
        if cached is not None:
            return cached
        r8 = (((key >> 10) & 31) << 3) | 4
        g8 = (((key >> 5) & 31) << 3) | 4
        b8 = ((key & 31) << 3) | 4
        idx = _kd_nearest(kd_root, r8, g8, b8)
        nearest_cache[key] = idx
        return idx

    indices = [-1] * n_pixels
    if all_opaque:
        if dither:
            spread = max(4, round(128.0 / (colors ** (1.0 / 3.0))))
            planes = (
                _dithered(plane, width, height, spread)
                for plane in (r_plane, g_plane, b_plane)
            )
            r_plane, g_plane, b_plane = planes
        keys = _keys(r_plane, g_plane, b_plane)
        table = {key: _lookup_15bit(key) for key in set(keys)}
        indices = list(map(table.__getitem__, keys))
    elif dither:
        spread = max(4, round(128.0 / (colors ** (1.0 / 3.0))))
        bayer_offsets = tuple(
            tuple(round(((v + 0.5) / 16.0 - 0.5) * spread) for v in row)
            for row in _BAYER_4X4
        )
        for y in range(height):
            brow = bayer_offsets[y & 3]
            row_off = y * width
            for x in range(width):
                i = row_off + x
                if not all_opaque and a_plane[i] < 128:
                    continue
                d = brow[x & 3]
                r = r_plane[i] + d
                if r < 0:
                    r = 0
                elif r > 255:
                    r = 255
                g = g_plane[i] + d
                if g < 0:
                    g = 0
                elif g > 255:
                    g = 255
                b = b_plane[i] + d
                if b < 0:
                    b = 0
                elif b > 255:
                    b = 255
                key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
                indices[i] = _lookup_15bit(key)
    else:
        for i in range(n_pixels):
            if not all_opaque and a_plane[i] < 128:
                continue
            key = (
                ((r_plane[i] >> 3) << 10) | ((g_plane[i] >> 3) << 5) | (b_plane[i] >> 3)
            )
            indices[i] = _lookup_15bit(key)

    return palette, indices


def encode_sixel(
    image: Image,
    width: int,
    height: int,
    *,
    source: Rect | None = None,
    colors: int = 256,
    dither: bool = True,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> bytes:
    """Encode ``image`` scaled to ``width`` x ``height`` as a sixel DCS sequence."""
    if image.width <= 0 or image.height <= 0:
        raise ValueError(
            f"Image dimensions must be > 0, got {image.width}x{image.height}"
        )
    if width <= 0 or height <= 0:
        raise ValueError(f"Target dimensions must be > 0, got {width}x{height}")
    if not (2 <= colors <= 256):
        raise ValueError(f"colors must be between 2 and 256, got {colors}")
    if max_pixels <= 0:
        raise ValueError(f"max_pixels must be > 0, got {max_pixels}")
    if width * height > max_pixels:
        raise ValueError(
            f"Sixel target {width}x{height} ({width * height:,} pixels) "
            f"exceeds max_pixels={max_pixels:,}"
        )

    scaled = scale_image(image, width, height, source=source)
    palette, indices = _quantize_pixels(scaled.rgba, width, height, colors, dither)

    out: list[bytes] = [
        b"\x1bP0;1;0q",
        f'"1;1;{width};{height}'.encode("ascii"),
    ]

    used_colors = {c for c in indices if c >= 0}
    for c in sorted(used_colors):
        r, g, b = palette[c]
        rp = (r * 100 + 127) // 255
        gp = (g * 100 + 127) // 255
        bp = (b * 100 + 127) // 255
        out.append(f"#{c};2;{rp};{gp};{bp}".encode("ascii"))

    trans = _SIXEL_TRANS
    rle_re = _RLE_RE
    for band_y in range(0, height, 6):
        band_rows = [
            indices[y * width : (y + 1) * width]
            for y in range(band_y, min(band_y + 6, height))
        ]
        present: set[int] = set()
        for row in band_rows:
            present.update(row)
        present.discard(-1)

        if present:
            bufs = {c: bytearray(width) for c in present}
            for k, row in enumerate(band_rows):
                bit = 1 << k
                for x, c in enumerate(row):
                    if c >= 0:
                        bufs[c][x] |= bit

            first_color = True
            for c in sorted(present):
                buf = bufs[c]
                end = width
                while end > 0 and buf[end - 1] == 0:
                    end -= 1
                if end == 0:
                    continue
                if not first_color:
                    out.append(b"$")
                first_color = False
                encoded = rle_re.sub(_rle_sub, bytes(buf[:end]).translate(trans))
                out.append(f"#{c}".encode("ascii") + encoded)

        if band_y + 6 < height:
            out.append(b"-")

    out.append(b"\x1b\\")
    return b"".join(out)

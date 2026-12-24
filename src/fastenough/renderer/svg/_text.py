"""SVG ``<text>`` and ``<tspan>`` layout and display-list emission (step 6i-2)."""

from __future__ import annotations

import math
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from .._transforms import HIDDEN, has_transform, style_matrix
from ..display_list import (
    DisplayCommand,
    DrawPath,
    DrawText,
    FontSpec,
    PopGroup,
    PopPathClip,
    PopTransform,
    PushGroup,
    PushTransform,
)
from ..fonts.bitmap import (
    MAX_FONT_SIZE,
    BitmapFont,
    BitmapFontMeasurer,
    BitmapGlyph,
    font_key,
    select_font_size,
)
from ..fonts.matched import MatchingMeasurer
from ..fonts.truetype._font import VectorFont
from ..fonts.truetype._measurer import TrueTypeMeasurer
from ..geometry import Point, Rect
from ..layout.text import _spacing_length
from ..vector.path import Path, PathBuilder
from ..vector.stroke import Stroke, stroke_reach
from ..vector.transform import Transform
from ._clips import emit_clip_path
from ._geometry import resolve_length
from ._gradients import (
    SvgGradientDef,
    resolve_svg_paint,
    stroke_from_style,
    svg_paint_order,
)
from ._tree import SvgText, SvgTextSpan

_ZERO_WIDTH_MARK_CATS = frozenset({"Mn", "Me"})
_ZERO_WIDTH_ALL_CATS = frozenset({"Mn", "Me", "Cf"})
_HUGE_COORD = 1e15
_BMP_PATH_CACHE_CAP = 4096
_BMP_PATH_CACHE: OrderedDict[tuple[int, int, bool], Path] = OrderedDict()
# Glyph visits ``textLength`` may spend on one ``<text>``: nested spans each
# walk their own range, so without a bound 10,000 of them over 10,000
# characters cost 100,000,000. Spans past the budget keep their natural length.
_TEXT_LENGTH_MIN_BUDGET = 1_000_000
_TEXT_LENGTH_BUDGET_PER_CHAR = 8


@dataclass(slots=True)
class _TextPass:
    """What one paint of a tree shares between the ``<text>`` it lays out."""

    work: Any
    layouts: dict[tuple[int, float, float, float, int], tuple[Any, Any, Any]]


_PASS: ContextVar[_TextPass | None] = ContextVar("svg_text_pass", default=None)


@contextmanager
def text_pass(work: Any = None) -> Iterator[None]:
    """Share text layouts and ``work`` until the block ends; nests harmlessly.

    A ``<clipPath>`` with text is laid out once however many elements refer to
    it, and its layout reports through ``work``.
    """
    if _PASS.get() is not None:
        yield
        return
    token = _PASS.set(_TextPass(work, {}))
    try:
        yield
    finally:
        _PASS.reset(token)


def _cached_layout(
    text_node: SvgText,
    uvw: float,
    uvh: float,
    root_fs: float,
    measurer: Any,
) -> tuple[list[_GlyphPlacement], Rect]:
    """``_layout_svg_text`` once per pass. The glyphs must not be changed."""
    state = _PASS.get()
    if state is None:
        glyphs, bbox, _ = _layout_svg_text(text_node, uvw, uvh, root_fs, measurer)
        return glyphs, bbox
    key = (id(text_node), uvw, uvh, root_fs, id(measurer))
    entry = state.layouts.get(key)
    if entry is None:
        glyphs, bbox, _ = _layout_svg_text(
            text_node, uvw, uvh, root_fs, measurer, state.work
        )
        # The node and the measurer are kept so that their ids stay theirs.
        entry = (glyphs, bbox, (text_node, measurer))
        state.layouts[key] = entry
    return entry[0], entry[1]


@dataclass(slots=True)
class _SpanRecord:
    node: SvgText | SvgTextSpan
    start: int
    end: int
    parent: int


@dataclass(slots=True)
class _GlyphPlacement:
    char: str
    is_mark: bool
    style: Mapping[str, Any]
    span_idx: int
    x: float
    y: float
    baseline_y: float
    advance: float
    scale_x: float
    rotate: float
    ascent: float
    descent: float
    font_size: float
    vector_font: VectorFont | None
    gid: int
    synthetic_oblique: float
    synthetic_bold: bool
    bmp_font: BitmapFont | None
    bmp_scale: int


def _font_metrics_for(
    style: Mapping[str, Any],
    font_size: float,
    measurer: Any,
    vector_font: VectorFont | None,
) -> tuple[float, float, float]:
    """Return ``(ascent, descent, x_height)`` in SVG user units."""
    if font_size <= 0.0:
        return (0.0, 0.0, 0.0)
    if vector_font is not None:
        scale = font_size / vector_font.units_per_em
        ascent = max(0.0, vector_font.ascender * scale)
        descent = max(0.0, -vector_font.descender * scale)
        xh = vector_font.x_height
        x_height = float(xh * scale) if (xh is not None and xh > 0) else 0.5 * font_size
        return (ascent, descent, x_height)
    fm = measurer.font_metrics(style)
    x_height = fm.x_height if fm.x_height is not None else 0.5 * font_size
    return (fm.ascent, fm.descent, x_height)


def _baseline_keyword_offset(
    keyword: str, ascent: float, descent: float, x_height: float
) -> float:
    """Return Y offset (SVG +Y down) aligning ``keyword`` baseline to Y=0.

    Measured against Chrome 158 (Blink): ``text-top`` and ``text-bottom`` stay
    at ``0.0`` while ``text-before-edge`` / ``text-after-edge`` shift by
    ``+ascent`` / ``-descent``. ``hanging`` is 0.8 and ``mathematical`` 0.5 of
    the ascent.
    """
    if keyword == "middle":
        return 0.5 * x_height
    if keyword == "central":
        return 0.5 * (ascent - descent)
    if keyword == "hanging":
        return 0.8 * ascent
    if keyword == "mathematical":
        return 0.5 * ascent
    if keyword in ("ideographic", "text-after-edge"):
        return -descent
    if keyword == "text-before-edge":
        return ascent
    return 0.0


def _baseline_shift_offset(
    style: Mapping[str, Any],
    font_size: float,
    root_fs: float,
    ascent: float,
    descent: float,
) -> float:
    """Return SVG +Y delta for ``baseline-shift`` on an element (positive moves down)."""
    bs = style["baseline-shift"]
    if bs == "sub":
        return 0.5 * (ascent + descent)
    if bs == "super":
        return -0.5 * (ascent + descent)
    if isinstance(bs, (int, float)):
        return -float(bs)
    return -resolve_length(bs, font_size, font_size=font_size, root_font_size=root_fs)


def _bitmap_glyph_path(bundled_h: int, glyph: BitmapGlyph, bold: bool) -> Path:
    """Build (and cache) a ``Path`` of unit-pixel rectangles for a ``BitmapGlyph``."""
    key = (bundled_h, glyph.encoding, bold)
    cached = _BMP_PATH_CACHE.get(key)
    if cached is not None:
        _BMP_PATH_CACHE.move_to_end(key)
        return cached

    smear = max(1, bundled_h // 16) if bold else 0
    ew = glyph.width + smear
    top_rel = glyph.y_offset + glyph.height
    gx0 = glyph.x_offset
    builder = PathBuilder()
    for r, raw_bits in enumerate(glyph.rows):
        bits = raw_bits
        for k in range(1, smear + 1):
            bits |= raw_bits << k
        if bits == 0:
            continue
        y0 = float(-top_rel + r)
        y1 = y0 + 1.0
        x = 0
        while x < ew:
            if (bits >> (ew - 1 - x)) & 1:
                rx0 = x
                x += 1
                while x < ew and ((bits >> (ew - 1 - x)) & 1):
                    x += 1
                x0 = float(gx0 + rx0)
                x1 = float(gx0 + x)
                builder.move_to(x0, y0)
                builder.line_to(x1, y0)
                builder.line_to(x1, y1)
                builder.line_to(x0, y1)
                builder.close()
            else:
                x += 1
    path = builder.build()
    _BMP_PATH_CACHE[key] = path
    if len(_BMP_PATH_CACHE) > _BMP_PATH_CACHE_CAP:
        _BMP_PATH_CACHE.popitem(last=False)
    return path


def _resolve_char_font(
    ch: str,
    style: Mapping[str, Any],
    measurer: Any,
    base_match: Any,
    is_mark: bool,
    local_cache: dict[tuple[int, int, int], tuple[VectorFont | None, int, float, bool]],
) -> tuple[VectorFont | None, int, float, bool, Any]:
    """Return ``(vector_font, gid, oblique_deg, synth_bold, next_base_match)``."""
    if isinstance(measurer, MatchingMeasurer):
        base_arg = base_match if is_mark else None
        ckey = (id(style), ord(ch), id(base_arg))
        cached = local_cache.get(ckey)
        if cached is not None:
            vf, gid, ob, sb = cached
            return vf, gid, ob, sb, base_match
        match = measurer.matcher.match(style, ord(ch), base=base_arg)
        vf = measurer._measurer(match).font
        gid = vf.glyph_id(ord(ch))
        ob = match.oblique_angle if match.synthetic_oblique else 0.0
        sb = match.synthetic_bold
        if len(local_cache) < 16_384:
            local_cache[ckey] = (vf, gid, ob, sb)
        next_base = base_match if is_mark else match
        return vf, gid, ob, sb, next_base
    if isinstance(measurer, TrueTypeMeasurer):
        vf = measurer.font
        return vf, vf.glyph_id(ord(ch)), 0.0, False, None
    return None, 0, 0.0, False, None


def _resolve_rotations(
    spans: list[_SpanRecord], rot_arr: list[float], tick: Any
) -> None:
    """Give each character the ``rotate`` of its innermost span that has a list.

    A list's last value repeats to the end of its span. Spans are walked from
    the last, so descendants come first and every character is written once:
    ``skip`` jumps over those already written.
    """
    skip = list(range(len(rot_arr) + 1))

    def _next(i: int) -> int:
        root = i
        while skip[root] != root:
            root = skip[root]
        while skip[i] != root:
            skip[i], i = root, skip[i]
        return root

    for rec in reversed(spans):
        rlist = rec.node.rotate
        if not rlist:
            continue
        rlen = len(rlist)
        last = rlist[-1]
        i = _next(rec.start)
        while i < rec.end:
            if tick is not None and not i & 4095:
                tick()
            j = i - rec.start
            rot_arr[i] = rlist[j] if j < rlen else last
            skip[i] = i + 1
            i = _next(i + 1)


def _layout_svg_text(
    text_node: SvgText,
    uvw: float,
    uvh: float,
    root_fs: float,
    measurer: Any,
    work: Any = None,
) -> tuple[list[_GlyphPlacement], Rect, list[_SpanRecord]]:
    """Lay out ``text_node`` iteratively into positioned glyphs and its fill bbox."""
    tick = None if work is None else work.tick

    # Step 1: Iterative white-space processing & pre-order span collection.
    chars: list[str] = []
    char_span_idx: list[int] = []
    char_bs: list[float] = []
    char_collapsible: list[bool] = []
    spans: list[_SpanRecord] = []

    is_matching = isinstance(measurer, MatchingMeasurer)
    is_tt = isinstance(measurer, TrueTypeMeasurer)
    is_bmp = isinstance(measurer, BitmapFontMeasurer)

    def _node_bs(st: Mapping[str, Any]) -> float:
        fs = float(st["font-size"])
        if not math.isfinite(fs) or fs <= 0.0:
            return 0.0
        vf = None
        if is_matching:
            vf = measurer._measurer(measurer.matcher.first(st)).font
        elif is_tt:
            vf = measurer.font
        asc, desc, _ = _font_metrics_for(st, fs, measurer, vf)
        return _baseline_shift_offset(st, fs, root_fs, asc, desc)

    prev_collapsible_space = False
    stack: list[Any] = [("span", text_node, 0.0, -1)]

    while stack:
        frame = stack.pop()
        kind = frame[0]
        if kind == "exit":
            spans[frame[1]].end = len(chars)
            continue
        if kind == "span":
            _, node, parent_bs, parent_idx = frame
            sidx = len(spans)
            spans.append(_SpanRecord(node, len(chars), len(chars), parent_idx))
            cur_bs = parent_bs + _node_bs(node.style)
            collapse = node.style["white-space-collapse"] in (
                "collapse",
                "preserve-breaks",
            )
            stack.append(("exit", sidx))
            for child in reversed(node.children):
                if isinstance(child, str):
                    stack.append(("text", child, sidx, cur_bs, collapse))
                else:
                    stack.append(("span", child, cur_bs, sidx))
            continue

        # kind == "text"
        _, raw_str, sidx, cur_bs, collapse = frame
        if collapse:
            for idx_c, ch in enumerate(raw_str):
                if tick is not None and not idx_c & 4095:
                    tick()
                if ch in " \t\n\r\f":
                    if chars and not prev_collapsible_space:
                        chars.append(" ")
                        char_span_idx.append(sidx)
                        char_bs.append(cur_bs)
                        char_collapsible.append(True)
                        prev_collapsible_space = True
                else:
                    chars.append(ch)
                    char_span_idx.append(sidx)
                    char_bs.append(cur_bs)
                    char_collapsible.append(False)
                    prev_collapsible_space = False
        else:
            prev_collapsible_space = False
            if "\r" in raw_str or "\n" in raw_str or "\t" in raw_str:
                raw_str = (
                    raw_str.replace("\r\n", " ")
                    .replace("\r", " ")
                    .replace("\n", " ")
                    .replace("\t", " ")
                )
            base_len = len(chars)
            if tick is not None and len(raw_str) > 4096:
                for idx_c, ch in enumerate(raw_str):
                    if not idx_c & 4095:
                        tick()
                    chars.append(ch)
            else:
                chars.extend(raw_str)
            n_added = len(chars) - base_len
            char_span_idx.extend([sidx] * n_added)
            char_bs.extend([cur_bs] * n_added)
            char_collapsible.extend([False] * n_added)

    if chars and char_collapsible[-1]:
        chars.pop()
        char_span_idx.pop()
        char_bs.pop()
        char_collapsible.pop()

    n_chars = len(chars)
    if n_chars == 0:
        return [], Rect(0.0, 0.0, 0.0, 0.0), spans

    for rec in spans:
        rec.end = min(rec.end, n_chars)
        rec.start = min(rec.start, rec.end)

    # Step 2: Resolve x, y, dx, dy, rotate in pre-order across spans.
    x_arr: list[float | None] = [None] * n_chars
    y_arr: list[float | None] = [None] * n_chars
    dx_arr: list[float] = [0.0] * n_chars
    dy_arr: list[float] = [0.0] * n_chars
    rot_arr: list[float] = [0.0] * n_chars

    x_arr[0] = 0.0
    y_arr[0] = 0.0

    for rec in spans:
        if tick is not None:
            tick()
        s, e = rec.start, rec.end
        if s >= e:
            continue
        node = rec.node
        fs = float(node.style["font-size"])
        span_len = e - s
        if node.x:
            for j in range(min(len(node.x), span_len)):
                if tick is not None and not j & 4095:
                    tick()
                x_arr[s + j] = resolve_length(
                    node.x[j], uvw, font_size=fs, root_font_size=root_fs
                )
        if node.y:
            for j in range(min(len(node.y), span_len)):
                if tick is not None and not j & 4095:
                    tick()
                y_arr[s + j] = resolve_length(
                    node.y[j], uvh, font_size=fs, root_font_size=root_fs
                )
        if node.dx:
            for j in range(min(len(node.dx), span_len)):
                if tick is not None and not j & 4095:
                    tick()
                dx_arr[s + j] = resolve_length(
                    node.dx[j], uvw, font_size=fs, root_font_size=root_fs
                )
        if node.dy:
            for j in range(min(len(node.dy), span_len)):
                if tick is not None and not j & 4095:
                    tick()
                dy_arr[s + j] = resolve_length(
                    node.dy[j], uvh, font_size=fs, root_font_size=root_fs
                )

    _resolve_rotations(spans, rot_arr, tick)

    # Step 3: Measure glyphs, positions, baselines, kerning, spacing.
    glyphs: list[_GlyphPlacement] = []
    chunk_starts: list[int] = []
    chunk_anchors: list[float] = []
    chunk_modes: list[str] = []

    pen_x = 0.0
    pen_y = 0.0
    prev_vf: VectorFont | None = None
    prev_gid = -1
    base_match: Any = None
    last_base_rot = 0.0
    local_font_cache: dict[
        tuple[int, int, int], tuple[VectorFont | None, int, float, bool]
    ] = {}
    spacing_cache: dict[int, tuple[float, float]] = {}
    metrics_cache: dict[
        tuple[int, int], tuple[float, float, float, BitmapFont | None, int]
    ] = {}
    adv_cache: dict[tuple[int, str], float] = {}

    for i, ch in enumerate(chars):
        if tick is not None and not i & 4095:
            tick()
        sidx = char_span_idx[i]
        style = spans[sidx].node.style
        fs = float(style["font-size"])
        if not math.isfinite(fs) or fs < 0.0:
            fs = 0.0
        bs_off = char_bs[i]

        code = ord(ch)
        is_mark = (code >= 0x7F or code < 0x20) and (
            unicodedata.category(ch) in _ZERO_WIDTH_MARK_CATS
        )
        is_zw = is_mark or (
            (code >= 0x7F or code < 0x20)
            and unicodedata.category(ch) in _ZERO_WIDTH_ALL_CATS
        )

        vf, gid, ob, sb, base_match = _resolve_char_font(
            ch, style, measurer, base_match, is_mark, local_font_cache
        )

        mkey = (id(style), id(vf))
        m_entry = metrics_cache.get(mkey)
        if m_entry is None:
            bmp_font_v: BitmapFont | None = None
            bmp_scale_v = 1
            if is_bmp:
                bmp_font_v, bmp_scale_v = measurer.font_and_scale(style)
            asc, desc, xh = _font_metrics_for(style, fs, measurer, vf)
            m_entry = (asc, desc, xh, bmp_font_v, bmp_scale_v)
            if len(metrics_cache) < 4096:
                metrics_cache[mkey] = m_entry
        asc, desc, xh, bmp_font, bmp_scale = m_entry

        ab = style["alignment-baseline"]
        bl_kw = style["dominant-baseline"] if ab == "auto" else ab
        bl_off = _baseline_keyword_offset(bl_kw, asc, desc, xh) + bs_off

        sp = spacing_cache.get(id(style))
        if sp is None:
            sp = (
                _spacing_length(style["letter-spacing"], fs),
                _spacing_length(style["word-spacing"], fs),
            )
            spacing_cache[id(style)] = sp
        letter_sp, word_sp = sp

        if not is_mark:
            has_x = x_arr[i] is not None
            has_y = y_arr[i] is not None
            if i == 0 or has_x or has_y:
                if has_x:
                    pen_x = float(x_arr[i])  # type: ignore[arg-type]
                if has_y:
                    pen_y = float(y_arr[i])  # type: ignore[arg-type]
                pen_x += dx_arr[i]
                pen_y += dy_arr[i]
                chunk_starts.append(i)
                chunk_anchors.append(pen_x)
                chunk_modes.append(style["text-anchor"])
                prev_vf = None
                prev_gid = -1
            else:
                dx_int = dx_arr[i]
                pen_x += dx_int
                pen_y += dy_arr[i]
                if dx_int != 0.0 or dy_arr[i] != 0.0:
                    prev_vf = None
                    prev_gid = -1

        if vf is not None:
            scale = fs / vf.units_per_em if fs > 0.0 else 0.0
            if not is_mark and vf.has_kerning and prev_vf is vf and prev_gid >= 0:
                pen_x += vf.kerning(prev_gid, gid) * scale
            if is_zw and gid == 0:
                adv = 0.0
            else:
                adv = vf.advance_width(gid) * scale
            prev_vf = vf
            prev_gid = gid
        else:
            prev_vf = None
            prev_gid = -1
            if is_zw:
                adv = 0.0
            else:
                akey = (id(style), ch)
                cached_adv = adv_cache.get(akey)
                if cached_adv is None:
                    cached_adv = measurer.measure_width(ch, style)
                    if len(adv_cache) < 4096:
                        adv_cache[akey] = cached_adv
                adv = cached_adv

        if not is_zw:
            adv += letter_sp
            if ch == " " or ch == "\u00a0":
                adv += word_sp

        rot = last_base_rot if is_mark else rot_arr[i]
        if not is_mark:
            last_base_rot = rot

        gx = pen_x
        gy = pen_y + bl_off
        glyphs.append(
            _GlyphPlacement(
                char=ch,
                is_mark=is_mark,
                style=style,
                span_idx=sidx,
                x=gx,
                y=pen_y,
                baseline_y=gy,
                advance=adv,
                scale_x=1.0,
                rotate=rot,
                ascent=asc,
                descent=desc,
                font_size=fs,
                vector_font=vf,
                gid=gid,
                synthetic_oblique=ob,
                synthetic_bold=sb,
                bmp_font=bmp_font,
                bmp_scale=bmp_scale,
            )
        )
        pen_x += adv

    # Step 4: textLength / lengthAdjust (inner-to-outer).
    chunk_of_char = [0] * n_chars
    c_idx = -1
    next_cs = chunk_starts[0] if chunk_starts else n_chars
    cs_ptr = 0
    for i in range(n_chars):
        if i == next_cs:
            c_idx += 1
            cs_ptr += 1
            next_cs = chunk_starts[cs_ptr] if cs_ptr < len(chunk_starts) else n_chars
        chunk_of_char[i] = c_idx

    budget = max(_TEXT_LENGTH_MIN_BUDGET, _TEXT_LENGTH_BUDGET_PER_CHAR * n_chars)
    # Characters that an ancestor's textLength moves as part of one unit: all
    # but the first of a descendant that has its own (as Chrome 158 does).
    absorbed = bytearray(n_chars)
    for rec in reversed(spans):
        if tick is not None:
            tick()
        node = rec.node
        if node.text_length is None:
            continue
        s, e = rec.start, rec.end
        if s >= e or budget <= 0:
            continue
        budget -= e - s
        fs = float(node.style["font-size"])
        target_len = resolve_length(
            node.text_length, uvw, font_size=fs, root_font_size=root_fs
        )
        if not math.isfinite(target_len) or target_len <= 0.0:
            continue
        # Sum natural sub-chunk lengths inside [s, e) (includes advances, internal dx, and kerning).
        actual_len = 0.0
        sub_s = s
        while sub_s < e:
            cur_c = chunk_of_char[sub_s]
            sub_e = sub_s + 1
            while sub_e < e and chunk_of_char[sub_e] == cur_c:
                sub_e += 1
            actual_len += (
                glyphs[sub_e - 1].x + glyphs[sub_e - 1].advance - glyphs[sub_s].x
            )
            sub_s = sub_e
        if not math.isfinite(actual_len):
            continue
        if node.length_adjust == "spacingAndGlyphs":
            if actual_len <= 0.0:
                continue
            ratio = target_len / actual_len
            span_start_x = glyphs[s].x
            for k in range(s, e):
                g = glyphs[k]
                g.x = span_start_x + (g.x - span_start_x) * ratio
                g.advance *= ratio
                g.scale_x *= ratio
            shift_after = target_len - actual_len
            last_chunk = chunk_of_char[e - 1]
            for k in range(e, n_chars):
                if chunk_of_char[k] != last_chunk:
                    break
                glyphs[k].x += shift_after
                budget -= 1
            absorbed[s + 1 : e] = b"\x01" * (e - s - 1)
        else:
            n_units = sum(
                1 for k in range(s, e) if not glyphs[k].is_mark and not absorbed[k]
            )
            if n_units <= 1:
                absorbed[s + 1 : e] = b"\x01" * (e - s - 1)
                continue
            delta = (target_len - actual_len) / (n_units - 1)
            accum = 0.0
            cur_chunk = chunk_of_char[s]
            for k in range(s, e):
                if chunk_of_char[k] != cur_chunk:
                    accum = 0.0
                    cur_chunk = chunk_of_char[k]
                glyphs[k].x += accum
                if not glyphs[k].is_mark and not absorbed[k]:
                    accum += delta
            for k in range(e, n_chars):
                if chunk_of_char[k] != cur_chunk:
                    break
                glyphs[k].x += accum
                budget -= 1
            absorbed[s + 1 : e] = b"\x01" * (e - s - 1)

    # Step 5: Apply text-anchor per chunk.
    for ci, cs in enumerate(chunk_starts):
        if tick is not None and not ci & 1023:
            tick()
        ce = chunk_starts[ci + 1] if ci + 1 < len(chunk_starts) else n_chars
        mode = chunk_modes[ci]
        if mode == "start" or cs >= ce:
            continue
        anchor_x = chunk_anchors[ci]
        first_x = glyphs[cs].x
        max_x = max(glyphs[k].x + glyphs[k].advance for k in range(cs, ce))
        width = max_x - first_x
        if mode == "middle":
            shift = anchor_x - (first_x + width * 0.5)
        elif mode == "end":
            shift = anchor_x - (first_x + width)
        else:
            continue
        if shift:
            for k in range(cs, ce):
                glyphs[k].x += shift

    # Step 6: Compute Chrome-matching <text> bounding box (union of character em-boxes).
    min_x = min_y = math.inf
    max_x = max_y = -math.inf
    for gi, g in enumerate(glyphs):
        if tick is not None and not gi & 1023:
            tick()
        top = g.baseline_y - g.ascent
        bot = g.baseline_y + g.descent
        x0, x1 = g.x, g.x + g.advance
        if g.rotate != 0.0:
            rot_m = (
                Transform.translate(g.x, g.baseline_y)
                @ Transform.rotate(g.rotate)
                @ Transform.translate(-g.x, -g.baseline_y)
            )
            for px in (x0, x1):
                for py in (top, bot):
                    tx, ty = rot_m.apply(px, py)
                    min_x = min(min_x, tx)
                    min_y = min(min_y, ty)
                    max_x = max(max_x, tx)
                    max_y = max(max_y, ty)
        else:
            min_x = min(min_x, x0, x1)
            min_y = min(min_y, top, bot)
            max_x = max(max_x, x0, x1)
            max_y = max(max_y, top, bot)

    if not math.isfinite(min_x):
        bbox = Rect(0.0, 0.0, 0.0, 0.0)
    else:
        bbox = Rect(min_x, min_y, max(0.0, max_x - min_x), max(0.0, max_y - min_y))
    return glyphs, bbox, spans


def text_fill_bbox(
    text_node: SvgText,
    uvw: float,
    uvh: float,
    root_fs: float,
    measurer: Any,
    work: Any = None,
) -> Rect:
    """Return the local-space fill bounding box of ``text_node``."""
    with text_pass(work):
        return _cached_layout(text_node, uvw, uvh, root_fs, measurer)[1]


def _glyph_outline_and_transforms(
    g: _GlyphPlacement,
    ctm: Transform,
) -> tuple[Path | None, Transform, Transform]:
    """Return ``(path, base_unscaled_transform, pos_transform)`` for ``g``."""
    ctm_scale = max(math.hypot(ctm.a, ctm.b), math.hypot(ctm.c, ctm.d))
    if g.vector_font is not None:
        vf = g.vector_font
        fs = g.font_size
        if fs <= 0.0 or ctm_scale <= 0.0:
            return None, Transform(), Transform()
        eff_fs = fs
        if fs * ctm_scale > MAX_FONT_SIZE:
            eff_fs = MAX_FONT_SIZE / ctm_scale
        scale_y = eff_fs / vf.units_per_em
        skew = math.tan(math.radians(max(-45.0, min(45.0, g.synthetic_oblique))))
        base_t = Transform(scale_y, 0.0, skew * scale_y, -scale_y, 0.0, 0.0)
        path = vf.glyph_path(g.gid)
    elif g.bmp_font is not None:
        bmp_glyph = g.bmp_font.glyph(ord(g.char))
        bold = float(g.style["font-weight"]) >= 600
        path = _bitmap_glyph_path(g.bmp_font.cell_height, bmp_glyph, bold)
        scale_y = float(g.bmp_scale)
        skew = 0.25 if g.style["font-style"] in ("italic", "oblique") else 0.0
        base_t = Transform(scale_y, 0.0, -skew * scale_y, scale_y, 0.0, 0.0)
    else:
        return None, Transform(), Transform()

    if not path:
        return None, Transform(), Transform()
    if g.rotate == 0.0 and g.scale_x == 1.0:
        pos_t = Transform(1.0, 0.0, 0.0, 1.0, g.x, g.baseline_y)
    else:
        rot_t = Transform.rotate(g.rotate) if g.rotate else Transform()
        scale_t = Transform.scale(g.scale_x, 1.0) if g.scale_x != 1.0 else Transform()
        pos_t = Transform.translate(g.x, g.baseline_y) @ rot_t @ scale_t
    return path, base_t, pos_t


def flatten_svg_text_paths(
    text_node: SvgText,
    ctm: Transform,
    cur_vb: Rect,
    uvw: float,
    uvh: float,
    root_fs: float,
    measurer: Any,
    work: Any = None,
) -> list[tuple[Path, Transform, str]]:
    """Flatten ``text_node`` inside ``<clipPath>`` into ``(Path, Transform, clip_rule)``."""
    with text_pass(work):
        glyphs, bbox = _cached_layout(text_node, uvw, uvh, root_fs, measurer)
    if not glyphs:
        return []
    tstyle = text_node.style
    if has_transform(tstyle):
        ref = bbox if tstyle["transform-box"] != "view-box" else cur_vb
        local_t = style_matrix(tstyle, ref, origin_zero=not text_node.has_explicit_to)
        if local_t is HIDDEN:
            return []
        text_ctm = ctm if local_t is None else ctm @ local_t
    else:
        text_ctm = ctm
    if not text_ctm.is_finite:
        return []
    out: list[tuple[Path, Transform, str]] = []
    state = _PASS.get()
    if work is None and state is not None:
        work = state.work
    tick = None if work is None else work.tick
    for gi, g in enumerate(glyphs):
        if tick is not None and not gi & 1023:
            tick()
        if g.style["visibility"] != "visible":
            continue
        path, base_t, pos_t = _glyph_outline_and_transforms(g, text_ctm)
        if path is None:
            continue
        full_t = text_ctm @ pos_t @ base_t
        if full_t.is_finite:
            out.append((path, full_t, g.style["clip-rule"]))
    return out


def _text_stroke_bbox(
    base_box: Rect,
    glyphs: list[_GlyphPlacement],
    diag: float,
    root_fs: float,
) -> Rect:
    """Expand ``base_box`` by the maximum stroke reach across ``glyphs``."""
    max_pad = 0.0
    seen_styles: set[int] = set()
    for g in glyphs:
        st = g.style
        sid = id(st)
        if sid in seen_styles:
            continue
        seen_styles.add(sid)
        if st["stroke"] == "none":
            continue
        stroke = stroke_from_style(st, diag, root_fs)
        if stroke is not None:
            pad = min(1e12, stroke.width * 0.5 * stroke_reach(stroke))
            max_pad = max(max_pad, pad)
    if max_pad <= 0.0:
        return base_box
    return Rect(
        base_box.x - max_pad,
        base_box.y - max_pad,
        base_box.width + 2.0 * max_pad,
        base_box.height + 2.0 * max_pad,
    )


def _custom_font_spec(style: Mapping[str, Any], measurer: Any) -> FontSpec:
    spec_fn = getattr(measurer, "font_spec", None)
    if spec_fn is not None:
        return spec_fn(style)
    fs = float(style["font-size"])
    weight = int(style["font-weight"])
    fstyle = str(style["font-style"])
    bh, sc = select_font_size(fs)
    return FontSpec(size=fs, weight=weight, style=fstyle, key=font_key(bh, sc))


def _emit_glyph_stage(
    commands: list[DisplayCommand],
    g: _GlyphPlacement,
    stage: str,
    fill_spec: Any,
    stroke_spec: Any,
    stroke_obj: Stroke | None,
    non_scaling: bool,
    text_ctm: Transform,
    pushed_ctm: Transform | None,
    host_offset: Transform,
    host_offset_inv: Transform,
    measurer: Any,
    user_path_cache: dict[tuple[int, Transform], tuple[Path, Path]],
) -> None:
    """Emit either the ``fill`` or ``stroke`` command(s) for one glyph."""
    gstyle = g.style
    path, base_t, pos_t = _glyph_outline_and_transforms(g, text_ctm)
    if path is None:
        if (
            stage == "fill"
            and fill_spec is not None
            and fill_spec[1] is None
            and g.vector_font is None
            and g.bmp_font is None
        ):
            rot_t = Transform.rotate(g.rotate) if g.rotate else Transform()
            scale_t = (
                Transform.scale(g.scale_x, 1.0) if g.scale_x != 1.0 else Transform()
            )
            dt_t = text_ctm @ Transform.translate(g.x, g.baseline_y) @ rot_t @ scale_t
            commands.append(PushTransform(dt_t))
            commands.append(
                DrawText(
                    Point(0.0, 0.0),
                    g.char,
                    _custom_font_spec(gstyle, measurer),
                    fill_spec[0],
                )
            )
            commands.append(PopTransform())
        return

    if stage == "fill" and fill_spec is not None:
        fill_rgba, fill_grad = fill_spec
        if pos_t.b == 0.0 and pos_t.c == 0.0 and pos_t.a == 1.0 and pos_t.d == 1.0:
            glyph_local_t = Transform(
                base_t.a, base_t.b, base_t.c, base_t.d, pos_t.e, pos_t.f
            )
            full_t = Transform(
                text_ctm.a * base_t.a + text_ctm.c * base_t.b,
                text_ctm.b * base_t.a + text_ctm.d * base_t.b,
                text_ctm.a * base_t.c + text_ctm.c * base_t.d,
                text_ctm.b * base_t.c + text_ctm.d * base_t.d,
                text_ctm.a * pos_t.e + text_ctm.c * pos_t.f + text_ctm.e,
                text_ctm.b * pos_t.e + text_ctm.d * pos_t.f + text_ctm.f,
            )
        else:
            glyph_local_t = pos_t @ base_t
            full_t = text_ctm @ glyph_local_t
        if not full_t.is_finite:
            return
        if fill_grad is not None:
            glyph_inv = glyph_local_t.inverse()
            if glyph_inv is None:
                return
            fill_grad = replace(fill_grad, transform=glyph_inv @ fill_grad.transform)
        fill_rule = gstyle["fill-rule"]
        if g.synthetic_bold and g.vector_font is not None:
            bold_w = g.vector_font.units_per_em / 32.0
            bold_stroke = Stroke(width=bold_w, join="round", cap="round")
            if fill_grad is None and fill_rgba[3] < 255:
                commands.append(PushGroup(fill_rgba[3] / 255.0))
                opaque = (fill_rgba[0], fill_rgba[1], fill_rgba[2], 255)
                commands.append(DrawPath(path, full_t, opaque, fill_rule=fill_rule))
                commands.append(DrawPath(path, full_t, opaque, stroke=bold_stroke))
                commands.append(PopGroup())
            else:
                commands.append(
                    DrawPath(
                        path, full_t, fill_rgba, fill_rule=fill_rule, gradient=fill_grad
                    )
                )
                commands.append(
                    DrawPath(
                        path,
                        full_t,
                        fill_rgba,
                        stroke=bold_stroke,
                        gradient=fill_grad,
                    )
                )
        else:
            commands.append(
                DrawPath(
                    path, full_t, fill_rgba, fill_rule=fill_rule, gradient=fill_grad
                )
            )
        return

    if stage == "stroke" and stroke_spec is not None and stroke_obj is not None:
        stroke_rgba, stroke_grad = stroke_spec
        ukey = (id(path), base_t)
        # The entry holds ``path``, so its id cannot be given to another.
        cached_path = user_path_cache.get(ukey)
        if cached_path is None:
            user_path = path.transformed(base_t)
            if len(user_path_cache) < 4096:
                user_path_cache[ukey] = (path, user_path)
        else:
            user_path = cached_path[1]
        if not user_path or not user_path.is_finite:
            return
        stroke_ctm = text_ctm @ pos_t
        if not stroke_ctm.is_finite:
            return
        if stroke_grad is not None:
            pos_inv = pos_t.inverse()
            if pos_inv is None:
                return
            stroke_grad = replace(
                stroke_grad, transform=pos_inv @ stroke_grad.transform
            )
        if non_scaling:
            full_shape_ctm = (
                stroke_ctm if pushed_ctm is None else pushed_ctm @ stroke_ctm
            )
            to_host = host_offset_inv @ full_shape_ctm
            ns_path = user_path.transformed(to_host)
            if not ns_path.is_finite:
                return
            pushed_inv = None if pushed_ctm is None else pushed_ctm.inverse()
            ns_ctm = host_offset if pushed_inv is None else pushed_inv @ host_offset
            ns_grad = (
                None
                if stroke_grad is None
                else replace(stroke_grad, transform=to_host @ stroke_grad.transform)
            )
            commands.append(
                DrawPath(
                    ns_path, ns_ctm, stroke_rgba, stroke=stroke_obj, gradient=ns_grad
                )
            )
        else:
            commands.append(
                DrawPath(
                    user_path,
                    stroke_ctm,
                    stroke_rgba,
                    stroke=stroke_obj,
                    gradient=stroke_grad,
                )
            )


def emit_svg_text(
    commands: list[DisplayCommand],
    text_node: SvgText,
    ctm: Transform,
    cur_vb: Rect,
    uvw: float,
    uvh: float,
    diag: float,
    root_fs: float,
    measurer: Any,
    paint_servers: Mapping[str, SvgGradientDef | None] | None = None,
    clip_paths: Mapping[str, Any] | None = None,
    pushed_ctm: Transform | None = None,
    host_offset: Transform | None = None,
    host_offset_inv: Transform | None = None,
    work: Any = None,
) -> None:
    """Emit display-list commands for ``text_node``."""
    tstyle = text_node.style
    text_opacity = float(tstyle["opacity"])
    if text_opacity <= 0.0:
        return

    glyphs, bbox, spans = _layout_svg_text(text_node, uvw, uvh, root_fs, measurer, work)
    if not glyphs:
        return

    if has_transform(tstyle):
        ref = bbox if tstyle["transform-box"] != "view-box" else cur_vb
        local_t = style_matrix(tstyle, ref, origin_zero=not text_node.has_explicit_to)
        if local_t is HIDDEN:
            return
        text_ctm = ctm if local_t is None else ctm @ local_t
    else:
        text_ctm = ctm

    if not text_ctm.is_finite or text_ctm.inverse() is None:
        return
    if any(
        abs(v) >= _HUGE_COORD
        for v in (
            text_ctm.a,
            text_ctm.b,
            text_ctm.c,
            text_ctm.d,
            text_ctm.e,
            text_ctm.f,
        )
    ):
        return

    if host_offset is None:
        host_offset = Transform()
    if host_offset_inv is None:
        host_offset_inv = Transform()

    stroke_boxes: list[Rect] = []

    def _stroke_bbox() -> Rect:
        # Every clipped <tspan> may ask: walk the glyphs once.
        if not stroke_boxes:
            stroke_boxes.append(_text_stroke_bbox(bbox, glyphs, diag, root_fs))
        return stroke_boxes[0]

    n_text_clips = emit_clip_path(
        commands,
        tstyle["clip-path"],
        clip_paths,
        text_ctm,
        tstyle,
        lambda: bbox,
        _stroke_bbox,
        cur_vb,
        uvw,
        uvh,
        diag,
        root_fs,
        measurer=measurer,
    )

    pushed_text_group = False
    if text_opacity < 1.0:
        commands.append(PushGroup(text_opacity))
        pushed_text_group = True

    bbox_tuple = (bbox.x, bbox.y, bbox.width, bbox.height)
    style_paint_cache: dict[
        int, tuple[Any, Any, Stroke | None, bool, tuple[str, ...]]
    ] = {}

    def _paints_for_style(
        st: Mapping[str, Any],
    ) -> tuple[Any, Any, Stroke | None, bool, tuple[str, ...]]:
        sid = id(st)
        cached = style_paint_cache.get(sid)
        if cached is not None:
            return cached
        el_color = st["color"]
        fspec = resolve_svg_paint(
            st["fill"],
            el_color,
            float(st["fill-opacity"]),
            paint_servers,
            bbox_tuple,
            uvw,
            uvh,
            diag,
            root_fs,
        )
        sspec = resolve_svg_paint(
            st["stroke"],
            el_color,
            float(st["stroke-opacity"]),
            paint_servers,
            bbox_tuple,
            uvw,
            uvh,
            diag,
            root_fs,
        )
        sobj = None if sspec is None else stroke_from_style(st, diag, root_fs)
        if sobj is None:
            sspec = None
        ns = st["vector-effect"] == "non-scaling-stroke"
        po = svg_paint_order(st)
        res = (fspec, sspec, sobj, ns, po)
        style_paint_cache[sid] = res
        return res

    # Identify <tspan> boundaries that open/close groups, clips, or paint-order shifts.
    root_po = svg_paint_order(tstyle)
    span_starts: dict[int, list[int]] = {}
    span_ends: dict[int, list[int]] = {}
    boundaries: set[int] = {0, len(glyphs)}
    for sidx in range(1, len(spans)):
        rec = spans[sidx]
        if rec.start >= rec.end:
            continue
        st = rec.node.style
        op = float(st["opacity"])
        cp = st["clip-path"]
        po = svg_paint_order(st)
        outer_po = svg_paint_order(spans[rec.parent].node.style)
        if op < 1.0 or (cp != "none" and cp is not None) or po != outer_po:
            span_starts.setdefault(rec.start, []).append(sidx)
            span_ends.setdefault(rec.end, []).append(sidx)
            boundaries.add(rec.start)
            boundaries.add(rec.end)

    sorted_bounds = sorted(boundaries)
    active_spans: list[tuple[int, bool, int]] = []  # (sidx, pushed_group, n_clips)
    po_stack: list[tuple[int, tuple[str, ...]]] = [(0, root_po)]
    hidden_depth = 0
    tick = None if work is None else work.tick
    user_path_cache: dict[tuple[int, Transform], tuple[Path, Path]] = {}

    for b_idx in range(len(sorted_bounds) - 1):
        seg_start = sorted_bounds[b_idx]
        seg_end = sorted_bounds[b_idx + 1]
        if seg_start in span_ends:
            for sidx in reversed(span_ends[seg_start]):
                if po_stack and po_stack[-1][0] == sidx:
                    po_stack.pop()
                if active_spans and active_spans[-1][0] == sidx:
                    _, pushed, n_clips = active_spans.pop()
                    if pushed:
                        commands.append(PopGroup())
                    elif (
                        n_clips == 0 and float(spans[sidx].node.style["opacity"]) <= 0.0
                    ):
                        hidden_depth -= 1
                    for _ in range(n_clips):
                        commands.append(PopPathClip())
        if seg_start in span_starts:
            for sidx in span_starts[seg_start]:
                st = spans[sidx].node.style
                op = float(st["opacity"])
                po_stack.append((sidx, svg_paint_order(st)))
                if op <= 0.0:
                    active_spans.append((sidx, False, 0))
                    hidden_depth += 1
                    continue
                n_clips = emit_clip_path(
                    commands,
                    st["clip-path"],
                    clip_paths,
                    text_ctm,
                    st,
                    lambda: bbox,
                    _stroke_bbox,
                    cur_vb,
                    uvw,
                    uvh,
                    diag,
                    root_fs,
                    measurer=measurer,
                )
                pushed = op < 1.0
                if pushed:
                    commands.append(PushGroup(op))
                active_spans.append((sidx, pushed, n_clips))

        if hidden_depth > 0 or seg_start >= seg_end:
            continue

        seg_po = po_stack[-1][1]
        has_fill = False
        has_stroke = False
        for k in range(seg_start, seg_end):
            gk = glyphs[k]
            if gk.style["visibility"] != "visible":
                continue
            fspec, sspec, _, _, _ = _paints_for_style(gk.style)
            if fspec is not None:
                has_fill = True
            if sspec is not None:
                has_stroke = True
            if has_fill and has_stroke:
                break

        for stage in seg_po:
            if stage == "fill" and not has_fill:
                continue
            if stage == "stroke" and not has_stroke:
                continue
            for k in range(seg_start, seg_end):
                if tick is not None and not k & 1023:
                    tick()
                gk = glyphs[k]
                if gk.style["visibility"] != "visible":
                    continue
                fspec, sspec, sobj, ns, _ = _paints_for_style(gk.style)
                _emit_glyph_stage(
                    commands,
                    gk,
                    stage,
                    fspec,
                    sspec,
                    sobj,
                    ns,
                    text_ctm,
                    pushed_ctm,
                    host_offset,
                    host_offset_inv,
                    measurer,
                    user_path_cache,
                )

    while active_spans:
        sidx, pushed, n_clips = active_spans.pop()
        if pushed:
            commands.append(PopGroup())
        for _ in range(n_clips):
            commands.append(PopPathClip())

    if pushed_text_group:
        commands.append(PopGroup())
    for _ in range(n_text_clips):
        commands.append(PopPathClip())

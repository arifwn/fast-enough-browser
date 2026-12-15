"""Pixel-level and determinism tests for ``RasterBackend``."""

from __future__ import annotations

import hashlib

from fastenough import dom, renderer
from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.display_list import (
    DisplayList,
    DrawText,
    FillRect,
    FontSpec,
    PopClip,
    PushClip,
)
from fastenough.renderer.fonts.bitmap import load_spleen_font
from fastenough.renderer.geometry import Point, Rect


def _px(buf: RasterBackend, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * buf.width + x) * 4
    return (buf.rgba[idx], buf.rgba[idx + 1], buf.rgba[idx + 2], buf.rgba[idx + 3])


def test_fill_rect_corners_and_outside_pixels() -> None:
    buf = RasterBackend(20, 20, background=(255, 255, 255, 255))
    dl = DisplayList([FillRect(Rect(3, 4, 5, 6), (10, 20, 30, 255))])
    buf.draw(dl)

    # Corners inside: (3, 4), (7, 4), (3, 9), (7, 9).
    for x, y in ((3, 4), (7, 4), (3, 9), (7, 9)):
        assert _px(buf, x, y) == (10, 20, 30, 255)
    # Just outside: (2, 4), (8, 4), (3, 3), (3, 10).
    for x, y in ((2, 4), (8, 4), (3, 3), (3, 10)):
        assert _px(buf, x, y) == (255, 255, 255, 255)


def test_translucent_blending_exact_bytes() -> None:
    # 1) Over opaque white (255, 255, 255, 255) with (100, 0, 200, 128).
    # sa=128, inv_sa=127:
    # r = (100*128 + 255*127 + 127) // 255 = (12800 + 32385 + 127) // 255 = 45312 // 255 = 177
    # g = (0*128 + 255*127 + 127) // 255 = 32512 // 255 = 127
    # b = (200*128 + 255*127 + 127) // 255 = 58112 // 255 = 227
    buf = RasterBackend(4, 4, background=(255, 255, 255, 255))
    buf.draw(DisplayList([FillRect(Rect(0, 0, 4, 4), (100, 0, 200, 128))]))
    assert _px(buf, 0, 0) == (177, 127, 227, 255)

    # 2) Over transparent (0, 0, 0, 0): straight alpha copies source directly.
    buf2 = RasterBackend(4, 4, background=(0, 0, 0, 0))
    buf2.draw(DisplayList([FillRect(Rect(0, 0, 4, 4), (100, 50, 200, 128))]))
    assert _px(buf2, 0, 0) == (100, 50, 200, 128)


def test_clipping_and_scroll_offset() -> None:
    buf = RasterBackend(16, 16, background=(0, 0, 0, 255))
    dl = DisplayList(
        [
            PushClip(Rect(4, 4, 6, 6)),
            FillRect(Rect(0, 0, 20, 20), (255, 0, 0, 255)),
            PopClip(),
        ]
    )
    buf.draw(dl, offset=(2, 2))
    # Shifted by (-2, -2): clip is [2, 8) x [2, 8).
    assert _px(buf, 2, 2) == (255, 0, 0, 255)
    assert _px(buf, 7, 7) == (255, 0, 0, 255)
    assert _px(buf, 1, 2) == (0, 0, 0, 255)
    assert _px(buf, 8, 7) == (0, 0, 0, 255)


def test_glyph_pixels_set_and_unset_at_16px() -> None:
    font = load_spleen_font(16)
    g = font.glyph(ord("H"))
    buf = RasterBackend(16, 20, background=(255, 255, 255, 255))
    spec = FontSpec(size=16.0, weight=400, style="normal", key="spleen-8x16@1")
    buf.draw(DisplayList([DrawText(Point(0, 12), "H", spec, (0, 0, 0, 255))]))

    # Compare every pixel in the glyph bounding box against the BDF bitmap.
    gy_top = 12 - (g.y_offset + g.height)
    gx_left = g.x_offset
    set_count = 0
    unset_count = 0
    for r, row_bits in enumerate(g.rows):
        for c in range(g.width):
            bit = (row_bits >> (g.width - 1 - c)) & 1
            px = _px(buf, gx_left + c, gy_top + r)
            if bit:
                assert px == (0, 0, 0, 255)
                set_count += 1
            else:
                assert px == (255, 255, 255, 255)
                unset_count += 1
    assert set_count > 0
    assert unset_count > 0


def test_bold_and_italic_glyph_rendering() -> None:
    buf_normal = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_bold = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_italic = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_normal.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 400, "normal", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    buf_bold.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 700, "normal", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    buf_italic.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 400, "italic", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    assert buf_bold.rgba != buf_normal.rgba
    assert buf_italic.rgba != buf_normal.rgba
    # Bold has strictly more black pixels than normal.
    black_normal = sum(
        1 for i in range(0, len(buf_normal.rgba), 4) if buf_normal.rgba[i] == 0
    )
    black_bold = sum(
        1 for i in range(0, len(buf_bold.rgba), 4) if buf_bold.rgba[i] == 0
    )
    assert black_bold > black_normal


def test_page_paint_determinism_sha256() -> None:
    html1 = (
        "<body style='margin:0;background:#f8f9fa'>"
        "<div style='margin:8px;padding:6px;border:2px solid #224466;background:#ffffff'>"
        "<h1 style='margin:0;font-size:32px'>Title</h1>"
        "<p style='margin:4px 0;text-decoration:underline'>Hello world</p>"
        "</div></body>"
    )
    html2 = (
        "<body style='margin:0'>"
        "<div style='width:80px;height:40px;background:rgba(200,50,50,0.5)'></div>"
        "<ul><li>One</li><li>Two</li></ul>"
        "</body>"
    )

    hashes = []
    for html in (html1, html2):
        page = renderer.Page(dom.parse(html), viewport_width=200)
        buf_a = RasterBackend(200, 120)
        buf_b = RasterBackend(200, 120)
        page.paint(buf_a)
        page.paint(buf_b)
        assert buf_a.rgba == buf_b.rgba
        hashes.append(hashlib.sha256(buf_a.rgba).hexdigest())

    assert hashes == [
        "28cf59cafa471cbb47716dffc6042da42900aaf3291b29d0f602b45c321ca5c5",
        "d2a37fce454ff03620d275088676875e468224b02eb40d6c513c75102a132a33",
    ]


def test_border_corners_split_on_the_diagonal() -> None:
    html = (
        "<body style='margin:0'>"
        "<div style='width:6px;height:6px;"
        "border-top:2px solid #ff0000;border-bottom:2px solid #00ff00;"
        "border-left:2px solid #0000ff;border-right:2px solid #ffff00'>"
        "</div></body>"
    )
    buf = RasterBackend(12, 12, background=(255, 255, 255, 255))
    renderer.Page(dom.parse(html), viewport_width=12).paint(buf)
    # Each corner is a 2x2 square cut by the line to the inner corner, as in
    # Chrome: one pixel to either side, and half each on the line.
    assert _px(buf, 1, 0) == (255, 0, 0, 255)
    assert _px(buf, 0, 1) == (0, 0, 255, 255)
    assert _px(buf, 0, 0) == (128, 0, 128, 255)
    assert _px(buf, 8, 0) == (255, 0, 0, 255)
    assert _px(buf, 9, 1) == (255, 255, 0, 255)
    assert _px(buf, 1, 9) == (0, 255, 0, 255)
    assert _px(buf, 0, 8) == (0, 0, 255, 255)
    assert _px(buf, 8, 9) == (0, 255, 0, 255)
    assert _px(buf, 9, 8) == (255, 255, 0, 255)
    # Middle left/right are blue/yellow; center is white.
    assert _px(buf, 0, 4) == (0, 0, 255, 255)
    assert _px(buf, 9, 4) == (255, 255, 0, 255)
    assert _px(buf, 4, 4) == (255, 255, 255, 255)


def test_canvas_background_fills_the_whole_buffer() -> None:
    # The canvas is infinite: a body background covers the buffer below the
    # content and at any scroll offset, not a rectangle the size of the page.
    html = "<body style='margin:0;background:#112233'><p style='margin:0'>hi</p></body>"
    page = renderer.Page(dom.parse(html), viewport_width=40)
    for offset in ((0, 0), (0, 500), (-30, -30)):
        buf = RasterBackend(40, 300)
        buf.draw(page.display_list(), offset=offset)
        for x, y in ((0, 0), (39, 299), (20, 150)):
            i = (y * 40 + x) * 4
            assert tuple(buf.rgba[i : i + 4]) == (0x11, 0x22, 0x33, 255), (offset, x, y)


def test_synthetic_bold_widens_strokes_with_the_font_size() -> None:
    from fastenough.renderer.fonts.bitmap import font_key

    def ink(weight: int, height: int) -> int:
        buf = RasterBackend(80, 80, background=(255, 255, 255, 255))
        spec = FontSpec(float(height), weight, "normal", font_key(height, 1))
        buf.draw(DisplayList([DrawText(Point(4, height), "l", spec, (0, 0, 0, 255))]))
        return sum(1 for i in range(0, len(buf.rgba), 4) if buf.rgba[i] == 0)

    # One extra column of ink per glyph row at 16px, four at 64px.
    assert ink(700, 16) > ink(400, 16)
    assert ink(700, 64) - ink(400, 64) >= 3 * (ink(700, 16) - ink(400, 16))


# --- DrawPath (step 6d) -------------------------------------------------------------
import pytest

from fastenough.renderer import (
    BuiltinPathRasterizer,
    DrawPath,
    Mask,
    Path,
    PathBuilder,
    PathRasterizerError,
    Stroke,
    Transform,
)

RECT = Path.rect(2, 2, 5, 4)


def _draw(
    commands, size=16, background=(255, 255, 255, 255), offset=(0.0, 0.0), **kwargs
) -> RasterBackend:
    buf = RasterBackend(size, size, background, **kwargs)
    buf.draw(DisplayList(commands), offset)
    return buf


@pytest.mark.parametrize(
    "background",
    [(255, 255, 255, 255), (0, 0, 0, 0), (50, 60, 70, 100)],
    ids=["opaque", "transparent", "translucent"],
)
@pytest.mark.parametrize(
    "color", [(10, 20, 30, 255), (200, 100, 50, 128), (9, 9, 9, 0)]
)
def test_a_covered_path_blends_exactly_like_a_fill_rect(background, color):
    path = _draw([DrawPath(RECT, Transform(), color)], background=background)
    rect = _draw([FillRect(Rect(2, 2, 5, 4), color)], background=background)
    assert path.rgba == rect.rgba


def test_partial_coverage_blends_by_hand_calculated_bytes():
    half = Path.rect(1.5, 1, 3, 1)  # pixel (1, 1) is half covered
    # coverage 128: effective alpha (255 * 128 + 127) // 255 = 128
    # over opaque white: (0 * 128 + 255 * 127 + 127) // 255 = 127
    assert _px(_draw([DrawPath(half, Transform(), (0, 0, 0, 255))]), 1, 1) == (
        127,
        127,
        127,
        255,
    )
    # over transparent: the colour, with the alpha of the coverage
    assert _px(
        _draw([DrawPath(half, Transform(), (0, 0, 0, 255))], background=(0, 0, 0, 0)),
        1,
        1,
    ) == (0, 0, 0, 128)
    # over a translucent pixel (200, 100, 50, 100) with (10, 20, 30): da_inv = 100 * 127 = 12700,
    # out_a * 255 = 128 * 255 + 12700 = 45340, so r = (10 * 32640 + 200 * 12700 + 22670) // 45340 = 63, ...
    got = _px(
        _draw(
            [DrawPath(half, Transform(), (10, 20, 30, 255))],
            background=(200, 100, 50, 100),
        ),
        1,
        1,
    )
    assert got == (63, 42, 36, 178)
    # a translucent colour scales its alpha by the coverage: (128 * 128 + 127) // 255 = 64
    assert _px(
        _draw([DrawPath(half, Transform(), (0, 0, 0, 128))], background=(0, 0, 0, 0)),
        1,
        1,
    ) == (0, 0, 0, 64)


def test_a_path_obeys_the_clip_stack_and_the_scroll_offset():
    big = Path.rect(0, 0, 40, 40)
    clipped = _draw(
        [
            PushClip(Rect(3, 3, 4, 5)),
            DrawPath(big, Transform(), (0, 0, 0, 255)),
            PopClip(),
        ]
    )
    inside = {
        (x, y)
        for y in range(16)
        for x in range(16)
        if _px(clipped, x, y) == (0, 0, 0, 255)
    }
    assert inside == {(x, y) for x in range(3, 7) for y in range(3, 8)}
    scrolled = _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255))], offset=(1.0, 2.0))
    assert _px(scrolled, 1, 0) == (0, 0, 0, 255)
    assert _px(scrolled, 5, 3) == (
        0,
        0,
        0,
        255,
    )
    assert _px(scrolled, 6, 3) == (255, 255, 255, 255)
    assert _px(scrolled, 1, 4) == (
        255,
        255,
        255,
        255,
    )
    fractional = _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255))], offset=(0.5, 0.0))
    assert _px(fractional, 1, 3) == (
        127,
        127,
        127,
        255,
    )  # not snapped: half of column 1 is covered


def test_the_transform_of_a_command_is_applied_after_the_scroll_offset():
    shifted = _draw(
        [DrawPath(RECT, Transform.translate(4, 0), (0, 0, 0, 255))], offset=(4.0, 0.0)
    )
    assert shifted.rgba == _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255))]).rgba


def test_a_translucent_stroke_that_crosses_itself_has_one_even_colour():
    cross = (
        PathBuilder()
        .move_to(2, 2)
        .line_to(14, 14)
        .line_to(14, 2)
        .line_to(2, 14)
        .build()
    )
    buf = _draw(
        [DrawPath(cross, Transform(), (0, 0, 200, 100), stroke=Stroke(3, join="round"))]
    )
    colours = {_px(buf, x, y) for y in range(16) for x in range(16)}
    inked = {c for c in colours if c != (255, 255, 255, 255)}
    # fully covered pixels all have the colour of one pass; partly covered ones are between it and white
    full = (
        155,
        155,
        233,
        255,
    )  # (0 * 100 + 255 * 155 + 127) // 255 for red, (200 * 100 + 255 * 155 + 127) // 255 for blue
    assert full in inked
    assert not any(
        c[0] < 155 for c in colours
    )  # nowhere is it darker: no double blending


def test_invisible_paths_draw_nothing():
    assert _draw([DrawPath(RECT, Transform(), (0, 0, 0, 0))]).rgba == _draw([]).rgba
    assert (
        _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255), stroke=Stroke(0))]).rgba
        == _draw([]).rgba
    )
    assert _draw([DrawPath(Path(), Transform(), (0, 0, 0, 255))]).rgba == _draw([]).rgba


def test_a_command_it_does_not_know_is_an_error():
    with pytest.raises(TypeError, match="unknown display list command"):
        _draw([object()])  # type: ignore[list-item]
    with pytest.raises(TypeError, match="unknown display list command"):
        DisplayList([object()]).dump()  # type: ignore[list-item]


class Recording:
    """A replacement path rasterizer: fills the rectangle (2, 2)-(6, 5) with ``coverage``."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def fill(self, path, transform, fill_rule, clip):
        self.calls.append(("fill", path, transform, fill_rule, clip))
        return (
            self.result
            if self.result is not None
            else Mask.from_bytes(2, 2, 4, 3, bytes([255] * 12))
        )

    def stroke(self, path, transform, stroke, clip):
        self.calls.append(("stroke", path, transform, stroke, clip))
        return Mask.from_bytes(0, 0, 2, 1, bytes([128, 255]))


def test_a_replacement_rasterizer_is_used_and_called_with_device_values():
    rec = Recording()
    buf = _draw(
        [
            PushClip(Rect(0, 0, 10, 10)),
            DrawPath(RECT, Transform.translate(1, 1), (0, 0, 0, 255), "evenodd"),
        ],
        offset=(0.5, 0.0),
        path_rasterizer=rec,
    )
    ((kind, path, transform, rule, clip),) = rec.calls
    assert (kind, path, rule, clip) == ("fill", RECT, "evenodd", (0, 0, 10, 10))
    assert transform == Transform(
        1, 0, 0, 1, 0.5, 1
    )  # the offset is part of the transform
    assert {(x, y) for y in range(16) for x in range(16) if _px(buf, x, y)[0] == 0} == {
        (x, y) for x in range(2, 6) for y in range(2, 5)
    }
    s = Stroke(2)
    rec2 = Recording()
    buf2 = _draw(
        [DrawPath(RECT, Transform(), (0, 0, 0, 255), stroke=s)], path_rasterizer=rec2
    )
    assert rec2.calls[0][0] == "stroke"
    assert rec2.calls[0][3] is s
    assert _px(buf2, 0, 0) == (127, 127, 127, 255)
    assert _px(buf2, 1, 0) == (0, 0, 0, 255)


def test_a_replacement_that_returns_nothing_draws_nothing():
    class Nothing:
        def fill(self, *args):
            return None

        stroke = fill

    assert (
        _draw(
            [DrawPath(RECT, Transform(), (0, 0, 0, 255))], path_rasterizer=Nothing()
        ).rgba
        == _draw([]).rgba
    )


@pytest.mark.parametrize(
    "result",
    [
        "not a mask",
        Mask.from_bytes(14, 2, 4, 3, bytes([255] * 12)),  # sticks out of the buffer
        Mask(2, 2, 4, 3, [None, None]),  # two rows for a height of three
        Mask(2, 2, 4, 1, [((0, 9, 255),)]),  # a run wider than the mask
        Mask(2, 2, 4, 1, [((0, 2, b"\xff"),)]),  # two pixels, one byte
    ],
)
def test_a_wrong_answer_from_a_replacement_is_an_error_not_a_fallback(result):
    rec = Recording(result)
    with pytest.raises(PathRasterizerError):
        _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255))], path_rasterizer=rec)


def test_a_failing_replacement_raises_its_own_error():
    class Broken:
        def fill(self, *args):
            raise RuntimeError("native library failed")

        stroke = fill

    with pytest.raises(RuntimeError, match="native library failed"):
        _draw([DrawPath(RECT, Transform(), (0, 0, 0, 255))], path_rasterizer=Broken())


def test_the_builtin_rasterizer_is_shared_and_replaceable_per_backend():
    a, b = RasterBackend(4, 4), RasterBackend(4, 4)
    assert a.path_rasterizer is b.path_rasterizer
    own = BuiltinPathRasterizer()
    assert RasterBackend(4, 4, path_rasterizer=own).path_rasterizer is own

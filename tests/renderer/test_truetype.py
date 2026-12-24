"""Tests for pure Python TrueType font parsing, measurement, and drawing (step 6g)."""

from __future__ import annotations

import importlib.util
import pathlib
import random
import time

import pytest

from fastenough import dom
from fastenough.renderer import (
    DisplayList,
    DrawText,
    FontError,
    FontSpec,
    Mask,
    Page,
    Path,
    PathRasterizer,
    Point,
    RasterBackend,
    TextBackend,
    Transform,
    TrueTypeFont,
    TrueTypeMeasurer,
    VectorFont,
    parse_truetype,
)
from fastenough.renderer.backends._text_tt import GLYPH_CACHE_BYTES, GlyphMaskCache
from fastenough.renderer.fonts.truetype import (
    MAX_COMPOSITE_DEPTH,
    MAX_GLYPH_POINTS,
)

_MAKE_PATH = pathlib.Path(__file__).parent / "data" / "ttf" / "make.py"
_SPEC = importlib.util.spec_from_file_location("_ttf_make", _MAKE_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
_MAKE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MAKE)

EmptyGlyph = _MAKE.EmptyGlyph
SimpleGlyph = _MAKE.SimpleGlyph
CompositeComponent = _MAKE.CompositeComponent
CompositeGlyph = _MAKE.CompositeGlyph
build_cmap_format0 = _MAKE.build_cmap_format0
build_cmap_format4 = _MAKE.build_cmap_format4
build_cmap_format6 = _MAKE.build_cmap_format6
build_cmap_format12 = _MAKE.build_cmap_format12
build_cmap_table = _MAKE.build_cmap_table
build_ttc = _MAKE.build_ttc
build_ttf = _MAKE.build_ttf
make_sample_font = _MAKE.make_sample_font


def _style(css_text: str) -> dict:
    doc = dom.parse(f"<!doctype html><p style='{css_text}'>x</p>")
    p = doc.query_selector("p")
    assert p is not None
    from fastenough import css

    resolver = css.StyleResolver()
    return dict(resolver.computed_style(p))


# ----------------------------------------------------------------------
# Phase 1: sfnt, ttcf, tables, cmap, glyf, hostile input, fuzzing
# ----------------------------------------------------------------------


@pytest.mark.parametrize("loca_format", [0, 1])
def test_basic_tables_and_both_loca_formats(loca_format: int) -> None:
    data = make_sample_font(loca_format=loca_format)
    font = parse_truetype(data)
    assert isinstance(font, TrueTypeFont)
    assert isinstance(font, VectorFont)
    assert font.units_per_em == 1000
    assert font.family == "TestSans"
    assert font.subfamily == "Regular"
    assert font.weight == 400
    assert font.underline_position == -100
    assert font.underline_thickness == 50
    assert font.glyph_id(ord("A")) == 2
    assert font.glyph_id(ord("V")) == 3
    assert font.glyph_id(0x12345) == 0  # missing -> .notdef
    assert font.advance_width(2) == 680
    assert font.left_side_bearing(2) == 50
    assert font.kerning(2, 3) == -80


def test_sfnt_true_and_rejects_otto() -> None:
    g0 = SimpleGlyph([[(0, 0, True), (0, 500, True), (500, 500, True)]], 500)
    true_data = build_ttf([g0], {ord("a"): 0}, sfnt_version=b"true")
    font = TrueTypeFont.from_bytes(true_data)
    assert font.num_glyphs == 1

    otto_data = b"OTTO" + true_data[4:]
    with pytest.raises(FontError, match="CFF "):
        TrueTypeFont.from_bytes(otto_data)


def test_ttcf_collection() -> None:
    g0 = SimpleGlyph([[(0, 0, True), (0, 500, True), (500, 0, True)]], 500)
    f0 = build_ttf([g0], {ord("a"): 0}, family="First", subfamily="Regular")
    f1 = build_ttf(
        [g0], {ord("b"): 0}, family="Second", subfamily="Bold", os2={"weight": 700}
    )
    ttc = build_ttc([f0, f1], version=2)

    font0 = TrueTypeFont.from_bytes(ttc, index=0)
    font1 = TrueTypeFont.from_bytes(ttc, index=1)
    assert font0.family == "First"
    assert font1.family == "Second"
    assert font1.weight == 700
    assert font0.key != font1.key

    with pytest.raises(FontError):
        TrueTypeFont.from_bytes(ttc, index=2)
    with pytest.raises(FontError):
        TrueTypeFont.from_bytes(ttc, index=-1)
    with pytest.raises(FontError):
        TrueTypeFont.from_bytes(f0, index=1)


def test_cmap_formats_and_full_repertoire_preference() -> None:
    g0 = EmptyGlyph(500)
    g1 = SimpleGlyph([[(10, 0, True), (10, 500, True), (400, 0, True)]], 500)
    g2 = SimpleGlyph([[(20, 0, True), (20, 600, True), (420, 0, True)]], 600)

    for fmt in (0, 4, 6, 12):
        data = build_ttf([g0, g1], {ord("A"): 1}, cmap_format=fmt)
        font = TrueTypeFont.from_bytes(data)
        assert font.glyph_id(ord("A")) == 1
        assert font.glyph_id(ord("Z")) == 0

    # Both BMP format 4 (3, 1) and full-repertoire format 12 (3, 10) present:
    # format 12 must win and map supplementary plane code points!
    sub4 = build_cmap_format4({ord("A"): 1})
    sub12 = build_cmap_format12([(ord("A"), ord("A"), 2), (0x1F600, 0x1F600, 1)])
    cmap = build_cmap_table([(3, 1, sub4), (3, 10, sub12)])
    data = build_ttf([g0, g1, g2], cmap_table=cmap)
    font = TrueTypeFont.from_bytes(data)
    assert font.glyph_id(ord("A")) == 2
    assert font.glyph_id(0x1F600) == 1


def test_glyf_quadratic_implied_midpoints_and_offcurve_start() -> None:
    # Contour of 4 off-curve points -> 4 quadratics starting at midpoint(p3, p0)
    g0 = EmptyGlyph(500)
    circle = SimpleGlyph(
        contours=[
            [(250, 500, False), (500, 250, False), (250, 0, False), (0, 250, False)]
        ],
        advance_width=500,
    )
    # Contour starting off-curve with last point on-curve
    mixed = SimpleGlyph(
        contours=[[(250, 500, False), (500, 250, True), (0, 250, True)]],
        advance_width=500,
    )
    data = build_ttf([g0, circle, mixed], {ord("O"): 1, ord("D"): 2})
    font = TrueTypeFont.from_bytes(data)

    segs_o = list(font.glyph_path(1).segments())
    assert segs_o == [
        ("M", (125.0, 375.0)),
        ("Q", (250.0, 500.0, 375.0, 375.0)),
        ("Q", (500.0, 250.0, 375.0, 125.0)),
        ("Q", (250.0, 0.0, 125.0, 125.0)),
        ("Q", (0.0, 250.0, 125.0, 375.0)),
        ("Z", ()),
    ]
    segs_d = list(font.glyph_path(2).segments())
    assert segs_d == [
        ("M", (0.0, 250.0)),
        ("Q", (250.0, 500.0, 500.0, 250.0)),
        ("Z", ()),
    ]


def test_composite_glyph_flags_2x2_anchor_and_nested() -> None:
    g0 = EmptyGlyph(500)
    # Simple triangle: points 0=(0,0), 1=(100,200), 2=(200,0)
    tri = SimpleGlyph([[(0, 0, True), (100, 200, True), (200, 0, True)]], 300)
    # Simple dot: points 0=(0,0), 1=(0,50), 2=(50,0)
    dot = SimpleGlyph([[(0, 0, True), (0, 50, True), (50, 0, True)]], 100)
    # Composite 3: 2x2 rotation/scale (90 deg CCW: xx=0, xy=1, yx=-1, yy=0) + SCALED_COMPONENT_OFFSET
    comp_scaled = CompositeGlyph(
        [
            CompositeComponent(
                glyph_id=1,
                dx=10,
                dy=20,
                scale=(0.0, 1.0, -1.0, 0.0),
                flags_extra=0x0800,  # SCALED_COMPONENT_OFFSET
            )
        ],
        advance_width=300,
    )
    # Composite 4: anchor point matching (tri point 1 = (100,200) matched to dot point 0 = (0,0))
    comp_anchor = CompositeGlyph(
        [
            CompositeComponent(glyph_id=1, dx=0, dy=0),
            CompositeComponent(glyph_id=2, anchor=(1, 0)),
        ],
        advance_width=300,
    )
    # Composite 5: nested composite referencing composite 4 shifted by (50, 0)
    comp_nested = CompositeGlyph(
        [CompositeComponent(glyph_id=4, dx=50, dy=0)],
        advance_width=350,
    )
    data = build_ttf(
        [g0, tri, dot, comp_scaled, comp_anchor, comp_nested],
        {ord("a"): 3, ord("b"): 4, ord("c"): 5},
    )
    font = TrueTypeFont.from_bytes(data)

    pts3, _, _ = font._glyph_contours(3)
    # With SCALED_COMPONENT_OFFSET and (xx=0, xy=1, yx=-1, yy=0), dx=10, dy=20:
    # (x+10, y+20) transformed -> (-(y+20), x+10)
    assert pts3 == [(-20.0, 10.0), (-220.0, 110.0), (-20.0, 210.0)]

    pts4, ends4, _ = font._glyph_contours(4)
    assert ends4 == [2, 5]
    # dot shifted so point 0 is at (100, 200)
    assert pts4[3:] == [(100.0, 200.0), (100.0, 250.0), (150.0, 200.0)]

    pts5, ends5, _ = font._glyph_contours(5)
    assert ends5 == [2, 5]
    assert pts5[3:] == [(150.0, 200.0), (150.0, 250.0), (200.0, 200.0)]


def test_lazy_glyph_parsing_and_hostile_composites() -> None:
    g0 = EmptyGlyph(500)
    good = SimpleGlyph([[(0, 0, True), (0, 500, True), (500, 0, True)]], 500)
    # Self-recursive composite at glyph 2
    cycle = CompositeGlyph([CompositeComponent(glyph_id=2)], 500)
    # Mutual cycle 3 <-> 4
    c3 = CompositeGlyph([CompositeComponent(glyph_id=4)], 500)
    c4 = CompositeGlyph([CompositeComponent(glyph_id=3)], 500)

    data = build_ttf([g0, good, cycle, c3, c4], {ord("a"): 1, ord("b"): 2, ord("c"): 3})
    # Opening must succeed without decoding glyphs 2, 3, 4!
    font = TrueTypeFont.from_bytes(data)
    assert len(font.glyph_path(1)) > 0

    with pytest.raises(FontError, match="cycle"):
        font.glyph_path(2)
    with pytest.raises(FontError, match="cycle"):
        font.glyph_path(3)

    # Exponential DAG attack (20 levels where each includes the previous twice)
    dag_glyphs: list = [good]
    for prev_id in range(20):
        dag_glyphs.append(
            CompositeGlyph(
                [
                    CompositeComponent(glyph_id=prev_id),
                    CompositeComponent(glyph_id=prev_id),
                ],
                500,
            )
        )
    dag_data = build_ttf(dag_glyphs, {ord("a"): len(dag_glyphs) - 1})
    dag_font = TrueTypeFont.from_bytes(dag_data)
    with pytest.raises(FontError):
        dag_font.glyph_path(len(dag_glyphs) - 1)


def test_fuzz_mutated_font_only_raises_font_error() -> None:
    base = bytearray(make_sample_font())
    rng = random.Random(20261222)
    for _ in range(300):
        mutated = bytearray(base)
        # Mutate 1 to 4 random bytes or truncate
        if rng.random() < 0.2:
            cut = rng.randint(0, len(mutated) - 1)
            mutated = mutated[:cut]
        else:
            for _ in range(rng.randint(1, 4)):
                idx = rng.randrange(len(mutated))
                mutated[idx] = rng.randrange(256)
        try:
            font = TrueTypeFont.from_bytes(mutated)
            for gid in range(min(font.num_glyphs, 12)):
                font.advance_width(gid)
                font.left_side_bearing(gid)
                font.glyph_path(gid)
            for cp in (0x20, ord("A"), ord("V"), 0x00C1, 0xFFFF):
                font.glyph_id(cp)
        except FontError:
            pass


# ----------------------------------------------------------------------
# Phase 2: TrueTypeMeasurer
# ----------------------------------------------------------------------


def test_measurer_metrics_kerning_and_notdef() -> None:
    g0 = SimpleGlyph(
        [[(0, 0, True), (0, 600, True), (400, 600, True), (400, 0, True)]], 450
    )
    space = EmptyGlyph(250)
    g_a = SimpleGlyph([[(0, 0, True), (250, 700, True), (500, 0, True)]], 500)
    g_v = SimpleGlyph([[(0, 700, True), (250, 0, True), (500, 700, True)]], 500)

    # 1. USE_TYPO_METRICS = True -> uses OS/2 typo metrics (750, -250, 50)
    ttf_typo = build_ttf(
        [g0, space, g_a, g_v],
        {32: 1, ord("A"): 2, ord("V"): 3},
        ascender=900,
        descender=-300,
        line_gap=200,
        os2={
            "typo_ascender": 750,
            "typo_descender": -250,
            "typo_line_gap": 50,
            "use_typo_metrics": True,
        },
        kern_pairs={(2, 3): -100},
    )
    font_typo = TrueTypeFont.from_bytes(ttf_typo)
    m_typo = TrueTypeMeasurer(font_typo)
    for method in (
        "measure_width",
        "line_height",
        "space_width",
        "font_metrics",
        "snap_inline",
        "snap_block",
    ):
        assert callable(getattr(m_typo, method))

    s20 = _style("font-size: 20px; line-height: normal")
    fm = m_typo.font_metrics(s20)
    assert fm.ascent == pytest.approx(15.0)
    assert fm.descent == pytest.approx(5.0)
    assert fm.height == pytest.approx(21.0)  # (750 + 250 + 50) * 20 / 1000
    assert m_typo.line_height(s20) == pytest.approx(21.0)
    assert m_typo.space_width(s20) == pytest.approx(5.0)
    assert m_typo.snap_inline(3.4) == 3.4
    assert m_typo.snap_block(3.4) == 3.4

    # Kerning: A (500) + V (500) + kern(-100) = 900 units = 18.0 px at 20px
    assert m_typo.measure_width("A", s20) == pytest.approx(10.0)
    assert m_typo.measure_width("AV", s20) == pytest.approx(18.0)
    # Missing character measures with glyph 0 (.notdef = 450 units = 9.0 px)
    assert m_typo.measure_width("?", s20) == pytest.approx(9.0)

    # 2. USE_TYPO_METRICS = False -> uses hhea (900, -300, 200)
    ttf_hhea = build_ttf(
        [g0, space, g_a, g_v],
        {32: 1, ord("A"): 2, ord("V"): 3},
        ascender=900,
        descender=-300,
        line_gap=200,
        os2={
            "typo_ascender": 750,
            "typo_descender": -250,
            "typo_line_gap": 50,
            "use_typo_metrics": False,
        },
    )
    m_hhea = TrueTypeMeasurer(TrueTypeFont.from_bytes(ttf_hhea))
    fm_h = m_hhea.font_metrics(s20)
    assert fm_h.ascent == pytest.approx(18.0)
    assert fm_h.descent == pytest.approx(6.0)
    assert fm_h.height == pytest.approx(28.0)
    assert m_hhea.line_height(
        _style("font-size: 20px; line-height: 1.5")
    ) == pytest.approx(30.0)


# ----------------------------------------------------------------------
# Phase 3: RasterBackend glyph drawing, fractional pos, effects, replacement
# ----------------------------------------------------------------------


def _inked_pixels(buf: RasterBackend) -> list[tuple[int, int, int]]:
    out = []
    rgba = buf.rgba
    for y in range(buf.height):
        for x in range(buf.width):
            i = (y * buf.width + x) * 4
            if rgba[i] < 255 or rgba[i + 1] < 255 or rgba[i + 2] < 255:
                out.append((x, y, 255 - rgba[i]))
    return out


def test_raster_draws_antialiased_glyphs_and_fractional_positions() -> None:
    font = TrueTypeFont.from_bytes(make_sample_font())
    measurer = TrueTypeMeasurer(font)
    html = "<body style='margin:0'><p style='margin:10px;font-size:24px'>AVO g\u00c1?</p></body>"
    page = Page(dom.parse(html), viewport_width=300.0, measurer=measurer)
    buf = RasterBackend(300, 80, background=(255, 255, 255, 255))
    page.paint(buf)
    inked = _inked_pixels(buf)
    assert inked
    # Anti-aliasing produces intermediate gray coverage values, not just 0/255
    assert any(0 < darkness < 255 for _, _, darkness in inked)

    # Fractional position difference (x=10.0 vs x=10.5) changes pixel coverage!
    spec = FontSpec(24.0, 400, "normal", font.key)
    dl0 = DisplayList([DrawText(Point(10.0, 30.0), "O", spec, (0, 0, 0, 255))])
    dl5 = DisplayList([DrawText(Point(10.5, 30.0), "O", spec, (0, 0, 0, 255))])
    b0 = RasterBackend(40, 40, background=(255, 255, 255, 255))
    b5 = RasterBackend(40, 40, background=(255, 255, 255, 255))
    b0.draw(dl0)
    b5.draw(dl5)
    assert b0.rgba != b5.rgba


def test_unknown_font_key_raises_never_falls_back() -> None:
    spec = FontSpec(16.0, 400, "normal", "truetype:does-not-exist@0")
    dl = DisplayList([DrawText(Point(5.0, 20.0), "A", spec, (0, 0, 0, 255))])
    buf = RasterBackend(40, 40)
    with pytest.raises(FontError):
        buf.draw(dl)


def test_decorations_shadow_text_clip_opacity_and_transform() -> None:
    font = TrueTypeFont.from_bytes(make_sample_font())
    measurer = TrueTypeMeasurer(font)
    html = (
        "<body style='margin:4px;font-size:20px'>"
        "<div style='text-decoration:underline line-through;text-shadow:2px 2px 2px #888'>AV</div>"
        "<div style='background:linear-gradient(red,blue);-webkit-background-clip:text;"
        "background-clip:text;color:transparent'>OO</div>"
        "<div style='opacity:0.5'>AV</div>"
        "<div style='transform:rotate(10deg)'>AV</div>"
        "</body>"
    )
    page = Page(dom.parse(html), viewport_width=200.0, measurer=measurer)
    buf = RasterBackend(200, 180, background=(255, 255, 255, 255))
    page.paint(buf)
    assert _inked_pixels(buf)

    # TextBackend remains unchanged
    grid = TextBackend(columns=40).render(Page(dom.parse("<p>AV</p>")))
    assert "AV" in grid.to_string()


def test_replaceable_parser_and_path_rasterizer() -> None:
    class CustomFont:
        key = "custom:mock-font"
        units_per_em = 1000
        ascender = 800
        descender = -200
        line_gap = 0
        x_height = 500
        underline_position = -100
        underline_thickness = 50
        has_kerning = False

        def glyph_id(self, codepoint: int) -> int:
            return 1 if codepoint == ord("X") else 0

        def advance_width(self, glyph_id: int) -> int:
            return 600

        def left_side_bearing(self, glyph_id: int) -> int:
            return 50

        def kerning(self, left_glyph: int, right_glyph: int) -> int:
            return 0

        def glyph_path(self, glyph_id: int) -> Path:
            return Path.rect(50, 0, 400, 700)

        def glyph_bounds(self, glyph_id: int):
            return (50.0, 0.0, 450.0, 700.0)

    custom_font = CustomFont()
    assert isinstance(custom_font, VectorFont)
    measurer = TrueTypeMeasurer(custom_font)
    page = Page(
        dom.parse("<p style='margin:0;font-size:20px'>X</p>"),
        viewport_width=100.0,
        measurer=measurer,
    )
    dl = page.display_list()
    # Explicit fonts= on RasterBackend finds CustomFont cleanly
    buf = RasterBackend(100, 40, fonts=[custom_font])
    buf.draw(dl)
    assert _inked_pixels(buf)

    # Custom PathRasterizer is invoked and its error is never hidden
    calls = 0

    class CountingRasterizer:
        def fill(self, path: Path, transform: Transform, fill_rule: str, clip):
            nonlocal calls
            calls += 1
            return Mask.from_bytes(clip[0], clip[1], 1, 1, b"\xff")

        def stroke(self, path: Path, transform: Transform, stroke, clip):
            return None

    assert isinstance(CountingRasterizer(), PathRasterizer)
    buf2 = RasterBackend(
        100, 40, path_rasterizer=CountingRasterizer(), fonts=custom_font
    )
    buf2.draw(dl)
    assert calls == 1
    # Second draw hits the glyph mask cache
    buf2.draw(dl)
    assert calls == 1

    class BrokenRasterizer:
        def fill(self, path, transform, fill_rule, clip):
            raise RuntimeError("boom")

        def stroke(self, path, transform, stroke, clip):
            return None

    buf3 = RasterBackend(100, 40, path_rasterizer=BrokenRasterizer(), fonts=custom_font)
    with pytest.raises(RuntimeError, match="boom"):
        buf3.draw(dl)


# ----------------------------------------------------------------------
# Hostile tests at two sizes with a ratio bound
# ----------------------------------------------------------------------


def _make_many_point_glyph(n_points: int) -> SimpleGlyph:
    contour = [(i % 800, (i * 7) % 800, True) for i in range(n_points)]
    return SimpleGlyph([contour], advance_width=900)


def test_hostile_65000_point_glyph_scales_linearly() -> None:
    times: list[float] = []
    for n in (6_500, 65_000):
        assert n <= MAX_GLYPH_POINTS
        ttf = build_ttf([_make_many_point_glyph(n)], {ord("a"): 0}, loca_format=1)
        t0 = time.perf_counter()
        font = TrueTypeFont.from_bytes(ttf)
        path = font.glyph_path(0)
        assert len(path) == n + 1  # M + (n-1) L + Z
        buf = RasterBackend(64, 64)
        buf.draw(
            DisplayList(
                [
                    DrawText(
                        Point(5.0, 50.0),
                        "a",
                        FontSpec(40.0, 400, "normal", font.key),
                        (0, 0, 0, 255),
                    )
                ]
            )
        )
        times.append(time.perf_counter() - t0)
    ratio = times[1] / max(times[0], 1e-6)
    assert ratio < 20.0, (
        f"65k vs 6.5k point glyph ratio too high: {ratio:.1f} ({times})"
    )


def test_hostile_10000_distinct_glyphs_cache_budget_and_scaling() -> None:
    glyphs = [
        SimpleGlyph(
            [[(50, 0, True), (50, 700, True), (450, 700, True), (450, 0, True)]], 500
        )
        for _ in range(10_000)
    ]
    mapping = {0xE000 + i: i for i in range(10_000)}
    ttf = build_ttf(glyphs, mapping, loca_format=1, cmap_format=12)
    font = TrueTypeFont.from_bytes(ttf)

    times: list[float] = []
    for count in (1_000, 10_000):
        text = "".join(chr(0xE000 + i) for i in range(count))
        dl = DisplayList(
            [
                DrawText(
                    Point(0.0, 20.0),
                    text,
                    FontSpec(16.0, 400, "normal", font.key),
                    (0, 0, 0, 255),
                )
            ]
        )
        buf = RasterBackend(256, 64, path_rasterizer=None)
        buf._glyph_cache = GlyphMaskCache(256 * 1024)
        t0 = time.perf_counter()
        buf.draw(dl)
        times.append(time.perf_counter() - t0)
        _, used_bytes, _, _ = buf.glyph_cache_info()
        assert used_bytes <= 256 * 1024
        assert GLYPH_CACHE_BYTES == 8 * 1024 * 1024
    ratio = times[1] / max(times[0], 1e-6)
    assert ratio < 20.0, (
        f"10k vs 1k distinct glyphs ratio too high: {ratio:.1f} ({times})"
    )


def test_hostile_composite_chain_at_depth_limit() -> None:
    base = SimpleGlyph([[(0, 0, True), (0, 500, True), (500, 0, True)]], 500)
    # Build chain of length MAX_COMPOSITE_DEPTH + 2:
    # gid 0 = base, gid k = composite(gid k-1). Depth of gid k is k.
    glyphs: list = [base]
    for prev in range(MAX_COMPOSITE_DEPTH + 1):
        glyphs.append(
            CompositeGlyph([CompositeComponent(glyph_id=prev, dx=1, dy=0)], 500)
        )
    ttf = build_ttf(
        glyphs, {ord("a"): MAX_COMPOSITE_DEPTH, ord("b"): MAX_COMPOSITE_DEPTH + 1}
    )
    font = TrueTypeFont.from_bytes(ttf)

    # At half limit vs exact limit: linear, both succeed
    t0 = time.perf_counter()
    pts_half, _, _ = font._glyph_contours(MAX_COMPOSITE_DEPTH // 2)
    t_half = time.perf_counter() - t0

    t1 = time.perf_counter()
    pts_max, _, _ = font._glyph_contours(MAX_COMPOSITE_DEPTH)
    t_max = time.perf_counter() - t1
    assert pts_half[0] == (float(MAX_COMPOSITE_DEPTH // 2), 0.0)
    assert pts_max[0] == (float(MAX_COMPOSITE_DEPTH), 0.0)
    assert t_max / max(t_half, 1e-6) < 10.0

    # One step past the depth limit raises FontError
    with pytest.raises(FontError, match="depth"):
        font.glyph_path(MAX_COMPOSITE_DEPTH + 1)


def test_hostile_cmap_format12_100000_groups_ratio() -> None:
    g0 = SimpleGlyph([[(0, 0, True), (0, 500, True), (500, 0, True)]], 500)
    times: list[float] = []
    for n_groups in (10_000, 100_000):
        # Non-contiguous codepoints (every 2nd codepoint) -> n_groups separate format 12 groups
        groups = [(0x10000 + i * 2, 0x10000 + i * 2, 0) for i in range(n_groups)]
        cmap = build_cmap_table([(3, 10, build_cmap_format12(groups))])
        ttf = build_ttf([g0], cmap_table=cmap)
        t0 = time.perf_counter()
        font = TrueTypeFont.from_bytes(ttf)
        for probe in (
            0x10000,
            0x10000 + (n_groups // 2) * 2,
            0x10000 + (n_groups - 1) * 2,
        ):
            assert font.glyph_id(probe) == 0
        times.append(time.perf_counter() - t0)
    ratio = times[1] / max(times[0], 1e-6)
    assert ratio < 20.0, (
        f"100k vs 10k cmap groups ratio too high: {ratio:.1f} ({times})"
    )

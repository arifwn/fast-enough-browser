"""Images in ``content`` and ``list-style-image`` (step 6d-2d).

Expected numbers are worked out by hand, or measured from headless screenshots
of Google Chrome 158.0.8127.107 (noted as "Chrome").
"""

from __future__ import annotations

import base64
import logging

import pytest

from fastenough import dom, renderer

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
RED = (255, 0, 0)
GREEN = (0, 128, 0)
BLUE = (0, 0, 255)
YELLOW = (255, 255, 0)


def _png_url(width: int, height: int, rgba: bytes) -> str:
    raw = renderer.encode_png(width, height, rgba)
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _svg_url(body: str) -> str:
    raw = f'<svg xmlns="http://www.w3.org/2000/svg" {body}</svg>'.encode("ascii")
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


PNG_20X10_RED = _png_url(20, 10, bytes((255, 0, 0, 255)) * 200)
PNG_10X30_BLUE = _png_url(10, 30, bytes((0, 0, 255, 255)) * 300)
PNG_30X40_RED = _png_url(30, 40, bytes((255, 0, 0, 255)) * 1200)
PNG_2X1_SPLIT = _png_url(2, 1, bytes((255, 0, 0, 255, 0, 0, 255, 255)))
SVG_NOSIZE = _svg_url('><rect width="100%" height="100%" fill="green"/>')
SVG_RATIO_2_1 = _svg_url('viewBox="0 0 2 1"><rect width="2" height="1" fill="green"/>')
SVG_30X20 = _svg_url(
    'width="30" height="20"><rect width="30" height="20" fill="green"/>'
)
SVG_W40 = _svg_url('width="40"><rect width="40" height="40" fill="green"/>')


def paint(
    html: str,
    width: int = 200,
    height: int = 160,
    *,
    loader=None,
    url: str | None = None,
    resolution: float = 1.0,
):
    from fastenough.css.media import MediaContext

    doc = dom.parse(f"<body style='margin:0'>{html}")
    page = renderer.Page(
        doc,
        viewport_width=width,
        viewport_height=height,
        url=url,
        loader=loader,
    )
    if resolution != 1.0:
        from fastenough import css

        resolver = css.StyleResolver(
            css.document_stylesheets(doc, url=url, loader=loader),
            media=MediaContext(width=width, height=height, resolution=resolution),
        )
        page = renderer.Page(
            doc,
            viewport_width=width,
            viewport_height=height,
            url=url,
            loader=loader,
            resolver=resolver,
        )
    target = renderer.RasterBackend(width, height)
    page.paint(target)

    def pixel(x: int, y: int) -> tuple[int, ...]:
        at = (y * width + x) * 4
        return tuple(target.rgba[at : at + 3])

    pixel.page = page  # type: ignore[attr-defined]
    pixel.data = bytes(target.rgba)  # type: ignore[attr-defined]
    return pixel


def extent(pixel, width: int = 200, height: int = 160, color=RED):
    found = [
        (x, y) for y in range(height) for x in range(width) if pixel(x, y) == color
    ]
    if not found:
        return None
    xs, ys = zip(*found, strict=True)
    return (min(xs), min(ys), max(xs) + 1, max(ys) + 1)


# -- ::before / ::after content ------------------------------------------------


def test_before_and_after_png_and_mixed_text() -> None:
    html = (
        f"<style>p{{margin:0;font-size:16px}}"
        f"p::before{{content:url({PNG_20X10_RED}) ' '}}"
        f"p::after{{content:url({PNG_10X30_BLUE})}}</style>"
        "<p>hi</p>"
    )
    pixel = paint(html)
    # 10x30 blue ::after raises the line baseline to 30px; 20x10 red sits at y=20..30.
    assert extent(pixel, color=RED) == (0, 20, 20, 30)
    bx0, by0, bx1, by1 = extent(pixel, color=BLUE)
    assert (bx1 - bx0, by1 - by0) == (10, 30)
    assert (by0, by1) == (0, 30)
    assert bx0 > 20


def test_before_width_height_do_not_resize_bitmap_but_size_gradient() -> None:
    # Chrome: ::before { display: block; width: 60px; height: 40px } keeps a 20x10 PNG
    # at 20x10, while a gradient takes the 60x40 pseudo-element content box.
    png_html = (
        f"<style>p{{margin:0}}p::before{{display:block;width:60px;height:40px;"
        f"content:url({PNG_20X10_RED})}}</style><p></p>"
    )
    # Spleen 16px: ascent = 12 -> 10px image sits at y=2..12 (width=20, not 60x40).
    assert extent(paint(png_html), color=RED) == (0, 2, 20, 12)

    grad_html = (
        "<style>p{margin:0}p::before{display:block;width:60px;height:40px;"
        "content:linear-gradient(red,red)}</style><p></p>"
    )
    assert extent(paint(grad_html), color=RED) == (0, 0, 60, 40)


def test_before_inline_gradient_in_sized_parent() -> None:
    # Chrome: an inline ::before gradient takes the parent block's content size.
    html = (
        "<style>div{width:80px;height:50px}"
        "div::before{content:linear-gradient(red,red)}</style><div></div>"
    )
    assert extent(paint(html), color=RED) == (0, 0, 80, 50)


@pytest.mark.parametrize(
    "grad",
    [
        "linear-gradient(red, red)",
        "radial-gradient(red, red)",
        "conic-gradient(red, red)",
        "repeating-linear-gradient(red 0 5px, red 5px 10px)",
        "repeating-radial-gradient(red 0 5px, red 5px 10px)",
        "repeating-conic-gradient(red 0 10deg, red 10deg 20deg)",
    ],
)
def test_all_six_gradient_functions_in_content(grad: str) -> None:
    html = f"<style>div{{width:40px;height:30px;content:{grad}}}</style><div></div>"
    assert extent(paint(html), color=RED) == (0, 0, 40, 30)


def test_before_svg_size_only_and_image_set() -> None:
    # SVG without dimensions defaults to 300x150 (Chrome) and paints nothing yet;
    # a border on ::before around it still shows its 300x150 layout size.
    svg_html = (
        f"<style>div{{display:inline-block;border:2px solid blue}}"
        f"div::before{{content:url({SVG_30X20})}}</style><div></div>"
    )
    pixel = paint(svg_html)
    # 30x20 SVG + 4px Spleen 16px descent below baseline + 4px border = 34x28.
    assert extent(pixel, color=BLUE) == (0, 0, 34, 28)
    assert pixel(10, 10) == WHITE
    assert "image/svg+xml" in str(pixel.page.image_errors[SVG_30X20])

    # image-set() picks 2x at resolution=2.
    set_html = (
        "<style>p{margin:0}p::before{content:image-set("
        f"url({PNG_20X10_RED}) 1x, url({PNG_30X40_RED}) 2x)}}</style><p></p>"
    )
    p1 = paint(set_html, resolution=1.0)
    p2 = paint(set_html, resolution=2.0)
    # 20x10 at 1x -> 20x10; 30x40 at 2x -> 15x20.
    r1 = extent(p1, color=RED)
    r2 = extent(p2, color=RED)
    assert (r1[2] - r1[0], r1[3] - r1[1]) == (20, 10)
    assert (r2[2] - r2[0], r2[3] - r2[1]) == (15, 20)


def test_shrink_to_fit_intrinsic_size_around_before_image() -> None:
    html = (
        f"<style>div{{display:inline-block;background:blue;font-size:0}}"
        f"div::before{{content:url({PNG_20X10_RED})}}</style><div></div>"
    )
    pixel = paint(html)
    # Spleen minimum ascent=12 -> 10px image sits at y=2..12.
    assert extent(pixel, color=RED) == (0, 2, 20, 12)
    # The inline-block shrank to 20px wide, not 300px or 200px.
    assert pixel(20, 5) == WHITE

    # SVG without explicit dimensions defaults to 300px in intrinsic sizing too
    # (300x150 + 4px Spleen 16px descent + 4px border = 304x158).
    svg_html = (
        f"<style>div{{display:inline-block;border:2px solid blue}}"
        f"div::before{{content:url({SVG_NOSIZE})}}</style><div></div>"
    )
    assert extent(
        paint(svg_html, width=400, height=200), width=400, height=200, color=BLUE
    ) == (
        0,
        0,
        304,
        158,
    )


# -- Element content -----------------------------------------------------------


def test_element_content_single_image_replaces_and_uses_object_fit() -> None:
    html = (
        f"<style>div{{width:60px;height:40px;object-fit:contain;background:blue;"
        f"content:url({PNG_20X10_RED})}}</style><div>ignored text</div>"
    )
    pixel = paint(html)
    # 20x10 contained in 60x40 -> 60x30 centred vertically (y=5..35), blue top/bottom.
    assert extent(pixel, color=RED) == (0, 5, 60, 35)
    assert extent(pixel, color=BLUE) == (0, 0, 60, 40)


def test_element_content_gradient_image_set_and_svg() -> None:
    grad = (
        "<style>div{width:50px;height:30px;content:linear-gradient(red,red)}</style>"
        "<div>ignored</div>"
    )
    assert extent(paint(grad), color=RED) == (0, 0, 50, 30)

    # Auto-sized gradient on an element is 0x0 (Chrome).
    auto_grad = "<style>div{content:linear-gradient(red,red)}</style><div>ignored</div>"
    assert extent(paint(auto_grad), color=RED) is None

    # image-set on element.
    iset = (
        f"<style>div{{content:image-set(url({PNG_20X10_RED}) 1x)}}</style>"
        "<div>ignored</div>"
    )
    assert extent(paint(iset), color=RED) == (0, 0, 20, 10)

    # SVG ratio-only on element stretches to containing width when auto.
    svg = (
        f"<style>div{{width:100px;border:2px solid blue;content:url({SVG_RATIO_2_1})}}</style>"
        "<div>ignored</div>"
    )
    assert extent(paint(svg), color=BLUE) == (0, 0, 104, 54)


def test_element_content_non_replacement_is_ignored() -> None:
    # Chrome: multiple items, mixed image+text, or strings do not replace children.
    for val in (
        f"url({PNG_20X10_RED}) url({PNG_10X30_BLUE})",
        f"url({PNG_20X10_RED}) 'x'",
        "'hello'",
    ):
        html = (
            f"<style>div{{width:60px;height:30px;background:yellow;content:{val}}}</style>"
            "<div>child</div>"
        )
        pixel = paint(html)
        assert extent(pixel, color=RED) is None
        assert extent(pixel, color=BLUE) is None
        # Child text was painted inside the yellow box.
        assert any(pixel(x, y) == BLACK for y in range(30) for x in range(60)), val


# -- Markers: list-style-image and ::marker content ----------------------------


def test_list_style_image_outside_and_inside_png() -> None:
    # Chrome: outside marker ends 7px left of content edge, bottom on first baseline.
    out_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-image:url({PNG_20X10_RED})}}</style><ul><li>X</ul>"
    )
    p_out = paint(out_html)
    # Spleen 16px: ascent = 12 -> 10px tall image sits at y=2..12; x = 50 - 20 - 7 = 23..43.
    assert extent(p_out, color=RED) == (23, 2, 43, 12)

    # Inside marker starts at content edge (50), 7px gap before 'X' (starts at 77).
    in_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-position:inside;list-style-image:url({PNG_20X10_RED})}}"
        f"span{{background:yellow}}</style><ul><li><span>X</span></ul>"
    )
    p_in = paint(in_html)
    assert extent(p_in, color=RED) == (50, 2, 70, 12)
    yx0, _, _, _ = extent(p_in, color=YELLOW)
    assert yx0 == 77


def test_list_style_image_tall_outside_pushes_first_line_baseline() -> None:
    # Chrome: a 30x40 marker pushes the first line's baseline down to 40.
    html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-image:url({PNG_30X40_RED})}}</style><ul><li>X</ul>"
    )
    pixel = paint(html)
    assert extent(pixel, color=RED) == (13, 0, 43, 40)
    # 'X' sits near baseline 40 (above y=40, well below y=16).
    bx0, by0, _bx1, by1 = extent(pixel, color=BLACK)
    assert bx0 == 50
    assert by1 > 25
    assert by0 >= 20


def test_list_style_image_gradient_image_set_and_svg() -> None:
    # Gradient marker size is floor(ascent / 2) square (6x6 at Spleen 16px, ascent=12).
    grad_html = (
        "<style>ul{margin:0 0 0 50px;padding:0}li{font-size:16px;"
        "list-style-image:linear-gradient(red,red)}</style><ul><li>X</ul>"
    )
    assert extent(paint(grad_html), color=RED) == (37, 6, 43, 12)

    # image-set() in list-style-image.
    set_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-image:image-set(url({PNG_20X10_RED}) 1x)}}</style><ul><li>X</ul>"
    )
    assert extent(paint(set_html), color=RED) == (23, 2, 43, 12)

    # SVG ratio-only contained in 6x6 -> 6x3; width-only 40 -> 40x6.
    p_ratio = paint(
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-image:url({SVG_RATIO_2_1})}}</style><ul><li>X</ul>"
    )
    # SVG is not drawn, so verify marker_box size directly.
    li_ratio = p_ratio.page.layout().children[0].children[0].children[0]
    assert li_ratio.marker is not None
    assert (li_ratio.marker.border_box.width, li_ratio.marker.border_box.height) == (
        6.0,
        3.0,
    )

    p_w40 = paint(
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-image:url({SVG_W40})}}</style><ul><li>X</ul>"
    )
    li_w40 = p_w40.page.layout().children[0].children[0].children[0]
    assert li_w40.marker is not None
    assert (li_w40.marker.border_box.width, li_w40.marker.border_box.height) == (
        40.0,
        6.0,
    )


def test_marker_content_images_have_zero_gap_and_no_fallback() -> None:
    # Chrome: ::marker { content: url(...) } has 0px gap.
    out_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px}}"
        f"li::marker{{content:url({PNG_20X10_RED})}}</style><ul><li>X</ul>"
    )
    assert extent(paint(out_html), color=RED) == (30, 2, 50, 12)

    in_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px;"
        f"list-style-position:inside}}li::marker{{content:url({PNG_20X10_RED})}}"
        f"span{{background:yellow}}</style><ul><li><span>X</span></ul>"
    )
    p_in = paint(in_html)
    assert extent(p_in, color=RED) == (50, 2, 70, 12)
    assert extent(p_in, color=YELLOW)[0] == 70

    # image-set() in ::marker content.
    set_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px}}"
        f"li::marker{{content:image-set(url({PNG_20X10_RED}) 1x)}}</style><ul><li>X</ul>"
    )
    assert extent(paint(set_html), color=RED) == (30, 2, 50, 12)

    # SVG size-only in ::marker content.
    svg_html = (
        f"<style>ul{{margin:0 0 0 50px;padding:0}}li{{font-size:16px}}"
        f"li::marker{{content:url({SVG_30X20})}}</style><ul><li>X</ul>"
    )
    p_svg = paint(svg_html)
    li_svg = p_svg.page.layout().children[0].children[0].children[0]
    assert li_svg.marker is not None
    assert li_svg.marker.border_box == renderer.Rect(20.0, 0.0, 30.0, 20.0)

    # Gradient in outside ::marker content is 0x0 (Chrome); inside takes container width x 0.
    grad_html = (
        "<style>ul{margin:0 0 0 50px;padding:0}li{font-size:16px}"
        "li::marker{content:linear-gradient(red,red)}</style><ul><li>X</ul>"
    )
    assert extent(paint(grad_html), color=RED) is None

    # Failed ::marker content does NOT fall back to list-style-type.
    fail_html = (
        "<style>ul{margin:0 0 0 50px;padding:0}li{font-size:16px;"
        "list-style-type:square}li::marker{content:url(missing.png)}</style>"
        "<ul><li>X</ul>"
    )
    p_fail = paint(fail_html, loader=lambda _u: None)
    assert extent(p_fail, color=BLACK)[0] >= 50


# -- Failed images, alt text, caching, base URL, image_errors ------------------


def test_failed_image_with_and_without_alt_and_list_fallback() -> None:
    # ::before failed without alt -> nothing; with alt -> [alt].
    p_no = paint(
        "<style>p{margin:0}p::before{content:url(bad.png)}</style><p></p>",
        loader=lambda _u: None,
    )
    assert extent(p_no, color=BLACK) is None

    p_alt = paint(
        "<style>p{margin:0}p::before{content:url(bad.png) / 'ALT'}</style><p></p>",
        loader=lambda _u: None,
    )
    assert extent(p_alt, color=BLACK) is not None

    # Element content failed without alt -> 0x0 (or specified size) with children suppressed;
    # with alt -> [alt].
    el_no = paint(
        "<style>div{width:40px;height:20px;background:yellow;content:url(bad.png)}</style>"
        "<div>ignored</div>",
        loader=lambda _u: None,
    )
    assert extent(el_no, color=YELLOW) == (0, 0, 40, 20)
    assert extent(el_no, color=BLACK) is None

    el_alt = paint(
        "<style>div{content:url(bad.png) / 'ALT'}</style><div>ignored</div>",
        loader=lambda _u: None,
    )
    assert extent(el_alt, color=BLACK) is not None

    # list-style-image failed or empty image-set falls back to list-style-type.
    lsi_fail = paint(
        "<style>ul{margin:0 0 0 50px;padding:0}"
        "li{list-style-type:square;list-style-image:url(bad.png)}</style><ul><li>X</ul>",
        loader=lambda _u: None,
    )
    assert extent(lsi_fail, color=BLACK)[0] < 50

    lsi_empty_set = paint(
        "<style>ul{margin:0 0 0 50px;padding:0}"
        "li{list-style-type:square;list-style-image:image-set(url(x.jxl) type('image/jxl'))}"
        "</style><ul><li>X</ul>"
    )
    assert extent(lsi_empty_set, color=BLACK)[0] < 50


def test_loader_called_once_base_url_resolved_and_image_errors_logged(caplog) -> None:
    calls: list[str] = []
    png_bytes = renderer.encode_png(10, 10, bytes((255, 0, 0, 255)) * 100)

    def loader(url: str):
        calls.append(url)
        if url == "https://ex.test/assets/pic.png":
            return png_bytes
        if url == "https://ex.test/styles/app.css":
            return (
                b"p::before { content: url(../assets/pic.png); }"
                b"div { content: url(../assets/pic.png); }"
                b"li { list-style-image: url(../assets/pic.png); }"
                b"p::after { content: url(missing.png); }"
            )
        return None

    html = (
        '<link rel="stylesheet" href="styles/app.css">'
        "<p>x</p><div>y</div><ul><li>z</ul>"
        '<img src="assets/pic.png">'
    )
    with caplog.at_level(logging.WARNING, logger="fastenough.renderer.page"):
        pixel = paint(html, loader=loader, url="https://ex.test/page.html")

    assert calls.count("https://ex.test/assets/pic.png") == 1
    assert calls.count("https://ex.test/styles/missing.png") == 1
    assert "https://ex.test/styles/missing.png" in pixel.page.image_errors
    assert any("missing.png" in r.message for r in caplog.records)


# -- Text mode -----------------------------------------------------------------


def test_text_mode_content_and_marker_images() -> None:
    html = (
        f"<style>"
        f"p::before{{content:url({PNG_20X10_RED}) / 'badge'}}"
        f"div{{content:url({PNG_20X10_RED}) / 'hero'}}"
        f".g{{content:linear-gradient(red,blue) / 'grad'}}"
        f"li.lsi{{list-style-image:url({PNG_20X10_RED})}}"
        f"li.mc::marker{{content:url({PNG_20X10_RED})}}"
        f"</style>"
        "<p>text</p><div>ignored</div><div class='g'>ignored</div>"
        "<ul><li class='lsi'>one<li class='mc'>two</ul>"
    )
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{html}"), viewport_width=320
    )

    g_art = renderer.TextBackend(columns=40, images="halfblocks").render(page)
    s_art = g_art.to_string()
    assert len(g_art.images) == 2
    assert "data:" not in s_art
    assert "• one" in s_art
    assert "• two" in s_art
    assert "[grad]" in s_art

    g_alt = renderer.TextBackend(columns=40, images="alt").render(page)
    s_alt = g_alt.to_string()
    assert g_alt.images == []
    assert "[badge]text" in s_alt
    assert "[hero]" in s_alt
    assert "[grad]" in s_alt
    assert "• one" in s_alt
    assert "• two" in s_alt
    assert "data:" not in s_alt

    g_none = renderer.TextBackend(columns=40, images="none").render(page)
    s_none = g_none.to_string()
    assert g_none.images == []
    assert "[badge]" not in s_none
    assert "[hero]" not in s_none
    assert "• one" in s_none
    assert "• two" in s_none
    assert "data:" not in s_none

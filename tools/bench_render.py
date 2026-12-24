"""Benchmark HTML parse, CSS cascade, renderer layout, and text rendering.

Generates a large synthetic page (thousands of paragraphs, lists, links, and
inline styling) and times each stage separately, best of three runs.

    .venv/bin/python tools/bench_render.py
"""

from __future__ import annotations

import argparse
import base64
import cProfile
import importlib.util
import io
import math
import pstats
import re
import time
from pathlib import Path

from fastenough import css, dom, renderer
from fastenough.css.media import MediaContext
from fastenough.renderer import terminal
from fastenough.renderer.backends.cellart import render_image_cells
from fastenough.renderer.boxes import build_box_tree
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.geometry import Size
from fastenough.renderer.images import (
    DecodedImage,
    Image,
    decode_gif,
    decode_jpeg,
    decode_png,
    decode_webp,
)
from fastenough.renderer.layout.block import layout_block_tree
from fastenough.renderer.paint import paint_box_tree

RUNS = 3


def generate_page_html(sections: int = 800) -> str:
    """Generate a large deterministic HTML page with varied content."""
    parts = [
        "<!doctype html><html><head><style>",
        "body { margin: 8px; }",
        ".card { margin: 12px 0; padding: 8px; }",
        ".lead { color: #224466; }",
        "em { font-style: italic; } strong { font-weight: 700; }",
        "</style></head><body>",
    ]
    for i in range(sections):
        parts.append(
            f'<section class="card">'
            f"<h2>Section {i}</h2>"
            f'<p class="lead">This is <strong>paragraph {i}</strong> with '
            f'<em>styled inline</em> text and a <a href="/item/{i}">link {i}</a> '
            f"that wraps across columns in text mode.</p>"
            f"<ul><li>First item {i}</li><li>Second item {i}</li></ul>"
            f"</section>"
        )
    parts.append("</body></html>")
    return "".join(parts)


def _tile_jpeg(data: bytes, copies: int) -> bytes:
    """Stack ``copies`` of a JPEG that has a restart marker after each MCU row.

    A progressive file has them in every scan, and each scan is tiled.
    """
    frame = next(i for i in (data.find(b"\xff\xc0"), data.find(b"\xff\xc2")) if i >= 0)
    height = int.from_bytes(data[frame + 5 : frame + 7], "big")
    tiled = bytearray()
    done = 0
    while (scan := data.find(b"\xff\xda", done)) >= 0:
        start = scan + 2 + int.from_bytes(data[scan + 2 : scan + 4], "big")
        end = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]").search(data, start)
        assert end is not None
        intervals = re.split(rb"\xff[\xd0-\xd7]", data[start : end.start()])
        tiled += data[done:start]
        for index, interval in enumerate(intervals * copies):
            if index:
                tiled += bytes((0xFF, 0xD0 + (index - 1) % 8))
            tiled += interval
        done = end.start()
    tiled += data[done:]
    tiled[frame + 5 : frame + 7] = (height * copies).to_bytes(2, "big")
    return bytes(tiled)


def _walk_elements(doc: dom.Document) -> list[dom.Element]:
    out: list[dom.Element] = []
    root = doc.document_element
    if root is None:
        return out
    stack = [root]
    while stack:
        el = stack.pop()
        out.append(el)
        stack.extend(reversed(list(el.element_children())))
    return out


def _best_of(fn, runs: int = RUNS) -> tuple[float, object]:
    best = float("inf")
    result = None
    for _ in range(runs):
        t0 = time.perf_counter()
        result = fn()
        dt = time.perf_counter() - t0
        best = min(best, dt)
    return best, result


def _bench_paths() -> None:
    """Path filler (step 6d): an icon new and cached, a stroke, a full-viewport shape, hostile input."""
    from fastenough.renderer import (
        BuiltinPathRasterizer,
        DisplayList,
        DrawPath,
        PathBuilder,
        RasterBackend,
        Stroke,
        Transform,
    )

    def icon():
        b = PathBuilder().move_to(12, 2)
        for i in range(1, 24):  # about 100 segments: lines, quadratics and cubics
            a = i * math.pi / 12
            r = 9 if i % 2 else 5
            if i % 3 == 0:
                b.cubic_to(
                    12 + r * math.cos(a - 0.2),
                    12 + r * math.sin(a - 0.2),
                    12 + r * math.cos(a),
                    12 + r * math.sin(a),
                    12 + 10 * math.cos(a),
                    12 + 10 * math.sin(a),
                )
            elif i % 3 == 1:
                b.quad_to(
                    12 + r * math.cos(a),
                    12 + r * math.sin(a),
                    12 + 9 * math.cos(a),
                    12 + 9 * math.sin(a),
                )
            else:
                b.line_to(12 + r * math.cos(a), 12 + r * math.sin(a))
        b.close()
        for k in range(15):
            b.move_to(6 + k % 4, 6 + k // 4).line_to(8 + k % 4, 6 + k // 4).line_to(
                7 + k % 4, 8 + k // 4
            ).close()
        for k in range(12):
            b.move_to(14, 14 + k * 0.3).quad_to(18, 12, 20, 16 + k * 0.1).cubic_to(
                18, 20, 16, 20, 14, 14 + k * 0.3
            )
        return b.build()

    path = icon()
    n_seg = len(path)

    def draw(commands, rasterizer=None, size=(1024, 768)):
        target = RasterBackend(*size, path_rasterizer=rasterizer)
        target.draw(DisplayList(commands))
        return target

    cmd = DrawPath(path, Transform(), (0, 0, 0, 255))
    new_t, _ = _best_of(lambda: draw([cmd], BuiltinPathRasterizer(), (24, 24)))
    warm = BuiltinPathRasterizer()
    draw([cmd], warm, (24, 24))
    cached_t, _ = _best_of(lambda: draw([cmd], warm, (24, 24)))
    stroke_cmd = DrawPath(
        path, Transform(), (0, 0, 0, 255), stroke=Stroke(1.5, "round", "round")
    )
    stroke_t, _ = _best_of(
        lambda: draw([stroke_cmd], BuiltinPathRasterizer(), (24, 24))
    )
    dash_cmd = DrawPath(
        renderer.Path.ellipse(12, 12, 9),
        Transform(),
        (0, 0, 0, 255),
        stroke=Stroke(2, dashes=(5, 3)),
    )
    dash_t, _ = _best_of(lambda: draw([dash_cmd], BuiltinPathRasterizer(), (24, 24)))
    print(
        f"Path icon:   {new_t * 1000:7.2f} ms new ({n_seg} segments, 24x24, buffer included)"
    )
    print(
        f"Path cached: {cached_t * 1000:7.3f} ms (same icon, same position within a pixel)"
    )
    print(
        f"Path stroke: {stroke_t * 1000:7.2f} ms (the icon stroked, round joins and caps) / dashed circle {dash_t * 1000:.2f} ms"
    )
    big = renderer.Path.ellipse(512, 384, 600, 500)
    big_t, _ = _best_of(
        lambda: draw(
            [DrawPath(big, Transform(), (0, 0, 0, 255))], BuiltinPathRasterizer()
        )
    )
    big_s, _ = _best_of(
        lambda: draw(
            [
                DrawPath(
                    renderer.Path.rect(20, 20, 984, 728, 60),
                    Transform(),
                    (0, 0, 0, 255),
                    stroke=Stroke(6),
                )
            ],
            BuiltinPathRasterizer(),
        )
    )
    print(
        f"Path 1024x768: {big_t * 1000:7.2f} ms (ellipse covering the viewport) / rounded rect stroke {big_s * 1000:.2f} ms"
    )
    far = DrawPath(
        path,
        Transform.translate(0, 100_000),
        (0, 0, 0, 255),
        stroke=Stroke(2, miter_limit=100),
    )
    far_t, _ = _best_of(lambda: draw([far], BuiltinPathRasterizer(), (1024, 768)))
    print(
        f"Path far:    {far_t * 1000:7.3f} ms (icon 100,000 px below the viewport, stroked)"
    )
    n = 200_000
    coords = [800.0, 380.0]
    for i in range(n):
        a = i / n * 2 * math.pi
        r = 300 * (1 + 0.1 * math.sin(a * 50))
        coords += (500 + r * math.cos(a), 380 + r * math.sin(a))
    ring = renderer.Path(bytes([0]) + bytes([1]) * n, coords)
    ring_t, _ = _best_of(
        lambda: draw(
            [DrawPath(ring, Transform(), (0, 0, 0, 255))], BuiltinPathRasterizer()
        ),
        runs=1,
    )
    print(f"Path ring:   {ring_t * 1000:7.1f} ms ({n:,} segments, 1024x768)")


def _bench_borders() -> None:
    """Rounded dotted borders, round avatars and outlines (step 6d-2a)."""
    png = renderer.encode_png(32, 32, bytes((40, 90, 160, 255)) * (32 * 32))
    src = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    cases = (
        (
            "dotted",
            "width:40px;height:20px;border:3px dotted #246;border-radius:8px",
            "",
        ),
        ("avatars", "width:32px;height:32px", f'<img src="{src}">'),
        (
            "outlines",
            "width:40px;height:20px;outline:2px solid #246;outline-offset:2px",
            "",
        ),
    )
    for name, css_text, inner in cases:
        html = (
            "<!doctype html><style>body{margin:8px;line-height:0}"
            f".b{{display:inline-block;margin:4px;{css_text}}}"
            "img{width:32px;height:32px;border-radius:50%}</style>"
            + f'<div class="b">{inner}</div>'
            * 1000
        )
        page = renderer.Page(dom.parse(html), viewport_width=1024.0)
        height = int(page.content_size().height) + 1
        page.display_list()

        def run(page=page, height=height):
            target = renderer.RasterBackend(1024, height)
            page.paint(target)
            return target

        elapsed, target = _best_of(run)
        entries, _, hits, misses = target.path_rasterizer.cache_info()
        print(
            f"Borders {name + ':':9} {elapsed * 1000:7.2f} ms (1,000 boxes, 1024x{height};"
            f" mask cache {entries} entries, {hits:,} hits, {misses} misses)"
        )


def _bench_layers() -> None:
    """Step 6d-2c: rounded clips holding an image, and opacity groups."""
    png = renderer.encode_png(64, 64, bytes((40, 90, 160, 255)) * (64 * 64))
    src = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    cards = (
        "<div class=g><div class=a></div><div class=b></div>"
        "<p>Card text over the boxes</p></div>"
    )
    style = (
        "body{margin:8px}.g{display:inline-block;position:relative;width:80px;"
        "height:60px;margin:4px;opacity:.9}.a,.b{position:absolute;width:50px;"
        "height:40px}.a{left:0;top:0;background:#c33}.b{left:20px;top:15px;"
        "background:#36c}p{position:absolute;margin:0;left:2px;top:2px;font-size:12px}"
    )
    cases = (
        ("opacity", style, cards * 1000),
        (
            "clipped images",
            (
                "body{margin:8px}.c{display:inline-block;margin:4px;width:48px;"
                "height:48px;overflow:hidden;border-radius:12px}.c img{width:64px;"
                "height:64px}"
            ),
            f'<div class="c"><img src="{src}"></div>' * 1000,
        ),
    )
    for name, css_text, body in cases:
        html = f"<!doctype html><style>{css_text}</style>{body}"
        page = renderer.Page(dom.parse(html), viewport_width=1024.0)
        height = int(page.content_size().height) + 1
        page.display_list()

        def run(page=page, height=height):
            target = renderer.RasterBackend(1024, height)
            page.paint(target)
            return target

        elapsed, _ = _best_of(run)
        print(
            f"Layers {name + ':':15} {elapsed * 1000:8.2f} ms (1,000 boxes, 1024x{height})"
        )

    def time_page(name: str, body: str, what: str, height: int | None = None) -> None:
        page = renderer.Page(
            dom.parse(f"<!doctype html><body style=margin:0>{body}"),
            viewport_width=1024.0,
            viewport_height=768.0,
        )
        rows = height or int(page.content_size().height) + 1
        page.display_list()

        def run():
            target = renderer.RasterBackend(1024, rows)
            page.paint(target)
            return target

        elapsed, _ = _best_of(run)
        print(f"Layers {name + ':':15} {elapsed * 1000:8.2f} ms ({what}, 1024x{rows})")

    row = "<div style='position:relative;padding:4px;height:24px'>Row {}</div>"
    time_page(
        "rounded list",
        "<div style='overflow:hidden;border-radius:8px'>"
        + "".join(row.format(i) for i in range(300))
        + "</div>",
        "300 relative rows",
    )
    box = (
        "<div style='float:left;width:90px;height:40px;margin:5px;background:#9cf;"
        "border:2px solid #246;{}'>Text</div>"
    )
    for name, value in (
        ("centred", "translate(-50%,-50%)"),
        ("rotated", "rotate(7deg)"),
        ("scaled", "scale(1.05)"),
    ):
        time_page(name, box.format(f"transform:{value}") * 1000, "1,000 boxes")
    time_page(
        "one rotation",
        "<div style='width:1024px;height:768px;background:#9cf;border:8px solid #246;"
        "transform:rotate(7deg)'>Text</div>",
        "1 box",
        768,
    )
    time_page(
        "50 nested",
        (
            "<div style='width:300px;height:300px;background:red;transform:rotate(1deg)'>"
            * 50
        )
        + ("</div>" * 50),
        "50 levels",
        768,
    )


def _bench_content_images() -> None:
    """Step 6d-2d: list-style-image markers and ::before gradients."""
    png = renderer.encode_png(12, 12, bytes((40, 90, 160, 255)) * 144)
    src = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    cases = (
        (
            "list-style-image",
            f"<style>ul{{margin:0 0 0 24px;padding:0}}li{{list-style-image:url({src})}}</style>"
            + "<ul>"
            + "<li>Item</li>" * 1000
            + "</ul>",
            "1,000 items",
        ),
        (
            "::before grad",
            "<style>p{margin:2px}p::before{display:inline-block;width:16px;height:16px;"
            "content:linear-gradient(red,blue)}</style>" + "<p>x</p>" * 1000,
            "1,000 boxes",
        ),
    )
    for name, body, what in cases:
        page = renderer.Page(
            dom.parse(f"<!doctype html><body style=margin:0>{body}"),
            viewport_width=1024.0,
            viewport_height=768.0,
        )
        rows = int(page.content_size().height) + 1
        page.display_list()

        def run(page=page, rows=rows):
            target = renderer.RasterBackend(1024, rows)
            page.paint(target)
            return target

        elapsed, _ = _best_of(run)
        print(f"Content {name + ':':17} {elapsed * 1000:7.2f} ms ({what}, 1024x{rows})")


def _bench_effects() -> None:
    """Step 6d-2b: gradients, box and text shadows."""
    from fastenough.renderer.backends import _effects

    def page_of(style: str, count: int, body: str = "") -> renderer.Page:
        boxes = "".join(
            f"<div style='{style}'>{body.format(i=i)}</div>" for i in range(count)
        )
        html = f"<body style=margin:0><style>div{{float:left}}</style>{boxes}"
        return renderer.Page(
            dom.parse(html),
            viewport_width=1024.0,
            viewport_height=768.0,
            measurer=renderer.BitmapFontMeasurer(),
        )

    size = "width:90px;height:40px;margin:5px;"
    cases = (
        (
            "linear",
            page_of(size + "background:linear-gradient(33deg,red,blue)", 1000),
        ),
        ("radial", page_of(size + "background:radial-gradient(red,blue)", 1000)),
        (
            "box-shadow",
            page_of(
                size + "border-radius:8px;box-shadow:0 4px 12px rgba(0,0,0,.2)", 1000
            ),
        ),
        (
            "text-shadow",
            page_of(size + "text-shadow:1px 1px 3px #888", 1000, "run {i}"),
        ),
        (
            "full radial",
            page_of(
                "width:1024px;height:768px;background:radial-gradient(red,blue)", 1
            ),
        ),
        (
            "full conic",
            page_of("width:1024px;height:768px;background:conic-gradient(red,blue)", 1),
        ),
    )
    for name, page in cases:
        display_list = page.display_list()
        height = max(768, math.ceil(page.layout().border_box.height))

        def run(display_list=display_list, height=height):
            _effects._CACHE.clear()
            target = renderer.RasterBackend(1024, height)
            target.draw(display_list)
            return target

        seconds, _ = _best_of(run, 1)
        print(f"Effects:     {seconds * 1000:7.1f} ms {name} (1024x{height})")


def _bench_truetype() -> None:
    """Step 6g: open a TrueType font, lay out and draw a paragraph."""
    from fastenough.renderer.backends._text_tt import default_glyph_cache

    sys_font = Path("/usr/share/fonts/liberation/LiberationSans-Regular.ttf")
    if sys_font.is_file():
        font_bytes = sys_font.read_bytes()
        label = "LiberationSans"
    else:
        make_path = Path(__file__).parent.parent / "tests/renderer/data/ttf/make.py"
        spec = importlib.util.spec_from_file_location("_bench_ttf_make", make_path)
        assert spec is not None
        assert spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        font_bytes = mod.make_sample_font()
        label = "TestSans"

    open_t, font = _best_of(lambda: renderer.TrueTypeFont.from_bytes(font_bytes))
    assert isinstance(font, renderer.TrueTypeFont)

    para = (
        "The quick brown fox jumps over the lazy dog. "
        "Pack my box with five dozen liquor jugs. "
        "Sphinx of black quartz, judge my vow! "
    ) * 4
    html = (
        "<!doctype html><html><body style='margin:8px'>"
        f"<p style='font-size:16px;line-height:1.4'>{para}</p>"
        "</body></html>"
    )
    doc = dom.parse(html)

    def run_cold() -> renderer.RasterBackend:
        default_glyph_cache().clear()
        measurer = renderer.TrueTypeMeasurer(font)
        page = renderer.Page(
            doc, viewport_width=600.0, viewport_height=400.0, measurer=measurer
        )
        buf = renderer.RasterBackend(
            600, 400, path_rasterizer=renderer.BuiltinPathRasterizer(cache_bytes=0)
        )
        page.paint(buf)
        return buf

    cold_t, _ = _best_of(run_cold)

    warm_measurer = renderer.TrueTypeMeasurer(font)
    warm_page = renderer.Page(
        doc, viewport_width=600.0, viewport_height=400.0, measurer=warm_measurer
    )
    warm_buf = renderer.RasterBackend(600, 400)
    warm_page.paint(warm_buf)

    def run_warm() -> renderer.RasterBackend:
        warm_page._layouts.clear()
        warm_page._display_lists.clear()
        buf = renderer.RasterBackend(600, 400)
        warm_page.paint(buf)
        return buf

    warm_t, _ = _best_of(run_warm)
    print(
        f"TrueType:    {open_t * 1000:7.2f} ms open ({label}), "
        f"{cold_t * 1000:6.2f} ms cold / {warm_t * 1000:6.2f} ms warm "
        f"({len(para)} chars, 600x400)"
    )


def _bench_cff() -> None:
    """Step 6h-4: open a CID-keyed CFF font and draw 1,000 CJK characters."""
    sys_font = Path("/usr/share/fonts/adobe-source-han-sans/SourceHanSansCN-Heavy.otf")
    if sys_font.exists():
        font_bytes = sys_font.read_bytes()
        label = sys_font.name
    else:
        make_path = Path(__file__).parent.parent / "tests/renderer/data/ttf/make.py"
        spec = importlib.util.spec_from_file_location("_bench_cff_make", make_path)
        assert spec is not None
        assert spec.loader is not None
        make = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(make)
        font_bytes = make.make_sample_cff_font()
        label = "generated"

    open_t, font = _best_of(lambda: renderer.TrueTypeFont.from_bytes(font_bytes))
    assert isinstance(font, renderer.TrueTypeFont)
    text = "".join(chr(c) for c in range(0x4E00, 0x9FFF) if font.glyph_id(c))[:1000]
    text = text or "AOx"

    def draw() -> None:
        # A new font and backend, so that every outline and mask is made again.
        cold = renderer.TrueTypeFont.from_bytes(font_bytes)
        spec = renderer.TrueTypeMeasurer(cold).font_spec({"font-size": 16.0})
        commands = [
            renderer.DrawText(
                renderer.Point(8.0, 20.0 + 18.0 * (i // 50)),
                text[i : i + 50],
                spec,
                (0, 0, 0, 255),
            )
            for i in range(0, len(text), 50)
        ]
        renderer.RasterBackend(820, 380, fonts=cold).draw(
            renderer.DisplayList(commands)
        )

    draw_t, _ = _best_of(draw)
    print(
        f"CFF:         {open_t * 1000:7.2f} ms open ({label}), "
        f"{draw_t * 1000:7.2f} ms open and draw {len(text)} characters at 16px"
    )


def _bench_svg() -> None:
    """Step 6e-2: a page with 200 inline SVG icons."""
    icon_a = (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="#24292f">'
        '<path d="M12 2L15 8L22 9L17 14L18 21L12 18L6 21L7 14L2 9L9 8Z"/>'
        "</svg>"
    )
    icon_b = (
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="#2563eb" stroke-width="2" stroke-linecap="round">'
        '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>'
        "</svg>"
    )
    icon_c = (
        '<svg width="24" height="24" viewBox="0 0 24 24">'
        '<rect x="3" y="4" width="18" height="16" rx="3" fill="#f59e0b"/>'
        '<circle cx="12" cy="12" r="4" fill="#fff"/>'
        "</svg>"
    )
    icon_d = (
        '<svg width="24" height="24" viewBox="0 0 24 24">'
        '<use href="#bench-sym" width="24" height="24" fill="#16a34a"/>'
        "</svg>"
    )
    icons = [icon_a, icon_b, icon_c, icon_d]
    body = "".join(icons[i % 4] for i in range(200))
    html = (
        "<!doctype html><html><body style='margin:8px'>"
        '<svg style="display:none"><defs><symbol id="bench-sym" viewBox="0 0 24 24">'
        '<polygon points="12,3 21,20 3,20"/></symbol></defs></svg>'
        f"<div>{body}</div></body></html>"
    )
    doc = dom.parse(html)
    measurer = BitmapFontMeasurer()

    def run_cold() -> renderer.RasterBackend:
        page = renderer.Page(
            doc, viewport_width=512.0, viewport_height=512.0, measurer=measurer
        )
        buf = renderer.RasterBackend(
            512, 512, path_rasterizer=renderer.BuiltinPathRasterizer(cache_bytes=0)
        )
        page.paint(buf)
        return buf

    cold_t, _ = _best_of(run_cold)

    warm_ras = renderer.BuiltinPathRasterizer()
    warm_page = renderer.Page(
        doc, viewport_width=512.0, viewport_height=512.0, measurer=measurer
    )
    warm_page.paint(renderer.RasterBackend(512, 512, path_rasterizer=warm_ras))

    def run_warm() -> renderer.RasterBackend:
        warm_page._layouts.clear()
        warm_page._display_lists.clear()
        buf = renderer.RasterBackend(512, 512, path_rasterizer=warm_ras)
        warm_page.paint(buf)
        return buf

    warm_t, _ = _best_of(run_warm)
    print(
        f"Inline SVG:  {cold_t * 1000:7.2f} ms cold / {warm_t * 1000:6.2f} ms warm "
        "(200 inline icons, 512x512)"
    )


def _bench_svg_text() -> None:
    """Step 6i-2: a page with 100 inline SVG labels and wordmarks."""
    label = (
        '<svg width="120" height="32" viewBox="0 0 120 32">'
        '<rect width="120" height="32" rx="6" fill="#1f2937"/>'
        '<text x="60" y="21" text-anchor="middle" font-size="14" fill="#fff">'
        'Get <tspan font-weight="bold" fill="#93c5fd">Started</tspan></text></svg>'
    )
    wordmark = (
        '<svg width="120" height="32" viewBox="0 0 120 32">'
        '<text x="4" y="24" font-size="22" fill="#2563eb" stroke="#1e3a8a" '
        'stroke-width="0.5" letter-spacing="1">fastenough</text></svg>'
    )
    body = (label + wordmark) * 50
    doc = dom.parse(
        f"<!doctype html><html><body style='margin:8px'><div>{body}</div></body></html>"
    )
    measurer = BitmapFontMeasurer()

    def run_cold() -> renderer.RasterBackend:
        page = renderer.Page(
            doc, viewport_width=512.0, viewport_height=512.0, measurer=measurer
        )
        buf = renderer.RasterBackend(
            512, 512, path_rasterizer=renderer.BuiltinPathRasterizer(cache_bytes=0)
        )
        page.paint(buf)
        return buf

    cold_t, _ = _best_of(run_cold)
    print(
        f"SVG text:    {cold_t * 1000:7.2f} ms cold "
        "(100 inline <svg> with <text>, 512x512)"
    )


def _bench_svg_images() -> None:
    """Step 6f: 200 <img> icons from 4 SVG files plus an SVG tiled background."""
    files = {
        "https://ex/a.svg": (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#24292f">'
            b'<path d="M12 2L15 8L22 9L17 14L18 21L12 18L6 21L7 14L2 9L9 8Z"/></svg>'
        ),
        "https://ex/b.svg": (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b"<style>circle,path{fill:none;stroke:#2563eb;stroke-width:2;stroke-linecap:round}</style>"
            b'<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>'
        ),
        "https://ex/c.svg": (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<rect x="3" y="4" width="18" height="16" rx="3" fill="#f59e0b"/>'
            b'<circle cx="12" cy="12" r="4" fill="#fff"/></svg>'
        ),
        "https://ex/d.svg": (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<polygon points="12,3 21,20 3,20" fill="#16a34a"/></svg>'
        ),
    }
    names = ["a.svg", "b.svg", "c.svg", "d.svg"]
    imgs = "".join(
        f'<img src="{names[i % 4]}" width="24" height="24">' for i in range(200)
    )
    html = (
        "<!doctype html><html><body style='margin:8px'>"
        "<div style='width:512px;height:512px;"
        "background:url(c.svg) 0 0/32px 32px repeat'>"
        f"{imgs}</div></body></html>"
    )
    doc = dom.parse(html)
    measurer = BitmapFontMeasurer()

    def run_cold() -> renderer.RasterBackend:
        page = renderer.Page(
            doc,
            viewport_width=528.0,
            viewport_height=528.0,
            url="https://ex/",
            measurer=measurer,
            loader=files.get,
        )
        buf = renderer.RasterBackend(528, 528)
        page.paint(buf)
        return buf

    cold_t, _ = _best_of(run_cold)

    warm_page = renderer.Page(
        doc,
        viewport_width=528.0,
        viewport_height=528.0,
        url="https://ex/",
        measurer=measurer,
        loader=files.get,
    )
    warm_page.paint(renderer.RasterBackend(528, 528))

    def run_warm() -> renderer.RasterBackend:
        warm_page._layouts.clear()
        warm_page._display_lists.clear()
        buf = renderer.RasterBackend(528, 528)
        warm_page.paint(buf)
        return buf

    warm_t, _ = _best_of(run_warm)
    print(
        f"SVG images:  {cold_t * 1000:7.2f} ms cold / {warm_t * 1000:6.2f} ms warm "
        "(200 <img> + tiled bg from 4 SVGs, 528x528)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark renderer pipeline.")
    parser.add_argument("--sections", type=int, default=800)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args(argv)

    html = generate_page_html(args.sections)
    print(f"Page: {args.sections} sections, {len(html):,} bytes")

    parse_t, doc = _best_of(lambda: dom.parse(html))
    assert isinstance(doc, dom.Document)
    elements = _walk_elements(doc)
    print(f"Parse:   {parse_t * 1000:7.2f} ms ({len(elements):,} elements)")

    author = css.document_stylesheets(doc)
    ua = css.default_stylesheet()
    media_ctx = MediaContext(width=640.0, height=720.0)

    def run_cascade() -> css.StyleResolver:
        r = css.StyleResolver(user_agent=ua, author=author, media=media_ctx)
        for el in elements:
            r.computed_style(el)
        return r

    cascade_t, resolver = _best_of(run_cascade)
    assert isinstance(resolver, css.StyleResolver)
    print(f"Cascade: {cascade_t * 1000:7.2f} ms")

    measurer = CellMeasurer()

    def run_layout() -> renderer.BlockBox:
        root = build_box_tree(doc, resolver)
        layout_block_tree(root, 640.0, measurer)
        return root

    layout_t, _ = _best_of(run_layout)
    print(f"Layout:  {layout_t * 1000:7.2f} ms")

    page = renderer.Page(doc, resolver=resolver)
    # Warm layout cache once for pure TextBackend rendering measurement
    page.layout(width=640.0, measurer=measurer)
    backend = renderer.TextBackend(columns=80)

    def run_text() -> str:
        return backend.render(page).to_string()

    text_t, rendered = _best_of(run_text)
    assert isinstance(rendered, str)
    print(f"Text:    {text_t * 1000:7.2f} ms ({len(rendered):,} chars)")

    bmp_measurer = BitmapFontMeasurer()
    bmp_media = MediaContext(width=1024.0, height=720.0)
    bmp_resolver = css.StyleResolver(user_agent=ua, author=author, media=bmp_media)

    def run_bmp_layout() -> renderer.BlockBox:
        root = build_box_tree(doc, bmp_resolver)
        layout_block_tree(root, 1024.0, bmp_measurer)
        return root

    bmp_layout_t, bmp_root = _best_of(run_bmp_layout)
    assert isinstance(bmp_root, renderer.BlockBox)
    print(f"Layout(bmp): {bmp_layout_t * 1000:7.2f} ms")

    bmp_page = renderer.Page(
        doc, viewport_width=1024.0, measurer=bmp_measurer, resolver=bmp_resolver
    )
    bmp_page.layout(width=1024.0, measurer=bmp_measurer)
    content_sz = bmp_page.content_size(width=1024.0, measurer=bmp_measurer)
    paint_sz = Size(max(1024.0, content_sz.width), content_sz.height)

    def run_display_list() -> renderer.DisplayList:
        return paint_box_tree(bmp_root, paint_sz, bmp_measurer)

    dl_t, dl = _best_of(run_display_list)
    assert isinstance(dl, renderer.DisplayList)
    print(f"Paint(DL):   {dl_t * 1000:7.2f} ms ({len(dl):,} cmds)")

    def run_raster_viewport() -> renderer.RasterBackend:
        buf = renderer.RasterBackend(1024, 768)
        buf.draw(dl)
        return buf

    raster_vp_t, vp_buf = _best_of(run_raster_viewport)
    assert isinstance(vp_buf, renderer.RasterBackend)
    print(f"Raster(vp):  {raster_vp_t * 1000:7.2f} ms (1024x768)")

    full_h = max(1, min(16_384, math.ceil(content_sz.height)))

    def run_raster_full() -> renderer.RasterBackend:
        buf = renderer.RasterBackend(1024, full_h)
        buf.draw(dl)
        return buf

    raster_full_t, _ = _best_of(run_raster_full, runs=1)
    print(f"Raster(full):{raster_full_t * 1000:7.2f} ms (1024x{full_h})")

    png_t, png_bytes = _best_of(
        lambda: renderer.encode_png(vp_buf.width, vp_buf.height, vp_buf.rgba)
    )
    assert isinstance(png_bytes, bytes)
    print(f"PNG(vp):     {png_t * 1000:7.2f} ms ({len(png_bytes):,} bytes)")

    dec_vp_t, _ = _best_of(lambda: decode_png(png_bytes))
    print(f"Decode(vp):  {dec_vp_t * 1000:7.2f} ms (1024x768)")

    # Photo-like 1024x768 PNG decode benchmark
    pw, ph = 1024, 768
    photo_rgba = bytearray(pw * ph * 4)
    for py in range(ph):
        row_base = py * pw * 4
        for px in range(pw):
            idx = row_base + px * 4
            noise = ((px * 73856093) ^ (py * 19349663)) & 0x1F
            photo_rgba[idx] = ((px >> 2) + noise) & 0xFF
            photo_rgba[idx + 1] = ((py >> 2) + noise) & 0xFF
            photo_rgba[idx + 2] = (((px + py) >> 3) + noise) & 0xFF
            photo_rgba[idx + 3] = 255
    photo_png = renderer.encode_png(pw, ph, photo_rgba, compress_level=1)
    dec_photo_t, _ = _best_of(lambda: decode_png(photo_png))
    print(f"Decode(pho): {dec_photo_t * 1000:7.2f} ms (1024x768 photo-like)")

    # A 512x1920 4:2:0 photo, just under a megapixel.
    photo = Path(__file__).parent.parent / "tests/renderer/data/jpeg/photo.jpg"
    jpeg = _tile_jpeg(photo.read_bytes(), 5)
    jpeg_t, decoded = _best_of(lambda: decode_jpeg(jpeg))
    assert isinstance(decoded, Image)
    print(
        f"Decode(jpg): {jpeg_t * 1000:7.2f} ms "
        f"({decoded.width}x{decoded.height}, {len(jpeg):,} bytes)"
    )

    # The same picture and coefficients in progressive scans.
    progressive = Path(__file__).parent.parent / "tests/renderer/data/jpeg/p-photo.jpg"
    jpeg = _tile_jpeg(progressive.read_bytes(), 5)
    jpeg_t, decoded = _best_of(lambda: decode_jpeg(jpeg))
    assert isinstance(decoded, Image)
    print(
        f"Decode(pjp): {jpeg_t * 1000:7.2f} ms "
        f"({decoded.width}x{decoded.height} progressive, {len(jpeg):,} bytes)"
    )

    # A dithered 144x108 photo in one frame.
    photo = Path(__file__).parent.parent / "tests/renderer/data/gif/photo.gif"
    gif = photo.read_bytes()
    gif_t, animation = _best_of(lambda: decode_gif(gif))
    assert isinstance(animation, DecodedImage)
    print(
        f"Decode(gif): {gif_t * 1000:7.2f} ms "
        f"({animation.width}x{animation.height}, {len(gif):,} bytes)"
    )

    for label, kind in (("wpy", "lossy"), ("wpl", "lossless")):
        webp = Path(__file__).parent / "data/webp" / f"photo-{kind}.webp"
        data = webp.read_bytes()
        webp_t, picture = _best_of(lambda data=data: decode_webp(data))
        assert isinstance(picture, DecodedImage)
        print(
            f"Decode({label}): {webp_t * 1000:7.2f} ms "
            f"({picture.width}x{picture.height} {kind}, {len(data):,} bytes)"
        )

    art_img = Image(160, 120, bytes(photo_rgba[: 160 * 120 * 4]))
    art_t, _ = _best_of(
        lambda: render_image_cells(art_img, 40, 15, method="halfblocks")
    )
    print(f"CellArt:     {art_t * 1000:7.2f} ms (40x15 halfblocks)")

    term_img = Image(640, 480, bytes(photo_rgba[: 640 * 480 * 4]))
    kitty_t, kitty_b = _best_of(lambda: terminal.encode_kitty(term_img, 80, 30))
    assert isinstance(kitty_b, bytes)
    print(f"Kitty:       {kitty_t * 1000:7.2f} ms (640x480, {len(kitty_b):,} bytes)")

    iterm2_t, iterm2_b = _best_of(lambda: terminal.encode_iterm2(term_img, 80, 30))
    assert isinstance(iterm2_b, bytes)
    print(f"iTerm2:      {iterm2_t * 1000:7.2f} ms (640x480, {len(iterm2_b):,} bytes)")

    sixel_t, sixel_b = _best_of(lambda: terminal.encode_sixel(term_img, 640, 480))
    assert isinstance(sixel_b, bytes)
    print(f"Sixel:       {sixel_t * 1000:7.2f} ms (640x480, {len(sixel_b):,} bytes)")

    # Inline-block-heavy benchmark (step 2a).
    ib_items = "".join(f'<span class="ib">Tag {i}</span> ' for i in range(400))
    ib_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}.ib{display:inline-block;padding:4px 8px;margin:2px;border:1px solid #333}"
        f"</style></head><body><div>{ib_items}</div></body></html>"
    )
    ib_doc = dom.parse(ib_html)
    ib_page = renderer.Page(ib_doc, viewport_width=1024.0, measurer=bmp_measurer)
    ib_t, _ = _best_of(
        lambda: (
            ib_page._layouts.clear(),
            ib_page.layout(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(f"InlineBlock: {ib_t * 1000:7.2f} ms (400 inline-blocks)")

    # Tiled background-image raster benchmark (step 2a).
    bg_tile = renderer.encode_png(16, 16, b"\x20\x40\x60\xff" * (16 * 16))
    bg_html = (
        "<style>body{margin:0}"
        "div{width:1024px;height:768px;background-image:url('https://ex/tile.png')}"
        "</style><div></div>"
    )
    bg_page = renderer.Page(
        dom.parse(bg_html), viewport_width=1024.0, loader=lambda _u: bg_tile
    )
    bg_dl = bg_page.display_list(width=1024.0)

    def run_bg_raster() -> renderer.RasterBackend:
        buf = renderer.RasterBackend(1024, 768)
        buf.draw(bg_dl)
        return buf

    bg_t, _ = _best_of(run_bg_raster)
    print(f"BgImage(vp): {bg_t * 1000:7.2f} ms (1024x768, 16x16 tile)")

    # Float-heavy benchmark (step 2b).
    fl_items = "".join(
        f'<div class="fl">Float {i}</div><p>Text wrapping beside float {i} in the band.</p>'
        for i in range(400)
    )
    fl_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}.fl{float:left;width:80px;height:32px;margin:2px;background:#ccc}"
        f"</style></head><body><div>{fl_items}</div></body></html>"
    )
    fl_doc = dom.parse(fl_html)
    fl_page = renderer.Page(fl_doc, viewport_width=1024.0, measurer=bmp_measurer)
    fl_t, _ = _best_of(
        lambda: (
            fl_page._layouts.clear(),
            fl_page.layout(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(f"Floats:      {fl_t * 1000:7.2f} ms (400 floats + paragraphs)")

    pos_items = "".join(
        f'<div class="abs" style="left:{(i * 17) % 800}px;top:{(i * 7) % 400}px;z-index:{(i * 31) % 20 - 10}">P{i}</div>'
        for i in range(400)
    )
    pos_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}.rel{position:relative;left:4px;top:4px;width:960px;height:500px}"
        ".abs{position:absolute;width:60px;height:20px;background:#eee}"
        f"</style></head><body><div class='rel'>{pos_items}</div></body></html>"
    )
    pos_doc = dom.parse(pos_html)
    pos_page = renderer.Page(
        pos_doc, viewport_width=1024.0, viewport_height=768.0, measurer=bmp_measurer
    )
    pos_t, _ = _best_of(
        lambda: (
            pos_page._layouts.clear(),
            pos_page._display_lists.clear(),
            pos_page.display_list(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(f"Positioned:  {pos_t * 1000:7.2f} ms (400 abs+z-index + relative)")

    # Flex-heavy benchmark (step 3): nav bars, wrapped card grids, nested row/column.
    flex_blocks = []
    for i in range(40):
        cards = "".join(
            f'<div class="card"><h4>Card {i}.{j}</h4><p>Summary text.</p></div>'
            for j in range(6)
        )
        flex_blocks.append(
            f'<nav class="nav"><span>Logo {i}</span>'
            f'<a href="#a" style="margin-left:auto">Docs</a><a href="#b">Blog</a></nav>'
            f'<div class="row"><div class="col"><div class="grid">{cards}</div></div>'
            f'<aside class="side">Side {i}</aside></div>'
        )
    flex_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}"
        ".nav{display:flex;align-items:center;gap:12px;padding:4px 8px;background:#eee}"
        ".row{display:flex;gap:12px;margin:8px 0}"
        ".col{display:flex;flex-direction:column;flex:1}"
        ".grid{display:flex;flex-wrap:wrap;gap:8px}"
        ".card{flex:1 1 200px;padding:6px;border:1px solid #ccc}"
        ".side{width:140px;padding:6px;background:#f7f7f7}"
        f"</style></head><body>{''.join(flex_blocks)}</body></html>"
    )
    flex_doc = dom.parse(flex_html)
    flex_page = renderer.Page(
        flex_doc, viewport_width=1024.0, viewport_height=768.0, measurer=bmp_measurer
    )
    flex_t, _ = _best_of(
        lambda: (
            flex_page._layouts.clear(),
            flex_page._display_lists.clear(),
            flex_page.display_list(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(
        f"Flex:        {flex_t * 1000:7.2f} ms (40 navs + 240 wrapped cards + nested)"
    )

    # Table-heavy benchmark (step 4): large data table + nested layout tables.
    data_rows = "".join(
        f'<tr class="{"even" if i % 2 == 0 else "odd"}">'
        f"<td>Row {i}</td><td>Col B</td><td>Col C</td>"
        f'<td class="num">{i * 17}</td><td>Notes {i}</td></tr>'
        for i in range(200)
    )
    nested_tbls = "".join(
        f'<table class="lay" width="100%"><tr><td>'
        f'<table class="lay"><tr><td width="40">{i}.</td><td>Item {i}</td></tr></table>'
        f"</td></tr></table>"
        for i in range(30)
    )
    table_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}"
        ".data{border-collapse:collapse;width:100%}"
        ".data th,.data td{border:1px solid #999;padding:4px}"
        ".data .even{background:#f7f7f7}"
        ".data .num{text-align:right}"
        ".lay{border-spacing:0}"
        f'</style></head><body><table class="data"><thead><tr>'
        f"<th>Name</th><th>B</th><th>C</th><th>Num</th><th>Notes</th>"
        f"</tr></thead><tbody>{data_rows}</tbody></table>{nested_tbls}</body></html>"
    )
    table_doc = dom.parse(table_html)
    table_page = renderer.Page(
        table_doc, viewport_width=1024.0, viewport_height=768.0, measurer=bmp_measurer
    )
    table_t, _ = _best_of(
        lambda: (
            table_page._layouts.clear(),
            table_page._display_lists.clear(),
            table_page.display_list(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(f"Tables:      {table_t * 1000:7.2f} ms (200x5 data + 30 nested layout)")

    # Grid-heavy benchmark (step 5): card grids, areas page, and nested grids.
    grid_cards = "".join(
        f'<div class="card"><h4>Card {i}</h4><p>Text {i}</p></div>' for i in range(180)
    )
    grid_nested = "".join(
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:4px">'
        '<div style="display:grid;grid-template-columns:1fr">L</div>'
        "<div>R</div></div>"
        for _ in range(40)
    )
    grid_html = (
        "<!doctype html><html><head><style>"
        "body{margin:8px}"
        ".hg{display:grid;grid-template-columns:140px 1fr 140px;grid-template-rows:32px 1fr 32px;"
        'grid-template-areas:"h h h" "n m a" "f f f";gap:8px;min-height:160px}'
        ".cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px}"
        ".card{padding:8px;border:1px solid #ccc}"
        "</style></head><body>"
        '<div class="hg">'
        '<header style="grid-area:h">Header</header>'
        '<nav style="grid-area:n">Nav</nav>'
        '<main style="grid-area:m">Main</main>'
        '<aside style="grid-area:a">Aside</aside>'
        '<footer style="grid-area:f">Footer</footer>'
        "</div>"
        f'<div class="cards">{grid_cards}</div>'
        f"{grid_nested}"
        "</body></html>"
    )
    grid_doc = dom.parse(grid_html)
    grid_page = renderer.Page(
        grid_doc, viewport_width=1024.0, viewport_height=768.0, measurer=bmp_measurer
    )
    grid_t, _ = _best_of(
        lambda: (
            grid_page._layouts.clear(),
            grid_page._display_lists.clear(),
            grid_page.display_list(width=1024.0, measurer=bmp_measurer),
        )
    )
    print(f"Grid:        {grid_t * 1000:7.2f} ms (areas + 180 cards + 40 nested)")

    _bench_paths()
    _bench_borders()
    _bench_effects()
    _bench_layers()
    _bench_content_images()
    _bench_truetype()
    _bench_cff()
    _bench_svg()
    _bench_svg_images()

    matcher = renderer.FontMatcher([renderer.SystemFontSource()])

    def run_system_fonts():
        system_page = renderer.Page(
            doc, viewport_width=1024.0, resolver=bmp_resolver, fonts=matcher
        )
        system_page.paint(renderer.RasterBackend(1024, 768))

    system_t, _ = _best_of(run_system_fonts)
    print(
        f"System fonts: {system_t * 1000:7.2f} ms (layout, paint and viewport raster; warm source)"
    )

    web_font = Path("/usr/share/fonts/liberation/LiberationSans-Regular.ttf")
    if web_font.is_file():
        web_bytes = web_font.read_bytes()
        web_html = generate_page_html(args.sections).replace(
            "</style>",
            "@font-face{font-family:BenchWeb;src:url(bench.ttf)}"
            "body{font-family:BenchWeb,serif}</style>",
            1,
        )
        web_doc = dom.parse(web_html)

        def run_web_fonts():
            web_page = renderer.Page(
                web_doc,
                viewport_width=1024.0,
                fonts=matcher,
                loader=lambda _: web_bytes,
            )
            web_page.paint(renderer.RasterBackend(1024, 768))

        web_t, _ = _best_of(run_web_fonts)
        print(
            f"Web fonts:    {web_t * 1000:7.2f} ms (layout, paint and viewport raster; warm source)"
        )

    _bench_svg_text()

    if args.profile or layout_t > cascade_t or text_t > cascade_t:
        print("\nProfiling layout + text render:")
        prof = cProfile.Profile()
        prof.enable()
        run_layout()
        run_text()
        prof.disable()
        s = io.StringIO()
        pstats.Stats(prof, stream=s).sort_stats("tottime").print_stats(15)
        print(s.getvalue())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

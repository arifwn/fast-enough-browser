"""Resolver-backed web-font sources and lazy face selection."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fastenough import css, dom
from fastenough.renderer import FontMatcher, Page, RasterBackend, SystemFontSource
from fastenough.renderer.fonts.web import WebFontSource
from fastenough.renderer.geometry import Rect
from fastenough.utils.progress import ProgressCancelled

_spec = importlib.util.spec_from_file_location(
    "_web_font_make", Path(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)


def test_web_face_loads_only_for_covered_text(tmp_path):
    data = _make.make_sample_font()
    (tmp_path / "font.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    sheet = css.parse_stylesheet(
        "@font-face {font-family: Web; src:url(web.ttf);unicode-range: U+41}"
    )
    resolver = css.StyleResolver(author=sheet)
    calls = []

    def loader(url):
        calls.append(url)
        return data

    web = WebFontSource(
        resolver, loader, base_url="https://example.com/css/", sources=[system]
    )
    matcher = FontMatcher([web, system], generic={}, fallback=())
    style = {"font-family": ("Web", "TestSans")}
    matcher.match(style, ord("B"))
    assert not calls
    face = matcher.match(style, ord("A")).face
    assert face.family == "Web"
    assert calls == ["https://example.com/css/web.ttf"]
    matcher.match(style, ord("A"))
    assert len(calls) == 1


def test_size_adjust_and_metric_overrides():
    from fastenough.renderer import TrueTypeFont, TrueTypeMeasurer

    data = _make.make_sample_font()
    sheet = css.parse_stylesheet(
        "@font-face {font-family: Web;src:url(web.ttf);size-adjust:150%;"
        "ascent-override:150%;descent-override:40%;line-gap-override:20%}"
    )
    web = WebFontSource(css.StyleResolver(author=sheet), lambda _: data)
    face = web.faces()[0]
    font = face.open()
    measurer = TrueTypeMeasurer(font)
    style = {"font-size": 100.0}
    metrics = measurer.font_metrics(style)
    assert metrics.ascent == pytest.approx(225)
    assert metrics.descent == pytest.approx(60)
    assert metrics.height == pytest.approx(315)
    normal = TrueTypeMeasurer(TrueTypeFont.from_bytes(data))
    assert measurer.measure_width("A", style) == pytest.approx(
        normal.measure_width("A", style) * 1.5
    )


def test_local_full_and_postscript_names(tmp_path):
    import struct

    names = [(1, "Family"), (4, "Full Face"), (6, "FullFacePS")]
    records = bytearray()
    strings = bytearray()
    for ident, value in names:
        raw = value.encode("utf-16-be")
        records += struct.pack(">6H", 3, 1, 0x409, ident, len(raw), len(strings))
        strings += raw
    table = struct.pack(">3H", 0, len(names), 6 + len(records)) + records + strings
    data = _make.build_ttf(
        [_make.EmptyGlyph(500), _make.EmptyGlyph(500)],
        {65: 1},
        extra_tables={"name": table},
    )
    (tmp_path / "face.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    sheet = css.parse_stylesheet(
        '@font-face {font-family: Web;src:local("FullFacePS")}'
    )
    web = WebFontSource(css.StyleResolver(author=sheet), None, sources=[system])
    assert system.local_face("full face") is system.local_face("FULLFACEPS")
    assert web.faces()[0].has_character(65)


def test_overlapping_ranges_prefer_later_and_failed_sources_continue(tmp_path):
    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    sheet = css.parse_stylesheet("""
        @font-face {font-family: Web;src:url(first.ttf);unicode-range:U+41}
        @font-face {font-family: Web;src:url(unsupported) format("woff2"),url(bad),url(last.ttf);unicode-range:U+41}
    """)
    calls = []

    def loader(url):
        calls.append(url)
        return b"bad" if url == "bad" else data

    web = WebFontSource(css.StyleResolver(author=sheet), loader, sources=[system])
    matcher = FontMatcher([web, system], generic={}, fallback=())
    selected = matcher.match({"font-family": ("Web",)}, ord("A")).face
    assert selected is web.faces()[0]
    assert calls == ["bad", "last.ttf"]
    assert not web.errors


def test_data_url_does_not_call_loader():
    import base64

    data = _make.make_sample_font()
    encoded = base64.b64encode(data).decode("ascii")
    sheet = css.parse_stylesheet(
        f'@font-face {{font-family:Web;src:url("data:font/ttf;base64,{encoded}")}}'
    )
    calls = []
    web = WebFontSource(css.StyleResolver(author=sheet), calls.append)
    assert web.faces()[0].has_character(ord("A"))
    assert not calls


def test_page_loads_web_fonts_only_when_opted_in(tmp_path):
    from fastenough import dom
    from fastenough.renderer import DrawText, Page, TextBackend

    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    doc = dom.parse("""<style>@font-face{font-family:Web;src:url(web.ttf);size-adjust:150%}
        p{font-family:Web,TestSans}</style><p>A</p>""")
    calls = []

    def loader(url):
        calls.append(url)
        return data

    bitmap = Page(doc, loader=loader)
    bitmap.display_list()
    assert not calls
    page = Page(doc, loader=loader, fonts=system)
    assert (
        TextBackend(columns=40).render(page).to_string()
        == TextBackend(columns=40).render(bitmap).to_string()
    )
    assert not calls
    commands = [c for c in page.display_list() if isinstance(c, DrawText)]
    assert calls == ["web.ttf"]
    assert any(":css:" in c.font.key for c in commands)
    page.display_list(width=400)
    assert calls == ["web.ttf"]
    assert not page.font_errors


@pytest.mark.slow
@pytest.mark.parametrize(
    "exception",
    [
        ValueError,
        pytest.param(ProgressCancelled, id="cancel"),
    ],
)
def test_web_font_progress_cancellation_and_retry(tmp_path, exception):
    from fastenough import dom
    from fastenough.renderer import Page

    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    system.faces()
    doc = dom.parse(
        "<style>@font-face{font-family:Web;src:url(web.ttf)} p{font-family:Web,TestSans}</style><p>A</p>"
    )
    reports = []
    page = Page(doc, fonts=system, loader=lambda _: data, progress=reports.append)
    reports.clear()
    page.layout()
    font_indices = [
        i for i, event in enumerate(reports) if event.work in ("fetch", "parse-font")
    ]
    assert font_indices
    assert {reports[i].work for i in font_indices} == {"fetch", "parse-font"}
    for target in font_indices:
        count = 0
        active = False
        calls = []

        def report(event):
            nonlocal count
            if active and count == target:  # noqa: B023
                raise exception("stop")
            if active:  # noqa: B023
                count += 1

        def loader(url):
            calls.append(url)  # noqa: B023
            return data

        page = Page(doc, fonts=system, loader=loader, progress=report)
        active = True
        with pytest.raises(exception):
            page.layout()
        active = False
        assert not page.font_errors
        page.layout()
        assert calls.count("web.ttf") == 1


def test_page_reports_font_load_failure(tmp_path):
    from fastenough import dom
    from fastenough.renderer import Page

    (tmp_path / "system.ttf").write_bytes(_make.make_sample_font())
    page = Page(
        dom.parse(
            "<style>@font-face{font-family:Web;src:url(missing)}p{font-family:Web,TestSans}</style><p>A</p>"
        ),
        fonts=SystemFontSource([tmp_path]),
        loader=lambda _: b"invalid",
    )
    page.layout()
    assert "missing" in page.font_errors


def test_page_font_size_and_fetch_limits(tmp_path):
    from fastenough import dom
    from fastenough.renderer import Page

    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    doc = dom.parse("""<style>
        @font-face{font-family:Web;src:url(a);unicode-range:U+41}
        @font-face{font-family:Web;src:url(b);unicode-range:U+42}
        p{font-family:Web,TestSans}</style><p>AB</p>""")
    calls = []

    def loader(url):
        calls.append(url)
        return data

    page = Page(doc, fonts=system, loader=loader, max_font_fetches=1)
    page.layout()
    assert len(calls) == 1
    assert page.font_errors
    calls.clear()
    page = Page(doc, fonts=system, loader=loader, max_font_bytes=10)
    page.layout()
    assert len(calls) == 2
    assert all("size limit" in str(error) for error in page.font_errors.values())
    with pytest.raises(ValueError, match="max_font_bytes"):
        Page(doc, max_font_bytes=-1)


def test_missing_range_does_not_select_a_different_weight(tmp_path):
    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    system = SystemFontSource([tmp_path])
    sheet = css.parse_stylesheet("""
        @font-face {font-family:Web;src:url(regular);font-weight:400;unicode-range:U+41}
        @font-face {font-family:Web;src:url(bold);font-weight:700;unicode-range:U+69}
    """)
    calls = []

    def loader(url):
        calls.append(url)
        return data

    web = WebFontSource(css.StyleResolver(author=sheet), loader, sources=[system])
    matcher = FontMatcher([web, system], generic={}, fallback=())
    chosen = matcher.match(
        {"font-family": ("Web", "TestSans"), "font-weight": 400}, ord("i")
    )
    assert chosen.face.family == "TestSans"
    assert not calls


def test_external_stylesheet_font_url_uses_sheet_base(tmp_path):
    from fastenough import dom
    from fastenough.renderer import Page

    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    calls = []

    def loader(url):
        calls.append(url)
        if url.endswith("/css/site.css"):
            return b"@font-face{font-family:Web;src:url(fonts/web.ttf)}p{font-family:Web,TestSans}"
        if url == "https://example.test/css/fonts/web.ttf":
            return data
        return None

    page = Page(
        dom.parse('<link rel="stylesheet" href="css/site.css"><p>A</p>'),
        url="https://example.test/index.html",
        loader=loader,
        fonts=SystemFontSource([tmp_path]),
    )
    page.layout()
    assert calls == [
        "https://example.test/css/site.css",
        "https://example.test/css/fonts/web.ttf",
    ]
    assert not page.font_errors


def test_a_culled_paint_of_a_web_font_equals_a_full_one(tmp_path):
    """Culling measures text with the fonts the page painted it with."""
    data = _make.make_sample_font()
    (tmp_path / "font.ttf").write_bytes(data)
    html = (
        "<style>@font-face {font-family: Web; src: url(web.ttf)}"
        "p {font-family: Web; font-size: 32px}</style><p>AB AB<p>AB"
    )
    page = Page(
        dom.parse(html),
        url="https://example.com/",
        loader=lambda url: data,
        fonts=SystemFontSource([tmp_path]),
    )
    full = RasterBackend(200, 200)
    page.paint(full)
    again = RasterBackend(200, 200)
    page.paint(again)
    page.paint(again, clip=Rect(0, 0, 100, 100), cull=True)
    assert again.rgba == full.rgba

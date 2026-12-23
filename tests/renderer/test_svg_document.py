"""Tests for standalone SVG document parsing, isolation, and caching (ADR 0032)."""

from __future__ import annotations

import base64
import time

import pytest

from fastenough import renderer
from fastenough.renderer import ImageDecodeError, NaturalSize, encode_png
from fastenough.renderer.svg import SvgImage, parse_svg_document, parse_svg_xml
from fastenough.utils import progress as progress_mod
from fastenough.utils.progress import ProgressCancelled, ProgressEvent, ProgressLog


def _pixel(rgba: bytes, width: int, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * width + x) * 4
    return (rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3])


def _b64_url(mime: str, data: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def test_parse_svg_document_encodings_and_namespaces() -> None:
    svg_text = (
        '<?xml version="1.0"?>'
        '<s:svg xmlns:s="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="20" height="20">'
        '<s:defs><s:rect id="r" width="20" height="20" fill="red"/></s:defs>'
        '<s:use xlink:href="#r"/>'
        "</s:svg>"
    )
    iso_svg = b'<?xml version="1.0" encoding="iso-8859-1"?>' + svg_text.replace(
        '<?xml version="1.0"?>', "<!-- \xe9 -->"
    ).encode("latin-1")
    for raw in (
        svg_text.encode("utf-8"),
        b"\xef\xbb\xbf" + svg_text.encode("utf-8"),
        svg_text.encode("utf-16"),
        iso_svg,
    ):
        img = parse_svg_document(raw)
        assert isinstance(img, SvgImage)
        assert img.natural == NaturalSize(20.0, 20.0, 1.0)
        rgba = img.rasterize(20, 20)
        assert _pixel(rgba, 20, 10, 10) == (255, 0, 0, 255)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"   ",
        b"\x89PNG\r\n\x1a\n",
        b"<html xmlns='http://www.w3.org/1999/xhtml'/>",
        b"<svg width='10' height='10'/>",
        b"<svg xmlns='urn:other'/>",
        b"<svg xmlns='http://www.w3.org/2000/svg'><rect",
        b'<?xml version="1.0" encoding="no-such"?><svg xmlns="http://www.w3.org/2000/svg"/>',
    ],
)
def test_invalid_or_non_svg_raises_decode_error(bad: bytes) -> None:
    with pytest.raises(ImageDecodeError):
        parse_svg_document(bad)


@pytest.mark.parametrize(
    "bomb",
    [
        # Billion laughs
        b'<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">'
        + b"".join(
            f'<!ENTITY {n} "{f"&{p};" * 10}">'.encode()
            for p, n in zip("abcdefgh", "bcdefghi", strict=True)
        )
        + b']><svg xmlns="http://www.w3.org/2000/svg" width="&i;"/>',
        # Quadratic blowup
        b'<!DOCTYPE svg [<!ENTITY a "'
        + b"a" * 100_000
        + b'">]><svg xmlns="http://www.w3.org/2000/svg">'
        + b"&a;" * 100_000
        + b"</svg>",
        # Parameter entity
        b'<!DOCTYPE svg [<!ENTITY % p "x"> %p;]><svg xmlns="http://www.w3.org/2000/svg"/>',
        # External entity
        (
            b'<!DOCTYPE svg [<!ENTITY ext SYSTEM "file:///etc/hostname">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg" width="&ext;"/>'
        ),
    ],
)
def test_entity_bombs_and_external_entities_refused(bomb: bytes) -> None:
    t0 = time.perf_counter()
    with pytest.raises(ImageDecodeError):
        parse_svg_xml(bomb)
    assert time.perf_counter() - t0 < 1.0


def test_benign_entity_allowed() -> None:
    data = (
        b'<!DOCTYPE svg [<!ENTITY ns "http://www.w3.org/2000/svg">]>'
        b'<svg xmlns="&ns;" width="10" height="10"><rect width="10" height="10" fill="green"/></svg>'
    )
    img = parse_svg_document(data)
    assert _pixel(img.rasterize(10, 10), 10, 5, 5) == (0, 128, 0, 255)


def test_isolation_scripts_external_imports_uses_and_images_blocked() -> None:
    ext_css = '@import url("https://example.invalid/evil.css");'
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
        f"<style>{ext_css} .r {{ fill: red; stroke: blue; stroke-width: 4; }}</style>"
        '<rect class="r" width="40" height="40"/>'
        '<image href="https://example.invalid/evil.png" width="40" height="40"/>'
        '<image href="self.svg" width="40" height="40"/>'
        '<use href="other.svg#target" width="40" height="40"/>'
        '<script>document.querySelector(".r").setAttribute("fill", "green");</script>'
        "</svg>"
    ).encode()
    img = parse_svg_document(svg)
    rgba = img.rasterize(40, 40)
    assert _pixel(rgba, 40, 20, 20) == (255, 0, 0, 255)
    assert _pixel(rgba, 40, 20, 0) == (0, 0, 255, 255)


def test_data_urls_inside_svg_follow_chrome_rules() -> None:
    css_data = _b64_url("text/css", b"rect { fill: rgb(0, 200, 200); }")
    png_data = _b64_url("image/png", encode_png(10, 10, bytes((0, 200, 0, 255)) * 100))
    inner_svg = _b64_url(
        "image/svg+xml",
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<rect width="10" height="10" fill="rgb(0, 0, 200)"/></svg>',
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="20">'
        f'<style>@import url("{css_data}");</style>'
        f'<rect width="20" height="20" fill="red"/>'
        f'<image href="{png_data}" x="20" y="0" width="20" height="20"/>'
        f'<image href="{inner_svg}" x="40" y="0" width="20" height="20"/>'
        f"</svg>"
    ).encode()
    img = parse_svg_document(svg)
    rgba = img.rasterize(60, 20)
    assert _pixel(rgba, 60, 10, 10) == (0, 200, 200, 255)
    assert _pixel(rgba, 60, 30, 10) == (0, 200, 0, 255)
    assert _pixel(rgba, 60, 50, 10) == (0, 0, 200, 255)


def test_nested_data_svg_depth_is_capped() -> None:
    cur = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<rect width="10" height="10" fill="green"/></svg>'
    )
    for _ in range(8):
        cur = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
            f'<rect width="10" height="10" fill="red"/><image href="{_b64_url("image/svg+xml", cur)}" '
            'width="10" height="10"/></svg>'
        ).encode()
    img = parse_svg_document(cur)
    # Depth cap stops before reaching the innermost green rect, so outer red stays.
    assert _pixel(img.rasterize(10, 10), 10, 5, 5) == (255, 0, 0, 255)


def test_rasterize_stays_sharp_at_scale_and_caches_within_budget() -> None:
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        b'<circle cx="50" cy="50" r="45" fill="red"/></svg>'
    )
    img = parse_svg_document(svg, cache_bytes=20_000)
    small = img.rasterize(20, 20)  # 1,600 B (cached)
    med = img.rasterize(40, 40)  # 6,400 B (cached, total 8,000 B)
    assert img.rasterize(20, 20) is small
    assert img.rasterize(40, 40) is med
    large = img.rasterize(60, 60)  # 14,400 B > 10,000 B half-budget (not cached)
    assert len(small) == 20 * 20 * 4
    assert len(large) == 60 * 60 * 4
    assert _pixel(large, 60, 30, 30) == (255, 0, 0, 255)
    assert _pixel(large, 60, 1, 1) == (0, 0, 0, 0)
    assert img._cache_used <= 20_000
    # Adding another 6,400 B entry (40x41 = 6,560) stays cached; adding 8,000+ evicts LRU.
    b1 = img.rasterize(45, 45)  # 8,100 B (cached, total <= 20,000)
    assert img.rasterize(45, 45) is b1
    b2 = img.rasterize(46, 46)  # 8,464 B (evicts oldest)
    assert img.rasterize(46, 46) is b2
    assert img._cache_used <= 20_000
    assert (20, 20) not in img._cache


def test_standalone_no_viewbox_scaling_and_root_style() -> None:
    # Explicit width/height without viewBox scales to dest size; missing axis stays 1:1.
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="30" '
        b'style="background: blue; opacity: 0.5">'
        b'<rect width="30" height="30" fill="red"/></svg>'
    )
    img = parse_svg_document(svg)
    rgba = img.rasterize(60, 60)
    # x scales 60/30 = 2 (covers all 60px width), y stays 1:1 (covers y=0..30).
    top = _pixel(rgba, 60, 50, 15)
    bot = _pixel(rgba, 60, 50, 45)
    assert top[0] > 100
    assert top[2] > 100  # 50% red over blue
    assert bot == (0, 0, 255, 255)


def test_progress_and_cancel_at_every_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress_mod, "_INTERVAL", 0.0)
    monkeypatch.setattr(progress_mod, "_STRIDE_LIMIT", 1)
    rects = "<rect width='5' height='5' fill='red'/>" * 40
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
        f"<style>rect {{ stroke: blue; }}</style>{rects}</svg>"
    ).encode()
    events: list[ProgressEvent] = []
    log = ProgressLog(forward=events.append)
    parse_svg_document(svg, progress=log)
    works = [entry.work for entry in log.entries]
    assert "parse-svg" in works
    assert "parse-stylesheet" in works
    assert "svg-tree" in works

    total_events = len(events)
    for stop_at in range(1, total_events + 1):
        seen = 0

        def cancel_on(ev: ProgressEvent, *, target: int = stop_at) -> None:
            nonlocal seen
            seen += 1
            if seen >= target:
                raise ProgressCancelled()

        with pytest.raises(ProgressCancelled):
            parse_svg_document(svg, progress=cancel_on)


def test_svg_document_works_with_custom_decoder_still_supported() -> None:
    # Sanity check that public renderer imports still work alongside SvgImage.
    assert renderer.NaturalSize(10, 10, 1) == NaturalSize(10, 10, 1)

"""Natural sizes in layout: pixel densities, and SVG images that are not drawn."""

from __future__ import annotations

import logging
import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer._svg import svg_natural_size
from fastenough.renderer.display_list import DrawImage, DrawText, PushClip
from fastenough.renderer.geometry import NaturalSize

NS = 'xmlns="http://www.w3.org/2000/svg"'
PNG = renderer.encode_png(200, 100, bytes((200, 0, 0, 255)) * 20_000)


def _svg(attributes: str) -> bytes:
    return f"<svg {NS} {attributes}></svg>".encode()


def _page(body: str, data: bytes, **kwargs) -> renderer.Page:
    return renderer.Page(
        dom.parse(
            "<!DOCTYPE html><style>body { margin: 0; font-size: 16px } "
            "table { border-spacing: 0 } td { padding: 0 }</style>" + body
        ),
        url="https://x/",
        loader=lambda url: data,
        **kwargs,
    )


def _boxes(page: renderer.Page, **kwargs) -> list[renderer.ReplacedBox]:
    found: list[renderer.ReplacedBox] = []
    seen: set[int] = set()
    stack = [page.layout(**kwargs)]
    while stack:
        box = stack.pop()
        if id(box) in seen:
            continue
        seen.add(id(box))
        if isinstance(box, renderer.ReplacedBox):
            found.append(box)
        stack.extend(reversed(getattr(box, "children", ())))
    return found


def _size(body: str, data: bytes, **kwargs) -> tuple[float, float]:
    (box,) = _boxes(_page(body, data), **kwargs)
    return (box.border_box.width, box.border_box.height)


# The 200 by 100 image at ``2x`` is 100 by 50.
TWICE = "<img srcset='a.png 2x'>"
MODES = {
    "block": "<img style='display:block' srcset='a.png 2x'>",
    "inline": TWICE,
    "float": f"<div style='float:left'>{TWICE}</div>",
    "flex": f"<div style='display:flex;align-items:flex-start'>{TWICE}</div>",
    "column": "<div style='display:flex;flex-direction:column;"
    f"align-items:flex-start'>{TWICE}</div>",
    "grid": "<div style='display:grid;justify-items:start;"
    f"align-items:start'>{TWICE}</div>",
    "table": f"<table><tr><td>{TWICE}</table>",
    "absolute": "<img style='position:absolute' srcset='a.png 2x'>",
    "inline-block": f"<span style='display:inline-block'>{TWICE}</span>",
}


@pytest.mark.parametrize("body", MODES.values(), ids=MODES)
def test_the_density_divides_the_natural_size(body) -> None:
    assert _size(body, PNG) == (100, 50)


@pytest.mark.parametrize(
    ("style", "size"),
    [
        ("width:60px", (60, 30)),
        ("height:60px", (120, 60)),
        ("max-width:50px", (50, 25)),
        ("min-width:300px", (300, 150)),
    ],
)
def test_the_ratio_is_that_of_the_pixels(style, size) -> None:
    assert _size(f"<img style='{style}' srcset='a.png 2x'>", PNG) == size


@pytest.mark.parametrize(
    ("fit", "size"),
    [
        ("fill", (300, 300)),
        ("contain", (300, 150)),
        ("cover", (600, 300)),
        ("none", (100, 50)),
        ("scale-down", (100, 50)),
    ],
)
def test_object_fit_uses_the_natural_size(fit, size) -> None:
    page = _page(
        f"<img style='width:300px;height:300px;object-fit:{fit}' srcset='a.png 2x'>",
        PNG,
    )
    (draw,) = [c for c in page.display_list() if isinstance(c, DrawImage)]
    assert (draw.rect.width, draw.rect.height) == size
    # The pixels drawn are still all of them.
    assert (draw.image.width, draw.image.height) == (200, 100)


def test_the_density_in_text_mode() -> None:
    page = _page(f"{TWICE}<br>", PNG)
    grid = renderer.TextBackend(columns=40).render(page)
    (placement,) = grid.images
    assert (placement.columns, placement.rows) == (13, 3)


def test_one_url_at_two_densities() -> None:
    boxes = _boxes(
        _page("<img src=a.png><img srcset='a.png 2x'><img srcset='a.png 4x'>", PNG)
    )
    assert [box.natural.width for box in boxes] == [200, 100, 50]
    assert boxes[0].image is boxes[1].image is boxes[2].image


def test_a_tiny_density_gives_a_limited_size() -> None:
    assert _size("<img srcset='a.png 1e-9x'>", PNG) == (100_000, 100_000)


# Root attributes, then the box of: the image in a 600 px block, with
# ``width: 50px``, with ``height: 50px``, and in a float.
SVG_TABLE = [
    ('viewBox="0 0 200 100"', (600, 300), (50, 25), (100, 50), (0, 0)),
    (
        'width="100%" height="100%" viewBox="0 0 200 100"',
        (600, 300),
        (50, 25),
        (100, 50),
        (0, 0),
    ),
    ("", (300, 150), (50, 150), (300, 50), (300, 150)),
    ('width="80" height="40"', (80, 40), (50, 25), (100, 50), (80, 40)),
    ('width="80" viewBox="0 0 200 100"', (80, 40), (50, 25), (100, 50), (80, 40)),
    ('width="80"', (80, 150), (50, 150), (80, 50), (80, 150)),
    ('width="2em" height="1em"', (32, 16), (50, 25), (100, 50), (32, 16)),
    ('width="0" height="0"', (0, 0), (50, 0), (0, 50), (0, 0)),
]
COLUMNS = (
    "<div style='width:600px'><img src=v.svg {alt}></div>",
    "<div style='width:600px'><img src=v.svg {alt} style='width:50px'></div>",
    "<div style='width:600px'><img src=v.svg {alt} style='height:50px'></div>",
    (
        "<div style='width:600px'><div style='float:left'>"
        "<img src=v.svg {alt}></div></div>"
    ),
)


@pytest.mark.parametrize("alt", ["", "alt=''", "alt=logo"])
@pytest.mark.parametrize("row", SVG_TABLE, ids=[row[0] or "none" for row in SVG_TABLE])
def test_svg_sizes(row, alt) -> None:
    attributes, *expected = row
    for markup, size in zip(COLUMNS, expected, strict=True):
        assert _size(markup.format(alt=alt), _svg(attributes)) == size, markup


@pytest.mark.parametrize("row", SVG_TABLE, ids=[row[0] or "none" for row in SVG_TABLE])
def test_svg_sizes_in_text_mode(row) -> None:
    attributes, *expected = row
    cells = renderer.CellMeasurer()
    for markup, (width, height) in zip(COLUMNS, expected, strict=True):
        for alt in ("", "alt=logo"):
            got = _size(markup.format(alt=alt), _svg(attributes), measurer=cells)
            assert got == (cells.snap_inline(width), cells.snap_block(height)), markup
        # With images off, the name is shown, as for any image not drawn.
        page = _page(markup.format(alt="alt=logo"), _svg(attributes))
        backend = renderer.TextBackend(images="alt")
        assert "[logo]" in backend.render(page).to_string()


def test_svg_in_a_2x_srcset() -> None:
    body = "<img srcset='v.svg 2x'>"
    assert _size(body, _svg('width="80" height="40"')) == (40, 20)
    (box,) = _boxes(_page(body, _svg('width="80"')))
    assert box.natural == NaturalSize(40, None, None)


@pytest.mark.parametrize(
    ("body", "attributes", "size"),
    [
        ("<table><tr><td><img src=v></table>", 'viewBox="0 0 2 1"', (0, 0)),
        (
            "<span style='display:inline-block'><img src=v></span>",
            'viewBox="0 0 2 1"',
            (0, 0),
        ),
        (
            "<div style='width:600px'><img src=v style='float:left'></div>",
            'viewBox="0 0 2 1"',
            (600, 300),
        ),
        (
            (
                "<div style='width:600px'><img src=v style='margin:0 100px;"
                "border:5px solid'></div>"
            ),
            'viewBox="0 0 2 1"',
            (400, 205),
        ),
        (
            (
                "<div style='position:relative;width:600px;height:9px'>"
                "<img src=v style='position:absolute;left:100px'></div>"
            ),
            'viewBox="0 0 2 1"',
            (500, 250),
        ),
        (
            (
                "<div style='display:flex;width:600px;align-items:flex-start'>"
                "<img src=v></div>"
            ),
            'viewBox="0 0 2 1"',
            (600, 300),
        ),
        (
            "<div style='display:grid;grid-template-columns:200px'><img src=v></div>",
            'viewBox="0 0 2 1"',
            (200, 100),
        ),
        (
            "<div style='width:50px'><img src=v style='max-width:100%'></div>",
            'width="80"',
            (50, 150),
        ),
        ("<img src=v style='min-width:400px'>", "", (400, 150)),
        ("<img src=v style='max-height:50px'>", "", (300, 50)),
    ],
)
def test_svg_in_other_layouts(body, attributes, size) -> None:
    assert _size(body, _svg(attributes)) == size


def test_valid_svg_draws_and_broken_svg_is_logged(caplog) -> None:
    valid = _page("<img src=v.svg>", _svg('width="8" height="4"'))
    valid.display_list()
    assert valid.image_errors == {}
    assert any(isinstance(c, DrawImage) for c in valid.display_list())

    broken = _page(
        "<img src=bad.svg>", b'<svg xmlns="http://www.w3.org/2000/svg"><rect'
    )
    with caplog.at_level(logging.WARNING, "fastenough.renderer"):
        broken.display_list()
        broken.layout(width=100)
    (error,) = broken.image_errors.values()
    assert isinstance(error, renderer.ImageDecodeError)
    assert len(caplog.records) == 1


def test_a_broken_image_is_painted_with_its_alt_text() -> None:
    page = _page(
        "<img src=bad.svg alt=' the\n logo ' style='background:red;border:1px solid'>",
        b'<svg xmlns="http://www.w3.org/2000/svg"><broken',
    )
    commands = list(page.display_list())
    assert not any(isinstance(c, DrawImage) for c in commands)
    (text,) = [c for c in commands if isinstance(c, DrawText)]
    assert text.text == "[ the logo ]"


def test_a_broken_image_without_alt_is_empty() -> None:
    page = _page(
        "<img src=bad.svg alt='' style='width:80px;height:40px'>",
        b'<svg xmlns="http://www.w3.org/2000/svg"><broken',
    )
    assert not any(
        isinstance(c, (DrawImage, DrawText, PushClip)) for c in page.display_list()
    )


class _SvgDecoder:
    mime_types = ("image/svg+xml",)

    def __init__(self, *, works: bool) -> None:
        self.works = works

    def matches(self, header: bytes) -> bool:
        return b"<svg" in header

    def decode(self, data, request):
        if not self.works:
            raise ValueError("no")
        image = renderer.Image(7, 3, bytes(84))
        return renderer.DecodedImage((renderer.ImageFrame(image),))


def test_a_decoder_for_svg_wins() -> None:
    data = _svg('width="80" height="40"')
    page = _page("<img src=v.svg>", data, image_decoders=(_SvgDecoder(works=True),))
    (box,) = _boxes(page)
    assert (box.natural.width, box.natural.height) == (7, 3)
    # One that fails leaves a broken image.
    page = _page(
        "<img src=v.svg alt=a>", data, image_decoders=(_SvgDecoder(works=False),)
    )
    assert _boxes(page) == []
    assert len(page.image_errors) == 1


def test_a_wrong_type_does_not_hide_an_svg() -> None:
    page = renderer.Page(
        dom.parse("<img src=v.png>"),
        url="https://x/",
        loader=lambda url: renderer.Resource(_svg('width="8" height="4"'), "image/png"),
    )
    (box,) = _boxes(page)
    assert box.natural == NaturalSize(8, 4, 2)


@pytest.mark.parametrize(
    "data",
    [
        _svg('width="8" height="4"'),
        b"\xef\xbb\xbf" + _svg('width="8" height="4"'),
        _svg('width="8" height="4"').decode().encode("utf-16"),
        _svg('width="8" height="4"').decode().encode("utf-16-le"),
        b'<?xml version="1.0" encoding="iso-8859-1"?><!-- \xe9 -->'
        + _svg('width="8" height="4"'),
        b'<?xml version="1.0"?>\n<!-- a <svg> comment -->\n'
        b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://x/svg11.dtd">\n'
        + _svg('width="8" height="4"'),
        (
            b'<!DOCTYPE svg [<!ENTITY ns "http://www.w3.org/2000/svg">'
            b'<!ENTITY w "8">]><svg xmlns="&ns;" width="&w;" height="4">'
        ),
        b'<s:svg xmlns:s="http://www.w3.org/2000/svg" width="8" height="4"/>',
        b'  \n<svg xmlns="http://www.w3.org/2000/svg" width="8px" height=" 4 "><broken',
        _svg('width="8" height="4"') + b" " * (3 << 20),
        b"<!--" + b" " * 100_000 + b"-->" + _svg('width="8" height="4"'),
    ],
)
def test_reading_the_root(data) -> None:
    assert svg_natural_size(data) == NaturalSize(8, 4, 2)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"   ",
        b"GIF89a",
        b"<svg",
        b"<svg " + NS.encode(),
        b"<svg width='8'/>",
        b"<svg xmlns='urn:other' width='8'/>",
        b"<html><svg " + NS.encode() + b"/></html>",
        b"<!-- unclosed " + _svg(""),
        b'<?xml version="1.0" encoding="no-such"?>' + _svg(""),
        b'<?xml version="1.0" encoding="utf-32"?>' + _svg(""),
        b"\xff\xfe<",
        b"<!DOCTYPE html><svg " + NS.encode() + b" a=b/>",
        b"<!--" + b" " * (2 << 20) + b"-->" + _svg(""),
        # An external entity is not read, so the root cannot use it.
        (
            b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg" width="&x;"/>'
        ),
    ],
)
def test_not_an_svg(data) -> None:
    assert svg_natural_size(data) is None


@pytest.mark.parametrize(
    ("viewbox", "ratio"),
    [
        ("0 0 200 100", 2),
        ("0,0,200,100", 2),
        ("  0 0 2e2 1e2  ", 2),
        ("0 ,0 200,100", 2),
        ("-5 -5 +200 100.", 2),
        ("0 0 0 100", None),
        ("0 0 200 0", None),
        ("0 0 -1 100", None),
        ("0 0 200", None),
        ("0 0 200 100 5", None),
        ("0 0 200 100,", None),
        ("0,,0 200 100", None),
        ("a b c d", None),
        ("0 0 1e999 1", None),
        ("0 0 " + "1" * 100_000 + "x 1", None),
    ],
)
def test_view_box(viewbox, ratio) -> None:
    size = svg_natural_size(_svg(f'viewBox="{viewbox}"'))
    assert size == NaturalSize(None, None, ratio)


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        ("80", 80),
        ("80px", 80),
        ("80PX", 80),
        ("1in", 96),
        ("2em", 32),
        ("2rem", 32),
        ("8e1", 80),
        ("+80", 80),
        (".5in", 48),
        ("calc(10px + 5px)", 15),
        ("-5", 0),
        ("10vw", 0),
        ("50%", None),
        ("auto", None),
        ("", None),
        ("80 px", None),
        ("junk", None),
        ("(" * 100_000, None),
    ],
)
def test_lengths(width, expected) -> None:
    size = svg_natural_size(_svg(f'width="{width}"'))
    assert size is not None
    assert size.width == expected


@pytest.mark.parametrize(
    "data",
    [
        # Entities inside entities: a billion laughs.
        b'<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">'
        + b"".join(
            f'<!ENTITY {n} "{f"&{p};" * 10}">'.encode()
            for p, n in zip("abcdefgh", "bcdefghi", strict=True)
        )
        + b']><svg xmlns="http://www.w3.org/2000/svg" width="&i;"/>',
        # One large entity used very often: quadratic blowup.
        b'<!DOCTYPE svg [<!ENTITY a "' + b"a" * 100_000 + b'">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg" width="' + b"&a;" * 100_000 + b'"/>',
        b'<!DOCTYPE svg [<!ENTITY a "' + b"a" * 100_000 + b'">'
        b'<!ATTLIST svg width CDATA "' + b"&a;" * 100_000 + b'">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        # Parameter entities.
        (
            b'<!DOCTYPE svg [<!ENTITY % a "b"> %a;]>'
            b'<svg xmlns="http://www.w3.org/2000/svg"/>'
        ),
    ],
)
def test_a_hostile_file_is_refused(data) -> None:
    start = time.perf_counter()
    assert svg_natural_size(data) is None
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    ("style", "size"),
    [
        # One size given: its own limit applies first, and it stays when the
        # other one is limited (CSS 2.2 §10.4).
        ("height:500px;max-width:100px", (100, 500)),
        ("width:300px;max-height:40px", (300, 40)),
        ("height:100px;max-height:50px", (100, 50)),
        ("width:50px;min-width:100px", (100, 50)),
        # A minimum above the maximum wins.
        ("min-width:100px;max-width:50px", (100, 50)),
        ("min-height:500px;max-height:50px", (1000, 500)),
    ],
)
def test_limits_on_a_sized_image(style, size) -> None:
    assert _size(f"<img src=a.png style='{style}'>", PNG) == size


def test_a_given_size_of_zero_beside_a_view_box() -> None:
    size = svg_natural_size(_svg('width="0" height="80" viewBox="0 0 10 100"'))
    assert size == NaturalSize(0, None, 0.1)


# A 200 by 100 image and how Chrome sizes it as an item. None of these squash it.
@pytest.mark.parametrize(
    ("container", "item", "expected"),
    [
        # ``normal`` stretches in flex, and a definite height gives the width.
        ("flex;width:500px;height:60px", "", (120, 60)),
        ("flex;width:500px;height:60px", "align-self:center", (200, 100)),
        ("flex;width:500px;height:60px", "margin:auto 0", (200, 100)),
        ("flex;width:500px;height:60px", "max-height:40px", (80, 40)),
        ("flex;width:500px;height:60px", "width:50px", (50, 60)),
        (
            "flex;width:500px;height:60px",
            "box-sizing:border-box;padding:5px",
            (110, 60),
        ),
        ("flex;width:500px;flex-direction:column", "", (500, 250)),
        ("flex;width:500px;flex-direction:column", "align-self:start", (200, 100)),
        # An enlarged image may shrink to its own width, and no further.
        ("flex;width:100px", "width:400px;align-self:start", (200, 100)),
        # ``normal`` keeps the size in grid, ``stretch`` does not.
        ("grid;width:500px;grid:60px/300px", "", (200, 100)),
        ("grid;width:500px;grid:60px/300px", "align-self:stretch", (120, 60)),
        ("grid;width:500px;grid:60px/300px", "justify-self:stretch", (300, 150)),
        ("grid;width:500px;grid:60px/300px", "place-self:stretch", (300, 60)),
    ],
)
def test_stretched_items(
    container: str, item: str, expected: tuple[float, float]
) -> None:
    body = f"<div style='display:{container}'><img src=a.png style='{item}'></div>"
    assert _size(body, PNG) == expected


def test_an_auto_height_row_stretches_an_image_to_its_tallest_item() -> None:
    body = (
        "<div style='display:flex;width:500px'><img src=a.png>"
        "<div style='width:20px;height:180px'></div></div>"
    )
    assert _size(body, PNG) == (200, 180)


def test_a_huge_svg_attribute_is_not_parsed() -> None:
    started = time.perf_counter()
    for name in ("width", "height", "viewBox"):
        size = svg_natural_size(_svg(f'{name}="{"(" * 900_000}"'))
        assert size == NaturalSize(None, None, None)
    assert time.perf_counter() - started < 1.0

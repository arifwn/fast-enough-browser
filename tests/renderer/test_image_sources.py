"""``srcset``, ``sizes`` and ``<picture>``: which image an ``<img>`` shows."""

from __future__ import annotations

import time

import pytest

from fastenough import css, dom, renderer
from fastenough.css.media import (
    MediaContext,
    parse_media_condition,
    resolve_media_length,
)
from fastenough.renderer._sources import parse_srcset, source_size

WIDE = MediaContext(width=800, height=600)


def _png(width: int) -> bytes:
    height = width // 2
    return renderer.encode_png(width, height, bytes(width * height * 4))


class _Loader:
    """Serves ``<width>.png`` and records what was asked for."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes | None:
        self.calls.append(url)
        name = url.rsplit("/", 1)[-1].split("?")[0]
        if not name.endswith(".png") or not name[:-4].isdigit():
            return None
        return _png(int(name[:-4]))


def _page(body: str, loader: _Loader, **kwargs) -> renderer.Page:
    kwargs.setdefault("viewport_width", 800)
    return renderer.Page(
        dom.parse("<!DOCTYPE html><body style='margin:0'>" + body),
        url="https://x/",
        loader=loader,
        **kwargs,
    )


def _replaced(page: renderer.Page, **kwargs) -> list[renderer.ReplacedBox]:
    """The replaced boxes of a layout, in document order."""
    found: list[renderer.ReplacedBox] = []
    seen: set[int] = set()
    stack = [page.layout(**kwargs)]
    while stack:
        box = stack.pop()
        # An inline box is a child and also a fragment of a line.
        if id(box) in seen:
            continue
        seen.add(id(box))
        if isinstance(box, renderer.ReplacedBox):
            found.append(box)
        stack.extend(reversed(getattr(box, "children", ())))
    return found


def _shown(markup: str, **kwargs) -> tuple[list[str], tuple[float, float]]:
    """The URLs fetched and the size of the one image of ``markup``."""
    loader = _Loader()
    (box,) = [
        box
        for box in _replaced(_page(markup, loader, **kwargs))
        if box.image is not None
    ]
    size = (box.natural.width, box.natural.height)
    assert size == (box.content_box.width, box.content_box.height)
    return [url.removeprefix("https://x/") for url in loader.calls], size


ALL = "100.png 100w, 200.png 200w, 400.png 400w, 800.png 800w"


@pytest.mark.parametrize(
    ("attributes", "name", "size"),
    [
        (f"srcset='{ALL}'", "800.png", (800, 400)),
        (
            "srcset='100.png 100w, 200.png 200w, 400.png 400w' sizes=150px",
            "200.png",
            (150, 75),
        ),
        ("src=100.png srcset='200.png 2x'", "100.png", (100, 50)),
        ("srcset='200.png 2x'", "200.png", (100, 50)),
        ("src=100.png srcset='200.png 1x, 400.png'", "200.png", (200, 100)),
        ("src=800.png sizes=100px srcset='100.png 100w'", "100.png", (100, 50)),
        ("src=100.png srcset='200.png foo'", "100.png", (100, 50)),
        ("sizes=50% srcset='100.png 100w, 800.png 800w'", "800.png", (800, 400)),
        (
            "sizes='-1px, 100px' srcset='100.png 100w, 800.png 800w'",
            "100.png",
            (100, 50),
        ),
        ("sizes=0px srcset='100.png 100w, 800.png 800w'", "100.png", (0, 0)),
        # A ``0x`` descriptor counts as ``1x`` for the size.
        ("srcset='100.png 0x'", "100.png", (100, 50)),
        ("src=100.png srcset=''", "100.png", (100, 50)),
        ("src=100.png srcset=' , ,'", "100.png", (100, 50)),
        ("src='' srcset=200.png", "200.png", (200, 100)),
        ("srcset='100.png 2x, 200.png 2x'", "100.png", (50, 25)),
    ],
)
def test_the_chosen_image_and_its_natural_size(attributes, name, size) -> None:
    calls, got = _shown(f"<img {attributes}>")
    assert calls == [name]
    assert got == size


@pytest.mark.parametrize(
    ("srcset", "expected"),
    [
        ("a", [("a", None, None)]),
        ("\t\n a 2x \f\r", [("a", None, 2.0)]),
        (",,, a,,, b 2x ,,,", [("a", None, None), ("b", None, 2.0)]),
        ("a,b", [("a,b", None, None)]),
        ("a, b", [("a", None, None), ("b", None, None)]),
        ("a 1x,b", [("a", None, 1.0), ("b", None, None)]),
        ("data:,x,y 2x, b", [("data:,x,y", None, 2.0), ("b", None, None)]),
        ("a (1x, 2x), b", [("b", None, None)]),
        ("a (, b", []),
        ("a(x), b", [("a(x)", None, None), ("b", None, None)]),
        ("a 100w 50h", [("a", 100.0, None)]),
        ("a 50h", []),
        ("a 1x 100w", []),
        ("a 100w 1x", []),
        ("a 1x 2x", []),
        ("a 100w 100w", []),
        ("a 0w", []),
        ("a 100.0w", []),
        ("a -1x", []),
        ("a +1x", []),
        ("a 1.x", []),
        ("a .5x", [("a", None, 0.5)]),
        ("a 1e1x", [("a", None, 10.0)]),
        ("a 1e999x", []),
        ("a infinityx", []),
        ("a nanx", []),
        ("a 100W", []),
        ("a 1X", []),
        ("a 0x", [("a", None, 0.0)]),
        ("a x", []),
        ("", []),
    ],
)
def test_parse_srcset(srcset, expected) -> None:
    assert parse_srcset(srcset) == expected


def test_a_very_long_number_is_not_an_error() -> None:
    assert parse_srcset("a " + "9" * 100_000 + "w") == [("a", float("inf"), None)]


@pytest.mark.slow
@pytest.mark.parametrize(
    "srcset",
    [
        "a.png 1x, " * 500_000,
        "data:image/png;base64," + "A," * 2_500_000 + " 2x",
        "a " + "(" * 5_000_000,
        "a " + " " * 5_000_000,
        "," * 5_000_000,
        "a " + "x " * 2_500_000,
    ],
)
def test_a_5_mb_srcset_is_parsed_in_linear_time(srcset) -> None:
    start = time.perf_counter()
    parse_srcset(srcset)
    assert time.perf_counter() - start < 10.0


@pytest.mark.slow
@pytest.mark.parametrize(
    ("sizes", "size"),
    [
        (None, 800),
        ("", 800),
        ("100px", 100),
        ("100PX", 100),
        ("0", 0),
        ("10", 800),
        ("10em", 160),
        ("10rem", 160),
        ("10vw", 80),
        ("10vh", 60),
        ("1in", 96),
        ("calc(10px + 50vw)", 410),
        ("calc(calc(2 * min(10px, 1vw)) + 1px)", 17),
        ("min(100px, 50px)", 50),
        ("clamp(10px, 500px, 100px)", 100),
        ("calc(-10px), 100px", 0),
        ("-10px, 100px", 100),
        ("50%, 100px", 100),
        ("calc(50% + 1px), 100px", 100),
        ("auto, 100px", 100),
        ("auto", 800),
        ("(min-width: 100px) 100px, 50px", 100),
        ("(min-width: 1000px) 100px, 50px", 50),
        ("(min-width:1px)100px", 100),
        ("(min-width:1px) and (min-width:2px) 100px, 50px", 100),
        ("(min-width:1px) and (min-width:2000px) 100px, 50px", 50),
        ("(min-width:2000px) or (min-width:1px) 100px, 50px", 100),
        ("not (min-width:1px) 100px, 50px", 50),
        ("((min-width:1px) and (not (min-width:2000px))) 100px", 100),
        ("(min-width: calc(1px * 2)) 100px, 50px", 100),
        ("(foo) 100px, 50px", 50),
        ("not (foo) 100px, 50px", 50),
        ("foo(1) 100px, 50px", 50),
        ("screen 100px, 50px", 50),
        ("screen and (min-width:1px) 100px, 50px", 50),
        ("(min-width:1px) and 100px, 50px", 50),
        ("[a] 100px, 50px", 50),
        ("{} 100px, 50px", 50),
        ("/*c*/ 100px /*d*/", 100),
        ("(min-width:1px)/**/100px", 100),
        ("100px), 50px", 50),
        ("100px foo, 50px", 50),
        ("junk, , 100px,", 100),
        ("100px, (min-width:1px) 50px", 100),
        ("(" * 100_000 + "a" + ")" * 100_000 + " 100px, 50px", 50),
        # An unclosed bracket takes the rest of the list with it.
        ("(a 100px, 50px", 800),
        ("not " * 10_000 + "(min-width:1px) 100px, 50px", 50),
        ("calc(" * 10_000 + "1px, 50px", 800),
        ("calc(" * 100 + "1px" + ")" * 100 + ", 50px", 50),
    ],
)
def test_source_size(sizes, size) -> None:
    assert source_size(sizes, WIDE) == size


def test_media_helpers() -> None:
    condition = parse_media_condition("(min-width: 100px) and (max-width: 900px)")
    assert condition is not None
    assert condition.matches(WIDE)
    assert parse_media_condition("screen") is None
    assert parse_media_condition("") is None
    assert resolve_media_length("-2em", WIDE) == -32.0
    assert resolve_media_length("calc(-2em)", WIDE) == 0.0
    assert resolve_media_length("50%", WIDE) is None
    assert resolve_media_length("1px 2px", WIDE) is None


@pytest.mark.parametrize(
    ("sources", "name"),
    [
        ("<source srcset=200.png><source srcset=400.png>", "200.png"),
        ("<source srcset=200.png media='(min-width: 900px)'>", "100.png"),
        ("<source srcset=200.png media='(min-width: 500px)'>", "200.png"),
        ("<source srcset=200.png media=''>", "200.png"),
        ("<source srcset=200.png media=bogus>", "100.png"),
        ("<source srcset=200.png media=print>", "100.png"),
        ("<source srcset=200.png type=image/png>", "200.png"),
        ("<source srcset=200.png type=' IMAGE/PNG ; a=b'>", "200.png"),
        ("<source srcset=200.png type=''>", "200.png"),
        ("<source srcset=200.png type=image/avif>", "100.png"),
        ("<source srcset=200.png type=image/svg+xml>", "100.png"),
        ("<source srcset=200.png type=foo>", "100.png"),
        ("<source srcset=200.png type='image/png foo'>", "100.png"),
        ("<source src=200.png>", "100.png"),
        ("<source srcset=''><source srcset=' , '>", "100.png"),
        ("<source srcset='200.png foo'><source srcset=400.png>", "400.png"),
        ("<span><source srcset=200.png></span>", "100.png"),
        ("<svg><source srcset=200.png /></svg>", "100.png"),
        ("<source srcset='200.png 100w, 400.png 400w' sizes=100px>", "200.png"),
    ],
)
def test_picture_sources(sources, name) -> None:
    calls, _ = _shown(f"<picture>{sources}<img src=100.png></picture>")
    assert calls == [name]


@pytest.mark.parametrize(
    ("markup", "name"),
    [
        ("<picture><img src=100.png><source srcset=200.png></picture>", "100.png"),
        ("<picture><source srcset=200.png><img></picture>", "200.png"),
        (
            "<picture><source srcset=200.png><b><img src=100.png></b></picture>",
            "100.png",
        ),
        ("<div><source srcset=200.png><img src=100.png></div>", "100.png"),
        (
            "<picture><source srcset=200.png><img src=100.png sizes=1px></picture>",
            "200.png",
        ),
    ],
)
def test_where_a_picture_applies(markup, name) -> None:
    calls, _ = _shown(markup)
    assert calls == [name]


def test_every_image_after_a_source_takes_it() -> None:
    loader = _Loader()
    boxes = _replaced(
        _page(
            "<picture><img src=100.png><source srcset=200.png>"
            "<img src=300.png><img src=400.png></picture>",
            loader,
        )
    )
    assert [box.natural.width for box in boxes] == [100, 200, 200]
    assert loader.calls == ["https://x/100.png", "https://x/200.png"]


def test_a_picture_with_many_images_and_sources_is_linear() -> None:
    body = "<picture>" + "<source>" * 5000 + "<img src=100.png>" * 5000
    start = time.perf_counter()
    assert len(_replaced(_page(body, _Loader()))) == 5000
    assert time.perf_counter() - start < 30.0


class _Decoder:
    mime_types = ("IMAGE/X-TEST",)

    def matches(self, header: bytes) -> bool:
        return header == b"TEST"

    def decode(self, data, request):
        image = renderer.Image(6, 2, bytes(48))
        return renderer.DecodedImage((renderer.ImageFrame(image),))


def test_a_decoder_makes_a_type_supported() -> None:
    markup = "<picture><source srcset=t type=image/x-test><img src=100.png></picture>"
    page = renderer.Page(
        dom.parse(markup),
        url="https://x/",
        loader=lambda url: b"TEST" if url.endswith("/t") else _png(100),
        image_decoders=(_Decoder(),),
    )
    (box,) = _replaced(page)
    assert (box.natural.width, box.natural.height) == (6, 2)


def test_only_the_chosen_url_is_fetched_once() -> None:
    loader = _Loader()
    page = _page(f"<img srcset='{ALL}' sizes=100px>", loader)
    page.layout()
    page.layout(measurer=renderer.CellMeasurer())
    page.display_list()
    assert loader.calls == ["https://x/100.png"]


def test_two_widths_choose_two_images() -> None:
    loader = _Loader()
    page = _page(f"<img srcset='{ALL}'>", loader)
    (narrow,) = _replaced(page, width=200)
    (wide,) = _replaced(page, width=400)
    (again,) = _replaced(page, width=200)
    assert [b.natural.width for b in (narrow, wide, again)] == [200, 400, 200]
    assert loader.calls == ["https://x/200.png", "https://x/400.png"]


def test_urls_resolve_against_the_base() -> None:
    loader = _Loader()
    page = _page(
        "<base href=sub/><picture><source srcset=200.png><img></picture>"
        "<img srcset='100.png 2x'>",
        loader,
    )
    page.layout()
    assert loader.calls == ["https://x/sub/200.png", "https://x/sub/100.png"]


def test_no_second_attempt_after_a_failure() -> None:
    loader = _Loader()
    page = _page("<img src=100.png srcset='missing.png 1x, 200.png 2x' alt=a>", loader)
    assert _replaced(page) == []
    assert loader.calls == ["https://x/missing.png"]
    assert list(page.image_errors) == ["https://x/missing.png"]


def test_input_image_has_no_srcset() -> None:
    calls, _ = _shown("<input type=image src=100.png srcset=200.png>")
    assert calls == ["100.png"]


@pytest.mark.parametrize(
    ("resolution", "name", "width"),
    [
        (0.75, "100.png", 100),
        (1.0, "100.png", 100),
        (1.3, "200.png", 100),
        (2.0, "200.png", 100),
        (3.0, "200.png", 100),
    ],
)
def test_the_resolution_of_the_resolver(resolution, name, width) -> None:
    document = dom.parse("<img src=100.png srcset='200.png 2x'>")
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        media=MediaContext(width=800, resolution=resolution),
    )
    loader = _Loader()
    page = renderer.Page(document, url="https://x/", loader=loader, resolver=resolver)
    (box,) = _replaced(page)
    assert loader.calls == ["https://x/" + name]
    assert box.natural.width == width


@pytest.mark.parametrize(("resolution", "name"), [(1.0, "100.png"), (2.0, "200.png")])
def test_image_set_uses_the_same_resolution(resolution, name) -> None:
    document = dom.parse(
        "<div style='height:9px;background-image:"
        "image-set(url(100.png) 1x, url(200.png) 2x)'></div>"
    )
    sheets = css.document_stylesheets(document)
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        author=sheets,
        media=MediaContext(width=800, resolution=resolution),
    )
    loader = _Loader()
    renderer.Page(
        document, url="https://x/", loader=loader, resolver=resolver
    ).display_list()
    assert loader.calls == ["https://x/" + name]

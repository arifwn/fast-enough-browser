"""Resources that arrive after the page was drawn (ADR 0046)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.renderer import (
    CellMeasurer,
    Page,
    RasterBackend,
    ResourcePending,
    SystemFontSource,
    TextBackend,
    encode_png,
)
from fastenough.renderer.display_list import DrawImage, DrawTiledImage
from fastenough.utils.progress import ProgressCancelled

_spec = importlib.util.spec_from_file_location(
    "_progressive_font_make", Path(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)

BASE = "http://test/"
RED = encode_png(40, 30, bytes((200, 0, 0, 255)) * 1200)


class Loader:
    """Answers from ``files``; the names in ``waiting`` have not arrived."""

    def __init__(self, files, waiting=()):
        self.files = {BASE + name: data for name, data in files.items()}
        self.waiting = {BASE + name for name in waiting}
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        if url in self.waiting:
            raise ResourcePending(url)
        if url not in self.files:
            raise OSError("404")
        return self.files[url]

    def arrive(self, *names):
        urls = [BASE + name for name in names]
        self.waiting.difference_update(urls)
        return urls


def make(html, loader, **options):
    return Page(dom.parse(html), url=BASE, loader=loader, viewport_width=400, **options)


def pixels(page):
    backend = RasterBackend(400, 300)
    page.paint(backend)
    return bytes(backend.rgba)


def text(page):
    return TextBackend(50).render(page).to_string()


DOCUMENT = (
    "<body style='margin:0'><p><img src=a.png alt=one> <img src=b.png width=40"
    " height=30> <img src=c.png width=100> <img src=d.png style='width:200px;"
    "height:auto' width=400 height=300> <img src=e.png style='border:5px solid'>"
    "<div style='display:flex'><img src=f.png></div>"
    "<ul style='list-style-image:url(g.png)'><li>item</li></ul>"
    '<div style="content:url(h.png)"></div>'
    "<div style='height:40px;background:url(i.png)'></div><p>end"
)
NAMES = [f"{c}.png" for c in "abcdefghi"]
FILES = dict.fromkeys(NAMES, RED)


def test_pending_images_end_as_if_they_had_been_there():
    loader = Loader(FILES, NAMES)
    page = make(DOCUMENT, loader)
    before = pixels(page)
    assert page.image_errors == {}
    assert page.resources_arrived(loader.arrive(*NAMES))
    assert page.image_errors == {}
    whole = make(DOCUMENT, Loader(FILES))
    assert pixels(page) == pixels(whole) != before
    assert page.content_size() == whole.content_size()


def test_a_pending_image_is_asked_for_once():
    loader = Loader(FILES, NAMES)
    page = make(DOCUMENT, loader)
    pixels(page)
    page.layout(width=300)
    assert sorted(loader.asked) == sorted(BASE + name for name in NAMES)


def test_pending_boxes_take_what_is_known():
    loader = Loader(FILES, NAMES)
    page = make(DOCUMENT, loader)
    sizes = {}
    stack = [page.layout()]
    while stack:
        box = stack.pop()
        element = getattr(box, "element", None)
        get = getattr(element, "get_attribute", None)
        source = get("src") if get else None
        if source:
            sizes[source] = (box.content_box.width, box.content_box.height)
        stack.extend(getattr(box, "children", ()))
    assert sizes["a.png"] == (0, 0)
    assert sizes["b.png"] == (40, 30)
    assert sizes["c.png"] == (100, 0)
    assert sizes["d.png"] == (200, 150)
    assert sizes["e.png"] == (0, 0)


@pytest.mark.parametrize(
    "attributes",
    [
        "width=40 height=30",
        "width=80 height=60 style='height:auto;max-width:100%'",
        "style='width:40px;height:10px'",
    ],
)
def test_a_known_size_changes_no_layout(attributes):
    loader = Loader(FILES, ["a.png"])
    page = make(f"<img src=a.png {attributes}><p>x", loader)
    layout = page.layout()
    assert not any(isinstance(c, DrawImage) for c in page.display_list())
    assert page.resources_arrived(loader.arrive("a.png"))
    assert page.layout() is layout
    assert any(isinstance(c, DrawImage) for c in page.display_list())
    whole = make(f"<img src=a.png {attributes}><p>x", Loader(FILES))
    assert pixels(page) == pixels(whole)


@pytest.mark.parametrize(
    "html",
    [
        "<img src=a.png>",
        "<img src=a.png width=80 height=80 style='height:auto'>",
        "<img src=a.png width=50%>",
        "<div style='display:grid'><img src=a.png width=4 height=3></div>",
    ],
)
def test_an_unknown_size_is_laid_out_again(html):
    loader = Loader(FILES, ["a.png"])
    page = make(html, loader)
    layout = page.layout()
    assert page.resources_arrived(loader.arrive("a.png"))
    assert page.layout() is not layout
    assert pixels(page) == pixels(make(html, Loader(FILES)))


def test_a_background_needs_no_layout():
    loader = Loader(FILES, ["a.png"])
    page = make("<div style='height:30px;background:url(a.png)'>", loader)
    layout = page.layout()
    assert not any(isinstance(c, DrawTiledImage) for c in page.display_list())
    assert page.resources_arrived(loader.arrive("a.png"))
    assert page.layout() is layout
    assert any(isinstance(c, DrawTiledImage) for c in page.display_list())


def test_an_image_that_fails_after_it_was_pending():
    loader = Loader({}, ["a.png"])
    html = "<img src=a.png alt='no such picture'>"
    page = make(html, loader)
    pixels(page)
    assert page.image_errors == {}
    assert page.resources_arrived(loader.arrive("a.png"))
    assert pixels(page) == pixels(make(html, Loader({})))
    assert list(page.image_errors) == [BASE + "a.png"]


def test_text_mode_shows_the_alt_until_the_image_is_there():
    html = "<p>x <img src=a.png alt=picture> y"
    loader = Loader(FILES, ["a.png"])
    page = make(html, loader, measurer=CellMeasurer())
    assert "picture" in text(page)
    assert page.resources_arrived(loader.arrive("a.png"))
    assert text(page) == text(make(html, Loader(FILES), measurer=CellMeasurer()))


def test_an_animation_starts_when_it_arrives():
    data = (Path(__file__).parent / "data" / "gif" / "anim.gif").read_bytes()
    loader = Loader({"a.gif": data}, ["a.gif"])
    page = make("<img src=a.gif>", loader)
    pixels(page)
    assert not len(page.animations)
    page.resources_arrived(loader.arrive("a.gif"))
    pixels(page)
    assert len(page.animations) == 1


def test_style_sheets_that_arrive_later():
    html = (
        "<link rel=stylesheet href=a.css><link rel=stylesheet href=p.css"
        " media=print><style>@import 'i.css';</style><p>x"
    )
    files = {
        "a.css": "@import 'b.css'; p { margin-left: 20px }",
        "b.css": "p { height: 50px }",
        "i.css": "p { width: 60px }",
        "p.css": "p { color: red }",
    }
    loader = Loader(files, files)
    page = make(html, loader)
    assert page.pending_sheets() == [BASE + n for n in ("a.css", "p.css", "i.css")]
    assert page.pending_sheets(matching=True) == [BASE + "a.css", BASE + "i.css"]
    assert page.resources_arrived(loader.arrive("a.css", "i.css"))
    # What an arrived sheet imports is pending in turn.
    assert page.pending_sheets(matching=True) == [BASE + "b.css"]
    assert page.resources_arrived(loader.arrive("b.css"))
    assert page.pending_sheets(matching=True) == []
    layout = page.layout()
    # The print sheet changes nothing on the screen.
    assert not page.resources_arrived(loader.arrive("p.css"))
    assert page.layout() is layout
    assert page.pending_sheets() == []
    assert page.content_size() == make(html, Loader(files)).content_size()


def test_an_unknown_url_changes_nothing():
    page = make("<p>x", Loader({}))
    layout = page.layout()
    assert not page.resources_arrived([BASE + "a.png"])
    assert page.layout() is layout


def test_a_web_font_is_swapped_in(tmp_path):
    data = _make.make_sample_font()
    html = (
        "<style>@font-face{font-family:W;src:url(w.ttf),url(other.ttf)}"
        "p{font:40px W}</style><p>ABAB"
    )
    (tmp_path / "system.ttf").write_bytes(data)
    fonts = SystemFontSource([tmp_path])
    loader = Loader({"w.ttf": data}, ["w.ttf"])
    page = make(html, loader, fonts=fonts)
    pixels(page)
    # Waiting for the first ``src`` does not move on to the second.
    assert loader.asked == [BASE + "w.ttf"]
    assert page.font_errors == {}
    assert page.resources_arrived(loader.arrive("w.ttf"))
    assert pixels(page) == pixels(make(html, Loader({"w.ttf": data}), fonts=fonts))
    assert page.font_errors == {}


@pytest.mark.parametrize("stop_at", [1, 2, 3])
def test_cancel_while_arrived_images_are_decoded(stop_at):
    loader = Loader(FILES, NAMES)
    seen = []
    armed = []

    def progress(event):
        if armed:
            seen.append(event)
            if len(seen) == stop_at:
                armed.clear()
                raise ProgressCancelled

    page = make(DOCUMENT, loader, progress=progress)
    pixels(page)
    armed.append(True)
    urls = loader.arrive(*NAMES)
    with pytest.raises(ProgressCancelled):
        page.resources_arrived(urls)
    page.resources_arrived(urls)
    assert pixels(page) == pixels(make(DOCUMENT, Loader(FILES)))


def test_an_arrival_drops_the_text_to_select():
    # The text map belongs to one hit index; an arrival that lays the page out
    # again must not keep the old one (or its layout) alive.
    loader = Loader({"a.png": RED}, waiting=["a.png"])
    page = make('<p>before <img src="a.png" alt="A"> after</p>', loader)
    before = page.text_map()
    assert page.resources_arrived(loader.arrive("a.png"))
    after = page.text_map()
    assert after is not before
    assert len(page._text_maps) == 1

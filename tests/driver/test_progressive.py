"""A page shown before what it names has arrived (ADR 0046)."""

import importlib.util
import selectors
import sys
import threading
import time
from pathlib import Path

import pytest

from fastenough.driver import InProcessPages, Navigator
from fastenough.net import Session
from fastenough.renderer import SystemFontSource, encode_png
from fastenough.sandbox import SandboxPages

_spec = importlib.util.spec_from_file_location(
    "_driver_font_make",
    Path(__file__).parents[1] / "renderer" / "data" / "ttf" / "make.py",
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)

HTML = [("Content-Type", "text/html; charset=utf-8")]
RED = encode_png(40, 30, bytes((200, 0, 0, 255)) * 1200)


class Held:
    """A resource the server sends only after :meth:`send`."""

    def __init__(self, server, path, body, content_type, status=200):
        self.released = threading.Event()

        def route(handler):
            self.released.wait(20)
            handler.send_response_only(status)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        server.routes[path] = route

    def send(self):
        self.released.set()


@pytest.fixture
def held(server):
    made = []

    def make(path, body, content_type, status=200):
        made.append(Held(server, path, body, content_type, status))
        return made[-1]

    yield make
    for resource in made:
        resource.send()


def collect(navigator, events, until, timeout=10.0):
    """Drive the navigator until an event of ``until``; all the events."""
    seen = list(events)
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(navigator, selectors.EVENT_READ)
        while not any(e["type"] == until for e in seen):
            assert time.monotonic() < deadline, seen
            wait = navigator.timeout()
            selector.select(0.1 if wait is None else min(wait, 0.1))
            seen += navigator.handle()
    return seen


def quiet(navigator, seconds=0.5):
    """What happens in a while in which nothing should."""
    seen = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(0.02)
        seen += navigator.handle()
    return [e["type"] for e in seen if e["type"] != "progress"]


def kinds(events):
    return [e["type"] for e in events if e["type"] != "progress"]


def red(page):
    """How many pixels of the view are the red of the image."""
    rgba = page.frame_pixels(400, 300)["rgba"]
    return sum(rgba[i : i + 3] == b"\xc8\x00\x00" for i in range(0, len(rgba), 4))


def text_of(page, rows=20):
    frame = page.frame_cells(40, rows)
    return "\n".join("".join(cell[0] for cell in row) for row in frame["rows"])


@pytest.fixture(
    params=[
        "in-process",
        pytest.param(
            "sandbox",
            marks=[
                pytest.mark.slow,
                pytest.mark.skipif(
                    sys.platform != "linux", reason="no sandbox on this system"
                ),
            ],
        ),
    ]
)
def navigator(request, tmp_path):
    sandbox = request.param == "sandbox"
    pages = SandboxPages() if sandbox else InProcessPages()
    navigator = Navigator(Session(), pages, progressive=True)
    try:
        yield navigator
    finally:
        navigator.close()
        if sandbox:
            pages.close()


def test_an_image_arrives_after_the_page(server, held, navigator):
    server.reply(
        "/a",
        b"<title>A</title><body style=margin:0><p>text<img src=i.png>",
        headers=HTML,
    )
    image = held("/i.png", RED, "image/png")
    events = collect(navigator, navigator.load(server.url + "/a"), "page")
    assert navigator.page.info()["title"] == "A"
    assert red(navigator.page) == 0
    assert navigator.loading
    assert not navigator.navigating
    assert "loaded" not in kinds(events) + quiet(navigator, 0.3)
    image.send()
    events = collect(navigator, [], "loaded")
    assert kinds(events) == ["changed", "loaded"]
    assert not navigator.loading
    assert red(navigator.page) == 1200
    assert [r[1] for r in server.requests].count("/i.png") == 1


def test_blocking_style_sheets_and_their_imports(server, held, navigator):
    server.reply(
        "/a",
        b"<link rel=stylesheet href=s.css><link rel=stylesheet href=p.css"
        b" media=print><style>@import 'j.css';</style><p>seen<p class=x>hidden",
        headers=HTML,
    )
    sheet = held("/s.css", b"@import 'i.css';", "text/css")
    imported = held("/i.css", b".x { display: none }", "text/css")
    inline = held("/j.css", b"p::before { content: '>' }", "text/css")
    printed = held("/p.css", b"p { display: none }", "text/css")
    events = navigator.load(server.url + "/a")
    assert kinds(events) + quiet(navigator) == []
    sheet.send()
    inline.send()
    assert "page" not in quiet(navigator)
    imported.send()
    collect(navigator, [], "page")
    # The print sheet is still on its way, and the page does not wait for it.
    assert navigator.loading
    assert text_of(navigator.page).strip().split("\n") == [">seen"]
    printed.send()
    collect(navigator, [], "loaded")
    assert text_of(navigator.page).strip().split("\n") == [">seen"]


def test_what_a_style_sheet_names_never_blocks(server, held, tmp_path):
    data = _make.make_sample_font()
    (tmp_path / "system.ttf").write_bytes(data)
    server.reply(
        "/a",
        b"<style>@font-face{font-family:W;src:url(w.ttf)}p{font:40px W}"
        b"div{height:30px;width:40px;background:url(bg.png)}</style><p>AB<div>",
        headers=HTML,
    )
    font = held("/w.ttf", data, "font/ttf")
    background = held("/bg.png", RED, "image/png")
    pages = InProcessPages(fonts=SystemFontSource([tmp_path]))
    navigator = Navigator(Session(), pages, progressive=True)
    try:
        collect(navigator, navigator.load(server.url + "/a"), "page")
        started = time.monotonic()
        before = navigator.page.frame_pixels(400, 300)["rgba"]
        assert time.monotonic() - started < 5
        assert red(navigator.page) == 0
        # The render named them, so the page has not all arrived.
        quiet(navigator, 0.1)
        assert navigator.loading
        background.send()
        collect(navigator, [], "changed")
        assert red(navigator.page) == 1200
        font.send()
        collect(navigator, [], "changed")
        assert navigator.page.frame_pixels(400, 300)["rgba"] != before
    finally:
        navigator.close()


def test_stop_keeps_what_is_shown(server, navigator):
    server.reply("/a", b"<p>text<img src=never.png alt=gone>", headers=HTML)
    server.raw("/never.png", b"", hang=True)
    collect(navigator, navigator.load(server.url + "/a"), "page")
    assert "text" in text_of(navigator.page)
    assert navigator.loading
    events = navigator.stop()
    assert kinds(events) == ["changed", "stopped"]
    assert not navigator.loading
    # As an image that failed.
    assert "gone" in text_of(navigator.page)
    assert quiet(navigator, 0.3) == []


def test_stop_while_a_style_sheet_blocks(server, navigator):
    server.reply("/a", b"<link rel=stylesheet href=never.css>text", headers=HTML)
    server.raw("/never.css", b"", hang=True)
    events = navigator.load(server.url + "/a")
    assert kinds(events) + quiet(navigator, 0.3) == []
    assert kinds(navigator.stop()) == ["page", "stopped"]
    assert not navigator.loading
    assert text_of(navigator.page).strip() == "text"


def test_leaving_a_page_whose_image_never_ends(server, navigator):
    images = "".join(f"<img src=never{i}.png>" for i in range(10))
    server.reply("/a", images.encode(), headers=HTML)
    for i in range(10):
        server.raw(f"/never{i}.png", b"", hang=True)
    server.reply("/b", b"<link rel=stylesheet href=s.css><p>second", headers=HTML)
    server.reply(
        "/s.css", b"p::after{content:'!'}", headers=[("Content-Type", "text/css")]
    )
    collect(navigator, navigator.load(server.url + "/a"), "page")
    started = time.monotonic()
    collect(navigator, navigator.load(server.url + "/b"), "loaded")
    assert time.monotonic() - started < 5
    assert "second!" in text_of(navigator.page)


def test_history_and_reload_keep_the_scroll_position(server, held, navigator):
    body = b"<body style=margin:0><img src=i.png><p>" + b"line<br>" * 100
    server.reply("/a", body.replace(b"i.png", b"tall.png"), headers=HTML)
    server.reply("/b", b"<p>second", headers=HTML)
    tall = encode_png(10, 2000, bytes((0, 0, 0, 255)) * 20000)
    image = held("/tall.png", tall, "image/png")
    collect(navigator, navigator.load(server.url + "/a"), "page")
    image.send()
    collect(navigator, [], "loaded")
    navigator.page.frame_pixels(400, 300)
    navigator.page.scroll_to(0, 2500)
    collect(navigator, navigator.load(server.url + "/b"), "loaded")
    image.released.clear()
    collect(navigator, navigator.back(), "page")
    # The page is short until the image is there.
    assert navigator.page.frame_pixels(400, 300)["scroll_y"] < 2500
    assert navigator.page.scroll_position()["scroll_y"] == 2500
    image.send()
    collect(navigator, [], "loaded")
    assert navigator.page.frame_pixels(400, 300)["scroll_y"] == 2500
    image.released.clear()
    collect(navigator, navigator.reload(), "page")
    navigator.page.frame_pixels(400, 300)
    navigator.page.scroll_by(0, 16)
    moved = navigator.page.scroll_position()["scroll_y"]
    image.send()
    collect(navigator, [], "loaded")
    # Scrolled since: the position is the user's now.
    assert navigator.page.frame_pixels(400, 300)["scroll_y"] == moved


def test_a_refresh_counts_from_when_all_has_arrived(server, held, navigator):
    server.reply(
        "/a",
        b"<meta http-equiv=refresh content='0;url=/b'><img src=i.png>",
        headers=HTML,
    )
    server.reply("/b", b"<title>B</title>", headers=HTML)
    image = held("/i.png", RED, "image/png")
    collect(navigator, navigator.load(server.url + "/a"), "page")
    assert "page" not in quiet(navigator)
    image.send()
    events = collect(navigator, [], "page")
    assert "loaded" in kinds(events)
    assert navigator.page.info()["title"] == "B"


def test_a_sheet_that_arrives_while_the_page_asks_for_it(server, held):
    server.reply(
        "/a", b"<link rel=stylesheet href=s.css><p>seen<p class=x>not", headers=HTML
    )
    sheet = held("/s.css", b".x { display: none }", "text/css")

    class Late(InProcessPages):
        def __call__(self, *args):
            page = super().__call__(*args)
            ask = page.blocking_resources

            def blocking_resources():
                found = ask()
                sheet.send()
                for future in list(navigator._load.resources.values()):
                    future.result()
                return found

            page.blocking_resources = blocking_resources
            return page

    navigator = Navigator(Session(), Late(), progressive=True)
    try:
        collect(navigator, navigator.load(server.url + "/a"), "page")
        assert text_of(navigator.page).strip() == "seen"
    finally:
        navigator.close()


def test_what_is_named_after_loaded_is_loading_again(server, held, navigator):
    server.reply(
        "/a",
        b"<style>div{height:30px;width:40px;background:url(bg.png)}</style><div>",
        headers=HTML,
    )
    background = held("/bg.png", RED, "image/png")
    collect(navigator, navigator.load(server.url + "/a"), "loaded")
    assert not navigator.loading
    # As the window, which draws after the events of the load.
    navigator.page.frame_pixels(400, 300)
    quiet(navigator, 0.3)
    assert navigator.loading
    background.send()
    events = collect(navigator, [], "loaded")
    assert kinds(events) == ["changed", "loaded"]
    assert not navigator.loading

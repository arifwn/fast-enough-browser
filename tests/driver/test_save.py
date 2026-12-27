"""Saving the page shown (ADR 0049)."""

import json
import os
import selectors
import threading
import time

import pytest

from fastenough.driver import Downloads, InProcessPages, Navigator
from fastenough.driver.downloads import clean_filename
from fastenough.driver.save import SaveError, page_filename, save_html
from fastenough.net import Session

HTML = [("Content-Type", "text/html; charset=utf-8")]


def pump(source, events, kind, timeout=20.0):
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(source, selectors.EVENT_READ)
        while True:
            for event in events:
                if event["type"] == kind:
                    return event
            assert time.monotonic() < deadline, events
            wait = source.timeout()
            selector.select(0.5 if wait is None else min(wait, 0.5))
            events = source.handle()


def visit(navigator, target):
    return pump(navigator, navigator.load(target), "page")


def finished(downloads, number, kind="done"):
    event = pump(downloads, downloads.handle(), f"download_{kind}")
    assert event["id"] == number
    return event


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "dl"


@pytest.fixture
def session():
    return Session()


@pytest.fixture
def downloads(session, folder):
    manager = Downloads(session, folder)
    yield manager
    manager.close()


@pytest.fixture
def navigator(session, downloads):
    navigator = Navigator(session, InProcessPages(), manager=downloads)
    yield navigator
    navigator.close()


@pytest.mark.parametrize(
    ("url", "content_type", "title", "name"),
    [
        (
            "http://h/x",
            "text/html",
            "Smörgås / TCP:IP? a*b",
            "Smörgås _ TCP_IP_ a_b.html",
        ),
        ("http://h/x", None, ' "q" <x>|y. ', "_q_ _x__y..html"),
        ("http://h/p/notitle.php?a=1", "text/html", "", "notitle.html"),
        ("http://127.0.0.1:8766/", "text/html", "  \t ", "127.0.0.1.html"),
        ("http://h/x", "text/html", "..  .hid", "_. .hid.html"),
        ("http://h/img.php", "image/png", "img.php", "img.php"),
        ("http://h/logo", "image/png", "logo", "logo.png"),
        ("http://h/t.log", "text/plain", "", "t.log"),
        ("http://h/x", "text/html", "CON", "_CON.html"),
        ("data:text/html,a", "text/html", "", "saved.html"),
    ],
)
def test_page_filename(url, content_type, title, name):
    assert page_filename(url, content_type, title) == name


def test_names_are_plain_and_bounded():
    name = page_filename("http://h/", "text/html", "é" * 1000)
    assert len(name.encode()) <= 200
    assert name.endswith("é.html")
    for hostile in ("../../etc/passwd", "a\0b\nc", ".bashrc", "nul.txt", "x" * 999):
        for cleaned in (clean_filename(hostile), clean_filename("t", "." + hostile)):
            assert os.path.basename(cleaned) == cleaned
            assert cleaned not in ("", ".", "..")
            assert not cleaned.startswith(".")
            assert cleaned.isprintable()
            assert len(cleaned.encode()) <= 200


def test_the_bytes_as_they_came_without_asking_again(
    server, navigator, downloads, folder
):
    body = b"<title>A page</title>\r\n<p>caf\xe9 &amp; <B>bold"
    server.reply("/", body, headers=[("Content-Type", "text/html; charset=latin-1")])
    visit(navigator, server.url + "/")
    asked = len(server.requests)
    number = save_html(downloads, navigator.page_source())
    event = finished(downloads, number)
    assert event["page"]
    assert event["path"] == str(folder / "A page.html")
    assert (folder / "A page.html").read_bytes() == body
    assert len(server.requests) == asked
    assert not list(folder.glob("*.part"))
    number = save_html(downloads, navigator.page_source())
    assert finished(downloads, number)["name"] == "A page (1).html"
    assert downloads.list()[0]["state"] == "done"


def test_a_post_result_is_saved(server, navigator, downloads, folder):
    server.reply("/form", b"<title>Posted</title>ok", headers=HTML)
    request = {
        "method": "POST",
        "url": server.url + "/form",
        "body": b"a=1",
        "content_type": "application/x-www-form-urlencoded",
        "referrer": None,
        "target": None,
    }
    visit(navigator, request)
    asked = len(server.requests)
    finished(downloads, save_html(downloads, navigator.page_source()))
    assert (folder / "Posted.html").read_bytes() == b"<title>Posted</title>ok"
    assert len(server.requests) == asked


def test_a_file_page_is_copied(navigator, downloads, folder, tmp_path):
    page = tmp_path / "local.html"
    page.write_bytes(b"<p>mine")
    visit(navigator, page.as_uri())
    finished(downloads, save_html(downloads, navigator.page_source()))
    assert (folder / "local.html").read_bytes() == b"<p>mine"


def test_what_was_not_fetched_cannot_be_saved(server, navigator):
    with pytest.raises(SaveError):
        navigator.page_source()
    visit(navigator, "about:blank")
    with pytest.raises(SaveError):
        navigator.page_source()
    visit(navigator, "http://localhost:1/")  # an error page
    with pytest.raises(SaveError):
        navigator.page_source()
    server.reply("/gone", b"<p>ours", status=404, headers=HTML)
    visit(navigator, server.url + "/gone")
    assert navigator.page_source().body == b"<p>ours"


def test_a_page_over_the_fetch_limit_is_not_shown(server):
    server.reply("/big", b"x" * 2000, headers=HTML)
    navigator = Navigator(Session(max_body=1000), InProcessPages())
    try:
        event = visit(navigator, server.url + "/big")
        assert event["status"] == 0
        with pytest.raises(SaveError):
            navigator.page_source()
    finally:
        navigator.close()


def test_a_save_is_never_requested_paused_or_retried(session, tmp_path):
    state = tmp_path / "state.json"
    folder = tmp_path / "dl"
    started, go = threading.Event(), threading.Event()

    def write(target):
        target.write(b"part")
        started.set()
        assert go.wait(10)
        target.check()

    downloads = Downloads(session, folder, state=state)
    number = downloads.save("http://localhost:1/x", "x.html", write)
    assert started.wait(10)
    assert not downloads.pause(number)
    assert downloads.active == 1
    listed = json.loads(state.read_text())["downloads"][0]
    assert (listed["method"], listed["state"]) == ("SAVE", "in_progress")
    saved = state.read_text()
    downloads.cancel(number)
    go.set()
    downloads.close()
    assert list(folder.iterdir()) == []

    # As if the browser had died while it ran.
    state.write_text(saved)
    again = Downloads(session, folder, state=state)
    try:
        entry = again.list()[0]
        assert (entry["state"], entry["page"]) == ("failed", True)
        assert not entry["resumable"]
        assert not again.retry(entry["id"])
        assert not again.resume(entry["id"])
    finally:
        again.close()


def test_a_failed_save_leaves_nothing(session, downloads, folder):
    def write(target):
        target.write(b"doc")
        target.add("a.css", b"p{}")
        raise OSError("disk full")

    number = downloads.save("http://h/", "x.html", write, folder=True)
    event = finished(downloads, number, "failed")
    assert event["error"] == "disk full"
    assert list(folder.iterdir()) == []


def test_the_folder_is_new_and_never_followed(downloads, folder, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    folder.mkdir()
    (folder / "x_files").symlink_to(elsewhere)
    (folder / "x (1).html").write_bytes(b"old")

    def write(target):
        target.write(b"doc")
        target.add("a.css", b"p{}")
        for name in ("../a", "a/b", "..", ""):
            with pytest.raises(ValueError, match="not a file name"):
                target.add(name, b"")

    event = finished(downloads, downloads.save("u", "x.html", write, folder=True))
    assert event["name"] == "x (2).html"
    assert (folder / "x (2)_files" / "a.css").read_bytes() == b"p{}"
    assert list(elsewhere.iterdir()) == []
    assert (folder / "x (1).html").read_bytes() == b"old"

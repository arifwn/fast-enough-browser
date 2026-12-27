"""Saving the page shown (ADR 0049)."""

import json
import os
import selectors
import threading
import time

import pytest

from fastenough.driver import Downloads, InProcessPages, Navigator
from fastenough.driver.downloads import clean_filename
from fastenough.driver.save import (
    SaveError,
    page_filename,
    save_complete,
    save_html,
)
from fastenough.net import Session
from fastenough.renderer import encode_png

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


def png(color=b"\xff\0\0"):
    return encode_png(1, 1, color + b"\xff")


def complete(navigator, downloads, **kwargs):
    """Save the shown page with its files and wait; the event."""
    page = navigator.page.describe_for_saving()
    number = save_complete(downloads, navigator.page_source(), page, **kwargs)
    return finished(downloads, number)


def reply(server, path, body, kind):
    server.reply(path, body, headers=[("Content-Type", kind)])


def site(server):
    reply(
        server,
        "/main.css",
        b'@import "imp.css?v=2";\n'
        b"@namespace url(http://www.w3.org/1999/xhtml);\n"
        b"@font-face { font-family: F; src: url(f.ttf) }\n"
        b'p { background: url( "bg.png" ) } .no { x: url(unused.png) }\n'
        b'/* url(comment.png) */ q::after { content: "url(string.png)" }',
        "text/css",
    )
    reply(server, "/imp.css?v=2", b"h1 { color: red }", "text/css")
    reply(server, "/load.php?a=1&b=2", b"h2 { color: red }", "text/css")
    for name in (
        "a/pic.png",
        "b/pic.png",
        "bg.png",
        "two.png",
        "inline.png",
        "noext",
        "Case.png",
        "case.png",
    ):
        reply(server, "/" + name, png(), "image/png")
    reply(server, "/s.js", b"var x = '</p>'", "text/javascript")
    reply(
        server,
        "/index.html",
        (
            b'<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://x/s.dtd">'
            b"<html><head><meta charset=windows-1252><title>Caf\xe9 &amp; co</title>"
            b'<base href="/" target=_self><link rel=stylesheet href=main.css>'
            b'<link rel=stylesheet href="load.php?a=1&amp;b=2" integrity=x>'
            b"<link rel=icon href=fav.png><script src=s.js></script></head><body>"
            b'<p>x</p><a href="next?a=1&amp;b=2">n</a><a href="#top">t</a>'
            b'<img src="a/pic.png"><img src="b/pic.png"><img src=noext>'
            b"<img src=Case.png><img src=case.png><img src=missing.png>"
            b'<img src=a/pic.png srcset="two.png 2x, other.png 3x" sizes=10px>'
            b'<img srcset="two.png 2x">'
            b"<picture><source srcset=b/pic.png><img src=never.png></picture>"
            b'<div style="background:url(inline.png)">d</div>'
            b"<iframe src=frame.html></iframe><video poster=poster.png></video>"
            b"<pre>\n\nkeep</pre><template><img src=a/pic.png></template>"
            b'<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></body></html>'
        ),
        "text/html",
    )


def test_complete_copy(server, navigator, downloads, folder, tmp_path):
    site(server)
    visit(navigator, server.url + "/index.html")
    navigator.page.frame_pixels(400, 2000)  # load what the page paints
    event = complete(navigator, downloads)
    assert event["name"] == "Café & co.html"
    files = folder / "Café & co_files"
    assert sorted(p.name for p in files.iterdir()) == [
        "Case.png",
        "bg.png",
        "case(1).png",
        "imp.css",
        "inline.png",
        "load.php.css",
        "main.css",
        "noext.png",
        "pic(1).png",
        "pic.png",
        "s.js",
        "two.png",
    ]
    assert event["missing"] == 1  # missing.png
    html = (folder / "Café & co.html").read_text("utf-8")
    local = "./Caf%C3%A9%20%26%20co_files/"
    assert html.startswith(
        '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://x/s.dtd">\n'
        f"<!-- saved from url=({len(server.url) + 11:04}){server.url}/index.html -->"
    )
    assert 'charset=UTF-8"><title>Café &amp; co</title>' in html
    assert "windows-1252" not in html
    assert '<base target="_self">' in html
    assert f'href="{local}main.css"' in html
    assert f'href="{local}load.php.css">' in html  # no ``integrity``
    assert f'href="{server.url}/fav.png"' in html
    assert f'href="{server.url}/next?a=1&amp;b=2"' in html
    assert f'src="{local}s.js"' in html
    assert f'<img src="{local}pic.png"><img src="{local}pic%281%29.png">' in html
    assert f'src="{server.url}/missing.png"' in html
    assert f'<img src="{local}pic.png">' in html
    assert f'<img srcset="{local}two.png 2x" src="{local}two.png">' in html
    assert f'<picture><img src="{local}pic%281%29.png"></picture>' in html
    assert f"url(&quot;{local}inline.png&quot;)" in html
    assert f'<iframe src="{server.url}/frame.html">' in html
    assert f'poster="{server.url}/poster.png"' in html
    assert "<pre>\n\nkeep</pre>" in html
    assert f'<template><img src="{local}pic.png"></template>' in html
    assert "data:image/gif;base64," in html
    css = (files / "main.css").read_text()
    assert css.startswith('@charset "UTF-8";@import "imp.css";')
    assert "@namespace url(http://www.w3.org/1999/xhtml)" in css
    assert f'src: url("{server.url}/f.ttf")' in css
    assert 'url( "bg.png" )' in css
    assert f'url("{server.url}/unused.png")' in css
    assert "/* url(comment.png) */" in css
    assert 'content: "url(string.png)"' in css
    # Nothing was asked for twice, and no frame or font at all.
    asked = paths(server)
    assert not {"/frame.html", "/f.ttf"} & set(asked)

    # The copy shows without the server.
    copy = Navigator(Session(), InProcessPages())
    try:
        visit(copy, (folder / "Café & co.html").as_uri())
        page = copy.page
        page.frame_pixels(400, 2000)
        assert not page.blocking_resources()
    finally:
        copy.close()


def paths(server):
    return [request[1] for request in server.requests]


@pytest.mark.parametrize(
    "path",
    [
        "/../../../../etc/passwd",
        "/%2e%2e%2f%2e%2e%2fevil.png",
        "/.bashrc",
        "/CON.png",
        "/a%00b.png",
        "/" + "l" * 400 + ".png",
        "/a:b|c?d.png",
        "/..",
        "/x%5C..%5Cy",
    ],
)
def test_hostile_names_stay_in_the_folder(server, navigator, downloads, folder, path):
    reply(server, path, png(), "image/png")
    reply(server, "/i", f'<title>../..</title><img src="{path}">'.encode(), "text/html")
    visit(navigator, server.url + "/i")
    event = complete(navigator, downloads)
    assert event["name"] == "_._...html"
    files = list((folder / "_._.._files").iterdir())
    assert {p.name for p in folder.iterdir()} == {"_._...html", "_._.._files"}
    for found in files:
        assert found.is_file()
        assert not found.is_symlink()
        assert not found.name.startswith(".")
        assert found.name.isprintable()
        assert not set(found.name) & set('/\\\\:*?"<>|')
        assert found.name.partition(".")[0].lower() != "con"
        assert len(found.name.encode()) <= 110


def test_a_web_page_cannot_copy_a_local_file(
    server, navigator, downloads, folder, tmp_path
):
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"SECRET")
    reply(
        server,
        "/i",
        (
            f'<title>t</title><img src="{secret.as_uri()}">'
            f'<link rel=stylesheet href="{secret.as_uri()}">'
            f'<script src="{secret.as_uri()}"></script>'
        ).encode(),
        "text/html",
    )
    visit(navigator, server.url + "/i")
    event = complete(navigator, downloads)
    assert event["missing"] == 2
    assert list((folder / "t_files").iterdir()) == []
    assert b"SECRET" not in (folder / "t.html").read_bytes()


def test_a_taken_over_engine_cannot_either(
    server, navigator, downloads, folder, tmp_path
):
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"SECRET")
    reply(server, "/i", b"<title>t</title>", "text/html")
    visit(navigator, server.url + "/i")
    urls = [secret.as_uri(), "FILE://" + str(secret), "data:,SECRET", "ftp://h/x"]
    page = {
        "files": [{"text": "[]", "refs": [(1, n, False, "") for n in range(4)]}],
        "resources": [{"url": u, "kind": "file", "file": None} for u in urls],
    }
    number = save_complete(downloads, navigator.page_source(), page)
    assert finished(downloads, number)["missing"] == 4
    assert list((folder / "t_files").iterdir()) == []


def test_a_local_page_copies_its_local_files(navigator, downloads, folder, tmp_path):
    (tmp_path / "p.png").write_bytes(png())
    page = tmp_path / "l.html"
    page.write_text("<title>l</title><img src=p.png>")
    visit(navigator, page.as_uri())
    assert complete(navigator, downloads)["missing"] == 0
    assert (folder / "l_files" / "p.png").read_bytes() == png()


def test_the_size_limit_leaves_links(server, navigator, downloads, folder):
    reply(server, "/a.png", png(), "image/png")
    reply(server, "/big.png", png() + b"x" * 1000, "image/png")
    reply(
        server, "/i", b"<title>t</title><img src=big.png><img src=a.png>", "text/html"
    )
    visit(navigator, server.url + "/i")
    event = complete(navigator, downloads, max_bytes=500)
    assert event["missing"] == 1
    assert [p.name for p in (folder / "t_files").iterdir()] == ["a.png"]
    assert f'src="{server.url}/big.png"' in (folder / "t.html").read_text()


def test_cancelling_a_complete_save_leaves_nothing(
    server, navigator, downloads, folder
):
    reply(server, "/a.png", png(), "image/png")
    server.drip("/slow.png", b"HTTP/1.1 200 OK\r\nContent-Length: 999999\r\n\r\n", b"y")
    reply(server, "/i", b"<title>t</title>", "text/html")
    visit(navigator, server.url + "/i")
    urls = [server.url + "/a.png", server.url + "/slow.png"]
    page = {
        "files": [{"text": "", "refs": []}],
        "resources": [{"url": u, "kind": "file", "file": None} for u in urls],
    }
    number = save_complete(downloads, navigator.page_source(), page)
    deadline = time.monotonic() + 10
    while not (folder / "t_files" / "a.png").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert downloads.cancel(number)
    downloads.close()
    assert list(folder.iterdir()) == []

"""``driver.Downloads`` and how the navigator hands files to it (ADR 0044)."""

import json
import os
import selectors
import socket
import stat
import threading
import time
import tracemalloc

import pytest

from fastenough.driver import Downloads, InProcessPages, Navigator
from fastenough.net import NetworkError, Session
from fastenough.net.schemes import file as file_scheme

HTML = [("Content-Type", "text/html; charset=utf-8")]
FILE = [("Content-Type", "application/octet-stream")]
PIECE = b"\x5a" * 65536


def pump(source, events, kind, timeout=20.0):
    """Drive ``source`` until an event of ``kind``, and return it."""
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


def wait(downloads, kind):
    return pump(downloads, downloads.handle(), f"download_{kind}")


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "dl"


@pytest.fixture
def session():
    return Session()


@pytest.fixture
def downloads(session, folder):
    manager = Downloads(session, folder)
    try:
        yield manager
    finally:
        manager.close()


@pytest.fixture
def navigator(session, downloads):
    navigator = Navigator(session, InProcessPages(), manager=downloads)
    try:
        yield navigator
    finally:
        navigator.close()


def stuck(server, path, sent=b"half", length=100):
    """Headers and a part of the body, then silence."""
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\n"
    server.raw(path, head + b"Content-Length: %d\r\n\r\n" % length + sent, hang=True)


def started(folder, name, size):
    part = folder / f"{name}.part"
    deadline = time.monotonic() + 10
    while not (part.exists() and part.stat().st_size >= size):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    return part


def ranged(server, path, data, *, cut):
    """The first answer stops after ``cut`` bytes; ranges are honoured."""
    seen = []

    def route(handler):
        header = handler.headers.get("Range")
        start = int(header.removeprefix("bytes=").rstrip("-")) if header else 0
        seen.append(header)
        handler.send_response_only(206 if start else 200)
        handler.send_header("ETag", '"v"')
        if start:
            handler.send_header(
                "Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}"
            )
        handler.send_header("Content-Length", str(len(data) - start))
        handler.end_headers()
        handler.wfile.write(data[start : cut if len(seen) == 1 else None])

    server.routes[path] = route
    return seen


@pytest.mark.slow
def test_a_large_download(server, folder):
    pieces = 100 * 16  # 100 MiB, over what fetch takes

    def route(handler):
        handler.send_response_only(200)
        handler.send_header("Content-Length", str(pieces * len(PIECE)))
        handler.end_headers()
        for number in range(pieces):
            handler.wfile.write(PIECE)
            if number % 400 == 0:
                time.sleep(0.3)  # long enough for progress to be seen

    server.routes["/big.bin"] = route
    manager = Downloads(Session(), folder)
    events = []
    tracemalloc.start()
    try:
        number = manager.start(server.url + "/big.bin")
        deadline = time.monotonic() + 60
        while not events or events[-1]["type"] != "download_done":
            assert time.monotonic() < deadline, events
            time.sleep(0.02)
            events += manager.handle()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
        manager.close()
    assert peak < 6 * 1024 * 1024
    assert events[0]["type"] == "download_started"
    progress = [e for e in events if e["type"] == "download_progress"]
    assert any(e["speed"] > 0 and e["received"] < e["total"] for e in progress)
    done = events[-1]
    assert done["id"] == number
    assert done["received"] == done["total"] == pieces * len(PIECE)
    path = folder / "big.bin"
    assert done["path"] == str(path)
    assert path.stat().st_size == pieces * len(PIECE)
    assert not path.stat().st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    assert os.listdir(folder) == ["big.bin"]


def test_cancel_deletes_the_partial_file(server, downloads, folder):
    stuck(server, "/a.zip")
    number = downloads.start(server.url + "/a.zip")
    started(folder, "a.zip", 0)
    assert downloads.list()[0]["state"] == "in_progress"
    assert downloads.cancel(number)
    assert wait(downloads, "cancelled")["state"] == "cancelled"
    assert os.listdir(folder) == []
    assert not downloads.cancel(number)


def test_retry_resumes_with_a_range(server, downloads, folder):
    data = bytes(range(256)) * 1000
    seen = ranged(server, "/a.bin", data, cut=100_000)
    number = downloads.start(server.url + "/a.bin")
    failed = wait(downloads, "failed")
    assert "closed before the end" in failed["error"]
    assert (folder / "a.bin.part").stat().st_size == 100_000
    assert downloads.retry(number)
    wait(downloads, "done")
    assert seen == [None, "bytes=100000-"]
    assert (folder / "a.bin").read_bytes() == data
    assert os.listdir(folder) == ["a.bin"]
    assert not downloads.retry(number)


def test_retry_starts_over_without_a_validator(server, downloads, folder):
    stuck(server, "/a.zip")
    number = downloads.start(server.url + "/a.zip")
    started(folder, "a.zip", 0)
    downloads.cancel(number)
    server.reply("/a.zip", b"whole")
    assert downloads.retry(number)
    wait(downloads, "done")
    assert (folder / "a.zip").read_bytes() == b"whole"


def test_remove_keeps_the_file(server, downloads, folder):
    server.reply("/a.bin", b"x", headers=FILE)
    number = downloads.start(server.url + "/a.bin")
    wait(downloads, "done")
    assert downloads.remove(number)
    assert downloads.list() == []
    assert (folder / "a.bin").read_bytes() == b"x"


def test_names_clash_without_overwriting(server, downloads, folder):
    folder.mkdir()
    (folder / "a.tar.gz").write_bytes(b"mine")
    (folder / "a (1).tar.gz.part").write_bytes(b"also mine")
    server.reply("/a.tar.gz", b"theirs")
    downloads.start(server.url + "/a.tar.gz")
    assert wait(downloads, "done")["name"] == "a (2).tar.gz"
    assert (folder / "a.tar.gz").read_bytes() == b"mine"
    assert (folder / "a (1).tar.gz.part").read_bytes() == b"also mine"


def test_a_file_that_appears_meanwhile_is_kept(server, downloads, folder):
    release = threading.Event()

    def route(handler):
        handler.send_response_only(200)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"a")
        handler.wfile.flush()
        release.wait(10)
        handler.wfile.write(b"b")

    server.routes["/n"] = route
    downloads.start(server.url + "/n")
    started(folder, "n", 0)
    (folder / "n").write_bytes(b"mine")
    release.set()
    assert wait(downloads, "done")["name"] == "n (1)"
    assert (folder / "n").read_bytes() == b"mine"
    assert (folder / "n (1)").read_bytes() == b"ab"


@pytest.mark.parametrize(
    ("disposition", "name"),
    [
        ('attachment; filename="../../up"', "up"),
        ('attachment; filename="/etc/passwd"', "passwd"),
        ("attachment; filename*=UTF-8''..%2f..%2f%e2%82%ac.txt", "\u20ac.txt"),
        ('attachment; filename=".bashrc"', "bashrc"),
        ("attachment; filename*=UTF-8''a%00%0ab%1b.sh", "ab.sh"),
    ],
)
def test_hostile_names(server, downloads, folder, disposition, name):
    server.reply("/x", b"1", headers=[("Content-Disposition", disposition)])
    downloads.start(server.url + "/x", filename="suggested")
    assert wait(downloads, "done")["path"] == str(folder / name)


def test_the_suggested_name_and_an_error_status(server, downloads, folder):
    server.reply("/x", b"1")
    downloads.start(server.url + "/x", filename="../../wanted.txt")
    assert wait(downloads, "done")["name"] == "wanted.txt"
    downloads.start(server.url + "/nothing")
    assert "404" in wait(downloads, "failed")["error"]
    assert os.listdir(folder) == ["wanted.txt"]


def test_only_a_few_run_at_once(server, session, folder):
    stuck(server, "/a")
    stuck(server, "/b")
    server.reply("/c", b"c")
    manager = Downloads(session, folder, max_active=2)
    try:
        first, _, third = (manager.start(f"{server.url}/{name}") for name in "abc")
        assert [d["state"] for d in manager.list()] == [
            "in_progress",
            "in_progress",
            "queued",
        ]
        assert manager.active == 3
        manager.cancel(first)
        assert wait(manager, "done")["id"] == third
    finally:
        manager.close()


def test_close_while_downloading(server, session, folder):
    before = threading.active_count()
    stuck(server, "/a")
    stuck(server, "/b")
    manager = Downloads(session, folder, max_active=1)
    manager.start(server.url + "/a")
    manager.start(server.url + "/b")
    started(folder, "a", 0)
    started_at = time.monotonic()
    manager.close()
    manager.close()
    assert time.monotonic() - started_at < 2
    assert os.listdir(folder) == []
    assert [d["state"] for d in manager.list()] == ["cancelled", "cancelled"]
    assert not [t for t in threading.enumerate() if t.name.startswith("download")]
    server.stop.set()
    deadline = time.monotonic() + 5
    while threading.active_count() > before and time.monotonic() < deadline:
        time.sleep(0.01)


def visit(navigator, target, kind="page", **options):
    return pump(navigator, navigator.load(target, **options), kind)


def test_the_tab_is_free_while_the_file_comes(server, navigator, downloads, folder):
    server.reply("/a", b"<title>A</title>", headers=HTML)
    server.reply("/b", b"<title>B</title>", headers=HTML)
    stuck(server, "/get")
    visit(navigator, server.url + "/a")
    event = visit(navigator, server.url + "/get", "download_started")
    assert (event["id"], event["name"]) == (1, "get")
    assert not navigator.loading
    visit(navigator, server.url + "/b")
    assert navigator.page.info()["title"] == "B"
    assert len(navigator.history()["entries"]) == 2
    assert downloads.list()[0]["state"] == "in_progress"
    # Asked once: the manager took over the navigator's response.
    assert [r[1] for r in server.requests].count("/get") == 1


def link(navigator, server, anchor):
    """The request of a click on ``anchor`` in a page at ``/a``."""
    server.reply("/a", f"<title>A</title>{anchor}".encode(), headers=HTML)
    visit(navigator, server.url + "/a")
    navigator.page.focus_next()
    return navigator.page.activate()["navigate"]


def test_a_download_link(server, navigator, downloads, folder):
    server.reply("/p.html", b"<title>P</title>", headers=HTML)
    request = link(navigator, server, "<a href=p.html download=page.txt>get</a>")
    assert request["download"] == "page.txt"
    visit(navigator, request, "download_started")
    assert wait(downloads, "done")["name"] == "page.txt"
    assert navigator.page.info()["title"] == "A"
    assert server.requests[-1][2]["Referer"] == server.url + "/a"


def test_a_download_link_to_a_data_url(server, navigator, downloads, folder):
    request = link(navigator, server, '<a href="data:text/html,x" download>get</a>')
    assert request["download"] == ""
    visit(navigator, request, "download_started")
    assert wait(downloads, "done")["name"] == "download"


@pytest.mark.parametrize("redirect", [False, True])
def test_another_origin_is_a_navigation(server, navigator, downloads, redirect):
    other = server.url.replace("localhost", "127.0.0.1") + "/p"
    server.reply("/p", b"<title>P</title>", headers=HTML)
    if redirect:
        server.reply("/r", status=302, headers=[("Location", other)])
        request = link(navigator, server, "<a href=r download>get</a>")
        assert request["download"] == ""
    else:
        request = link(navigator, server, f"<a href={other} download>get</a>")
        assert "download" not in request
    visit(navigator, request)
    assert navigator.page.info()["title"] == "P"
    assert downloads.list() == []


def test_downloads_the_user_did_not_ask_for_are_limited(server, navigator, downloads):
    server.reply("/f", b"1", headers=FILE)
    url = server.url + "/f"
    for _ in range(3):
        visit(navigator, url, "download_started", user=False)
    event = visit(navigator, url, "failed", user=False)
    assert "did not ask for" in event["message"]
    visit(navigator, url, "download_started")  # the user's own
    visit(navigator, url, "download_started", user=False)
    assert len(downloads.list()) == 5


def test_a_refresh_is_not_the_users(server, navigator, downloads):
    server.reply("/a", b"<meta http-equiv=refresh content='0; url=f'>x", headers=HTML)
    server.reply("/f", b"1", headers=FILE)
    for _ in range(3):
        visit(navigator, server.url + "/a")
        pump(navigator, navigator.handle(), "download_started")
    assert navigator._automatic == 1  # each load of /a was the user's


def test_download_events_are_plain_data(server, downloads):
    server.reply("/f", b"1")
    downloads.start(server.url + "/f")
    event = wait(downloads, "done")
    assert set(event) == {"type", *downloads.list()[0]}
    json.dumps(event)


def test_save_false_refuses(session, downloads):
    navigator = Navigator(session, InProcessPages(), save=False, manager=downloads)
    try:
        event = visit(navigator, "data:application/pdf,x", "failed")
        assert "application/pdf" in event["message"]
        assert downloads.list() == []
    finally:
        navigator.close()


def test_an_adopted_response_that_died_is_asked_again(server, session, downloads):
    head = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n"
    server.raw("/f", head)  # the connection is closed before the body
    stream = session.open(server.url + "/f")
    server.reply("/f", b"whole")
    downloads.start(server.url + "/f", stream=stream)
    assert wait(downloads, "done")["received"] == 5


def test_an_adopted_response_that_breaks_later_fails(server, session, downloads):
    ranged(server, "/f", b"x" * 1000, cut=400)
    stream = session.open(server.url + "/f")
    number = downloads.start(server.url + "/f", stream=stream)
    assert "closed before the end" in wait(downloads, "failed")["error"]
    assert downloads.retry(number)
    assert wait(downloads, "done")["received"] == 1000
    assert [r[2]["Range"] for r in server.requests] == [None, "bytes=400-"]


def test_a_handed_over_error_status_fails(server, navigator, downloads, folder):
    """A 404 sent as a file is the server's error page, not the file."""
    server.reply("/gone.bin", b"no such file", status=404, headers=FILE)
    visit(navigator, server.url + "/gone.bin", "download_started")
    assert "404" in wait(downloads, "failed")["error"]
    assert not folder.exists() or os.listdir(folder) == []


def test_a_local_file_over_the_body_limit_downloads(tmp_path, folder):
    path = tmp_path / "big.bin"
    path.write_bytes(PIECE * 4)
    session = Session(max_body=len(PIECE))
    downloads = Downloads(session, folder)
    navigator = Navigator(session, InProcessPages(), manager=downloads)
    try:
        pump(navigator, navigator.load(path.as_uri()), "download_started")
        wait(downloads, "done")
    finally:
        navigator.close()
        downloads.close()
    assert (folder / "big.bin").read_bytes() == PIECE * 4


def test_a_page_of_the_web_may_not_download_a_local_file(
    navigator, downloads, tmp_path
):
    (tmp_path / "secret.bin").write_bytes(b"s")
    request = {
        "method": "GET",
        "url": (tmp_path / "secret.bin").as_uri(),
        "body": None,
        "content_type": None,
        "referrer": "https://example.org/",
        "target": None,
        "download": "",
    }
    events = navigator.load(request)
    assert [event["type"] for event in events] == ["refused"]
    assert not downloads.handle()


def test_retrying_a_local_copy_resumes_it(downloads, folder, tmp_path, monkeypatch):
    path = tmp_path / "a.bin"
    path.write_bytes(PIECE * 3)
    chunks = file_scheme._chunks

    def broken(fd, name, context):
        yield next(chunks(fd, name, context))
        raise NetworkError("the disk went away")

    monkeypatch.setattr(file_scheme, "_chunks", broken)
    number = downloads.start(path.as_uri())
    wait(downloads, "failed")
    assert (folder / "a.bin.part").stat().st_size == len(PIECE)

    offsets = []

    def record(fd, name, context):
        offsets.append(os.lseek(fd, 0, os.SEEK_CUR))
        return chunks(fd, name, context)

    monkeypatch.setattr(file_scheme, "_chunks", record)
    downloads.retry(number)
    wait(downloads, "done")
    assert offsets == [len(PIECE)]
    assert (folder / "a.bin").read_bytes() == PIECE * 3


def held(server, path, data, *, at):
    """Ranges honoured; the first answer stops after ``at`` bytes and stays
    open. Returns the ``Range`` headers asked."""
    seen = []

    def route(handler):
        header = handler.headers.get("Range")
        start = int(header.removeprefix("bytes=").rstrip("-")) if header else 0
        seen.append(header)
        handler.send_response_only(206 if start else 200)
        handler.send_header("ETag", '"v"')
        if start:
            handler.send_header(
                "Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}"
            )
        handler.send_header("Content-Length", str(len(data) - start))
        handler.end_headers()
        if len(seen) == 1:
            handler.wfile.write(data[:at])
            handler.wfile.flush()
            server.stop.wait(30)
        else:
            handler.wfile.write(data[start:])

    server.routes[path] = route
    return seen


def test_pause_and_resume(server, downloads, folder):
    data = bytes(range(256)) * 40_000
    seen = held(server, "/a.bin", data, at=3_000_000)
    number = downloads.start(server.url + "/a.bin")
    started(folder, "a.bin", 2_000_000)
    assert downloads.pause(number)
    assert not downloads.pause(number)
    paused = wait(downloads, "paused")
    assert paused["resumable"]
    assert downloads.active == 0
    # At once: the old attempt may still be writing.
    assert downloads.resume(number)
    assert not downloads.resume(number)
    done = wait(downloads, "done")
    assert (folder / "a.bin").read_bytes() == data
    assert os.listdir(folder) == ["a.bin"]
    assert done["received"] == len(data)
    assert seen[0] is None
    assert int(seen[1].removeprefix("bytes=").rstrip("-")) >= 2_000_000


def test_a_paused_download_can_be_cancelled_or_removed(server, downloads, folder):
    held(server, "/a.bin", b"x" * 100, at=50)
    number = downloads.start(server.url + "/a.bin")
    started(folder, "a.bin", 0)
    downloads.pause(number)
    assert not downloads.retry(number)
    assert downloads.cancel(number)
    assert os.listdir(folder) == []
    held(server, "/b.bin", b"x" * 100, at=50)
    number = downloads.start(server.url + "/b.bin")
    started(folder, "b.bin", 0)
    downloads.pause(number)
    assert downloads.remove(number)
    assert os.listdir(folder) == []


def test_pause_while_queued(server, session, folder):
    stuck(server, "/a")
    server.reply("/b", b"b")
    manager = Downloads(session, folder, max_active=1)
    try:
        manager.start(server.url + "/a")
        second = manager.start(server.url + "/b")
        assert manager.pause(second)
        assert manager.list()[1]["state"] == "paused"
        assert manager.active == 1
        assert manager.resume(second)
        assert manager.list()[1]["state"] == "queued"
        manager.cancel(1)
        assert wait(manager, "done")["id"] == second
    finally:
        manager.close()


def test_resume_without_a_validator_starts_over(server, downloads, folder):
    stuck(server, "/a.zip")
    number = downloads.start(server.url + "/a.zip")
    started(folder, "a.zip", 0)
    assert downloads.pause(number)
    assert not downloads.list()[0]["resumable"]
    server.reply("/a.zip", b"whole")
    assert downloads.resume(number)
    wait(downloads, "done")
    assert (folder / "a.zip").read_bytes() == b"whole"
    assert [r[2]["Range"] for r in server.requests] == [None, None]


def test_a_form_answer_cannot_be_paused(server, downloads):
    stuck(server, "/a.zip")
    number = downloads.start(server.url + "/a.zip", method="POST")
    assert not downloads.pause(number)


def test_close_while_connecting(folder, monkeypatch):
    """A connection that never completes does not hold the quit."""
    from fastenough.net.schemes import http

    waiting = threading.Event()

    class Never(socket.socket):
        def connect(self, address):
            raise BlockingIOError

    def wait_for_it(sock, write, context, deadline):
        waiting.set()
        while True:
            time.sleep(0.05)
            context.tick()

    monkeypatch.setattr(http.socket, "socket", Never)
    monkeypatch.setattr(http, "_wait", wait_for_it)
    manager = Downloads(Session(), folder)
    manager.start("http://127.0.0.1:8123/a")
    assert waiting.wait(5)
    begin = time.monotonic()
    manager.close()
    assert time.monotonic() - begin < 1
    assert manager.list()[0]["state"] == "cancelled"

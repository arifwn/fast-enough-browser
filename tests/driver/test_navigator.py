import gc
import selectors
import subprocess
import sys
import threading
import time
import weakref

import pytest

from fastenough.driver import InProcessPages, Navigator
from fastenough.driver.navigator import download_directory, safe_filename
from fastenough.net import Session
from fastenough.sandbox import SandboxPages
from fastenough.utils.progress import ProgressCancelled

FILE = [("Content-Type", "application/octet-stream")]
HTML = [("Content-Type", "text/html; charset=utf-8")]


def pump(navigator, events, kind="page", timeout=10.0):
    """Drive the navigator until an event of ``kind``, and return it."""
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(navigator, selectors.EVENT_READ)
        while True:
            for event in events:
                if event["type"] == kind:
                    return event
            assert time.monotonic() < deadline, events
            wait = navigator.timeout()
            selector.select(0.5 if wait is None else min(wait, 0.5))
            events = navigator.handle()


def visit(navigator, target, kind="page"):
    return pump(navigator, navigator.load(target), kind)


@pytest.fixture
def navigator(tmp_path):
    navigator = Navigator(Session(), InProcessPages(), downloads=tmp_path / "dl")
    try:
        yield navigator
    finally:
        navigator.close()


def text_of(navigator, columns=40, rows=20):
    frame = navigator.page.frame_cells(columns, rows)
    return "\n".join("".join(cell[0] for cell in row) for row in frame["rows"])


def paths(server):
    return [request[1] for request in server.requests]


def test_history_back_forward_reload_and_scroll(server, navigator):
    server.reply("/a", b"<title>A</title>" + b"<p>line</p>" * 60, headers=HTML)
    server.reply("/b", b"<title>B</title>second", headers=HTML)
    assert visit(navigator, server.url + "/a")["status"] == 200
    navigator.page.frame_cells(40, 10)
    navigator.page.scroll_to(0, 320)
    visit(navigator, server.url + "/b")
    assert [e["title"] for e in navigator.history()["entries"]] == ["A", "B"]
    pump(navigator, navigator.back())
    navigator.page.frame_cells(40, 10)
    assert navigator.page.scroll_position()["scroll_y"] == 320
    assert navigator.history()["index"] == 0
    pump(navigator, navigator.forward())
    assert navigator.page.info()["title"] == "B"
    assert navigator.forward() == []
    before = len(server.requests)
    pump(navigator, navigator.reload())
    assert len(server.requests) == before + 1
    assert navigator.history()["index"] == 1
    assert len(navigator.history()["entries"]) == 2


def test_fragments_are_entries_of_one_document(server, navigator):
    body = b"<a href='#far'>jump</a>" + b"<p>x</p>" * 60 + b"<p id=far>far</p>"
    server.reply("/a", body, headers=HTML)
    visit(navigator, server.url + "/a")
    page = navigator.page
    page.frame_cells(40, 10)
    event = visit(navigator, server.url + "/a#far")
    assert event["url"].endswith("#far")
    assert navigator.page is page
    page.frame_cells(40, 10)
    assert page.scroll_position()["scroll_y"] > 100
    pump(navigator, navigator.back())
    page.frame_cells(40, 10)
    assert navigator.page is page
    assert page.scroll_position()["scroll_y"] == 0
    assert paths(server) == ["/a"]
    # The page follows its own fragment link; the navigator takes note.
    frame = page.frame_cells(40, 10)
    assert frame["rows"]
    page.pointer_down(1, 1, cells=True)
    assert page.pointer_up(1, 1, cells=True)["navigate"] is None
    navigator.note_url()
    history = navigator.history()
    assert [e["url"].rpartition("/")[2] for e in history["entries"]] == ["a", "a#far"]
    assert history["index"] == 1
    assert history["entries"][0]["scroll_y"] == 0


def test_redirect_and_form_post(server, navigator):
    server.reply("/old", status=302, headers=[("Location", "/new")])
    server.reply("/new", b"<title>New</title>", headers=HTML)
    server.reply("/send", b"<title>Sent</title>", headers=HTML)
    assert visit(navigator, server.url + "/old")["url"] == server.url + "/new"
    visit(
        navigator,
        {
            "method": "POST",
            "url": server.url + "/send",
            "body": b"q=1",
            "content_type": "application/x-www-form-urlencoded",
            "referrer": server.url + "/new?a=1",
        },
    )
    method, _, headers, body = server.requests[-1]
    assert (method, body) == ("POST", b"q=1")
    assert headers["Origin"] == server.url
    assert headers["Referer"] == server.url + "/new?a=1"
    # Neither Back nor Reload sends the form again.
    pump(navigator, navigator.reload())
    pump(navigator, navigator.back())
    pump(navigator, navigator.forward())
    assert [r[0] for r in server.requests].count("POST") == 1
    assert navigator.page.info()["title"] == "Sent"


def test_subresources_are_fetched_in_parallel_and_once(server, navigator):
    both = threading.Barrier(2)

    def waiting(body):
        def route(handler):
            both.wait(5)
            handler.send_response_only(200)
            handler.send_header("Content-Type", "text/css")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        return route

    server.routes["/1.css"] = waiting(b"p { display: none }")
    server.routes["/2.css"] = waiting(b"div::after { content: 'styled' }")
    server.reply(
        "/a",
        b"<link rel=stylesheet href=1.css><link rel=stylesheet href=2.css>"
        b"<p>hidden</p><div></div>",
        headers=HTML,
    )
    visit(navigator, server.url + "/a")
    assert text_of(navigator).strip() == "styled"
    assert sorted(paths(server)) == ["/1.css", "/2.css", "/a"]


def test_stop_before_and_after_the_document(server, navigator):
    server.reply("/a", b"<title>A</title>", headers=HTML)
    server.raw("/never", b"", hang=True)
    server.raw("/slow.css", b"", hang=True)
    server.reply(
        "/b",
        b"<title>B</title><link rel=stylesheet href=slow.css>text",
        headers=HTML,
    )
    visit(navigator, server.url + "/a")
    navigator.load(server.url + "/never")
    assert navigator.loading
    started = time.monotonic()
    assert [e["type"] for e in navigator.stop()] == ["stopped"]
    assert not navigator.loading
    assert navigator.page.info()["title"] == "A"
    navigator.load(server.url + "/b")
    deadline = time.monotonic() + 10
    while "/slow.css" not in paths(server):
        assert time.monotonic() < deadline
        time.sleep(0.02)
        navigator.handle()
    navigator.handle()
    events = navigator.stop()
    assert [e["type"] for e in events] == ["page", "stopped"]
    assert text_of(navigator).strip() == "text"
    assert time.monotonic() - started < 8


def test_network_error_is_a_page(navigator):
    event = visit(navigator, "http://localhost:1/")
    assert event["status"] == 0
    assert event["error"]
    assert "Cannot open the page" in text_of(navigator)
    assert navigator.history()["entries"][0]["url"] == "http://localhost:1/"


def test_http_errors_show_their_body_or_an_error_page(server, navigator):
    server.reply("/gone", b"<p>our own page</p>", status=410, headers=HTML)
    server.reply("/empty", status=500, headers=HTML)
    event = visit(navigator, server.url + "/gone")
    assert (event["status"], event["error"]) == (410, None)
    assert "our own page" in text_of(navigator)
    event = visit(navigator, server.url + "/empty")
    assert event["error"].startswith("HTTP status 500")


def test_other_types_are_downloaded(server, navigator, tmp_path):
    server.reply("/a", b"<title>A</title>", headers=HTML)
    server.reply(
        "/get",
        b"\x00data",
        headers=[
            ("Content-Type", "application/octet-stream"),
            ("Content-Disposition", 'attachment; filename="../../.bashrc"'),
        ],
    )
    visit(navigator, server.url + "/a")
    first = visit(navigator, server.url + "/get", "download")
    second = visit(navigator, server.url + "/get", "download")
    assert first["path"] == str(tmp_path / "dl" / "bashrc")
    assert second["path"] == str(tmp_path / "dl" / "bashrc (1)")
    assert (tmp_path / "dl" / "bashrc").read_bytes() == b"\x00data"
    assert navigator.page.info()["title"] == "A"
    assert len(navigator.history()["entries"]) == 1


@pytest.mark.parametrize("save", [True, False])
def test_an_error_status_is_not_saved_as_a_file(server, tmp_path, save):
    server.reply("/a", b"nothing here", status=404, headers=FILE)
    navigator = Navigator(
        Session(), InProcessPages(), downloads=tmp_path / "dl", save=save
    )
    try:
        event = visit(navigator, server.url + "/a", "failed")
        assert event["message"] == "HTTP status 404"
        assert navigator.page is None
        assert not navigator.history()["entries"]
    finally:
        navigator.close()
    assert not (tmp_path / "dl").exists()


def test_downloads_can_be_turned_off():
    navigator = Navigator(Session(), InProcessPages(), save=False)
    try:
        event = visit(navigator, "data:application/pdf,x", "failed")
        assert "application/pdf" in event["message"]
    finally:
        navigator.close()


def test_meta_refresh(server, navigator):
    server.reply(
        "/a", b"<meta http-equiv=refresh content='0; url=b'>first", headers=HTML
    )
    server.reply("/b", b"<title>B</title>", headers=HTML)
    visit(navigator, server.url + "/a")
    assert navigator.timeout() == 0
    assert pump(navigator, navigator.handle())["url"] == server.url + "/b"
    assert [e["title"] for e in navigator.history()["entries"]] == ["B"]
    assert navigator.timeout() is None


def test_check_refuses_pages_subresources_and_refreshes(server):
    server.reply("/x", b"<title>web</title>", headers=HTML)

    def check(url):
        return None if url.startswith("data:") else "not without a sandbox"

    navigator = Navigator(Session(), InProcessPages(), check=check)
    try:
        assert navigator.load(server.url + "/x")[0]["type"] == "refused"
        visit(
            navigator,
            "data:text/html,<meta http-equiv=refresh content='0;"
            f"url={server.url}/x'><img src={server.url}/x>"
            f"<link rel=stylesheet href={server.url}/x>ok",
        )
        text_of(navigator)
        assert pump(navigator, navigator.handle(), "refused")
        assert server.requests == []
    finally:
        navigator.close()


def test_images_and_plain_text_are_shown(server, navigator):
    server.reply("/t", b"<b>not bold", headers=[("Content-Type", "text/plain")])
    visit(navigator, server.url + "/t")
    assert "<b>not bold" in text_of(navigator)


def test_close_joins_the_threads():
    before = threading.active_count()
    navigator = Navigator(Session(), InProcessPages())
    visit(navigator, "data:text/html,x")
    navigator.close()
    navigator.close()
    assert threading.active_count() == before


@pytest.mark.parametrize(
    ("disposition", "url", "name"),
    [
        (None, "http://h/dir/file.zip?x=1", "file.zip"),
        (None, "http://h/dir/", "download"),
        (None, "data:application/zip,abc/def", "download"),
        ('attachment; filename="a \\"b\\".txt"', "http://h/x", 'a "b".txt'),
        ("attachment; filename=plain.bin; size=3", "http://h/x", "plain.bin"),
        (
            "attachment; filename=no; filename*=UTF-8''%e2%82%ac.txt",
            "http://h/x",
            "\u20ac.txt",
        ),
        ('attachment; filename="..\\\\..\\\\evil\x1b\x07.sh"', "http://h/x", "evil.sh"),
        ('attachment; filename=".."', "http://h/x", "download"),
        ("attachment; filename*=nope''%41", "http://h/x.bin", "x.bin"),
        (None, "http://h/%2e%2e%2fetc%2fpasswd", "passwd"),
    ],
)
def test_safe_filename(disposition, url, name):
    assert safe_filename(disposition, url) == name


def test_long_names_keep_the_extension():
    name = safe_filename(None, "http://h/" + "é" * 300 + ".tar")
    assert name.endswith(".tar")
    assert len(name.encode()) <= 200


def test_download_directory(tmp_path):
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    assert download_directory({}, home) == home / "Downloads"
    dirs = home / ".config" / "user-dirs.dirs"
    dirs.write_text('# comment\nXDG_DOWNLOAD_DIR="$HOME/Unduhan"\n')
    assert download_directory({}, home) == home / "Unduhan"
    dirs.write_text('XDG_DOWNLOAD_DIR="$HOME/"\n')
    assert download_directory({}, home) == home / "Downloads"


def test_importing_the_navigator_loads_no_engine():
    code = (
        "import sys, fastenough.driver.navigator\n"
        "bad = [m for m in sys.modules if m.split('.')[:2] in"
        " (['fastenough', 'dom'], ['fastenough', 'css'], ['fastenough', 'renderer'])]\n"
        "print(bad)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "[]"


@pytest.mark.parametrize("source", ["web", "data"])
def test_only_a_local_file_may_send_the_browser_to_one(
    server, navigator, tmp_path, source
):
    secret = tmp_path / "secret.txt"
    secret.write_text("the secret")
    markup = f"<meta http-equiv=refresh content='0;url={secret.as_uri()}'>page"
    if source == "web":
        server.reply("/a", markup.encode(), headers=HTML)
        start = server.url + "/a"
    else:
        start = "data:text/html," + markup
    visit(navigator, start)
    refused = pump(navigator, navigator.handle(), "refused")
    assert refused["url"] == secret.as_uri()
    # A link or a form of the page is no different.
    request = {
        "method": "GET",
        "url": secret.as_uri(),
        "body": None,
        "content_type": None,
        "referrer": secret.as_uri(),
    }
    assert [e["type"] for e in navigator.load(request)] == ["refused"]
    assert "the secret" not in text_of(navigator)
    # The user may, and from a file a page may too.
    visit(navigator, secret.as_uri())
    assert "the secret" in text_of(navigator)
    visit(navigator, dict(request))


def test_old_pages_are_not_kept(navigator):
    visit(navigator, "data:text/html,a")
    old = weakref.ref(navigator._shown)
    visit(navigator, "data:text/html,b")
    gc.collect()
    assert old() is None


@pytest.mark.parametrize("path", ["/a", "/moved"])
def test_a_fragment_on_first_load(server, navigator, path):
    server.reply("/a", b"<p>x</p>" * 60 + b"<p id=far>far</p>", headers=HTML)
    server.reply("/moved", status=302, headers=[("Location", "/a")])
    event = visit(navigator, server.url + path + "#far")
    assert event["url"] == server.url + "/a#far"
    navigator.page.frame_cells(40, 10)
    assert navigator.page.scroll_position()["scroll_y"] > 100
    assert navigator.history()["entries"][0]["url"] == server.url + "/a#far"


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "linux", reason="no sandbox on this system")
def test_navigation_through_engine_processes(server):
    css = [("Content-Type", "text/css")]
    server.reply("/a", b"<link rel=stylesheet href=s.css><p>first", headers=HTML)
    server.reply("/b", b"<p>second", headers=HTML)
    server.reply("/s.css", b"p::after { content: '!' }", headers=css)
    pages = SandboxPages()
    navigator = Navigator(Session(), pages)
    try:
        engines = []
        for path in ("/a", "/b"):
            visit(navigator, server.url + path)
            engines.append(navigator.page._engine)
        # The page that was left has no process any more.
        assert not engines[0].alive
        assert "second" in text_of(navigator)
        pump(navigator, navigator.back())
        assert "first!" in text_of(navigator)
        # A dead engine does not stop the browser.
        navigator.page._engine._process.kill()
        visit(navigator, server.url + "/b")
        assert "second" in text_of(navigator)
    finally:
        navigator.close()
        assert not any(e.alive for e in pages._engines)
        pages.close()


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "linux", reason="no sandbox on this system")
def test_stop_from_the_page_factory(server):
    server.reply("/a", b"<div><p>word word</p></div>" * 20000, headers=HTML)
    stopping = [True]

    def stop(event):
        if stopping:
            raise ProgressCancelled

    pages = SandboxPages(progress=stop)
    navigator = Navigator(Session(), pages)
    try:
        visit(navigator, server.url + "/a", "stopped")
        assert not navigator.loading
        assert navigator.page is None
        stopping.clear()
        visit(navigator, server.url + "/a")
    finally:
        navigator.close()
        pages.close()


@pytest.mark.parametrize("source", ["web", "file"])
def test_the_opener_decides_about_local_files_in_a_new_navigator(
    server, navigator, tmp_path, source
):
    secret = tmp_path / "secret.txt"
    secret.write_text("the secret")
    server.reply("/a", b"page", headers=HTML)
    local = tmp_path / "a.html"
    local.write_text("page")
    visit(navigator, server.url + "/a" if source == "web" else local.as_uri())
    request = {
        "method": "GET",
        "url": secret.as_uri(),
        "body": None,
        "content_type": None,
        "referrer": None,
        "target": "_blank",
    }
    other = Navigator(Session(), InProcessPages())
    try:
        # With no opener a navigator showing nothing refuses.
        assert [e["type"] for e in other.load(request)] == ["refused"]
        events = other.load(request, opener=navigator.shown_url)
        if source == "web":
            assert [e["type"] for e in events] == ["refused"]
        else:
            pump(other, events)
            assert "the secret" in text_of(other)
    finally:
        other.close()

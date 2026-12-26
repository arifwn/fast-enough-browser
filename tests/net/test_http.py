import gzip
import socket
import threading
import time
import zlib

import pytest

from fastenough import net
from fastenough.utils.progress import ProgressCancelled

OK = b"HTTP/1.1 200 OK\r\n"


@pytest.fixture
def session():
    return net.Session(timeouts=net.Timeouts(connect=5, idle=5, total=10))


def test_a_response(server, session):
    server.reply(
        "/a%20b?q=%C3%A9",
        b"hello",
        headers=[("Content-Type", "text/html; charset=UTF-8"), ("X", "1"), ("X", "2")],
    )
    response = session.fetch(server.url + "/a b?q=é#frag")
    assert (response.status, response.status_text) == (200, "OK")
    assert response.body == b"hello"
    assert response.charset == "UTF-8"
    assert response.headers.get_all("x") == ["1", "2"]
    assert response.url == server.url + "/a%20b?q=%C3%A9#frag"
    method, _, headers, _ = server.requests[0]
    assert method == "GET"
    assert headers["Host"] == f"localhost:{server.server_port}"
    assert headers["User-Agent"] == net.DEFAULT_USER_AGENT
    assert headers["Accept"] == net.DEFAULT_ACCEPT
    assert headers["Accept-Language"] == "en-US,en;q=0.9"
    assert headers["Accept-Encoding"] == "gzip, deflate"
    assert headers["Connection"] == "close"


def test_settings_and_request_headers(server):
    server.reply("/", b"")
    session = net.Session(user_agent="x/1", accept_language="id")
    session.fetch(net.Request(server.url + "/", headers={"accept": "a/b"}))
    headers = server.requests[0][2]
    assert (headers["User-Agent"], headers["Accept-Language"]) == ("x/1", "id")
    assert headers.get_all("accept") == ["a/b"]


def test_a_404_is_a_response(server, session):
    response = session.fetch(server.url + "/missing")
    assert response.status == 404
    assert not response.ok
    assert response.body


def test_post_and_head(server, session):
    server.reply("/", b"abc")
    session.fetch(net.Request(server.url + "/", method="POST", body=b"a=1"))
    assert server.requests[0][3] == b"a=1"
    session.fetch(net.Request(server.url + "/", method="POST"))
    assert server.requests[1][2]["Content-Length"] == "0"
    head = session.fetch(net.Request(server.url + "/", method="HEAD"))
    assert (head.body, head.headers["content-length"]) == (b"", "3")


@pytest.mark.parametrize(
    "answer",
    [
        OK
        + b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2;x=y\r\nde\r\n0\r\nT: 1\r\n\r\n",
        OK + b"Transfer-Encoding: Chunked\r\nContent-Length: 1\r\n\r\n5\nabcde\n0\n\n",
        OK + b"Content-Length: 5\r\n\r\nabcdefgh",
        b"HTTP/1.0 200 OK\r\n\r\nabcde",
        b"HTTP/1.1 100 Continue\r\n\r\n" + OK + b"Content-Length: 5\r\n\r\nabcde",
        OK + b"Content-Length: nonsense\r\n\r\nabcde",
        OK + b"Content-Length: 5, 5\r\n\r\nabcde",
        OK + b"X: a\r\n folded\r\nContent-Length: 5\r\n\r\nabcde",
    ],
)
def test_bodies(server, session, answer):
    server.raw("/", answer)
    assert session.fetch(server.url + "/").body == b"abcde"


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (OK + b"Content-Length: 9\r\n\r\nabc", "closed before the end"),
        (OK + b"Transfer-Encoding: chunked\r\n\r\n9\r\nabc", "closed before"),
        (OK + b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n", "closed before"),
        (OK + b"Transfer-Encoding: chunked\r\n\r\n3\r\nabcde\r\n0\r\n\r\n", "line"),
        (OK + b"Transfer-Encoding: br\r\n\r\nabc", "transfer coding"),
        (OK + b"Content-Length: 1\r\nContent-Length: 2\r\n\r\nab", "conflicting"),
        (OK + b"no colon here\r\nContent-Length: 1\r\n\r\na", "malformed"),
        (b"HTTP/1.1 101 Switching\r\n\r\n", "switched"),
        (b"SSH-2.0-OpenSSH\r\n", "BadStatusLine"),
        (b"", "RemoteDisconnected"),
    ],
)
def test_broken_answers(server, session, answer, message):
    server.raw("/", answer)
    with pytest.raises(net.NetworkError, match=message) as info:
        session.fetch(server.url + "/")
    assert info.value.url == server.url + "/"


@pytest.mark.parametrize("size", [b"-1", b"+3", b"0x3", b"1_0", b"zz", b"", b"f" * 17])
def test_invalid_chunk_sizes(server, session, size):
    server.raw("/", OK + b"Transfer-Encoding: chunked\r\n\r\n" + size + b"\r\nabc\r\n")
    with pytest.raises(net.NetworkError, match="invalid chunk size"):
        session.fetch(server.url + "/")


def _raw_deflate(data):
    compressor = zlib.compressobj(wbits=-15)
    return compressor.compress(data) + compressor.flush()


TEXT = b"the quick brown fox " * 20_000


@pytest.mark.parametrize(
    ("coding", "body"),
    [
        ("gzip", gzip.compress(TEXT)),
        ("x-gzip", gzip.compress(TEXT[:100]) + gzip.compress(TEXT[100:])),
        ("GZip", gzip.compress(TEXT) + b"\0\0\0garbage"),
        ("gzip", gzip.compress(TEXT) + b"\0"),
        ("deflate", zlib.compress(TEXT)),
        ("deflate", _raw_deflate(TEXT)),
        ("gzip, deflate", zlib.compress(gzip.compress(TEXT))),
        ("identity, utf-8", TEXT),
    ],
    ids=["gzip", "members", "garbage", "one-byte", "zlib", "raw", "stacked", "none"],
)
def test_content_codings(server, session, coding, body):
    server.reply("/", body, headers=[("Content-Encoding", coding)])
    assert session.fetch(server.url + "/").body == TEXT


def test_an_empty_coded_body(server, session):
    server.reply("/", b"", headers=[("Content-Encoding", "gzip")])
    assert session.fetch(server.url + "/").body == b""


@pytest.mark.parametrize(
    ("coding", "body", "message"),
    [
        ("br", b"x", "unsupported"),
        ("zstd", b"x", "unsupported"),
        ("gzip", b"not gzip at all", "bad compressed"),
        ("gzip", gzip.compress(TEXT)[:-9], "cut short"),
        ("gzip", b"\x1f", "cut short"),
        ("gzip," * 6, b"", "over 5"),
    ],
)
def test_bad_codings(server, session, coding, body, message):
    server.reply("/", body, headers=[("Content-Encoding", coding)])
    with pytest.raises(net.DecodeError, match=message):
        session.fetch(server.url + "/")


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_methods(server, session, status):
    server.reply("/start", status=status, headers=[("Location", "next")])
    server.reply("/next", b"end")
    request = net.Request(
        server.url + "/start#f",
        method="POST",
        body=b"data",
        headers={"Content-Type": "a/b", "Authorization": "secret"},
    )
    response = session.fetch(request)
    assert response.body == b"end"
    assert response.url == server.url + "/next#f"
    assert response.url_list == (server.url + "/start#f", server.url + "/next#f")
    assert response.redirected
    method, _, headers, body = server.requests[1]
    assert headers["Authorization"] == "secret"
    if status in (307, 308):
        assert (method, body, headers["Content-Type"]) == ("POST", b"data", "a/b")
    else:
        assert (method, body, headers["Content-Type"]) == ("GET", b"", None)


def test_303_turns_put_into_get_but_301_does_not(server, session):
    server.reply("/a", status=303, headers=[("Location", "/c#own")])
    server.reply("/b", status=301, headers=[("Location", "/c")])
    server.reply("/c", b"")
    response = session.fetch(net.Request(server.url + "/a#f", method="PUT"))
    assert response.url.endswith("/c#own")
    assert server.requests[-1][0] == "GET"
    session.fetch(net.Request(server.url + "/b", method="PUT"))
    assert server.requests[-1][0] == "PUT"


def test_credentials_do_not_follow_to_another_origin(server, session):
    other = f"http://127.0.0.1:{server.server_port}/next"
    server.reply("/", status=302, headers=[("Location", other)])
    server.reply("/next", b"")
    headers = {"Authorization": "a", "Cookie": "b", "X": "c"}
    session.fetch(net.Request(server.url + "/", headers=headers))
    sent = server.requests[1][2]
    assert (sent["Authorization"], sent["Cookie"], sent["X"]) == (None, None, "c")


def test_location_in_utf_8_and_backslashes(server, session):
    server.raw(
        "/", b"HTTP/1.1 302 x\r\nLocation: \\\\localhost:%d\\\xc3\xa9\r\n\r\n" % 1
    )
    with pytest.raises(net.NetworkError):
        session.fetch(server.url + "/")  # port 1 is blocked
    server.raw("/x", b"HTTP/1.1 302 x\r\nLocation: \xc3\xa9\r\n\r\n")
    server.reply("/%C3%A9", b"e")
    assert session.fetch(server.url + "/x").body == b"e"


@pytest.mark.parametrize(
    "location", ["file:///etc/passwd", "data:,x", "javascript:1", "about:blank"]
)
def test_redirect_to_another_scheme_is_refused(server, session, location):
    server.reply("/", status=302, headers=[("Location", location)])
    with pytest.raises(net.RefusedError):
        session.fetch(server.url + "/")


def test_redirect_modes(server, session):
    server.reply("/", b"moved", status=302, headers=[("Location", "/x")])
    manual = session.fetch(net.Request(server.url + "/", redirect="manual"))
    assert (manual.status, manual.body) == (302, b"moved")
    with pytest.raises(net.NetworkError, match="none is allowed"):
        session.fetch(net.Request(server.url + "/", redirect="error"))
    server.reply("/plain", status=302)
    assert session.fetch(server.url + "/plain").status == 302


def test_twenty_redirects_and_not_one_more(server, session):
    for number in range(21):
        target = [("Location", f"/{number + 1}")]
        server.reply(f"/{number}", status=302, headers=target)
    server.reply("/21", b"end")
    assert len(session.fetch(server.url + "/1").url_list) == 21
    with pytest.raises(net.TooManyRedirectsError):
        session.fetch(server.url + "/0")


@pytest.mark.parametrize("port", [0, 22, 25, 6667, 10080])
def test_blocked_ports(session, port):
    with pytest.raises(net.RefusedError, match="blocked"):
        session.fetch(f"http://127.0.0.1:{port}/")


def test_connection_refused_and_unknown_host(session):
    import socket

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]  # bound, not listening
        with pytest.raises(net.NetworkError, match="refused"):
            session.fetch(f"http://127.0.0.1:{port}/")
    with pytest.raises(net.NetworkError):
        session.fetch("http://nonexistent.invalid/")


def test_https(tls_server, trusting):
    tls_server.reply("/", b"secret")
    session = net.Session(ssl_context=trusting)
    assert session.fetch(tls_server.url + "/").body == b"secret"
    by_address = tls_server.url.replace("localhost", "127.0.0.1")
    assert session.fetch(by_address + "/").body == b"secret"


def test_an_untrusted_certificate_fails(tls_server):
    with pytest.raises(net.TLSError, match="CERTIFICATE_VERIFY_FAILED"):
        net.Session().fetch(tls_server.url + "/")


def test_tls_to_a_server_that_does_not_speak_it(server, session):
    with pytest.raises(net.TLSError):
        session.fetch(server.url.replace("http:", "https:") + "/")


@pytest.mark.parametrize(
    "start",
    [b"", OK, OK + b"Content-Length: 5\r\n\r\nab"],
    ids=["no answer", "headers", "body"],
)
def test_idle_timeout(server, start):
    server.raw("/", start, hang=True)
    session = net.Session(timeouts=net.Timeouts(idle=0.2, total=10))
    started = time.monotonic()
    with pytest.raises(net.FetchTimeoutError, match="no data"):
        session.fetch(server.url + "/")
    assert time.monotonic() - started < 3


@pytest.mark.parametrize(
    ("start", "piece"),
    [
        (b"", b"H"),
        (OK, b"a"),
        (OK + b"\r\n", b"a"),
        (OK + b"Transfer-Encoding: chunked\r\n\r\n", b"1\r\nx\r\n"),
        (b"", b"HTTP/1.1 100 Continue\r\n\r\n"),
    ],
    ids=["status", "header", "body", "chunks", "continue"],
)
def test_overall_timeout_against_a_server_that_drips(server, start, piece):
    server.drip("/", start, piece)
    session = net.Session(timeouts=net.Timeouts(idle=5, total=0.5))
    started = time.monotonic()
    with pytest.raises((net.FetchTimeoutError, net.NetworkError)) as info:
        session.fetch(server.url + "/")
    assert time.monotonic() - started < 3
    if b"100" not in piece:  # newer Pythons give up on interim responses first
        assert isinstance(info.value, net.FetchTimeoutError)


def test_the_overall_timeout_covers_redirects(server):
    def route(handler):
        server.stop.wait(0.15)
        handler.wfile.write(b"HTTP/1.1 302 x\r\nLocation: /\r\n\r\n")

    server.routes["/"] = route
    session = net.Session(timeouts=net.Timeouts(total=0.5))
    with pytest.raises(net.FetchTimeoutError):
        session.fetch(server.url + "/")


def test_cancel_while_the_server_is_silent(server, session):
    server.raw("/", b"", hang=True)
    stop = threading.Event()
    timer = threading.Timer(0.3, stop.set)
    timer.start()

    def progress(event):
        if stop.is_set():
            raise ProgressCancelled

    started = time.monotonic()
    with pytest.raises(ProgressCancelled):
        session.fetch(server.url + "/", progress=progress)
    timer.join()
    assert time.monotonic() - started < 2


def test_cancel_stops_a_download_within_one_chunk(server, session, every_report):
    server.reply("/", b"x" * 10_000_000)
    steps = []

    def progress(event):
        if event.phase == "step" and event.done:
            steps.append((event.done, event.total))
            raise ProgressCancelled

    with pytest.raises(ProgressCancelled):
        session.fetch(server.url + "/", progress=progress)
    assert len(steps) == 1
    assert steps[0][0] <= 65536
    assert steps[0][1] == 10_000_000


@pytest.mark.parametrize("error", [ProgressCancelled, RuntimeError, OSError])
def test_cancel_at_every_report(server, session, make_events, every_report, error):
    server.reply("/", status=302, headers=[("Location", "/b")])
    body = gzip.compress(b"z" * 1000)
    server.raw(
        "/b",
        OK + b"Content-Encoding: gzip\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body),
    )
    whole = make_events()
    assert session.fetch(server.url + "/", progress=whole).body == b"z" * 1000
    assert whole.finish()[-2].done == len(body)
    number = 1
    while True:
        events = make_events(cancel_at=number, error=error)
        try:
            session.fetch(server.url + "/", progress=events)
        except error as raised:
            assert raised is events.raised  # noqa: PT017
        else:
            break  # fewer reports this time
        number += 1
        assert number < 1000
    assert number > 3


def test_the_failure_of_the_first_address_is_reported(monkeypatch, session):
    import socket

    class Fails(socket.socket):
        def connect(self, address):
            raise TimeoutError if address[1] == 1001 else OSError("unreachable")

    addresses = [
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))
        for port in (1001, 1002)
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: addresses)
    monkeypatch.setattr(socket, "socket", Fails)
    with pytest.raises(net.FetchTimeoutError):
        session.fetch("http://two.example/")


def test_referer_and_origin_across_origins(server, session):
    elsewhere = f"http://127.0.0.1:{server.server_port}/b"
    server.reply("/a", status=307, headers=[("Location", elsewhere)])
    server.reply("/b", status=307, headers=[("Location", server.url + "/c")])
    server.reply("/c")
    headers = {"Referer": server.url + "/private?token=1", "Origin": server.url}
    post = net.Request(server.url + "/a", method="POST", body=b"x", headers=headers)
    session.fetch(post)
    first, second, third = (request[2] for request in server.requests)
    assert first["Referer"] == server.url + "/private?token=1"
    assert second["Referer"] == server.url + "/"
    # As Fetch has it: the origin is withheld once another origin sends the
    # request on.
    assert (first["Origin"], second["Origin"], third["Origin"]) == (
        server.url,
        server.url,
        "null",
    )
    server.requests.clear()
    server.reply("/b", status=302, headers=[("Location", server.url + "/c")])
    session.fetch(post)
    assert server.requests[-1][0] == "GET"
    assert server.requests[-1][2]["Origin"] is None


class _Stop:
    """A progress callback that stops the fetch once ``after`` seconds are up."""

    def __init__(self, after=0.3):
        self.at = time.monotonic() + after

    def __call__(self, event):
        if time.monotonic() >= self.at:
            raise ProgressCancelled


def _pending_listener():
    """A listening socket whose backlog is full, so a connect stays pending."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(0)
    held = []
    for _ in range(8):
        client = socket.socket()
        held.append(client)
        client.setblocking(False)
        client.connect_ex(listener.getsockname())
    time.sleep(0.05)
    probe = socket.socket()
    probe.settimeout(0.2)
    try:
        probe.connect(listener.getsockname())
    except TimeoutError:
        return listener, held
    finally:
        probe.close()
    for each in (listener, *held):
        each.close()
    pytest.skip("the backlog does not hold connections back here")


def test_a_connect_that_never_completes_can_be_stopped():
    listener, held = _pending_listener()
    url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
    try:
        start = time.monotonic()
        with pytest.raises(ProgressCancelled):
            net.Session().fetch(url, progress=_Stop())
        assert time.monotonic() - start < 1.5
        session = net.Session(timeouts=net.Timeouts(connect=0.3))
        start = time.monotonic()
        with pytest.raises(net.FetchTimeoutError):
            session.fetch(url)
        assert time.monotonic() - start < 1.5
    finally:
        for each in (listener, *held):
            each.close()


@pytest.mark.parametrize("stop", [True, False])
def test_a_silent_tls_handshake_ends(stop):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        url = f"https://127.0.0.1:{listener.getsockname()[1]}/"
        session = net.Session(timeouts=net.Timeouts(connect=30 if stop else 0.3))
        start = time.monotonic()
        with pytest.raises(ProgressCancelled if stop else net.FetchTimeoutError):
            session.fetch(url, progress=_Stop() if stop else None)
        assert time.monotonic() - start < 1.5


def test_a_name_lookup_that_never_answers_can_be_stopped(monkeypatch):
    release = threading.Event()
    real = socket.getaddrinfo

    def lookup(host, port, *args, flags=0, **kwargs):
        if not flags:
            release.wait(10)
        return real(host, port, *args, flags=flags, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    try:
        start = time.monotonic()
        with pytest.raises(ProgressCancelled):
            net.Session().fetch("http://never.invalid/", progress=_Stop())
        assert time.monotonic() - start < 1.5
    finally:
        release.set()


def test_an_os_error_of_the_callback_ends_the_connect(monkeypatch):
    """It is not taken for the failure of an address."""
    listener, held = _pending_listener()
    failure = OSError("the callback's own")
    calls = []

    def progress(event):
        if event.phase == "step":
            calls.append(event)
            raise failure

    try:
        with pytest.raises(OSError, match="the callback's own") as raised:
            net.Session().fetch(
                f"http://127.0.0.1:{listener.getsockname()[1]}/", progress=progress
            )
        assert raised.value is failure
        assert len(calls) == 1
    finally:
        for each in (listener, *held):
            each.close()

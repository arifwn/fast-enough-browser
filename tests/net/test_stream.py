"""Streaming bodies: ``Session.open`` (ADR 0044)."""

import gzip
import io
import time
import tracemalloc
import zlib

import pytest

from fastenough import net
from fastenough.net.schemes import http as http_scheme
from fastenough.utils.progress import ProgressCancelled

PIECE = bytes(range(256)) * 256  # 64 KiB


class Counter:
    """A sink that keeps only the size and a checksum."""

    def __init__(self):
        self.size = 0
        self.crc = 0

    def write(self, data):
        self.size += len(data)
        self.crc = zlib.crc32(data, self.crc)


def generated(server, path, pieces, *, chunked=False, headers=()):
    """A body of ``pieces`` times :data:`PIECE`, never held whole."""

    def route(handler):
        handler.send_response_only(200)
        for name, value in headers:
            handler.send_header(name, value)
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
        else:
            handler.send_header("Content-Length", str(pieces * len(PIECE)))
        handler.end_headers()
        for _ in range(pieces):
            if chunked:
                handler.wfile.write(b"%x\r\n" % len(PIECE))
            handler.wfile.write(PIECE)
            if chunked:
                handler.wfile.write(b"\r\n")
        if chunked:
            handler.wfile.write(b"0\r\n\r\n")

    server.routes[path] = route


def checksum(pieces):
    crc = 0
    for _ in range(pieces):
        crc = zlib.crc32(PIECE, crc)
    return crc


@pytest.fixture
def session():
    return net.Session()


@pytest.mark.slow
def test_a_large_body_is_not_held_in_memory(server, session):
    pieces = 200 * 16  # 200 MiB, over the 64 MiB limit of fetch
    generated(server, "/big", pieces)
    events = []
    sink = Counter()
    tracemalloc.start()
    try:
        with session.open(server.url + "/big") as stream:
            assert stream.response.status == 200
            assert stream.response.body == b""
            assert stream.total == pieces * len(PIECE)
            written = stream.save(sink, progress=events.append)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert written == sink.size == pieces * len(PIECE)
    assert sink.crc == checksum(pieces)
    assert peak < 4 * 1024 * 1024
    steps = [e for e in events if e.phase == "step"]
    assert steps[-1].done == steps[-1].total == written
    assert [e.work for e in events if e.phase == "start"] == ["fetch"]


def test_fetch_keeps_its_limit_and_save_takes_one_of_its_own(server):
    generated(server, "/big", 4)
    session = net.Session(max_body=len(PIECE))
    with pytest.raises(net.TooLargeError):
        session.fetch(server.url + "/big")
    with session.open(server.url + "/big") as stream, pytest.raises(net.TooLargeError):
        stream.read()
    with session.open(server.url + "/big") as stream:
        assert stream.save(Counter()) == 4 * len(PIECE)
    with session.open(server.url + "/big") as stream, pytest.raises(net.TooLargeError):
        stream.save(Counter(), limit=3 * len(PIECE))


def test_chunked(server, session):
    generated(server, "/c", 40, chunked=True)
    sink = Counter()
    with session.open(server.url + "/c") as stream:
        assert stream.total is None
        assert stream.save(sink) == 40 * len(PIECE)
    assert sink.crc == checksum(40)


@pytest.mark.parametrize(
    ("content_type", "coding", "decoded"),
    [
        ("text/plain", "gzip", True),
        ("application/octet-stream", "gzip", True),
        ("application/gzip", "gzip", False),
        ("application/x-gzip; a=b", "x-gzip", False),
        ("application/gzip", "deflate", True),
    ],
)
def test_content_encoding(server, session, content_type, coding, decoded):
    plain = b"a tarball, say " * 1000
    sent = zlib.compress(plain) if coding == "deflate" else gzip.compress(plain)
    server.reply(
        "/f",
        sent,
        headers=[("Content-Type", content_type), ("Content-Encoding", coding)],
    )
    sink = io.BytesIO()
    events = []
    with session.open(server.url + "/f") as stream:
        assert stream.decodes is decoded
        stream.save(sink, progress=events.append)
    assert sink.getvalue() == (plain if decoded else sent)
    # Progress counts the bytes as sent.
    assert [e for e in events if e.phase == "step"][-1].done == len(sent)


def test_a_short_body_fails(server, session):
    server.raw("/s", b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf")
    sink = io.BytesIO()
    with (
        session.open(server.url + "/s") as stream,
        pytest.raises(net.NetworkError, match="closed before the end") as info,
    ):
        stream.save(sink)
    assert info.value.url == server.url + "/s"
    assert sink.getvalue() == b"half"


def test_cancel_in_the_middle(server, session, every_report):
    generated(server, "/big", 1000)
    sink = Counter()

    def progress(event):
        if event.phase == "step" and event.done > 3 * len(PIECE):
            raise ProgressCancelled

    with session.open(server.url + "/big") as stream, pytest.raises(ProgressCancelled):
        stream.save(sink, progress=progress)
    assert sink.size < 1000 * len(PIECE)


def test_a_stop_as_the_head_arrives_closes_the_connection(server, session, monkeypatch):
    """The end of the open's work is reported too: a callback that stops
    there leaves no connection open."""
    generated(server, "/big", 10)
    closed = []
    close = http_scheme._Body.close
    monkeypatch.setattr(
        http_scheme._Body, "close", lambda body: closed.append(close(body))
    )

    def progress(event):
        if event.phase == "end":
            raise ProgressCancelled

    with pytest.raises(ProgressCancelled):
        session.open(server.url + "/big", progress=progress)
    assert len(closed) == 1


def test_the_sink_stops_at_any_chunk_and_its_error_is_its_own(server, session):
    generated(server, "/big", 100)

    class Full:
        def write(self, data):
            raise OSError(28, "No space left on device")

    with (
        session.open(server.url + "/big") as stream,
        pytest.raises(OSError, match="No space"),
    ):
        stream.save(Full())


def test_a_stalled_server(server):
    server.raw("/s", b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nab", hang=True)
    session = net.Session(timeouts=net.Timeouts(idle=0.3))
    with (
        session.open(server.url + "/s") as stream,
        pytest.raises(net.FetchTimeoutError, match="no data"),
    ):
        stream.save(io.BytesIO())


def test_a_slow_body_has_no_total_deadline(server):
    def route(handler):
        handler.send_response_only(200)
        handler.send_header("Content-Length", "8")
        handler.end_headers()
        for _ in range(8):
            time.sleep(0.1)
            handler.wfile.write(b"x")
            handler.wfile.flush()

    server.routes["/slow"] = route
    session = net.Session(timeouts=net.Timeouts(idle=0.5, total=0.3))
    with session.open(server.url + "/slow") as stream:
        assert stream.save(io.BytesIO()) == 8
    with (
        session.open(server.url + "/slow") as stream,
        pytest.raises(net.FetchTimeoutError),
    ):
        stream.read()


def ranged(server, path, data, *, etag='"one"', ignore=False, status=None):
    def route(handler):
        start = 0
        header = handler.headers.get("Range")
        if header and not ignore and handler.headers.get("If-Range") == etag:
            start = int(header.removeprefix("bytes=").rstrip("-"))
        handler.send_response_only(status or (206 if start else 200))
        handler.send_header("ETag", etag)
        if start:
            handler.send_header(
                "Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}"
            )
        handler.send_header("Content-Length", str(len(data) - start))
        handler.end_headers()
        handler.wfile.write(data[start:])

    server.routes[path] = route


def test_resume(server, session):
    data = bytes(range(256)) * 100
    ranged(server, "/r", data)
    with session.open(server.url + "/r") as stream:
        validator = stream.validator
    assert validator == '"one"'
    events = []
    with session.open(server.url + "/r", offset=1000, validator=validator) as stream:
        assert (stream.response.status, stream.offset) == (206, 1000)
        assert stream.total == len(data)
        sink = io.BytesIO()
        stream.save(sink, progress=events.append)
    assert sink.getvalue() == data[1000:]
    assert [e for e in events if e.phase == "step"][-1].done == len(data)
    sent = server.requests[-1][2]
    assert sent["Range"] == "bytes=1000-"
    assert sent["Accept-Encoding"] == "identity"


@pytest.mark.parametrize(("ignore", "etag"), [(True, '"one"'), (False, '"two"')])
def test_resume_starts_over_on_200(server, session, ignore, etag):
    ranged(server, "/r", b"new content", etag=etag, ignore=ignore)
    with session.open(server.url + "/r", offset=3, validator='"one"') as stream:
        assert stream.offset == 0
        sink = io.BytesIO()
        stream.save(sink)
    assert sink.getvalue() == b"new content"


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (416, []),
        (404, []),
        (206, []),
        (206, [("Content-Range", "bytes 0-9/10")]),
        (206, [("Content-Range", "bytes 3-5/10")]),
    ],
)
def test_resume_fails_on_anything_else(server, session, status, headers):
    server.reply("/r", b"x" * 10, status=status, headers=headers)
    with pytest.raises(net.NetworkError):
        session.open(server.url + "/r", offset=3, validator='"one"')


@pytest.mark.parametrize(
    ("headers", "validator"),
    [
        ([("ETag", 'W/"w"')], None),
        ([("ETag", 'W/"w"'), ("Last-Modified", "yesterday")], "yesterday"),
        ([("ETag", '"s"'), ("Accept-Ranges", "none")], None),
        ([("ETag", '"s"'), ("Content-Encoding", "gzip")], None),
    ],
)
def test_validator(server, session, headers, validator):
    server.reply("/v", gzip.compress(b"x"), headers=headers)
    with session.open(server.url + "/v") as stream:
        assert stream.validator == validator


def test_cookies_and_the_cache(server, session):
    server.reply(
        "/f",
        b"file",
        headers=[("Set-Cookie", "a=1"), ("Cache-Control", "max-age=100")],
    )
    url = server.url + "/f"
    with session.open(url) as stream:
        assert [c.name for c in session.cookies.cookies()] == ["a"]
        stream.save(io.BytesIO())
    # Nothing streamed was stored; a body read is.
    with session.open(url) as stream:
        assert not stream.response.from_cache
        assert stream.read().body == b"file"
    with session.open(url) as stream:
        assert stream.response.from_cache
        sink = io.BytesIO()
        stream.save(sink)
        assert sink.getvalue() == b"file"
    assert len(server.requests) == 2


def test_data_and_file_urls(session, tmp_path):
    (tmp_path / "f.bin").write_bytes(b"local")
    for url, expected in (
        ("data:,hello", b"hello"),
        ((tmp_path / "f.bin").as_uri(), b"local"),
    ):
        sink = io.BytesIO()
        with session.open(url) as stream:
            assert stream.total == len(expected)
            stream.save(sink)
        assert sink.getvalue() == expected


def test_a_body_is_taken_once(server, session):
    server.reply("/f", b"x")
    with session.open(server.url + "/f") as stream:
        stream.read()
        with pytest.raises(RuntimeError):
            stream.save(io.BytesIO())


BIG = 100 * 1024 * 1024  # over the 64 MiB a body read into memory may have


def sparse(tmp_path, size=BIG):
    path = tmp_path / "big.bin"
    with path.open("wb") as file:
        file.write(b"head")
        file.truncate(size)
        file.seek(size - 4)
        file.write(b"tail")
    return path


@pytest.mark.slow
def test_a_local_file_over_the_body_limit_is_saved_in_pieces(tmp_path):
    path = sparse(tmp_path)
    session = net.Session()
    sink = Counter()
    events = []
    with session.open(path.as_uri()) as stream:
        assert (stream.total, stream.offset) == (BIG, 0)
        tracemalloc.start()
        try:
            assert stream.save(sink, progress=events.append) == BIG
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert sink.size == BIG
    assert peak < 2 * 1024 * 1024
    step = [event for event in events if event.phase == "step"][-1]
    assert (step.done, step.total) == (BIG, BIG)


def test_a_local_file_over_the_limit_cannot_be_read(tmp_path):
    path = sparse(tmp_path, 100_000)
    session = net.Session(max_body=1000)
    with pytest.raises(net.TooLargeError):
        session.fetch(path.as_uri())
    with session.open(path.as_uri()) as stream, pytest.raises(net.TooLargeError):
        stream.read()
    with session.open(path.as_uri()) as stream, pytest.raises(net.TooLargeError):
        stream.save(Counter(), limit=1000)
    with session.open(path.as_uri()) as stream:
        assert stream.save(Counter()) == 100_000


@pytest.mark.parametrize("how", ["sink", "progress"])
def test_saving_a_local_file_stops_in_the_middle(tmp_path, how):
    path = sparse(tmp_path, 4 * 1024 * 1024)
    session = net.Session()
    written = []

    class Sink:
        def write(self, data):
            written.append(len(data))
            if how == "progress":
                time.sleep(0.15)  # reports come at most every 0.1 s
            if how == "sink" and len(written) == 3:
                raise OSError("disk full")

    def progress(event):
        if how == "progress" and written:
            raise ProgressCancelled

    stream = session.open(path.as_uri())
    body = stream._body
    with pytest.raises(OSError if how == "sink" else ProgressCancelled), stream:
        stream.save(Sink(), progress=progress)
    assert sum(written) < 4 * 1024 * 1024
    assert body._fd is None


def test_a_local_file_that_says_it_is_empty_is_read_at_once(tmp_path):
    (tmp_path / "empty").write_bytes(b"")
    with net.Session().open((tmp_path / "empty").as_uri()) as stream:
        assert stream.validator is None
        assert stream.save(Counter()) == 0


def test_a_local_file_is_resumed_until_it_changes(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"0123456789")
    session = net.Session()
    with session.open(path.as_uri()) as stream:
        validator = stream.validator
    sink = io.BytesIO()
    with session.open(path.as_uri(), offset=4, validator=validator) as stream:
        assert (stream.offset, stream.total) == (4, 10)
        stream.save(sink)
    assert sink.getvalue() == b"456789"
    with pytest.raises(net.HTTPStatusError) as raised:
        session.open(path.as_uri(), offset=10, validator=validator)
    assert raised.value.status == 416
    path.write_bytes(b"another one")
    with session.open(path.as_uri(), offset=4, validator=validator) as stream:
        assert (stream.offset, stream.total) == (0, 11)


def test_the_file_policy_holds_for_open(server, tmp_path):
    path = tmp_path / "secret"
    path.write_bytes(b"s")
    session = net.Session()
    server.reply("/away", status=302, headers=[("Location", path.as_uri())])
    with pytest.raises(net.RefusedError):
        session.open(server.url + "/away")
    with pytest.raises(net.RefusedError):
        session.loader(server.url + "/")(path.as_uri())


def test_a_file_handler_a_program_registered_is_used_by_open(tmp_path):
    session = net.Session()
    session.register_scheme(
        "file", lambda request, context: net.Response(request.url, body=b"mine")
    )
    with session.open((tmp_path / "absent").as_uri()) as stream:
        assert stream.read().body == b"mine"

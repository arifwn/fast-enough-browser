"""Servers that mean harm. Each case ends with the right error, soon and small."""

import gzip
import io
import time
import tracemalloc
import zlib

import pytest

from fastenough import net

OK = b"HTTP/1.1 200 OK\r\n"
MB = 1 << 20


def _fetch_fails(server, error, *, max_body=MB, message=".", memory=8 * MB):
    """Fetch ``/`` and check the error, the time and the peak memory."""
    session = net.Session(timeouts=net.Timeouts(idle=5, total=10), max_body=max_body)
    tracemalloc.start()
    try:
        started = time.monotonic()
        with pytest.raises(error, match=message):
            session.fetch(server.url + "/")
        assert time.monotonic() - started < 5
        # The test server's threads are traced too.
        assert tracemalloc.get_traced_memory()[1] < memory
    finally:
        tracemalloc.stop()


def test_an_endless_redirect_loop(server):
    server.reply("/", status=302, headers=[("Location", "/")])
    _fetch_fails(server, net.TooManyRedirectsError)
    assert len(server.requests) == 21


def test_a_redirect_to_a_local_file(server):
    server.reply("/", status=302, headers=[("Location", "file:///etc/passwd")])
    _fetch_fails(server, net.RefusedError, message="file")


@pytest.mark.parametrize(
    ("head", "piece"),
    [
        (b"\r\n", b"x" * 65536),
        (
            b"Transfer-Encoding: chunked\r\n\r\n",
            b"10000\r\n" + b"x" * 65536 + b"\r\n",
        ),
    ],
    ids=["until-close", "chunked"],
)
def test_an_endless_body(server, head, piece):
    server.drip("/", OK + head, piece, interval=0)
    _fetch_fails(server, net.TooLargeError, message="limit")


def test_endless_trailers(server):
    start = OK + b"Transfer-Encoding: chunked\r\n\r\n0\r\n"
    server.drip("/", start, b"T: " + b"x" * 1000 + b"\r\n", interval=0)
    _fetch_fails(server, net.TooLargeError, message="trailers")


def test_a_huge_content_length_is_refused_before_reading(server):
    server.raw("/", OK + b"Content-Length: 10737418240\r\n\r\n", hang=True)
    _fetch_fails(server, net.TooLargeError, message="limit")
    server.raw("/", OK + b"Content-Length: " + b"9" * 5000 + b"\r\n\r\n", hang=True)
    _fetch_fails(server, net.TooLargeError, message="absurd")


def _bomb(size, coding="gzip"):
    """``size`` zero bytes, compressed without holding them."""
    out = io.BytesIO()
    compressor = zlib.compressobj(9, wbits=31 if coding == "gzip" else 15)
    block = bytes(MB)
    for _ in range(size // MB):
        out.write(compressor.compress(block))
    out.write(compressor.flush())
    return out.getvalue()


@pytest.mark.parametrize(
    ("coding", "body"),
    [
        ("gzip", _bomb(100 * MB)),
        ("deflate", _bomb(100 * MB, "deflate")),
        ("gzip, gzip", gzip.compress(_bomb(100 * MB))),
    ],
    ids=["gzip", "deflate", "twice"],
)
def test_a_compression_bomb(server, coding, body):
    assert len(body) < 200_000
    server.reply("/", body, headers=[("Content-Encoding", coding)])
    _fetch_fails(server, net.TooLargeError, message="limit")


def test_many_empty_gzip_members(server):
    body = gzip.compress(b"") * 20_000
    server.reply("/", body, headers=[("Content-Encoding", "gzip")])
    _fetch_fails(server, net.DecodeError, message="members")


def test_a_header_line_of_a_megabyte(server):
    server.raw("/", OK + b"X: " + b"a" * MB + b"\r\n\r\n")
    _fetch_fails(server, net.TooLargeError, message="headers")


def test_a_status_line_of_a_megabyte(server):
    server.raw("/", b"HTTP/1.1 200 " + b"a" * MB + b"\r\n\r\n")
    _fetch_fails(server, net.TooLargeError, message="headers")


def test_ten_thousand_headers(server):
    server.raw("/", OK + b"X: y\r\n" * 10_000 + b"\r\n")
    _fetch_fails(server, net.TooLargeError, message="headers")


@pytest.mark.parametrize("interval", [0.0, 0.05])
def test_endless_interim_responses(server, interval):
    server.drip("/", b"", b"HTTP/1.1 100 Continue\r\n\r\n", interval=interval)
    session = net.Session(timeouts=net.Timeouts(total=0.5))
    started = time.monotonic()
    with pytest.raises(net.NetworkError):
        session.fetch(server.url + "/")
    assert time.monotonic() - started < 5


@pytest.mark.slow
def test_one_byte_per_second_meets_the_idle_and_overall_limits(server):
    server.drip("/", OK + b"\r\n", b"x", interval=1.0)
    for timeouts, message in (
        (net.Timeouts(idle=0.5, total=10), "no data"),
        (net.Timeouts(idle=5, total=2.5), "took over"),
    ):
        started = time.monotonic()
        with pytest.raises(net.FetchTimeoutError, match=message):
            net.Session(timeouts=timeouts).fetch(server.url + "/")
        assert time.monotonic() - started < 4

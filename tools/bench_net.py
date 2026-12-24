"""Time fetching from a local server: a large body, cookies and the cache.

.venv/bin/python tools/bench_net.py [--size MB] [--runs N]
"""

from __future__ import annotations

import argparse
import gzip
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastenough import net

_CHUNK = 16 * 1024


def _text(size: int) -> bytes:
    """Words in random order, which compress about as well as HTML does."""
    chooser = random.Random(1)
    words = [
        "".join(chooser.choices("abcdefghijklmnopqrstuvwxyz", k=chooser.randint(2, 9)))
        for _ in range(2000)
    ]
    text = " ".join(chooser.choices(words, k=size // 5)).encode()
    return (text * (size // len(text) + 1))[:size]


def _serve(bodies: dict[str, tuple[bytes, str | None, bool]]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            body, coding, chunked = bodies[self.path]
            self.send_response(200)
            if self.path == "/cached":
                self.send_header("Cache-Control", "max-age=600")
            if coding:
                self.send_header("Content-Encoding", coding)
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if not chunked:
                self.wfile.write(body)
                return
            for start in range(0, len(body), _CHUNK):
                piece = body[start : start + _CHUNK]
                self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
            self.wfile.write(b"0\r\n\r\n")

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--size", type=int, default=10, help="body size in MB")
    parser.add_argument("--runs", type=int, default=5, help="the best run counts")
    args = parser.parse_args(argv)
    text = _text(args.size * 1_000_000)
    packed = gzip.compress(text, 6)
    bodies = {
        "/plain": (text, None, False),
        "/chunked": (text, None, True),
        "/gzip": (packed, "gzip", False),
    }
    bodies["/small"] = (b"x" * 1000, None, False)
    bodies["/cached"] = (text[:100_000], None, False)
    server = _serve(bodies)
    session = net.Session(cache=None)
    print(f"{args.size} MB body, {len(packed) / 1e6:.1f} MB gzipped")
    try:
        large = ("/plain", "/chunked", "/gzip")
        for path, progress in [(p, f) for p in large for f in (None, _ignore)]:
            times = []
            for _ in range(args.runs):
                start = time.perf_counter()
                url = f"http://127.0.0.1:{server.server_port}{path}"
                response = session.fetch(url, progress=progress)
                times.append(time.perf_counter() - start)
                assert response.body == text
            label = path[1:] + (" with progress" if progress else "")
            print(f"{label:24} {len(text) / min(times) / 1e6:8.0f} MB/s")
        _state(f"http://127.0.0.1:{server.server_port}", args.runs)
    finally:
        server.shutdown()
        server.server_close()


def _state(origin: str, runs: int) -> None:
    """A request with many cookies, and a response out of the cache."""
    heavy = net.Session(cache=None)
    for number in range(50):
        heavy.cookies.add(net.Cookie(f"c{number}", "v" * 100, "127.0.0.1"))
    cached = net.Session()
    for label, session, path in (
        ("no cookies", net.Session(cache=None), "/small"),
        ("50 cookies, 5.5 KB", heavy, "/small"),
        ("100 KB, no cache", net.Session(cache=None), "/cached"),
        ("100 KB, cache hit", cached, "/cached"),
    ):
        session.fetch(origin + path)
        times = []
        for _ in range(runs * 20):
            start = time.perf_counter()
            response = session.fetch(origin + path)
            times.append(time.perf_counter() - start)
        assert response.from_cache == (session is cached)
        print(f"{label:24} {min(times) * 1e6:8.0f} us a fetch")


def _ignore(event: object) -> None:
    pass


if __name__ == "__main__":
    main()

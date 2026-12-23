"""A local server whose answers each test writes, over HTTP and HTTPS."""

import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

CERTIFICATE = Path(__file__).parents[1] / "data" / "net" / "localhost.testpem"


class Server(ThreadingHTTPServer):
    # server_close() then waits for the handler threads.
    daemon_threads = False

    def __init__(self, tls=False):
        super().__init__(("127.0.0.1", 0), Handler)
        self.stop = threading.Event()
        self.routes = {}
        #: Every request: (method, target, headers, body).
        self.requests = []
        scheme = "http"
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(CERTIFICATE)
            self.socket = context.wrap_socket(self.socket, server_side=True)
            scheme = "https"
        self.url = f"{scheme}://localhost:{self.server_port}"

    def handle_error(self, request, client_address):
        pass  # clients that go away are part of the tests

    def reply(self, path, body=b"", status=200, headers=(), length=True):
        """A well-formed answer for ``path``."""

        def route(handler):
            handler.send_response_only(status)
            names = {name.lower() for name, _ in headers}
            for name, value in headers:
                handler.send_header(name, value)
            if length and "content-length" not in names:
                handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        self.routes[path] = route

    def raw(self, path, data, hang=False):
        """Send ``data`` as it is, then close, or wait for the test to end."""

        def route(handler):
            handler.wfile.write(data)
            handler.wfile.flush()
            if hang:
                self.stop.wait(30)

        self.routes[path] = route

    def drip(self, path, start, piece, interval=0.05):
        """Send ``start``, then ``piece`` every ``interval`` seconds."""

        def route(handler):
            handler.wfile.write(start)
            handler.wfile.flush()
            deadline = time.monotonic() + 30
            while not self.stop.wait(interval) and time.monotonic() < deadline:
                handler.wfile.write(piece)
                handler.wfile.flush()

        self.routes[path] = route


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def handle_one_request(self):
        self.close_connection = True
        self.raw_requestline = self.rfile.readline(65537)
        if not self.raw_requestline or not self.parse_request():
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.requests.append((self.command, self.path, self.headers, body))
        route = self.server.routes.get(self.path)
        if route is None:
            self.send_error(404)
        else:
            route(self)

    def log_message(self, format, *args):
        pass


def _serve(tls=False):
    server = Server(tls)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,))
    thread.start()
    try:
        yield server
    finally:
        server.stop.set()
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def server():
    yield from _serve()


@pytest.fixture
def tls_server():
    yield from _serve(tls=True)


@pytest.fixture
def trusting():
    """An SSL context that trusts the test certificate and nothing else."""
    return ssl.create_default_context(cafile=CERTIFICATE)

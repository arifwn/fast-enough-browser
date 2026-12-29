"""``https``: our own client and server against Node's results for the same
program, and against Python's server.
"""

from __future__ import annotations

import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
EXPECTED = json.loads((DATA / "https_cases.json").read_text(encoding="utf-8"))

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def results(run_program):
    status, out, err = run_program(DATA / "https_cases.js")
    assert status == 0, err
    return json.loads(out)


@pytest.mark.parametrize("label", list(EXPECTED))
def test_https_matches_node(results, label):
    assert results[label] == EXPECTED[label]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, body: bytes) -> None:
        self.send_response(200)
        if self.path == "/chunked":
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for i in range(0, len(body), 7000):
                part = body[i : i + 7000]
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def do_GET(self) -> None:
        # Which connection this is, and then enough to fill several records.
        self.reply(b"%d " % self.client_address[1] + b"x" * 50_000)

    def do_POST(self) -> None:
        self.reply(self.rfile.read(int(self.headers["Content-Length"])))

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def python_server():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(DATA / "server-cert.testpem", DATA / "server-key.testpem")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.handle_error = lambda request, address: None
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_python_server(program, python_server):
    status, out, err = program(
        """
const https = require('https');
const port = Number(process.argv[2]);
const send = (path, body) => new Promise((resolve, reject) => {
  const options = { port, host: '127.0.0.1', ca, path,
                    method: body ? 'POST' : 'GET' };
  const request = https.request(options, (response) => {
    const chunks = [];
    response.on('data', (chunk) => chunks.push(chunk));
    response.on('end', () => setImmediate(resolve, String(Buffer.concat(chunks))));
  });
  request.on('error', reject);
  request.end(body);
});
(async () => {
  const first = await send('/');
  const second = await send('/chunked');
  console.log(first.length > 50000, second.length === first.length,
              first.split(' ')[0] === second.split(' ')[0]);
  const sent = 'y'.repeat(100000);
  console.log(await send('/', sent) === sent);
  https.globalAgent.destroy();
})();
""",
        str(python_server),
    )
    assert status == 0, err
    assert out.split() == ["true", "true", "true", "true"]


def test_agent_options_and_loading(program):
    status, out, err = program("""
const https = require('https');
const agent = new https.Agent({ maxCachedSessions: 2 });
for (const key of ['a', 'b', 'c']) agent._cacheSession(key, key);
console.log(agent._getSession('a'), agent._getSession('b'), agent._getSession('c'));
agent._evictSession('b');
console.log(agent._getSession('b'), agent instanceof require('http').Agent);
// Equal contents name one pool, another object another.
const name = (options) => agent.getName(options);
const context = tls.createSecureContext({ ca });
console.log(name({ ca: [ca] }) === name({ ca: [Buffer.from(ca)] }),
            name({ ca: ['ab', 'c'] }) === name({ ca: ['a', 'bc'] }),
            name({ ciphers: 'a:', ecdhCurve: 'b' }) === name({ ciphers: 'a', ecdhCurve: ':b' }),
            name({ secureContext: context }) === name({ secureContext: context }),
            name({ secureContext: context }) ===
              name({ secureContext: tls.createSecureContext({ ca }) }),
            name({ key: [{ pem: 'k', passphrase: 'p' }] }) ===
              name({ key: [{ pem: 'k', passphrase: 'q' }] }));
try {
  https.createServer(5);
} catch (error) {
  console.log(error.code);
}
""")
    assert status == 0, err
    assert out.split("\n")[:4] == [
        "undefined b c",
        "undefined true",
        "true false false true false false",
        "ERR_INVALID_ARG_TYPE",
    ]

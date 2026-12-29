"""What no table of Node's outputs covers: key files, extra roots, other
transports, backpressure and timeouts.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile

import pytest

from fastenough.js.node.bindings import tls as binding

pytestmark = pytest.mark.slow


@pytest.fixture
def key_files(monkeypatch):
    """Records every directory and file made for PEM keys."""
    made: list[tuple[str, int]] = []
    directories: list[str] = []
    mkdtemp, open_ = tempfile.mkdtemp, os.open

    def record_directory(*args, **kwargs):
        path = mkdtemp(*args, **kwargs)
        directories.append(path)
        return path

    def record_file(path, flags, mode=0o777, **kwargs):
        if str(path).startswith(tuple(directories) or ("\0",)):
            made.append((str(path), mode))
        return open_(path, flags, mode, **kwargs)

    monkeypatch.setattr(binding.tempfile, "mkdtemp", record_directory)
    monkeypatch.setattr(binding.os, "open", record_file)
    return directories, made


@pytest.mark.parametrize(
    "options",
    [
        "{ cert: pem('server-cert'), key: pem('server-key') }",
        "{ cert: pem('server-cert'), key: pem('client-key') }",
        "{ cert: pem('server-cert'), key: pem('server-key-encrypted') }",
        "{ crl: 'nonsense' }",
    ],
)
def test_keys_leave_no_file(program, key_files, options):
    directories, made = key_files
    status, _, err = program(
        f"try {{ tls.createSecureContext({options}); }} catch {{}}"
    )
    assert status == 0, err
    assert directories
    assert not any(os.path.exists(path) for path in directories)
    assert made
    assert all(mode == stat.S_IRUSR | stat.S_IWUSR for _, mode in made)


def test_no_key_in_error_messages(program):
    status, out, err = program("""
const key = pem('server-key').toString();
const secret = key.split('\\n')[3];
for (const options of [
  { cert: pem('server-cert'), key: key.slice(0, 500) },
  { cert: pem('client-cert'), key },
  { cert: pem('server-cert'), key: pem('server-key-encrypted'), passphrase: 'hunter2' },
]) {
  try {
    tls.createSecureContext(options);
  } catch (error) {
    const text = String(error) + error.stack;
    console.log(text.includes(secret) || text.includes('hunter2'));
  }
}
""")
    assert status == 0, err
    assert out.split() == ["false"] * 3


CONNECT = """
const port = JSON.parse(process.argv[2]).%s;
const connect = (options, done) =>
  tls.connect({ port, host: '127.0.0.1', ...options }, done);
"""


def test_extra_ca_certificates(program, servers, tmp_path):
    from pathlib import Path

    extra = str(Path(__file__).parent / "data" / "ca-cert.testpem")
    source = (
        CONNECT % "ok"
        + """
const socket = connect({}, () => { console.log(socket.authorized); socket.end(); });
socket.on('error', (error) => console.log(error.code));
socket.resume();
socket.on('close', () => {
  // A `ca` of its own replaces the roots, the extra ones included.
  const other = connect({ ca: pem('inter-cert') });
  other.on('error', (error) => console.log(error.code));
});
"""
    )
    status, out, err = program(source, servers, env={"NODE_EXTRA_CA_CERTS": extra})
    assert status == 0, err
    assert out.split() == ["true", "UNABLE_TO_VERIFY_LEAF_SIGNATURE"]

    status, out, err = program(
        source, servers, env={"NODE_EXTRA_CA_CERTS": str(tmp_path / "missing")}
    )
    assert status == 0
    assert out.split()[0] == "UNABLE_TO_VERIFY_LEAF_SIGNATURE"
    assert "Warning: Ignoring extra certs from" in err


def test_environment_cannot_turn_the_check_off(program, servers):
    status, out, err = program(
        CONNECT % "selfsigned"
        + "connect({}).on('error', (error) => console.log(error.code));",
        servers,
        env={"NODE_TLS_REJECT_UNAUTHORIZED": "0"},
    )
    assert status == 0, err
    assert out.split() == ["DEPTH_ZERO_SELF_SIGNED_CERT"]


def test_a_mebibyte_each_way_in_small_writes(program, servers):
    status, out, err = program(
        CONNECT % "ok"
        + """
const chunk = Buffer.alloc(1024, 'a');
let sent = 0;
let received = 0;
let drains = 0;
const socket = connect({ ca }, function write() {
  while (sent < 1024) {
    sent++;
    if (!socket.write(chunk)) {
      drains++;
      socket.once('drain', write);
      return;
    }
  }
});
socket.on('data', (data) => {
  received += data.length;
  if (received === 1024 * 1024) socket.end();
});
socket.on('close', () => console.log(received, drains > 0, socket.bytesRead,
                                     socket.bytesWritten));
""",
        servers,
    )
    assert status == 0, err
    assert out.split() == ["1048576", "true", "1048576", "1048576"]


def test_a_paused_socket_reads_no_further(program, servers):
    status, out, err = program(
        CONNECT % "ok"
        + """
const socket = connect({ ca, highWaterMark: 16 * 1024 }, () => {
  socket.write(Buffer.alloc(8 * 1024 * 1024));
  setTimeout(() => {
    console.log(socket.readableLength < 512 * 1024);
    let total = 0;
    socket.on('data', (data) => {
      total += data.length;
      if (total === 8 * 1024 * 1024) { console.log('all'); socket.destroy(); }
    });
  }, 500);
});
""",
        servers,
    )
    assert status == 0, err
    assert out.split() == ["true", "all"]


def test_over_a_socket_and_over_a_duplex(program, servers):
    status, out, err = program(
        CONNECT % "ok"
        + """
const { Duplex } = require('stream');
function through(raw) {
  const wrapper = new Duplex({
    read() { raw.resume(); },
    write(chunk, encoding, done) { raw.write(chunk, done); },
    final(done) { raw.end(done); },
  });
  raw.on('data', (chunk) => { if (!wrapper.push(chunk)) raw.pause(); });
  raw.on('end', () => wrapper.push(null));
  return wrapper;
}
async function run(label, make) {
  const raw = net.connect(port, '127.0.0.1');
  if (label !== 'unconnected') await new Promise((r) => raw.on('connect', r));
  await new Promise((resolve) => {
    const socket = tls.connect({ socket: make(raw), ca, servername: 'localhost' });
    socket.write('over ' + label);
    socket.on('data', (data) => { console.log(String(data)); socket.end(); });
    socket.on('close', resolve);
  });
}
(async () => {
  await run('socket', (raw) => raw);
  await run('unconnected', (raw) => raw);
  await run('duplex', through);
})();
""",
        servers,
    )
    assert status == 0, err
    assert out.splitlines() == ["over socket", "over unconnected", "over duplex"]


def test_write_and_end_before_the_handshake(program, servers):
    status, out, err = program(
        CONNECT % "half"
        + """
const socket = connect({ ca });
socket.write('12345', () => console.log('written', socket.authorized));
socket.end('678');
socket.on('data', (data) => console.log(String(data)));
""",
        servers,
    )
    assert status == 0, err
    assert out.splitlines() == ["written true", "got 8"]


def test_destroy_and_timeout(program, servers):
    status, out, err = program(
        CONNECT % "ok"
        + """
const first = connect({ ca });
first.write('never', (error) => console.log('write', error.code));
first.destroy();
first.on('close', () => console.log('closed'));
const second = connect({ ca, timeout: 100 }, () => second.resume());
second.on('timeout', () => { console.log('timeout', second.authorized); second.destroy(); });
""",
        servers,
    )
    assert status == 0, err
    assert sorted(out.splitlines()) == [
        "closed",
        "timeout true",
        "write ERR_SOCKET_CLOSED_BEFORE_CONNECTION",
    ]


def test_addresses_and_socket_methods(program, servers):
    status, out, err = program(
        CONNECT % "ok"
        + """
const socket = connect({ ca }, () => {
  console.log(socket.remoteAddress, socket.remotePort === port,
              socket.address().port === socket.localPort, socket.readyState,
              socket.pending, socket instanceof tls.TLSSocket);
  socket.setNoDelay().setKeepAlive(true, 1000);
  socket.ref().unref();
});
""",
        servers,
    )
    assert status == 0, err
    assert out.split() == ["127.0.0.1", "true", "true", "open", "false", "true"]


def test_what_is_refused(program):
    status, out, err = program("""
for (const options of [{ pfx: 'x' }, { sigalgs: 'x' }, { dhparam: 'x' }]) {
  try {
    tls.createSecureContext(options);
  } catch (error) {
    console.log(error.code);
  }
}
console.log(tls.rootCertificates.length > 10, tls.getCiphers().includes('aes128-gcm-sha256'));
""")
    assert status == 0, err
    assert out.split() == ["ERR_NOT_SUPPORTED_YET"] * 3 + ["true", "true"]


def test_nothing_loads_before_it_is_used(run_program, tmp_path):
    import sys

    sys.modules.pop("fastenough.js.node.bindings.tls", None)
    path = tmp_path / "main.js"
    path.write_text("require('net'); console.log(1)", encoding="utf-8")
    status, out, _ = run_program(path)
    assert (status, json.loads(out)) == (0, 1)
    assert "fastenough.js.node.bindings.tls" not in sys.modules
    # Put it back for the tests that patch it.
    sys.modules["fastenough.js.node.bindings.tls"] = binding

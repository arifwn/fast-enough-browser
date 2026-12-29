"""Cut, reset and abandoned connections."""

from __future__ import annotations

import pytest

from fastenough.js.node.bindings import tls as binding

pytestmark = pytest.mark.slow

SERVER = """
const identity = { cert: pem('server-cert'), key: pem('server-key') };
const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});
"""


def check(program, source):
    status, out, err = program(SERVER + source)
    assert status == 0, err
    assert err == ""
    return out.splitlines()


def test_a_client_hello_cut_at_any_byte(program):
    out = check(
        program,
        """
const { Duplex } = require('stream');
const sink = (write) => new Duplex({
  read() {}, write(chunk, encoding, done) { write(chunk); done(); },
});
// The ClientHello, as a client sends it.
const first = new Promise((resolve) => {
  const wire = sink(resolve);
  tls.connect({ socket: wire, ca }).on('error', () => {}).write('x');
  setTimeout(() => wire.destroy(), 50);
});
(async () => {
  const hello = await first.then((chunk) => Buffer.from(chunk));
  const server = tls.createServer(identity);
  const codes = new Set();
  let failed = 0;
  server.on('tlsClientError', (error) => { codes.add(error.code); failed++; });
  // Every byte at both ends, every eleventh in the key shares between
  // (the parser is tried at every byte below).
  let cuts = 0;
  for (let cut = 0; cut <= hello.length; cut++) {
    if (cut > 96 && cut < hello.length - 96 && cut % 11) continue;
    cuts++;
    const wire = sink(() => {});
    server.emit('connection', wire);
    if (cut) wire.push(hello.subarray(0, cut));
    wire.push(null);
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setImmediate(resolve));
  console.log(hello.length > 200, failed === cuts, [...codes].join());
})();
""",
    )
    assert out == ["true true ECONNRESET"]


def test_either_side_of_a_handshake_cut(program):
    out = check(
        program,
        """
// A relay that passes `limit` bytes one way, then drops both ends.
function relay(port, side, limit) {
  return net.createServer((near) => {
    const far = net.connect(port, '127.0.0.1');
    let left = limit;
    const pass = (from, to, counted) => {
      from.on('data', (chunk) => {
        if (!counted) { to.write(chunk); return; }
        const part = chunk.subarray(0, left);
        left -= part.length;
        if (left > 0) to.write(part);
        else to.end(part, () => { near.destroy(); far.destroy(); });
      });
      from.on('end', () => to.end());
      from.on('error', () => {});
    };
    pass(far, near, side === 'server');
    pass(near, far, side === 'client');
  });
}
(async () => {
  const server = tls.createServer(identity, (socket) => socket.end('done'));
  server.on('tlsClientError', () => {});
  const port = await listen(server);
  for (const [side, limits] of [
    ['server', [1, 4, 5, 6, 100, 127, 128, 500, 900, 1215, 1216, 1500, 2000]],
    ['client', [1, 4, 5, 6, 100, 500, 1000, 1500]],
  ]) {
    const seen = new Set();
    for (const limit of limits) {
      const between = relay(port, side, limit);
      const through = await listen(between);
      await new Promise((resolve) => {
        const client = tls.connect({ port: through, host: '127.0.0.1', ca });
        let data = '';
        let code = null;
        client.on('data', (chunk) => { data += chunk; });
        client.on('error', (error) => { code = error.code; });
        client.on('close', () => { seen.add(code ?? (data || 'quiet')); resolve(); });
      });
      between.close();
    }
    console.log(side, [...seen].sort().join());
  }
  server.close();
})();
""",
    )
    # A client may be through before the server has its last flight.
    assert out[0] in ("server ECONNRESET", "server ECONNRESET,done")
    assert set(out[1].split()[1].split(",")) <= {"ECONNRESET", "quiet", "done"}


def test_resets_and_destroys(program):
    out = check(
        program,
        """
(async () => {
  const seen = [];
  const server = tls.createServer(identity, (socket) => {
    socket.on('error', (error) => seen.push(`server ${error.code}`));
    socket.resume();
  });
  server.on('tlsClientError', (error) => seen.push(`handshake ${error.code}`));
  const port = await listen(server);
  const closed = (socket) => new Promise((resolve) => socket.on('close', resolve));
  const wait = () => new Promise((resolve) => setTimeout(resolve, 100));

  // A reset before and during the handshake.
  for (const send of [null, Buffer.from([22, 3, 1])]) {
    const raw = net.connect(port, '127.0.0.1');
    await new Promise((resolve) => raw.on('connect', resolve));
    if (send) raw.write(send);
    await wait();
    raw.resetAndDestroy();
    await wait();
  }
  console.log(seen.splice(0).join());

  // A reset after it.
  const raw = net.connect(port, '127.0.0.1');
  const client = tls.connect({ socket: raw, ca });
  client.on('error', (error) => seen.push(`client ${error.code}`));
  await new Promise((resolve) => client.on('secureConnect', resolve));
  await wait();
  raw.resetAndDestroy();
  await wait();
  console.log(seen.splice(0).join());

  // Destroyed at each step of its own making.
  for (const when of [
    (socket) => socket.destroy(),
    (socket) => process.nextTick(() => socket.destroy()),
    (socket) => setImmediate(() => socket.destroy()),
    (socket) => socket.on('connect', () => socket.destroy()),
    (socket) => socket.on('secureConnect', () => socket.destroy()),
    (socket) => socket.on('session', () => socket.destroy()),
  ]) {
    const socket = tls.connect({ port, host: '127.0.0.1', ca });
    socket.on('error', (error) => seen.push(`client ${error.code}`));
    when(socket);
    socket.resume();
    await closed(socket);
  }
  await wait();
  console.log('destroyed', seen.filter((s) => s.startsWith('client')).length);
  server.close();

  // A server that destroys while it is still choosing.
  const slow = tls.createServer({
    ...identity,
    SNICallback: (name, done) => setTimeout(done, 100),
  });
  slow.on('tlsClientError', (error) => seen.push(error.code));
  const other = await listen(slow);
  const gone = tls.connect({ port: other, host: '127.0.0.1', ca, servername: 'localhost' });
  gone.on('error', () => {});
  await wait();
  gone.destroy();
  await new Promise((resolve) => setTimeout(resolve, 300));
  console.log('chosen too late', seen.includes('ECONNRESET'));
  slow.close();
})();
""",
    )
    assert out[0] == "handshake ECONNRESET,handshake ECONNRESET"
    assert out[1] == "server ECONNRESET"
    assert out[2:] == ["destroyed 0", "chosen too late true"]


def test_bytes_after_close(program):
    out = check(
        program,
        """
(async () => {
  const server = tls.createServer(identity);
  server.on('secureConnection', (socket) => {
    socket.on('error', () => {});
    // Our goodbye, then noise under it.
    socket.end('bye', () => {});
    socket.on('finish', () => raw.write('noise after the end'));
  });
  let raw;
  server.prependListener('connection', (connection) => { raw = connection; });
  const port = await listen(server);
  await new Promise((resolve) => {
    const client = tls.connect({ port, host: '127.0.0.1', ca });
    let data = '';
    client.on('data', (chunk) => { data += chunk; });
    client.on('error', (error) => console.log('error', error.code));
    client.on('close', () => { console.log(data); resolve(); });
  });
  server.close();
})();
""",
    )
    assert out == ["bye"]


def test_half_open_both_ways(program):
    out = check(
        program,
        """
(async () => {
  const server = tls.createServer({ ...identity, allowHalfOpen: true }, (socket) => {
    let data = '';
    socket.on('data', (chunk) => { data += chunk; });
    socket.on('end', () => socket.end(`heard ${data}`));
  });
  const port = await listen(server);
  const client = tls.connect({ port, host: '127.0.0.1', ca, allowHalfOpen: true });
  client.on('data', (chunk) => console.log(String(chunk)));
  client.on('close', () => server.close());
  client.end('this');
})();
""",
    )
    assert out == ["heard this"]


def hello(name: str | None = "a.example", protocols=("h2",)) -> bytes:
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.set_alpn_protocols(list(protocols))
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = context.wrap_bio(incoming, outgoing, server_hostname=name)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return outgoing.read()


def test_client_hello_parser():
    data = hello()
    expected = {"servername": "a.example", "alpn": ["h2"]}
    assert binding._client_hello(data) == expected
    for cut in range(len(data)):
        assert binding._client_hello(data[:cut]) is None
    # One message over many records.
    message = data[5:]
    records = b"".join(
        b"\x16\x03\x01\x00\x07" + message[i : i + 7]
        for i in range(0, len(message) - len(message) % 7, 7)
    )
    rest = message[len(message) - len(message) % 7 :]
    records += b"\x16\x03\x01" + len(rest).to_bytes(2, "big") + rest
    assert binding._client_hello(records) == expected
    assert binding._client_hello(b"GET / HTTP/1.1\r\n\r\n") is False
    assert binding._client_hello(b"\x16\x03\x01\x00\x00") is False
    assert binding._client_hello(b"\x16" * 200_000) is False


def test_damaged_client_hellos_do_not_raise():
    data = hello()
    for at in range(len(data)):
        for value in (0, 255):
            damaged = data[:at] + bytes([value]) + data[at + 1 :]
            found = binding._client_hello(damaged)
            assert found is None or found is False or isinstance(found, dict)


def test_a_handshake_that_comes_a_byte_at_a_time(program):
    out = check(
        program,
        """
(async () => {
  const server = tls.createServer(identity, (socket) => socket.end('hi'));
  const port = await listen(server);
  const slow = net.createServer((near) => {
    const far = net.connect(port, '127.0.0.1');
    near.once('data', (chunk) => {
      for (let i = 0; i < chunk.length; i++) far.write(chunk.subarray(i, i + 1));
      near.pipe(far);
    });
    far.pipe(near);
  });
  const socket = tls.connect({ port: await listen(slow), ca, servername: 'localhost' });
  let text = '';
  socket.on('data', (data) => { text += data; });
  socket.on('close', () => {
    console.log(text, socket.authorized);
    server.close();
    slow.close();
  });
})();
""",
    )
    assert out == ["hi true"]

// What a TLS server and its clients see, printed as JSON. Run by node
// (generate.sh) and by js.node (test_server.py).
'use strict';

const tls = require('tls');
const net = require('net');
const fs = require('fs');
const path = require('path');

const pem = (name) => fs.readFileSync(path.join(__dirname, `${name}.testpem`));
const ca = pem('ca-cert');
const identity = (name) => ({ cert: pem(`${name}-cert`), key: pem(`${name}-key`) });
const results = {};

function described(error) {
  const found = { name: error.name, code: error.code };
  if (String(error.code).startsWith('ERR_SSL_')) found.reason = error.reason;
  else found.message = error.message.replace(/; if the root CA.*$/, '');
  return found;
}

const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});

const closed = (emitter) => new Promise((resolve) => emitter.on('close', resolve));

// One server and one client. The server says who it saw, then ends.
async function run(label, serverOptions, clientOptions = {}, prepare = () => {}) {
  const seen = { server: {}, client: {} };
  results[label] = seen;
  let done;
  const serverDone = new Promise((resolve) => { done = resolve; });
  const server = tls.createServer(serverOptions, (socket) => {
    Object.assign(seen.server, {
      authorized: socket.authorized,
      authorizationError: socket.authorizationError,
      alpn: socket.alpnProtocol,
      servername: socket.servername,
      reused: socket.isSessionReused(),
      peer: socket.getPeerCertificate().subject?.CN ?? null,
      encrypted: socket.encrypted,
      sameServer: socket.server === server,
    });
    socket.on('error', (error) => { seen.server.error = described(error); });
    socket.on('close', done);
    socket.resume();
    socket.end('welcome');
  });
  server.on('tlsClientError', (error, socket) => {
    seen.server.tlsClientError = described(error);
    seen.server.destroyed = socket.destroyed;
    done();
  });
  prepare(server);
  const port = await listen(server);
  const client = tls.connect({ port, host: '127.0.0.1', ca, ...clientOptions });
  const chunks = [];
  client.on('secureConnect', () => {
    Object.assign(seen.client, {
      authorized: client.authorized,
      alpn: client.alpnProtocol,
      subject: client.getPeerCertificate().subject.CN,
      protocol: client.getProtocol(),
    });
  });
  client.on('data', (chunk) => chunks.push(chunk));
  client.on('error', (error) => { seen.client.error = described(error); });
  await Promise.all([closed(client), serverDone]);
  seen.client.data = Buffer.concat(chunks).toString();
  server.close();
  await closed(server);
}

// Sessions are resumed against one server.
async function resumption(label, options) {
  const server = tls.createServer({ ...identity('server'), ...options }, (socket) => {
    seen.push(['server', socket.isSessionReused(), socket.authorized]);
    socket.end('x');
  });
  const seen = results[label] = [];
  const port = await listen(server);
  const context = tls.createSecureContext({ ca, ...identity('client') });
  let session;
  for (let i = 0; i < 3; i++) {
    const client = tls.connect({ port, host: '127.0.0.1', secureContext: context, session });
    client.on('session', (value) => { session = value; });
    client.on('secureConnect', () => seen.push(['client', client.isSessionReused()]));
    client.resume();
    await closed(client);
  }
  server.close();
}

async function main() {
  const server = identity('server');
  await run('plain', server);
  await run('servername', server, { servername: 'localhost' });
  await run('alpn', { ...server, ALPNProtocols: ['h2', 'http/1.1'] }, { ALPNProtocols: ['http/1.1', 'h2'] });
  await run('alpn not spoken', { ...server, ALPNProtocols: ['h2'] }, { ALPNProtocols: ['x'] });
  await run('alpn not asked', { ...server, ALPNProtocols: ['h2'] });
  await run('alpn callback', { ...server, ALPNCallback: ({ protocols }) => protocols[1] }, { ALPNProtocols: ['a', 'b'] });
  await run('alpn callback refuses', { ...server, ALPNCallback: () => undefined }, { ALPNProtocols: ['a'] });
  await run('client certificate', { ...server, ca, requestCert: true }, identity('client'));
  await run('no client certificate', { ...server, ca, requestCert: true });
  await run('no client certificate, not rejected', { ...server, ca, requestCert: true, rejectUnauthorized: false });
  await run('unknown client certificate', { ...server, ca, requestCert: true }, identity('selfsigned'));
  await run('certificate not asked for', { ...server, ca }, identity('client'));
  await run('client refuses', identity('selfsigned'));
  await run('version', { ...server, maxVersion: 'TLSv1.2' }, { minVersion: 'TLSv1.3' });
  await run('no shared cipher', { ...server, ciphers: 'ECDHE-RSA-AES128-GCM-SHA256', maxVersion: 'TLSv1.2' },
    { ciphers: 'ECDHE-RSA-AES256-GCM-SHA384', maxVersion: 'TLSv1.2' });
  await run('no certificate', {});
  await run('ec and rsa', { cert: [pem('server-cert'), pem('ec-cert')], key: [pem('server-key'), pem('ec-key')] });

  const sni = (server_) => {
    server_.addContext('other.example', identity('othername'));
    server_.addContext('*.wild.example', tls.createSecureContext(identity('othername')));
  };
  await run('addContext', server, { servername: 'other.example' }, sni);
  await run('addContext wildcard', server, { servername: 'x.wild.example' }, sni);
  await run('addContext no match', server, { servername: 'localhost' }, sni);
  const callback = (servername, done) => setImmediate(done, null,
    servername === 'other.example' ? tls.createSecureContext(identity('othername')) : undefined);
  await run('SNICallback', { ...server, SNICallback: callback }, { servername: 'other.example' });
  await run('SNICallback default', { ...server, SNICallback: callback }, { servername: 'localhost' });
  await run('SNICallback without a name', { ...server, SNICallback: callback });
  await run('SNICallback fails', {
    ...server, SNICallback: (servername, done) => done(new Error(`no ${servername}`)),
  }, { servername: 'localhost' });
  await run('setSecureContext', server, { servername: 'other.example' },
    (server_) => server_.setSecureContext(identity('othername')));

  await resumption('resumption', {});
  await resumption('resumption with client certificates', { requestCert: true, ca });
  await resumption('resumption on TLS 1.2', { maxVersion: 'TLSv1.2' });

  // A client that says nothing runs out of time.
  {
    const slow = tls.createServer({ ...server, handshakeTimeout: 100 });
    const port = await listen(slow);
    const raw = net.connect(port, '127.0.0.1');
    await new Promise((resolve) => {
      slow.on('tlsClientError', (error) => { results.timeout = described(error); resolve(); });
    });
    raw.destroy();
    slow.close();
  }
  // TLS over a connection we already have, on both sides.
  {
    const plain = net.createServer((raw) => {
      const socket = new tls.TLSSocket(raw, { isServer: true, ...server });
      socket.on('secure', () => socket.end('upgraded'));
      socket.resume();
    });
    const port = await listen(plain);
    const raw = net.connect(port, '127.0.0.1');
    const client = tls.connect({ socket: raw, ca, servername: 'localhost' });
    let data = '';
    client.on('data', (chunk) => { data += chunk; });
    await closed(client);
    results.upgraded = data;
    plain.close();
  }
  console.log(JSON.stringify(results, null, 1));
}

main();

// What a TLS client sees, printed as JSON. Run by node (generate.sh) and by
// js.node (test_client.py), with the ports of server.py as the argument.
'use strict';

const tls = require('tls');
const fs = require('fs');
const path = require('path');

const ports = JSON.parse(process.argv[2]);
const pem = (name) => fs.readFileSync(path.join(__dirname, `${name}.testpem`));
const ca = pem('ca-cert');
const results = {};

// Node adds advice about its own options to some messages.
const words = (message) => message.replace(/; if the root CA.*$/, '');

function described(error) {
  const found = { name: error.name, code: error.code };
  // OpenSSL's text holds addresses and source lines.
  if (!String(error.code).startsWith('ERR_SSL_')) found.message = words(error.message);
  if (error.code === 'ERR_TLS_CERT_ALTNAME_INVALID') {
    found.reason = error.reason;
    found.host = error.host;
  }
  if (error.code === 'ECONNRESET') found.host = error.host;
  if (String(error.code).startsWith('ERR_SSL_')) {
    found.library = error.library;
    found.reason = error.reason;
  }
  return found;
}

// Connect, send `send` if given, and record what happens until the close.
function run(label, port, options = {}, send = 'hello') {
  const seen = { events: [] };
  results[label] = seen;
  return new Promise((resolve) => {
    const socket = tls.connect({ port: ports[port], host: '127.0.0.1', ca, ...options });
    const chunks = [];
    for (const name of ['connect', 'ready', 'secureConnect', 'end', 'close']) {
      socket.on(name, () => seen.events.push(name));
    }
    socket.once('session', () => { seen.session = true; });
    socket.on('secureConnect', () => {
      seen.authorized = socket.authorized;
      seen.authorizationError = socket.authorizationError;
      seen.alpn = socket.alpnProtocol;
      seen.servername = socket.servername;
      seen.protocol = socket.getProtocol();
      seen.cipher = socket.getCipher();
      seen.reused = socket.isSessionReused();
      if (send !== null) {
        socket.write(send);
        if (port === 'half') socket.end();
      }
    });
    socket.on('data', (chunk) => {
      chunks.push(chunk);
      if (port !== 'half' && port !== 'peer' && port !== 'bye') socket.end();
    });
    socket.on('error', (error) => { seen.error = described(error); });
    socket.on('close', () => {
      seen.data = Buffer.concat(chunks).toString();
      resolve(socket);
    });
  });
}

function certificate(cert) {
  if (cert === null || cert.subject === undefined) return cert;
  const found = {};
  for (const key of ['subject', 'issuer', 'subjectaltname', 'ca', 'modulus',
    'exponent', 'bits', 'fingerprint', 'fingerprint256', 'serialNumber',
    'ext_key_usage', 'asn1Curve', 'nistCurve', 'valid_from', 'valid_to']) {
    found[key] = cert[key];
  }
  found.keys = Object.keys(cert);
  found.pubkey = cert.pubkey && cert.pubkey.toString('base64');
  found.raw = cert.raw.length;
  return found;
}

async function certificates() {
  for (const port of ['ok', 'ec', 'chain']) {
    await new Promise((resolve) => {
      const socket = tls.connect({ port: ports[port], host: '127.0.0.1', ca }, () => {
        const chain = [];
        let cert = socket.getPeerCertificate(true);
        while (cert && !chain.includes(cert)) {
          chain.push(cert);
          cert = cert.issuerCertificate;
        }
        results[`certificate ${port}`] = {
          leaf: certificate(socket.getPeerCertificate()),
          chain: chain.map((item) => item.subject.CN),
          rootIsItsOwn: chain.at(-1).issuerCertificate === chain.at(-1),
          own: socket.getCertificate(),
        };
        socket.end();
      });
      socket.on('close', () => {
        results[`after close ${port}`] = [socket.getPeerCertificate(), socket.getCipher(), socket.getProtocol()];
        resolve();
      });
      socket.resume();
    });
  }
}

async function sessions() {
  let session;
  let context = tls.createSecureContext({ ca });
  const connect = (label, options) => new Promise((resolve) => {
    const socket = tls.connect({ port: ports.ok, host: '127.0.0.1', secureContext: context, ...options });
    let reused;
    let authorized;
    socket.on('session', (value) => { session = value; });
    socket.on('secureConnect', () => {
      reused = socket.isSessionReused();
      authorized = socket.authorized;
      socket.write('x');
    });
    socket.on('data', () => socket.end());
    socket.on('close', () => {
      results[label] = { reused, authorized, session: Buffer.isBuffer(session) };
      resolve();
    });
  });
  await connect('session first', {});
  await connect('session again', { session });
}

async function main() {
  await run('ok', 'ok');
  await run('servername', 'ok', { servername: 'localhost' });
  await run('host name', 'ok', { host: 'localhost' });
  await run('no ca', 'ok', { ca: undefined });
  await run('no ca, not rejected', 'ok', { ca: undefined, rejectUnauthorized: false });
  await run('wrong ca', 'ok', { ca: pem('inter-cert') });
  await run('ca, not rejected', 'ok', { rejectUnauthorized: false });
  await run('self-signed', 'selfsigned');
  await run('self-signed, not rejected', 'selfsigned', { rejectUnauthorized: false });
  await run('self-signed as ca', 'selfsigned', { ca: pem('selfsigned-cert') });
  await run('expired', 'expired');
  await run('expired, not rejected', 'expired', { rejectUnauthorized: false });
  await run('other name', 'othername');
  await run('other name, not rejected', 'othername', { rejectUnauthorized: false });
  await run('other name asked', 'othername', { servername: 'other.example' });
  await run('wildcard', 'othername', { servername: 'a.wild.example' });
  await run('own check refuses', 'ok', {
    checkServerIdentity: (host, cert) => new Error(`no ${host} ${cert.subject.CN}`),
  });
  await run('own check accepts', 'othername', { checkServerIdentity: () => undefined });
  await run('chain', 'chain');
  await run('chain, no ca', 'chain', { ca: undefined });
  await run('ec', 'ec');
  await run('alpn', 'alpn', { ALPNProtocols: ['http/1.1', 'x'] });
  await run('alpn as buffer', 'alpn', { ALPNProtocols: Buffer.from('\x02h2') });
  await run('alpn not spoken', 'ok', { ALPNProtocols: ['x'] });
  await run('tls 1.2', 'old', { ciphers: 'ECDHE-RSA-AES128-GCM-SHA256' });
  await run('version refused', 'old', { minVersion: 'TLSv1.3' });
  await run('client certificate', 'peer', { cert: pem('client-cert'), key: pem('client-key') }, null);
  await run('encrypted key', 'peer', { cert: pem('server-cert'), key: pem('server-key-encrypted'), passphrase: 'test-only' }, null);
  await run('no client certificate', 'peer', {}, null);
  await run('half close', 'half', {}, 'x'.repeat(100000));
  await run('server ends first', 'bye', {}, null);
  await run('not tls', 'plain');
  await run('closed early', 'silent', { host: '127.0.0.1' });
  await certificates();
  await sessions();
  console.log(JSON.stringify(results, null, 1));
}

main();

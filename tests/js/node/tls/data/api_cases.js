// The parts of `tls` that need no connection, printed as JSON.
'use strict';

const tls = require('tls');
const fs = require('fs');
const path = require('path');

const pem = (name) => fs.readFileSync(path.join(__dirname, `${name}.testpem`));
const results = {};

function outcome(run) {
  try {
    const value = run();
    return value === undefined ? 'undefined' : value;
  } catch (error) {
    return [error.name, error.code ?? null, error.message];
  }
}

const san = (names, cn) => ({ subject: cn === undefined ? {} : { CN: cn }, subjectaltname: names });
const identities = [
  ['a.example', san('DNS:a.example')],
  ['A.Example', san('DNS:a.example')],
  ['a.example.', san('DNS:A.example.')],
  ['b.wild.example', san('DNS:*.wild.example')],
  ['a.b.wild.example', san('DNS:*.wild.example')],
  ['wild.example', san('DNS:*.wild.example')],
  ['foo.com', san('DNS:*.com')],
  ['fab.example.com', san('DNS:f*b.example.com')],
  ['fab.example.com', san('DNS:*a*.example.com')],
  ['xn--abc.example.com', san('DNS:x*.example.com')],
  ['xn--abc.example.com', san('DNS:*.example.com')],
  ['a.xn--abc.example.com', san('DNS:a.xn--abc.example.com')],
  ['1.2.3.4', san('DNS:1.2.3.4')],
  ['1.2.3.4', san('IP Address:1.2.3.4')],
  ['::1', san('IP Address:0:0:0:0:0:0:0:1')],
  ['2001:db8::a', san('IP Address:2001:DB8:0:0:0:0:0:A')],
  ['::1', san('DNS:x.y')],
  ['a.example', san(undefined, 'a.example')],
  ['a.example', san(undefined, ['b.example', 'a.example'])],
  ['c.example', san(undefined, ['b.example', 'a.example'])],
  ['a.example', san(undefined, undefined)],
  ['a.example', san('DNS:b.example', 'a.example')],
  ['a.example', san('email:x@y', 'a.example')],
  ['a.example', {}],
  ['a.example', san('DNS:a..example')],
  ['a.example', san('DNS:"x, DNS:a.example"')],
  ['a.example', san('DNS:b.example, DNS:a.example')],
];
results.identities = identities.map(([host, cert]) => {
  const error = tls.checkServerIdentity(host, cert);
  return error ? [error.code, error.message, error.reason, error.host] : null;
});

const contexts = {
  'bad ca': { ca: 'garbage' },
  'bad key': { cert: pem('server-cert'), key: 'garbage' },
  'bad cert': { cert: 'garbage' },
  'other key': { cert: pem('server-cert'), key: pem('client-key') },
  'no passphrase': { cert: pem('server-cert'), key: pem('server-key-encrypted') },
  'wrong passphrase': { cert: pem('server-cert'), key: pem('server-key-encrypted'), passphrase: 'x' },
  'passphrase': { cert: pem('server-cert'), key: pem('server-key-encrypted'), passphrase: 'test-only' },
  'key object': { cert: pem('server-cert'), key: [{ pem: pem('server-key-encrypted'), passphrase: 'test-only' }] },
  'no cipher': { ciphers: 'nope' },
  'minimum': { minVersion: 'x' },
  'maximum': { maxVersion: 'SSLv3' },
  'method and version': { secureProtocol: 'TLSv1_2_method', minVersion: 'TLSv1.2' },
  'method': { secureProtocol: 'x' },
  'old method': { secureProtocol: 'SSLv3_method' },
  'key type': { key: 5 },
  'ca type': { ca: {} },
  'cert type': { cert: [5] },
  'ciphers type': { ciphers: 5 },
  'curve': { ecdhCurve: 'nope' },
  'typed array': { ca: new Uint8Array(pem('ca-cert')) },
};
for (const [name, options] of Object.entries(contexts)) {
  results[name] = outcome(() => { tls.createSecureContext(options); return 'ok'; });
}

results.alpn = [
  ['h2', 'http/1.1'], [], ['a'.repeat(256)], [1], Buffer.from('\x02h2'), 'h2',
].map((protocols) => outcome(() => {
  const out = {};
  tls.convertALPNProtocols(protocols, out);
  return out.ALPNProtocols === undefined ? null : out.ALPNProtocols.toString('hex');
}));

results.connect = [
  [5], ['x', 'y'], [{ port: -1 }], [{}], [{ port: 1, checkServerIdentity: 5 }],
].map((args) => outcome(() => {
  tls.connect(...args).on('error', () => {}).destroy();
  return 'ok';
}));

results.defaults = [tls.DEFAULT_MIN_VERSION, tls.DEFAULT_MAX_VERSION,
  tls.DEFAULT_ECDH_CURVE, tls.CLIENT_RENEG_LIMIT, tls.CLIENT_RENEG_WINDOW];

const before = tls.connect({ port: 1, host: '127.0.0.1' });
results.before = [before.connecting, before.pending, before.readyState,
  before.authorized, before.encrypted, before.alpnProtocol, before.servername,
  before.getPeerCertificate(), before.getCipher() ?? 'undefined',
  before.isSessionReused(), before.getSession() ?? 'undefined',
  before instanceof require('net').Socket];
before.on('error', (error) => {
  results.refused = [error.code, error.message.replace(/:\d+$/, ''), Object.keys(error)];
  before.on('close', () => console.log(JSON.stringify(results, null, 1)));
});

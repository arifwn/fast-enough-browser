// What `https` clients and servers see, printed as JSON. Run by node
// (generate.sh) and by js.node (test_https.py).
'use strict';

const https = require('https');
const tls = require('tls');
const net = require('net');
const fs = require('fs');
const path = require('path');

const pem = (name) => fs.readFileSync(path.join(__dirname, `${name}.testpem`));
const ca = pem('ca-cert');
const identity = (name) => ({ cert: pem(`${name}-cert`), key: pem(`${name}-key`) });
const results = {};

const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});
const stopped = (server) => new Promise((resolve) => server.close(resolve));

// One request. Says what came back and which socket carried it.
function send(options, body) {
  return new Promise((resolve) => {
    const seen = {};
    const request = https.request(options, (response) => {
      let data = '';
      seen.status = response.statusCode;
      seen.authorized = response.socket.authorized;
      response.setEncoding('utf8');
      response.on('data', (chunk) => { data += chunk; });
      response.on('end', () => { seen.data = data; });
    });
    request.on('socket', (socket) => { seen.socket = socket; });
    request.on('error', (error) => { seen.error = error.code ?? error.message; });
    request.on('close', () => {
      seen.reusedSocket = request.reusedSocket;
      // The socket is back in the pool a turn later.
      setImmediate(() => resolve(seen));
    });
    request.end(body);
  });
}

async function main() {
  const server = https.createServer(identity('server'), (request, response) => {
    let body = '';
    request.on('data', (chunk) => { body += chunk; });
    request.on('end', () => {
      const { socket } = request;
      response.setHeader('content-type', 'text/plain');
      response.end([
        request.method, request.url, request.headers.host.split(':')[0],
        socket.encrypted, socket.alpnProtocol, socket.servername,
        socket.isSessionReused(), body,
      ].join(' '));
    });
  });
  const port = await listen(server);
  const base = { host: '127.0.0.1', port, ca };
  const sockets = [];
  const record = async (label, options, body) => {
    const seen = await send(options, body);
    let which = sockets.indexOf(seen.socket);
    if (which === -1) which = sockets.push(seen.socket) - 1;
    seen.socket = which;
    results[label] = seen;
  };

  // The global agent keeps the connection for requests like it only.
  await record('first', { ...base, path: '/a' });
  await record('again', { ...base, path: '/b', method: 'POST' }, 'a body');
  await record('unchecked', { ...base, rejectUnauthorized: false });
  await record('checked again', base);
  await record('unchecked, other ca',
               { ...base, ca: undefined, rejectUnauthorized: false });
  await record('other ca', { ...base, ca: pem('selfsigned-cert') });
  await record('no ca', { ...base, ca: undefined });
  await record('other name', { ...base, servername: 'wrong.example' });
  await record('other host header', { ...base, headers: { host: 'wrong.example' } });
  await record('good host header', { ...base, headers: { host: 'localhost' } });
  await record('lowest version', { ...base, minVersion: 'TLSv1.3' });
  await record('protocols', { ...base, ALPNProtocols: ['http/1.1'] });
  await record('own check', { ...base, checkServerIdentity: () => undefined });
  const same = () => undefined;
  await record('same own check', { ...base, checkServerIdentity: same });
  await record('same own check again', { ...base, checkServerIdentity: same });
  await record('own check refusing',
               { ...base, checkServerIdentity: () => new Error('not this one') });
  await record('after it all', base);

  // Sessions, for connections that are not kept.
  const agent = new https.Agent();
  await record('new session', { ...base, agent });
  await record('resumed session', { ...base, agent });
  await record('other options, other session',
               { ...base, agent, rejectUnauthorized: false });
  await record('no agent', { ...base, agent: false });
  const none = new https.Agent({ maxCachedSessions: 0 });
  await record('no cache', { ...base, agent: none });
  await record('no cache again', { ...base, agent: none });

  // An agent's own options count over the request's.
  const loose = new https.Agent({ keepAlive: true, rejectUnauthorized: false });
  await record('agent option', { host: '127.0.0.1', port, agent: loose });

  results.url = await new Promise((resolve) => {
    https.get(`https://127.0.0.1:${port}/from-url?q=1`, { ca }, (response) => {
      let data = '';
      response.on('data', (chunk) => { data += chunk; });
      response.on('end', () => resolve(data));
    });
  });

  const names = [
    { host: 'a', port: 1 },
    { host: 'a', port: 1, key: 'k', passphrase: 'p' },
    { host: 'a', port: 1, ca: 'x', servername: 's', rejectUnauthorized: false },
    { host: 'a', port: 1, servername: 'a', ALPNProtocols: ['a'],
      key: Buffer.from('k'), minVersion: 'TLSv1.2', secureOptions: 0 },
  ];
  results.names = names.map((options) => https.globalAgent.getName(options));
  results.defaults = {
    keys: Object.keys(https),
    port: https.globalAgent.defaultPort,
    protocol: https.globalAgent.protocol,
    keepAlive: https.globalAgent.keepAlive,
    sessions: https.globalAgent.maxCachedSessions,
    server: server instanceof tls.Server && server instanceof https.Server,
  };
  https.globalAgent.destroy();
  loose.destroy();
  await stopped(server);

  // A server that asks who is there.
  const asking = https.createServer(
    { ...identity('server'), ca, requestCert: true },
    (request, response) => {
      response.end(request.socket.getPeerCertificate().subject.CN);
    });
  const askingPort = await listen(asking);
  await record('client certificate',
               { ...base, port: askingPort, agent: false, ...identity('client') });
  await record('no client certificate', { ...base, port: askingPort, agent: false });
  await stopped(asking);

  // What is not TLS does not stop a server.
  const plain = https.createServer(identity('server'));
  const clientErrors = [];
  plain.on('clientError', (error, socket) => {
    clientErrors.push(error.code.startsWith('ERR_SSL_'));
    socket.destroy();
  });
  const silent = https.createServer(identity('server'));
  for (const [label, target] of [['with clientError', plain], ['without', silent]]) {
    const where = await listen(target);
    await new Promise((resolve) => {
      const raw = net.connect(where, '127.0.0.1', () => {
        raw.write('GET / HTTP/1.1\r\n\r\n');
      });
      raw.on('error', () => {});
      raw.on('close', resolve);
      raw.resume();
    });
    results[label] = clientErrors.splice(0);
    await stopped(target);
  }
  for (const each of Object.values(results)) {
    if (each.socket?.destroyed !== undefined) delete each.socket;
  }
  console.log(JSON.stringify(results, null, 1));
}

main();

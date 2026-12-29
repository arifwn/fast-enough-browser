// The server, both ends in JS: raw bytes through `net`, and `http` clients.
'use strict';
const http = require('http');
const net = require('net');

const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Send `pieces` as they are, give everything that comes until the end.
function raw(port, ...pieces) {
  return new Promise((resolve) => {
    let got = '';
    const socket = net.connect(port, '127.0.0.1', async () => {
      for (const piece of pieces) {
        socket.write(piece, 'latin1');
        await sleep(10);
      }
    });
    socket.setEncoding('latin1');
    socket.on('data', (d) => { got += d; });
    socket.on('error', (e) => { got += `[${e.code}]`; });
    socket.on('close', () => resolve(
      JSON.stringify(got.replace(/Date: [^\r]+/g, 'Date: D'))));
  });
}

function handler(req, res) {
  const chunks = [];
  req.on('data', (d) => chunks.push(d));
  req.on('end', () => {
    const body = Buffer.concat(chunks).toString();
    switch (req.url) {
      case '/plain': res.end('hello'); break;
      case '/write':
        res.write('one');
        res.write('two', () => {});
        res.end('three');
        break;
      case '/head':
        res.writeHead(201, 'Made', { 'X-A': '1', 'x-b': ['2', '3'] });
        res.end('made');
        break;
      case '/both':
        res.setHeader('X-Set', 'a');
        res.setHeader('X-Over', 'a');
        res.setHeader('Set-Cookie', ['a=1', 'b=2']);
        res.writeHead(200, ['x-over', 'b', 'X-New', 'c']);
        res.end();
        break;
      case '/204': res.statusCode = 204; res.end('ignored'); break;
      case '/304': res.writeHead(304); res.end(); break;
      case '/empty': res.end(); break;
      case '/length':
        res.setHeader('Content-Length', 4);
        res.write('ab');
        res.end('cd');
        break;
      case '/nodate': res.sendDate = false; res.end('x'); break;
      case '/close':
        res.setHeader('Connection', 'close');
        res.end('bye');
        break;
      case '/trailers':
        res.writeHead(200, { Trailer: 'X-Sum' });
        res.write('data');
        res.addTrailers({ 'X-Sum': '4' });
        res.end();
        break;
      case '/flush':
        res.flushHeaders();
        setTimeout(() => res.end('later'), 10);
        break;
      case '/hints':
        res.writeEarlyHints({ link: '</a.css>; rel=preload', 'x-h': '1' });
        res.writeEarlyHints({ link: ['</b>; rel=next', '</c>; rel=prev'] });
        res.writeProcessing();
        res.end('hinted');
        break;
      case '/slow':
        setTimeout(() => res.end(`slow ${req.method}`), 30);
        break;
      default:
        res.end(JSON.stringify([req.method, req.url, req.httpVersion,
                                req.headers, req.trailers, body]));
    }
  });
}

const get = (path, rest = '') =>
  `GET ${path} HTTP/1.1\r\nHost: h\r\n${rest}\r\n`;
const last = (path) => get(path, 'Connection: close\r\n');

async function main() {
  const server = http.createServer(handler);
  const port = await listen(server);
  console.log(server.timeout, server.requestTimeout, server.headersTimeout,
              server.keepAliveTimeout, server.maxHeadersCount,
              server.maxRequestsPerSocket, server.requireHostHeader);
  const show = async (...pieces) => console.log(await raw(port, ...pieces));

  for (const path of ['/plain', '/write', '/head', '/both', '/204', '/304',
                      '/empty', '/length', '/nodate', '/close', '/trailers',
                      '/flush', '/hints']) {
    await show(last(path));
  }
  await show(`HEAD /plain HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n`);
  await show(`HEAD /write HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n`);
  await show('GET /plain HTTP/1.0\r\n\r\n');
  await show('GET /write HTTP/1.0\r\nConnection: keep-alive\r\n\r\n',
             'GET /plain HTTP/1.0\r\n\r\n');
  await show('GET /write HTTP/1.0\r\nTE: chunked\r\n\r\n');
  // Keep-alive and pipelining: in order, though the first is slower.
  await show(get('/slow') + get('/plain') + last('/write'));
  await show(get('/plain'), get('/plain'), last('/plain'));
  await show('POST /p HTTP/1.1\r\nHost: h\r\nContent-Length: 6\r\n' +
             'Connection: close\r\n\r\nabc', 'def');
  await show('POST /p HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n' +
             'Connection: close\r\n\r\n', '3\r\nabc\r\n0\r\nT: 1\r\n\r\n');
  // Errors the parser finds.
  await show('BAD / HTTP/1.1\r\n\r\n');
  await show('GET / HTTP/1.1\r\nHost : h\r\n\r\n');
  await show('POST / HTTP/1.1\r\nHost: h\r\nContent-Length: 1\r\n' +
             'Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n');
  await show(`GET / HTTP/1.1\r\nHost: h\r\nX: ${'a'.repeat(17000)}\r\n\r\n`);
  await show('GET / HTTP/1.1\r\n\r\n');
  await show(last('/plain') + 'GET / HTTP/1.1\r\n\r\n');
  await show(get('/plain') + 'nonsense\r\n\r\n');
  await show('GET / HTTP/1.1\r\nHost: h\r\nExpect: nothing\r\n' +
             'Connection: close\r\n\r\n');
  await show('POST /p HTTP/1.1\r\nHost: h\r\nExpect: 100-continue\r\n' +
             'Content-Length: 1\r\nConnection: close\r\n\r\n', 'x');
  // An upgrade nobody takes is an ordinary request.
  await show('GET /plain HTTP/1.1\r\nHost: h\r\nConnection: Upgrade\r\n' +
             'Upgrade: x\r\n\r\n' + last('/plain'));
  await show('CONNECT a:1 HTTP/1.1\r\nHost: h\r\n\r\n');
  server.close();

  // clientError, checkContinue, checkExpectation, upgrade, connect.
  const events = http.createServer(handler);
  events.on('clientError', (error, socket) => {
    console.log('clientError', error.code, error.message, error.bytesParsed,
                error.rawPacket?.length);
    socket.end('no\r\n');
  });
  events.on('checkContinue', (req, res) => {
    console.log('checkContinue', req.url);
    res.writeContinue();
    handler(req, res);
  });
  events.on('checkExpectation', (req, res) => {
    console.log('checkExpectation', req.headers.expect);
    res.end('fine');
  });
  events.on('upgrade', (req, socket, head) => {
    console.log('upgrade', req.method, req.headers.upgrade, String(head),
                req.upgrade);
    socket.write('HTTP/1.1 101 S\r\n\r\n');
    socket.on('data', (d) => socket.end(String(d).toUpperCase()));
  });
  events.on('connect', (req, socket, head) => {
    console.log('connect', req.method, req.url, String(head));
    socket.end('HTTP/1.1 200 OK\r\n\r\ntunnel');
  });
  const other = await listen(events);
  console.log(await raw(other, 'BAD\r\n\r\n'));
  console.log(await raw(other, 'POST /p HTTP/1.1\r\nHost: h\r\n' +
    'Expect: 100-continue\r\nContent-Length: 1\r\nConnection: close\r\n\r\n',
                        'x'));
  console.log(await raw(other, 'GET / HTTP/1.1\r\nHost: h\r\n' +
    'Expect: x\r\nConnection: close\r\n\r\n'));
  console.log(await raw(other, 'GET / HTTP/1.1\r\nHost: h\r\n' +
    'Connection: Upgrade\r\nUpgrade: shout\r\n\r\nfirst', 'abc'));
  console.log(await raw(other, 'CONNECT a:1 HTTP/1.1\r\nHost: h\r\n\r\nhi'));
  events.close();

  // Limits.
  const limited = http.createServer(
    { maxHeaderSize: 80, requireHostHeader: false, joinDuplicateHeaders: true },
    handler);
  limited.maxRequestsPerSocket = 2;
  limited.maxHeadersCount = 2;
  limited.on('dropRequest', (req) => console.log('dropRequest', req.url));
  const third = await listen(limited);
  console.log(await raw(third, get('/plain') + get('/plain') + get('/plain') +
                        last('/plain')));
  console.log(await raw(third, 'GET /x HTTP/1.1\r\nA: 1\r\nA: 2\r\nB: 3\r\n' +
                        'Connection: close\r\n\r\n'));
  console.log(await raw(third, `GET / HTTP/1.1\r\nX: ${'a'.repeat(90)}\r\n`));
  limited.close();

  for (const options of [{ headersTimeout: 10, requestTimeout: 5 },
                         { requestTimeout: -1 }, { keepAliveTimeout: 1.5 },
                         { maxHeaderSize: '1' }, { requireHostHeader: 1 }]) {
    try {
      http.createServer(options);
    } catch (error) {
      console.log(error.code, error.message);
    }
  }
}

main();

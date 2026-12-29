// The client against peers.py (PORT): each step prints what Node prints.
'use strict';
const http = require('http');
const port = Number(process.env.PORT);

function read(res) {
  return new Promise((resolve, reject) => {
    let body = '';
    res.setEncoding('utf8');
    res.on('data', (d) => { body += d; });
    res.on('end', () => resolve(body));
    res.on('error', reject);
  });
}

function request(path, options = {}, body) {
  return new Promise((resolve) => {
    const events = [];
    const req = http.request({ port, path, ...options });
    const closed = new Promise((ok) => req.once('close', ok));
    const done = (text) => closed.then(
      () => resolve([...events, text].join(' | ')));
    req.on('socket', () => events.push(`socket reused=${req.reusedSocket}`));
    req.on('finish', () => events.push('finish'));
    req.on('continue', () => events.push('continue'));
    req.on('information', (info) => {
      events.push(`info ${info.statusCode} ${info.statusMessage} ` +
                  JSON.stringify(info.headers));
    });
    req.on('error', (e) => done(`error ${e.code} ${e.message}`));
    req.on('response', (res) => {
      events.push(`response ${res.statusCode} ${res.statusMessage} ` +
                  `${res.httpVersion}`);
      read(res).then(
        (text) => done(`body ${JSON.stringify(text)} ${res.complete} ` +
                       JSON.stringify(res.trailers)),
        (e) => done(`res error ${e.code} ${e.message} ${res.complete}`));
    });
    if (typeof body === 'function') body(req);
    else req.end(body);
  });
}

async function main() {
  const show = async (...args) => console.log(await request(...args));

  await show('/echo');
  await show('/echo', { method: 'post' }, 'body');
  await show('/echo', { method: 'POST' }, (req) => {
    req.write('a');
    req.write('bc');
    req.end('d');
  });
  await show('/echo', { method: 'PUT' }, (req) => {
    req.write('one', () => console.log('written'));
    req.cork();
    req.write('two');
    req.write('three');
    req.uncork();
    req.end(() => console.log('ended'));
  });
  await show('/echo', { method: 'POST' }, (req) => req.end());
  await show('/echo', { method: 'DELETE' }, (req) => req.end('x'));
  await show('/echo', { method: 'GET' }, (req) => {
    req.write('ignored');
    req.end();
  });
  await show('/echo', {
    headers: { 'X-One': '1', 'x-list': ['a', 'b'], cookie: ['c=1', 'd=2'] },
    auth: 'user:päss',
    setHost: false,
  });
  await show('/echo', { headers: ['A', '1', 'a', '2', 'Host', 'h'] });
  await show('/echo', { method: 'POST' }, (req) => {
    req.setHeader('Content-Type', 'text/plain');
    req.appendHeader('X-Two', '1');
    req.appendHeader('x-two', ['2', '3']);
    console.log(req.getHeader('content-type'), req.getHeaderNames(),
                req.getRawHeaderNames(), req.hasHeader('X-TWO'));
    req.setHeader('X-Gone', 'y');
    req.removeHeader('x-gone');
    req.end(Buffer.from([0xc3, 0xa9]));
    console.log(req.headersSent, req.writableEnded, Object.keys(req.getHeaders()));
    try {
      req.setHeader('late', '1');
    } catch (error) {
      console.log(error.code, error.message);
    }
    req.write('late', (e) => console.log('write after end', e.code));
    req.on('error', () => {});
  });
  await show('/echo', { method: 'POST', agent: false }, (req) => {
    req.write('é€', 'latin1');
    req.addTrailers({ 'X-T': 'v' });
    req.end('z', 'ascii');
  });
  await show('/echo', { headers: { connection: 'close' } });

  await show('/chunked');
  await show('/eof');
  await show('/close');
  await show('/nocontent');
  await show('/notmodified');
  await show('/x', { method: 'HEAD' });
  await show('/missing');
  await show('/early');
  await show('/expect', { method: 'POST', headers: { expect: '100-continue' } },
             (req) => req.on('continue', () => req.end('after continue')));
  await show('/hangup');
  await show('/short');
  await show('/bad');
  await show('/extra');
  await show('/count');
  await show('/slow', { timeout: 50 }, (req) => {
    req.on('timeout', () => {
      console.log('timeout');
      req.destroy();
    });
    req.end();
  });
  await show('/slow', {}, (req) => {
    req.setTimeout(50, () => req.destroy(new Error('took too long')));
    req.end();
  });
  await show('/slow', {}, (req) => {
    req.on('abort', () => console.log('abort event'));
    req.end(() => req.abort());
  });
  await show('/count', {}, (req) => {
    req.destroy();
  });
  const controller = new AbortController();
  await show('/slow', { signal: controller.signal }, (req) => {
    req.end(() => controller.abort());
  });
  await show('/count', { signal: AbortSignal.abort() });

  const res = await new Promise((resolve) => {
    http.get(`http://127.0.0.1:${port}/headers`, resolve);
  });
  console.log(res.headers['set-cookie'], res.headers['x-a'],
              res.headers['content-type'], res.headersDistinct['x-a']);
  await read(res);
  const viaUrl = await new Promise((resolve) => {
    http.get(new URL(`http://u:p@localhost:${port}/echo?q=1`), resolve);
  });
  console.log(JSON.stringify(await read(viaUrl)));

  for (const [name, path] of [['upgrade', '/upgrade'], ['connect', 'a:1']]) {
    await new Promise((resolve) => {
      const req = http.request({
        port, path, method: name === 'connect' ? 'CONNECT' : 'GET',
        headers: name === 'upgrade'
          ? { Connection: 'Upgrade', Upgrade: 'shout' } : {},
      });
      req.on('response', () => console.log('no response expected'));
      req.on(name, (res, socket, head) => {
        console.log(name, res.statusCode, res.statusMessage, String(head),
                    res.upgrade);
        socket.on('data', (d) => {
          console.log('tunnel', String(d));
          socket.end();
        });
        socket.on('close', resolve);
        socket.write('abc');
      });
      req.on('close', () => console.log('request closed'));
      req.end();
    });
  }
}

main();

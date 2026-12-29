// Timeouts, closing, aborts and the events around them, both ends in JS.
'use strict';
const http = require('http');
const net = require('net');

const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function raw(port, piece) {
  return new Promise((resolve) => {
    let got = '';
    const socket = net.connect(port, '127.0.0.1', () => {
      if (piece) socket.write(piece);
    });
    socket.on('data', (d) => { got += d; });
    socket.on('close', () => resolve(
      JSON.stringify(got.replace(/Date: [^\r]+/g, 'Date: D'))));
  });
}

const get = (options) => new Promise((resolve) => {
  const req = http.get(options, (res) => {
    let body = '';
    res.on('data', (d) => { body += d; });
    res.on('end', () => resolve(`${res.statusCode} ${body}`));
    res.on('error', (e) => resolve(`res ${e.code} ${e.message}`));
  });
  req.on('error', (e) => resolve(`req ${e.code} ${e.message}`));
});

async function timeouts() {
  const server = http.createServer(
    { headersTimeout: 60, requestTimeout: 200, connectionsCheckingInterval: 20 },
    (req, res) => { req.resume(); req.on('end', () => res.end('ok')); });
  const port = await listen(server);
  console.log(await raw(port, ''));
  console.log(await raw(port, 'GET / HTTP/1.1\r\nHost: h\r\n'));
  console.log(await raw(port,
                        'POST / HTTP/1.1\r\nHost: h\r\nContent-Length: 2\r\n\r\n'));
  server.close();

  const idle = http.createServer({ keepAliveTimeout: 100,
                                   keepAliveTimeoutBuffer: 0 },
                                 (req, res) => res.end('k'));
  const second = await listen(idle);
  console.log(await raw(second, 'GET / HTTP/1.1\r\nHost: h\r\n\r\n'));
  idle.close();

  const slow = http.createServer(() => {});
  slow.setTimeout(50, (socket) => {
    console.log('server timeout', typeof socket.write);
    socket.destroy();
  });
  const third = await listen(slow);
  console.log(await get({ port: third }));
  slow.close();
  const each = http.createServer((req, res) => {
    res.setTimeout(50, () => {
      console.log('response timeout');
      res.end('late');
    });
  });
  const fourth = await listen(each);
  console.log(await get({ port: fourth }));
  each.close();
}

async function closing() {
  let arrived;
  const waiting = new Promise((resolve) => { arrived = resolve; });
  const server = http.createServer((req, res) => {
    if (req.url === '/wait') {
      arrived();
      setTimeout(() => res.end('waited'), 500);
    } else {
      res.end('now');
    }
  });
  const closed = new Promise((resolve) => server.on('close', resolve));
  const port = await listen(server);
  const agent = new http.Agent({ keepAlive: true });
  console.log(await get({ port, agent }));
  const silent = raw(port, '');
  const busy = get({ port, path: '/wait' , agent: false });
  await waiting;
  server.close();
  console.log('silent', await silent);
  // Which of these two is first is a matter of timing.
  console.log(await busy);
  await closed;
  console.log('server closed');
  agent.destroy();

  let came;
  const request = new Promise((resolve) => { came = resolve; });
  const again = http.createServer(() => came());
  const second = await listen(again);
  const pending = get({ port: second, agent: false });
  await request;
  again.closeIdleConnections();
  console.log('still there', again.listening);
  again.closeAllConnections();
  console.log(await pending);
  again.close();
}

async function aborts() {
  const log = [];
  let seen;
  const server = http.createServer((req, res) => {
    req.on('aborted', () => log.push('server req aborted'));
    req.on('error', (e) => log.push(`server req error ${e.code} ${e.message}`));
    req.on('close', () => log.push(`server req close ${req.complete}`));
    res.on('close', () => {
      log.push(`server res close ${res.writableFinished}`);
      seen();
    });
    res.on('finish', () => log.push('server res finish'));
    req.on('data', () => {});
    if (req.url === '/half') {
      res.writeHead(200, { 'content-length': 10 });
      res.write('abc');
    }
    if (req.url === '/destroy') {
      res.write('abc', () => setTimeout(() => res.destroy(), 20));
    }
    if (req.url === '/socket') res.socket.destroy();
  });
  const port = await listen(server);
  const run = async (name, start) => {
    log.length = 0;
    const done = new Promise((resolve) => { seen = resolve; });
    const client = await start();
    await done;
    await sleep(20);
    console.log(name, client, log);
  };
  await run('client gives up mid-body', () => new Promise((resolve) => {
    const req = http.request({ port, method: 'POST' });
    req.on('error', (e) => resolve(`${e.code} ${e.message}`));
    req.write('part', () => setTimeout(() => {
      req.destroy();
      resolve('destroyed');
    }, 20));
  }));
  await run('client gives up on the response', () => new Promise((resolve) => {
    const req = http.get({ port, path: '/half', agent: false }, (res) => {
      res.on('data', () => req.destroy());
      res.on('aborted', () => resolve('aborted'));
    });
  }));
  await run('server destroys after headers', () => new Promise((resolve) => {
    const events = [];
    const req = http.get({ port, path: '/destroy', agent: false }, (res) => {
      res.on('data', (d) => events.push(String(d)));
      res.on('aborted', () => events.push('aborted'));
      res.on('error', (e) => events.push(`${e.code} ${e.message}`));
      res.on('close', () => events.push(`close ${res.complete}`));
    });
    req.on('close', () => setTimeout(() => resolve(events.join(', ')), 5));
  }));
  await run('server destroys at once', () => get({ port, path: '/socket',
                                                    agent: false }));
  server.close();
}

async function signals() {
  const server = http.createServer((req, res) => {
    req.signal.addEventListener('abort', () => console.log('request signal'));
    res.write('x');
  });
  const port = await listen(server);
  await new Promise((resolve) => {
    const controller = new AbortController();
    const req = http.get({ port, signal: controller.signal }, (res) => {
      res.on('data', () => controller.abort());
      res.on('error', (e) => console.log('res', e.code, e.message));
    });
    req.on('error', (e) => console.log('req', e.name, e.code));
    req.on('close', () => setTimeout(resolve, 30));
  });
  server.close();
}

async function rejections() {
  const server = http.createServer(async () => {
    throw new Error('async handler');
  });
  require('events').captureRejections = false;
  const caught = new Promise((resolve) => {
    process.once('unhandledRejection', (e) => resolve(e.message));
  });
  const port = await listen(server);
  const req = http.get({ port, agent: false });
  req.on('error', () => {});
  console.log('unhandled', await caught);
  req.destroy();
  server.close();
}

async function main() {
  await timeouts();
  await closing();
  await aborts();
  await signals();
  await rejections();
}

main();

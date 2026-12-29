// Large bodies, pipeline, bodies nobody reads, and failures after the head.
'use strict';
const http = require('http');
const { pipeline, Readable, Writable, Transform } = require('stream');
const net = require('net');

const listen = (server) => new Promise((resolve) => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});

const size = 3 * 1024 * 1024;
const big = Buffer.alloc(size, 'x');
for (let i = 0; i < size; i += 4096) big[i] = 65 + (i / 4096) % 26;
const sum = (chunks) => {
  const all = Buffer.concat(chunks);
  return `${all.length} ${all.equals(big)}`;
};

const ends = [];
const agent = new http.Agent({ keepAlive: true, maxSockets: 1 });

function exchange(port, path, send, receive) {
  return new Promise((resolve) => {
    const req = http.request({ port, path, method: 'POST', agent });
    req.on('response', (res) => {
      if (receive) {
        receive(res, resolve, req);
        return;
      }
      const chunks = [];
      res.on('data', (d) => chunks.push(d));
      res.on('end', () => resolve(`${res.statusCode} ${String(
        Buffer.concat(chunks)).slice(0, 40)} reused=${req.reusedSocket}`));
      res.on('error', (e) => resolve(`res ${e.code} ${e.message}`));
    });
    req.on('error', (e) => resolve(`req ${e.code} ${e.message}`));
    send(req);
  });
}

async function main() {
  const server = http.createServer((req, res) => {
    const chunks = [];
    switch (req.url) {
      case '/take':
        req.on('data', (d) => chunks.push(d));
        req.on('end', () => res.end(sum(chunks)));
        break;
      case '/slowly': {
        // A reader slower than the sender.
        let pauses = 0;
        req.on('data', (d) => {
          chunks.push(d);
          if (pauses++ % 8 === 0) {
            req.pause();
            setTimeout(() => req.resume(), 2);
          }
        });
        req.on('end', () => res.end(sum(chunks)));
        break;
      }
      case '/give': {
        const ready = res.write(big);
        console.log('write returned', ready, res.writableNeedDrain);
        res.once('drain', () => console.log('drain'));
        res.end();
        break;
      }
      case '/give-length':
        req.resume();
        res.end(big);
        break;
      case '/pipeline':
        pipeline(req, new Transform({
          transform(chunk, encoding, callback) { callback(null, chunk); },
        }), res, (error) => ends.push(`server pipeline ${error?.code}`));
        break;
      case '/unread':
        res.end('did not read');
        break;
      case '/early':
        res.writeHead(413);
        res.end('too big');
        break;
      case '/fail':
        res.writeHead(200);
        res.write('partial');
        setTimeout(() => res.destroy(new Error('gave up')), 20);
        res.on('error', (e) => console.log('res error', e.message));
        break;
      case '/throw-after':
        res.end('done');
        try {
          res.setHeader('a', 'b');
        } catch (error) {
          console.log(error.code);
        }
        res.on('error', (e) => console.log('res error', e.code));
        res.write('more', (e) => console.log('callback', e.code));
        break;
      default:
        res.end();
    }
  });
  const port = await listen(server);
  const run = async (...args) => console.log(await exchange(port, ...args));

  await run('/take', (req) => req.end(big));
  await run('/take', (req) => {
    let sent = 0;
    const more = () => {
      while (sent < size) {
        const piece = big.subarray(sent, sent + 100_000);
        sent += piece.length;
        if (!req.write(piece)) {
          req.once('drain', more);
          return;
        }
      }
      req.end();
    };
    more();
  });
  await run('/slowly', (req) => req.end(big));
  const collect = (res, resolve) => {
    const chunks = [];
    res.on('data', (d) => chunks.push(d));
    res.on('end', () => resolve(`${res.statusCode} ${sum(chunks)}`));
  };
  await run('/give', (req) => req.end(), collect);
  await run('/give-length', (req) => req.end(), collect);
  await run('/give-length', (req) => req.end(), (res, resolve) => {
    const chunks = [];
    res.on('readable', () => {
      let chunk;
      while ((chunk = res.read()) !== null) chunks.push(chunk);
    });
    res.on('end', () => resolve(`readable ${sum(chunks)}`));
  });
  await run('/pipeline', (req) => {
    let sent = 0;
    pipeline(new Readable({
      read() {
        this.push(sent < size ? big.subarray(sent, sent += 65536) : null);
      },
    }), req, (error) => ends.push(`client pipeline ${error?.code}`));
  }, (res, resolve) => {
    const chunks = [];
    pipeline(res, new Writable({
      write(chunk, encoding, callback) {
        chunks.push(chunk);
        callback();
      },
    }), (error) => resolve(`${error?.code} ${sum(chunks)}`));
  });
  // Which side finishes first is a matter of timing.
  console.log(ends.sort());
  await run('/unread', (req) => req.end(big));
  await run('/unread', (req) => req.end('small'));
  await run('/early', (req) => req.end(big));
  await run('/take', (req) => req.end('after the unread ones'));
  await run('/fail', (req) => req.end());
  await run('/throw-after', (req) => req.end());
  agent.destroy();
  server.close();
  await together();
}

// Chunks that come in one packet are one 'data', on both sides.
async function together() {
  const chunks = '1\r\na\r\n1\r\nb\r\n0\r\n\r\n';
  const head = 'Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n';
  const server = http.createServer((req, res) => {
    req.on('data', (d) => console.log('server data', String(d)));
    req.on('end', () => res.end());
  });
  const port = await listen(server);
  await new Promise((resolve) => {
    const socket = net.connect(port, '127.0.0.1', () => {
      socket.write(`POST / HTTP/1.1\r\nHost: h\r\n${head}${chunks}`);
    });
    socket.resume();
    socket.on('close', resolve);
  });
  server.close();
  const plain = net.createServer((socket) => {
    socket.on('data', () => socket.end(`HTTP/1.1 200 OK\r\n${head}${chunks}`));
  });
  const other = await listen(plain);
  await new Promise((resolve) => {
    http.get({ port: other, agent: false }, (res) => {
      res.on('data', (d) => console.log('client data', String(d)));
      res.on('end', resolve);
    });
  });
  plain.close();
}

main();

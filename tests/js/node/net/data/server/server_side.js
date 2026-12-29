'use strict';
const net = require('net');
const L = (...a) => console.log(...a);
process.on('uncaughtException', (e) => L('uncaught', e.message));
const server = net.createServer((s) => {
  s.on('error', (e) => L('server error', e.code));
  s.once('data', (d) => {
    if (String(d) === 'throw') { s.end(); throw new Error('boom'); }
    if (String(d) === 'pause') {
      let n = 0; s.pause(); s.write('paused ');
      setTimeout(() => { s.on('data', (c) => { n += c.length; }); s.on('end', () => { s.end(String(n)); }); s.resume(); }, 50);
    }
    if (String(d) === 'idle') s.setTimeout(30, () => { L('idle server socket'); s.destroy(); });
    if (String(d) === 'gone') s.destroy();
  });
});
const run = (first, then) => new Promise((done) => {
  const c = net.connect(server.address().port, '127.0.0.1');
  c.setEncoding('utf8');
  c.on('error', (e) => L('client error', e.code));
  c.on('data', (d) => L(first, 'got', d));
  c.on('close', (h) => { L(first, 'close', h); done(); });
  c.write(first);
  then?.(c);
});
server.listen(0, '127.0.0.1', async () => {
  await run('throw');
  await run('pause', (c) => c.once('data', () => {
    let flushed = 0;
    for (let i = 0; i < 100; i++) c.write(Buffer.alloc(100000), () => flushed++);
    c.end(() => L('flushed', flushed));
  }));
  await run('idle');
  await run('gone', (c) => c.on('close', () => {
    c.write('x', (e) => L('write1', e?.code));
    c.write('y', (e) => L('write2', e?.code));
  }));
  await new Promise((done) => setImmediate(done));
  server.close();
});

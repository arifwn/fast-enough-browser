'use strict';
const net = require('net');
const { pipeline, Readable, PassThrough } = require('stream');
const { once } = require('events');
const L = (...a) => console.log(...a);
const server = net.createServer((s) => { s.on('error', () => {}); s.pipe(s); });
server.listen(0, '127.0.0.1', async () => {
  const { port } = server.address();
  const open = async () => { const s = net.connect(port, '127.0.0.1'); await once(s, 'connect'); return s; };
  // write after end
  let s = await open();
  s.on('error', (e) => L('error', e.code, e.message));
  s.end('a');
  L(s.write('b', (e) => L('cb', e.code)));
  await once(s, 'close').catch((e) => L('once', e.code));
  L(s.destroyed, s.readyState, s.bytesWritten, s.remotePort === port, typeof s.localPort, JSON.stringify(s.address()).length > 2);
  // reuse of a closed socket
  s = await open(); s.resume(); s.end(); await once(s, 'close');
  s.connect(port, '127.0.0.1', () => { s.end('again'); });
  let t = ''; s.on('data', (c) => { t += c; }); await once(s, 'close'); L('reused', t);
  // async iteration
  s = await open(); s.end('iterate me'); for await (const c of s) L(String(c)); L('iterated', s.destroyed);
  // pipeline
  s = await open(); let n = 0; const sink = new PassThrough(); sink.on('data', (c) => { n += c.length; });
  await new Promise((done) => pipeline(Readable.from([Buffer.alloc(100000), Buffer.alloc(100000)]), s, sink, (e) => { L('pipeline', e?.code, n); done(); }));
  // write after destroy
  s = await open(); s.destroy(); s.write('x', (e) => L('after destroy', e.code)); s.on('error', (e) => L('err', e.code)); s.end(() => L('end cb'));
  await new Promise((r) => setTimeout(r, 20));
  // large write then destroy
  s = await open(); L(s.write(Buffer.alloc(16 * 1024 * 1024), (e) => L('big', e?.code))); s.on('close', () => L('closed big')); s.destroy();
  await new Promise((r) => setTimeout(r, 50));
  // late data listener
  s = await open(); s.write('late'); setTimeout(() => { s.on('data', (c) => { L(String(c)); s.destroy(); server.close((e) => L('closed', e)); server.close((e) => L('again', e.code)); }); }, 30);
});

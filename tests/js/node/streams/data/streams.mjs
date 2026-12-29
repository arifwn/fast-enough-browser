// Generate expected event/callback logs from Node for stream table tests:
//   node tests/js/node/streams/data/streams.mjs
import { writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';

const cases = {
  readableFlowingPushSync: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({
      read() {
        log.push('read');
        this.push('a');
        this.push('b');
        this.push(null);
      },
      destroy(err, cb) { log.push('destroy:' + (err && err.message)); cb(err); }
    });
    r.on('data', c => log.push('data:' + c.toString()));
    r.on('end', () => log.push('end:' + r.readableEnded));
    r.on('close', () => log.push('close:' + r.closed));
    process.nextTick(() => log.push('tick1'));
    Promise.resolve().then(() => log.push('micro1'));
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  readableFlowingPushAsync: `
    const { Readable } = require('stream');
    const log = [];
    let i = 0;
    const r = new Readable({
      read() {
        log.push('read:' + i);
        const n = ++i;
        setImmediate(() => {
          if (n <= 2) r.push('c' + n);
          else r.push(null);
        });
      }
    });
    log.push('flowing0:' + r.readableFlowing);
    r.on('data', c => log.push('data:' + c));
    log.push('flowing1:' + r.readableFlowing);
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close:' + r.readableEnded + ':' + r.destroyed);
      console.log(JSON.stringify(log));
    });
  `,

  readablePausedManualRead: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    r.on('readable', () => {
      log.push('readable');
      let c;
      while ((c = r.read(2)) !== null) {
        log.push('chunk:' + c.toString());
      }
    });
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    r.push('abcde');
    r.push('f');
    r.push(null);
  `,

  readableUnshift: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    r.push('hello world');
    const first = r.read(5);
    log.push('first:' + first.toString());
    r.unshift(first.subarray(2));
    r.push(null);
    r.on('data', c => log.push('data:' + c.toString()));
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
  `,

  readableEncodingUtf8Split: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ encoding: 'utf8', read() {} });
    log.push('enc:' + r.readableEncoding);
    // Euro sign U+20AC = E2 82 AC; smiley U+1F600 = F0 9F 98 80; dangling E2
    r.push(Buffer.from([0xe2]));
    r.push(Buffer.from([0x82, 0xac, 0xf0, 0x9f]));
    r.push(Buffer.from([0x98, 0x80, 0xe2]));
    r.push(null);
    r.on('data', c => log.push('data:' + JSON.stringify(c)));
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
  `,

  readableEncodingUtf16leSplit: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    r.setEncoding('utf16le');
    // 'A' (41 00) + surrogate pair U+1F600 (3D D8 00 DE) split mid-pair
    r.push(Buffer.from([0x41, 0x00, 0x3d]));
    r.push(Buffer.from([0xd8, 0x00]));
    r.push(Buffer.from([0xde]));
    r.push(null);
    r.on('data', c => log.push(c));
    r.on('end', () => console.log(JSON.stringify(log)));
  `,

  readableObjectMode: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ objectMode: true, read() {} });
    log.push('hwm:' + r.readableHighWaterMark + ':obj:' + r.readableObjectMode);
    r.push({ a: 1 });
    r.push(0);
    r.push('');
    r.push(false);
    log.push('len:' + r.readableLength);
    r.push(null);
    r.on('data', item => log.push(['data', item]));
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
  `,

  readablePauseResume: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    r.on('pause', () => log.push('pause:' + r.isPaused() + ':' + r.readableFlowing));
    r.on('resume', () => log.push('resume:' + r.isPaused() + ':' + r.readableFlowing));
    r.on('data', c => {
      log.push('data:' + c.toString());
      if (c.toString() === '1') {
        r.pause();
        process.nextTick(() => {
          log.push('in-tick-paused:' + r.isPaused());
          r.resume();
        });
      }
    });
    r.on('end', () => log.push('end'));
    r.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    r.push('1');
    r.push('2');
    r.push(null);
  `,

  writableSyncAndCallbacks: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({
      write(chunk, enc, cb) {
        log.push('_write:' + chunk.toString() + ':' + enc);
        cb();
      },
      final(cb) {
        log.push('_final');
        cb();
      }
    });
    w.on('prefinish', () => log.push('prefinish'));
    w.on('finish', () => log.push('finish:' + w.writableFinished + ':' + w.writable));
    w.on('close', () => log.push('close:' + w.closed));
    w.write('a', () => log.push('cb-a'));
    w.write('b', () => log.push('cb-b'));
    w.end('c', () => log.push('cb-end'));
    process.nextTick(() => log.push('tick'));
    Promise.resolve().then(() => log.push('micro'));
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  writableWritev: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({
      write(chunk, enc, cb) {
        log.push('single:' + chunk.toString());
        cb();
      },
      writev(chunks, cb) {
        log.push('writev:' + chunks.length + ':' + chunks.allBuffers + ':' +
          chunks.map(c => c.chunk.toString()).join(','));
        cb();
      }
    });
    w.cork();
    w.write('a', () => log.push('cb1'));
    w.write('b', () => log.push('cb2'));
    w.write('c', () => log.push('cb3'));
    log.push('corked:' + w.writableCorked);
    w.uncork();
    log.push('after-uncork:' + w.writableCorked);
    w.end(() => log.push('cb-end'));
    w.on('finish', () => log.push('finish'));
    w.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
  `,

  writableBackpressureDrain: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({
      highWaterMark: 4,
      write(chunk, enc, cb) {
        log.push('_write:' + chunk.toString());
        setImmediate(() => {
          log.push('cb-calling');
          cb();
        });
      }
    });
    w.on('drain', () => log.push('drain:' + w.writableNeedDrain + ':' + w.writableLength));
    w.on('finish', () => log.push('finish'));
    w.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    const r1 = w.write('ab', () => log.push('w1'));
    const r2 = w.write('cde', () => log.push('w2'));
    log.push('ret:' + r1 + ':' + r2 + ':needDrain:' + w.writableNeedDrain);
    w.once('drain', () => {
      const r3 = w.write('f', () => log.push('w3'));
      log.push('r3:' + r3);
      w.end(() => log.push('wend'));
    });
  `,

  writableObjectMode: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({
      objectMode: true,
      highWaterMark: 2,
      write(chunk, enc, cb) {
        log.push(['_write', chunk, enc]);
        setImmediate(cb);
      }
    });
    log.push('hwm:' + w.writableHighWaterMark + ':obj:' + w.writableObjectMode);
    log.push('w1:' + w.write({ x: 1 }));
    log.push('w2:' + w.write({ x: 2 }));
    log.push('len:' + w.writableLength + ':needDrain:' + w.writableNeedDrain);
    w.on('drain', () => log.push('drain'));
    w.end({ x: 3 });
    w.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
  `,

  writableDecodeStringsFalse: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({
      decodeStrings: false,
      defaultEncoding: 'latin1',
      write(chunk, enc, cb) {
        log.push([typeof chunk, Buffer.isBuffer(chunk), String(chunk), enc]);
        cb();
      }
    });
    w.write('abc');
    w.setDefaultEncoding('hex');
    w.write('4142');
    w.end(Buffer.from('ok'));
    w.on('close', () => console.log(JSON.stringify(log)));
  `,

  pipeBackpressure: `
    const { Readable, Writable } = require('stream');
    const log = [];
    let count = 0;
    const r = new Readable({
      highWaterMark: 4,
      read() {
        count++;
        log.push('r.read#' + count);
        if (count <= 4) {
          this.push('12345');
        } else {
          this.push(null);
        }
      }
    });
    const w = new Writable({
      highWaterMark: 4,
      write(chunk, enc, cb) {
        log.push('w.write:' + chunk.toString());
        setImmediate(cb);
      }
    });
    r.on('pause', () => log.push('r.pause'));
    r.on('resume', () => log.push('r.resume'));
    r.on('end', () => log.push('r.end'));
    r.on('close', () => log.push('r.close'));
    w.on('pipe', () => log.push('w.pipe'));
    w.on('unpipe', () => log.push('w.unpipe'));
    w.on('drain', () => log.push('w.drain'));
    w.on('finish', () => log.push('w.finish'));
    w.on('close', () => {
      log.push('w.close');
      console.log(JSON.stringify(log));
    });
    r.pipe(w);
  `,

  pipeErrorSource: `
    const { Readable, Writable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    const w = new Writable({ write(c, e, cb) { log.push('w:' + c); cb(); } });
    r.on('error', e => log.push('r.error:' + e.message));
    r.on('close', () => log.push('r.close'));
    w.on('unpipe', () => log.push('w.unpipe'));
    w.on('close', () => log.push('w.close'));
    r.pipe(w);
    r.push('ok');
    process.nextTick(() => r.destroy(new Error('src-boom')));
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  pipeErrorDest: `
    const { Readable, Writable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    const w = new Writable({
      write(c, e, cb) {
        log.push('w:' + c);
        cb(new Error('dest-boom'));
      }
    });
    r.on('close', () => log.push('r.close'));
    w.on('unpipe', () => log.push('w.unpipe'));
    w.on('error', e => log.push('w.error:' + e.message));
    w.on('close', () => log.push('w.close'));
    r.pipe(w);
    r.push('ok');
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  pipeAutoEndFalse: `
    const { Readable, Writable } = require('stream');
    const log = [];
    const r = Readable.from(['a', 'b']);
    const w = new Writable({
      objectMode: true,
      write(c, e, cb) { log.push('w:' + c); cb(); }
    });
    w.on('unpipe', () => log.push('unpipe'));
    w.on('finish', () => log.push('finish'));
    w.on('close', () => log.push('close'));
    r.on('end', () => {
      log.push('r.end:writableEnded=' + w.writableEnded);
      w.end('last');
    });
    r.pipe(w, { end: false });
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  unpipeExplicit: `
    const { Readable, Writable } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    const w = new Writable({ write(c, e, cb) { log.push('w:' + c); cb(); } });
    w.on('pipe', () => log.push('pipe'));
    w.on('unpipe', () => log.push('unpipe'));
    r.on('pause', () => log.push('pause'));
    r.pipe(w);
    r.push('one');
    process.nextTick(() => {
      r.unpipe(w);
      r.push('two');
      log.push('after-unpipe:' + r.readableFlowing);
      setTimeout(() => console.log(JSON.stringify(log)), 20);
    });
  `,

  destroyReadable: `
    const { Readable } = require('stream');
    const log = [];
    const r = new Readable({
      read() { log.push('read'); },
      destroy(err, cb) {
        log.push('destroy:' + err.message);
        cb(err);
      }
    });
    r.on('error', e => log.push('error:' + e.message));
    r.on('close', () => log.push('close'));
    r.destroy(new Error('bad'));
    log.push('sync:' + r.destroyed + ':' + r.readable + ':' + r.readableAborted + ':' + r.errored.message);
    setTimeout(() => console.log(JSON.stringify(log)), 20);
  `,

  destroyWritableCorked: `
    const { Writable } = require('stream');
    const log = [];
    const w = new Writable({ write(c, e, cb) { log.push('_write'); cb(); } });
    w.cork();
    w.write('a', e => log.push('cb-a:' + e?.message));
    w.write('b', e => log.push('cb-b:' + e?.message));
    w.on('error', e => log.push('error:' + e.message));
    w.on('close', () => log.push('close'));
    w.destroy(new Error('w-boom'));
    log.push('sync:' + w.destroyed + ':' + w.writable + ':' + w.writableAborted);
    setTimeout(() => console.log(JSON.stringify(log)), 20);
  `,

  destroyWritableMidWrite: `
    const { Writable } = require('stream');
    const log = [];
    let savedCb;
    const w = new Writable({
      write(c, e, cb) { log.push('write:' + c); savedCb = cb; }
    });
    w.write('first', e => log.push('cb1:' + e?.message));
    w.write('second', e => log.push('cb2:' + e?.message));
    w.on('error', e => log.push('error:' + e.message));
    w.on('close', () => log.push('close'));
    w.destroy(new Error('boom'));
    setTimeout(() => {
      log.push('finish-first');
      savedCb();
      setTimeout(() => console.log(JSON.stringify(log)), 20);
    }, 20);
  `,

  duplexHalfOpen: `
    const { Duplex } = require('stream');
    const log = [];
    const d1 = new Duplex({ read() {}, write(c, e, cb) { cb(); } });
    d1.on('end', () => log.push('d1.end:writableEnded=' + d1.writableEnded));
    d1.push(null);
    d1.resume();

    const d2 = new Duplex({
      allowHalfOpen: false,
      read() {},
      write(c, e, cb) { log.push('d2.write:' + c); cb(); }
    });
    d2.on('end', () => log.push('d2.end'));
    d2.on('finish', () => log.push('d2.finish'));
    d2.on('close', () => log.push('d2.close'));
    d2.push(null);
    d2.resume();
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  duplexIndependentSides: `
    const { Duplex } = require('stream');
    const log = [];
    const d = new Duplex({
      readableObjectMode: true,
      writableObjectMode: false,
      readableHighWaterMark: 3,
      writableHighWaterMark: 5,
      read() {},
      write(c, e, cb) {
        this.push({ len: c.length, text: c.toString() });
        cb();
      },
      final(cb) {
        this.push(null);
        cb();
      }
    });
    log.push([d.readableObjectMode, d.writableObjectMode, d.readableHighWaterMark, d.writableHighWaterMark]);
    d.on('data', obj => log.push(['data', obj]));
    d.on('finish', () => log.push('finish'));
    d.on('end', () => log.push('end'));
    d.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    d.end('hi');
  `,

  transformExpandsAndBackpressure: `
    const { Transform } = require('stream');
    const log = [];
    const t = new Transform({
      highWaterMark: 4,
      transform(chunk, enc, cb) {
        log.push('transform:' + chunk.toString());
        const s = chunk.toString();
        this.push(s + '1');
        this.push(s + '2');
        this.push(s + '3');
        cb();
      },
      flush(cb) {
        log.push('flush');
        this.push('END');
        cb();
      }
    });
    t.on('drain', () => log.push('drain'));
    t.on('finish', () => log.push('finish'));
    t.on('end', () => log.push('end'));
    t.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    // Write while paused on readable side to trigger readable backpressure.
    const w1 = t.write('aa', () => log.push('cb-aa'));
    const w2 = t.write('bb', () => log.push('cb-bb'));
    log.push('writes:' + w1 + ':' + w2);
    t.end(() => log.push('cb-end'));
    process.nextTick(() => {
      log.push('start-reading');
      t.on('data', c => log.push('data:' + c.toString()));
    });
  `,

  forAwaitOverReadable: `
    const { Readable } = require('stream');
    const log = [];
    let i = 0;
    const r = new Readable({
      objectMode: true,
      read() {
        const n = ++i;
        setImmediate(() => {
          if (n <= 3) r.push('item-' + n);
          else r.push(null);
        });
      }
    });
    r.on('close', () => log.push('r.close'));
    (async () => {
      for await (const chunk of r) {
        log.push('got:' + chunk);
      }
      log.push('after-loop:' + r.closed);
      // Early break destroys stream
      const r2 = Readable.from([10, 20, 30]);
      r2.on('close', () => log.push('r2.close'));
      for await (const item of r2) {
        log.push('r2:' + item);
        if (item === 20) break;
      }
      log.push('r2.destroyed:' + r2.destroyed);
      setTimeout(() => console.log(JSON.stringify(log)), 20);
    })();
  `,

  readableFromAndHelpers: `
    const { Readable } = require('stream');
    (async () => {
      const a1 = await Readable.from([1, 2, 3, 4, 5])
        .filter(x => x % 2 === 1)
        .map(x => x * 10)
        .drop(1)
        .take(2)
        .toArray();
      const sum = await Readable.from([1, 2, 3, 4]).reduce((acc, x) => acc + x, 0);
      const seen = [];
      await Readable.from(['x', 'y']).forEach(v => seen.push(v));
      async function* gen() { yield 'a'; await Promise.resolve(); yield 'b'; }
      const fromAsync = await Readable.from(gen()).toArray();
      console.log(JSON.stringify({ a1, sum, seen, fromAsync }));
    })();
  `,

  constructOrder: `
    const { Readable, Writable } = require('stream');
    const log = [];
    const r = new Readable({
      construct(cb) {
        log.push('r.construct');
        process.nextTick(() => { log.push('r.construct-done'); cb(); });
      },
      read() {
        log.push('r.read');
        this.push('hi');
        this.push(null);
      }
    });
    r.on('data', c => log.push('r.data:' + c));
    r.on('end', () => log.push('r.end'));

    const w = new Writable({
      construct(cb) {
        log.push('w.construct');
        process.nextTick(() => { log.push('w.construct-done'); cb(); });
      },
      write(c, e, cb) {
        log.push('w.write:' + c);
        cb();
      }
    });
    w.write('ok', () => log.push('w.cb'));
    w.end(() => log.push('w.end-cb'));
    w.on('finish', () => log.push('w.finish'));
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  legacyStreamPipe: `
    const Stream = require('stream');
    const { Writable } = Stream;
    const log = [];
    const legacy = new Stream();
    legacy.readable = true;
    const w = new Writable({
      write(c, e, cb) { log.push('w:' + c.toString()); cb(); }
    });
    w.on('pipe', () => log.push('pipe'));
    w.on('finish', () => log.push('finish'));
    w.on('close', () => {
      log.push('close');
      console.log(JSON.stringify(log));
    });
    legacy.pipe(w);
    legacy.emit('data', Buffer.from('one'));
    legacy.emit('data', Buffer.from('two'));
    legacy.emit('end');
  `,

  duplexFromPair: `
    const { Readable, Writable, Duplex } = require('stream');
    const log = [];
    const w = new Writable({
      write(c, e, cb) { log.push('w:' + c.toString()); cb(); }
    });
    const d = Duplex.from({ readable: Readable.from(['x', 'y']), writable: w });
    d.on('data', c => log.push('d.data:' + c));
    d.on('end', () => log.push('d.end'));
    d.on('finish', () => log.push('d.finish'));
    d.end('hello');
    setTimeout(() => console.log(JSON.stringify(log)), 30);
  `,

  errorCodesAndMessages: `
    const { Readable, Writable, Transform } = require('stream');
    const out = [];
    const sync = (label, fn) => {
      try { fn(); } catch (e) { out.push([label, e.name, e.code, e.message]); }
    };
    sync('nullWrite', () => new Writable({ write(c,e,cb){cb()} }).write(null));
    sync('badChunk', () => new Writable({ write(c,e,cb){cb()} }).write(123));
    sync('badEnc', () => new Readable({ read(){} }).setEncoding('nope'));
    sync('badHwm', () => new Readable({ highWaterMark: -1, read(){} }));

    sync('writeNotImpl', () => new Writable().write('a'));
    sync('transformNotImpl', () => new Transform().write('a'));

    const asyncErr = (label, setup) => {
      const s = setup(e => out.push([label, e.name, e.code, e.message]));
    };
    asyncErr('pushAfterEOF', (onErr) => {
      const r = new Readable({ read(){} });
      r.on('error', onErr);
      r.push(null);
      r.push('a');
      return r;
    });
    asyncErr('writeAfterEnd', (onErr) => {
      const w = new Writable({ write(c,e,cb){cb()} });
      w.on('error', onErr);
      w.end();
      w.write('a', e => out.push(['writeAfterEndCB', e.name, e.code, e.message]));
      return w;
    });
    asyncErr('multiCB', (onErr) => {
      const w = new Writable({ write(c,e,cb){ cb(); cb(); } });
      w.on('error', onErr);
      w.write('a');
      return w;
    });
    asyncErr('readNotImpl', (onErr) => {
      const r = new Readable();
      r.on('error', onErr);
      r.read();
      return r;
    });
    asyncErr('cannotPipe', (onErr) => {
      const w = new Writable({ write(c,e,cb){cb()} });
      w.on('error', onErr);
      w.pipe(new Writable({ write(c,e,cb){cb()} }));
      return w;
    });
    const wD = new Writable({ write(c,e,cb){cb()} });
    wD.destroy();
    wD.write('a', e => out.push(['writeDestroyedCB', e.name, e.code, e.message]));

    const rU = new Readable({ read(){} });
    rU.on('error', e => out.push(['unshiftAfterEnd', e.name, e.code, e.message]));
    rU.on('end', () => rU.unshift('a'));
    rU.push(null);
    rU.resume();

    setTimeout(() => console.log(JSON.stringify(out)), 30);
  `,
};

const table = {};
for (const [name, code] of Object.entries(cases)) {
  const run = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  if (run.status !== 0 || run.stderr) {
    console.error(`Case ${name} failed:`, run.status, run.stderr);
    process.exit(1);
  }
  table[name] = {
    code: code.trim(),
    expected: JSON.parse(run.stdout),
  };
}

writeFileSync(
  new URL('streams.json', import.meta.url),
  `${JSON.stringify(table, null, 2)}\n`
);
console.log(`Wrote ${Object.keys(table).length} stream test cases.`);

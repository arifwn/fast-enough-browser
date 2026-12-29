const fs = require('fs');
const path = require('path');
const stream = require('stream');
const { pipeline } = require('stream/promises');
const consumers = require('stream/consumers');
const {
  ReadableStream, WritableStream, TransformStream,
} = require('stream/web');

const { Readable, Writable, Duplex, PassThrough } = stream;
const tick = () => new Promise((resolve) => setImmediate(resolve));
// Node runs the script from standard input, the tests run it as -e code with
// data/ as the working directory: a relative name serves both.
const lines = fs.existsSync('lines.txt') ? 'lines.txt' : path.join('data', 'lines.txt');

function webSource(chunks) {
  return new ReadableStream({
    start(c) {
      for (const chunk of chunks) c.enqueue(chunk);
      c.close();
    },
  });
}

function webSink(log, extra) {
  return new WritableStream({
    write(chunk) { log('write', Buffer.isBuffer(chunk), [...Buffer.from(chunk)]); },
    close() { log('sink close'); },
    abort(reason) { log('sink abort', reason?.name, reason?.message); },
    ...extra,
  });
}

cases.fileToWeb = async (log) => {
  const web = Readable.toWeb(fs.createReadStream(lines, { highWaterMark: 4 }));
  log(web.constructor.name);
  let text = '';
  const decoder = new TextDecoder();
  for await (const chunk of web) {
    log(chunk.constructor.name, chunk.length);
    text += decoder.decode(chunk, { stream: true });
  }
  log(text);
};

cases.toWebBytes = async (log) => {
  const web = Readable.toWeb(Readable.from([Buffer.from('abc')], { objectMode: false }),
    { type: 'bytes' });
  const reader = web.getReader({ mode: 'byob' });
  const { value } = await reader.read(new Uint8Array(8));
  log([...value], (await reader.read(new Uint8Array(8))).done);
};

cases.toWebObjects = async (log) => {
  const out = [];
  for await (const value of Readable.toWeb(Readable.from([{ a: 1 }, 'two']))) {
    out.push(value);
  }
  log(out);
};

cases.toWebErrorsAndCancel = async (log) => {
  const failing = new Readable({ read() { this.destroy(new Error('broken')); } });
  log(await rejected(Readable.toWeb(failing).getReader().read()));
  const cancelled = new Readable({ read() {} });
  cancelled.on('error', (e) => log('error', e.message));
  await Readable.toWeb(cancelled).cancel(new Error('enough'));
  await tick();
  log(cancelled.destroyed);
  const premature = new Readable({ read() {} });
  const reader = Readable.toWeb(premature).getReader();
  premature.destroy();
  log(await rejected(reader.read()));
  const ended = Readable.from([]);
  await consumers.text(ended);
  log((await Readable.toWeb(ended).getReader().read()).done);
};

cases.fromWeb = async (log) => {
  const node = Readable.fromWeb(webSource(['a', 'b']), { encoding: 'utf8' });
  node.on('end', () => log('end'));
  node.on('close', () => log('close'));
  for await (const chunk of node) log(chunk);
  const objects = Readable.fromWeb(webSource([{ n: 1 }]), { objectMode: true });
  log(await objects.toArray());
};

cases.fromWebErrors = async (log) => {
  const source = new ReadableStream({
    start(c) { c.enqueue(new Uint8Array([1])); },
    pull(c) { c.error(new Error('web broke')); },
  });
  const node = Readable.fromWeb(source);
  node.on('data', (chunk) => log('data', [...chunk]));
  await new Promise((resolve) => {
    node.on('error', (e) => log('error', e.message));
    node.on('close', resolve);
  });
  log(node.destroyed);
  const cancelled = new ReadableStream({ cancel(reason) { log('cancel', reason?.message); } });
  const other = Readable.fromWeb(cancelled);
  other.on('error', (e) => log('error', e.message));
  other.destroy(new Error('no more'));
  await tick();
};

cases.writableFromWeb = async (log) => {
  const node = Writable.fromWeb(webSink(log));
  await pipeline(Readable.from([Buffer.from('ab'), Buffer.from('c')]), node);
  log('done', node.writableFinished);
  const strings = Writable.fromWeb(webSink(log));
  await new Promise((resolve) => strings.end('xy', resolve));
};

cases.writableFromWebErrors = async (log) => {
  const failing = Writable.fromWeb(new WritableStream({
    write() { throw new Error('sink broke'); },
  }));
  log(await rejected(pipeline(Readable.from(['a']), failing)));
  const aborted = Writable.fromWeb(webSink(log));
  aborted.on('error', (e) => log('error', e.message));
  aborted.destroy(new Error('give up'));
  await tick();
  await tick();
};

cases.writableToWeb = async (log) => {
  const node = new Writable({
    write(chunk, encoding, callback) { log('write', String(chunk)); callback(); },
    final(callback) { log('final'); callback(); },
  });
  const writer = Writable.toWeb(node).getWriter();
  await writer.write('one');
  await writer.write('two');
  await writer.close();
  log(node.writableFinished);
  const broken = new Writable({
    write(chunk, encoding, callback) { callback(new Error('disk full')); },
  });
  const other = Writable.toWeb(broken).getWriter();
  other.write('x').catch(() => {});
  log(await rejected(other.closed));
  const destroyed = new Writable({ write(c, e, cb) { cb(); } });
  const third = Writable.toWeb(destroyed).getWriter();
  destroyed.destroy();
  log(await rejected(third.closed));
  const ended = new Writable({ write(c, e, cb) { cb(); } });
  ended.end();
  log(await rejected(Writable.toWeb(ended).getWriter().write(1)));
};

cases.duplexFromWeb = async (log) => {
  const { readable, writable } = new TransformStream({
    transform(chunk, c) { c.enqueue(chunk.toString().toUpperCase()); },
  });
  const duplex = Duplex.fromWeb({ readable, writable }, { encoding: 'utf8' });
  const events = [];
  duplex.on('finish', () => events.push('finish'));
  duplex.on('close', () => events.push('close'));
  duplex.end('quiet');
  let text = '';
  for await (const chunk of duplex) text += chunk;
  await tick();
  log(text, events);
};

cases.duplexToWeb = async (log) => {
  const { readable, writable } = Duplex.toWeb(new PassThrough());
  const writer = writable.getWriter();
  writer.write(Buffer.from('round'));
  writer.close();
  log(await consumers.text(readable));
};

cases.consumers = async (log) => {
  const inputs = {
    web: () => webSource([new Uint8Array([0x7b, 0x22, 0x61]), new Uint8Array([0x22, 0x3a, 0x31, 0x7d])]),
    node: () => Readable.from([Buffer.from('{"a"'), Buffer.from(':1}')]),
    generator: () => (async function* () { yield '{"a"'; yield ':1}'; })(),
  };
  for (const [kind, make] of Object.entries(inputs)) {
    log(kind, await consumers.text(make()), await consumers.json(make()));
    log(await consumers.buffer(make()), [...await consumers.bytes(make())],
      (await consumers.arrayBuffer(make())).byteLength);
  }
  const split = [new Uint8Array([0xe2]), new Uint8Array([0x82, 0xac])];
  log(await consumers.text(webSource(split)));
  log(await consumers.buffer([1, 'é', new Uint8Array([2]).buffer]));
  log((await rejected(consumers.text([1])))[1]);
  log((await rejected(consumers.json(['{'])))[0]);
};

// A slow sink and a fast source hold no more than the high-water marks.
cases.backpressureFromNode = async (log) => {
  let produced = 0;
  let consumed = 0;
  let most = 0;
  const source = new Readable({
    highWaterMark: 4,
    read() {
      produced += 1;
      this.push(produced <= 40 ? Buffer.from('x') : null);
      most = Math.max(most, produced - consumed);
    },
  });
  const sink = Writable.fromWeb(new WritableStream({
    async write() { await tick(); consumed += 1; },
  }, { highWaterMark: 2 }), { highWaterMark: 2 });
  await pipeline(source, sink);
  log(consumed, most <= 16);
};

cases.backpressureToWeb = async (log) => {
  let produced = 0;
  const source = new Readable({
    highWaterMark: 4,
    read() { produced += 1; this.push(Buffer.from('x')); },
  });
  const web = Readable.toWeb(source);
  for (let i = 0; i < 20; i++) await tick();
  log(produced <= 10);
  const reader = web.getReader();
  for (let i = 0; i < 5; i++) await reader.read();
  for (let i = 0; i < 20; i++) await tick();
  log(produced <= 16);
  await reader.cancel();
};

cases.backpressureWritableToWeb = async (log) => {
  const releases = [];
  const node = new Writable({
    highWaterMark: 4,
    write(chunk, encoding, callback) { releases.push(callback); },
  });
  const writer = Writable.toWeb(node).getWriter();
  let written = 0;
  const writes = [];
  for (let i = 0; i < 6; i++) {
    writes.push(writer.write(Buffer.from('abc')).then(() => { written += 1; }));
  }
  for (let i = 0; i < 5; i++) await tick();
  log(written, releases.length, node.writableLength);
  while (written < 6) {
    releases.shift()?.();
    await tick();
  }
  await Promise.all(writes);
  log('all written');
};

cases.argumentErrors = async (log) => {
  const bad = [
    () => Readable.fromWeb(1),
    () => Readable.fromWeb(new ReadableStream(), 1),
    () => Readable.fromWeb(new ReadableStream(), { encoding: 'xx' }),
    () => Readable.fromWeb(new ReadableStream(), { objectMode: 1 }),
    () => Readable.fromWeb(new ReadableStream(), { signal: 1 }),
    () => Readable.toWeb(1),
    () => Readable.toWeb(new PassThrough(), { type: 'x' }),
    () => Writable.fromWeb(1),
    () => Writable.fromWeb(new WritableStream(), { decodeStrings: 1 }),
    () => Writable.toWeb(1),
    () => Duplex.fromWeb(1),
    () => Duplex.fromWeb({}),
    () => Duplex.fromWeb({ readable: new ReadableStream() }),
    () => Duplex.toWeb(1),
  ];
  for (const fn of bad) log(thrown(fn));
  log(Readable.fromWeb.length, Readable.toWeb.length, Writable.fromWeb.length,
    Writable.toWeb.length, Duplex.fromWeb.length, Duplex.toWeb.length);
};

run();

const zlib = require('zlib');
const { Readable, Writable, pipeline } = require('stream');
const g = zlib.gzipSync('hello');
const d = zlib.deflateSync('hello');

const collect = (stream) => new Promise((resolve) => {
  const parts = [];
  stream.on('data', (chunk) => parts.push(chunk));
  stream.on('end', () => resolve(Buffer.concat(parts)));
  stream.on('error', (error) => resolve(describe(error)));
});

// Write `writes` one by one, each once the last is taken.
function run(stream, writes) {
  return new Promise((resolve) => {
    const data = [];
    const events = [];
    stream.on('data', (c) => data.push(c.toString('latin1')));
    stream.on('end', () => events.push(`end ${stream.bytesWritten}`));
    stream.on('error', (e) => events.push(`error ${e.code} ${e.message}`));
    stream.on('close', () => resolve([data.join(''), events]));
    let i = 0;
    const next = () => {
      if (stream.destroyed) return;
      if (i < writes.length) stream.write(writes[i++], () => setImmediate(next));
      else stream.end();
    };
    next();
  });
}
const bytes = (buffer) => [...buffer].map((b) => Buffer.from([b]));

test('members', () => run(zlib.createGunzip(), [g, g]));
test('junk', () => run(zlib.createGunzip(), [g, 'abc']));
test('zlib junk', () => run(zlib.createInflate(), [d, 'abc', 'def']));
test('byte by byte', () => run(zlib.createGunzip(), bytes(g)));
test('unzip byte by byte', () => run(zlib.createUnzip(), bytes(Buffer.concat([g, g]))));
test('truncated', () => run(zlib.createInflate(), [d.subarray(0, 4)]));
test('magic split', () => run(zlib.createGunzip(),
  [Buffer.concat([g, Buffer.from([0x1f])]), Buffer.from([0x8b])]));
test('zeros', () => run(zlib.createGunzip(), [g, Buffer.from([0, 0])]));
test('reject', () => run(zlib.createInflate({ rejectGarbageAfterEnd: true }),
  [d, 'abc']));
test('not gzip', () => run(zlib.createGunzip(), ['not gzip at all']));

test('flush', async () => {
  const stream = zlib.createDeflate();
  const out = [];
  stream.on('data', (c) => out.push(c.toString('hex')));
  const flush = (kind) => new Promise((resolve) => stream.flush(kind, () => {
    setImmediate(() => resolve([out.join(''), stream.bytesWritten]));
  }));
  stream.write('abc');
  const first = await flush();
  const second = await flush(zlib.constants.Z_FULL_FLUSH);
  stream.write('abc');
  const third = await flush(zlib.constants.Z_PARTIAL_FLUSH);
  stream.end();
  await new Promise((resolve) => stream.on('end', resolve));
  return [first, second, third, zlib.inflateSync(Buffer.from(out.join(''), 'hex')).toString()];
});

for (const [name, make, read] of [
  ['deflate', zlib.createDeflate, zlib.inflateSync],
  ['gzip', zlib.createGzip, zlib.gunzipSync],
  ['raw', zlib.createDeflateRaw, zlib.inflateRawSync],
]) {
  test(`params ${name}`, async () => {
    const stream = make();
    const done = collect(stream);
    stream.write('one '.repeat(100));
    await new Promise((resolve) => stream.params(0, 0, resolve));
    stream.write('two '.repeat(100));
    await new Promise((resolve) => stream.params(9, 1, resolve));
    await new Promise((resolve) => stream.params(9, 1, resolve));
    stream.end('three');
    return read(await done).toString();
  });
}
test('params before write', async () => {
  const stream = zlib.createDeflate({ dictionary: Buffer.from('hello') });
  const done = collect(stream);
  await new Promise((resolve) => stream.params(1, 0, resolve));
  stream.end('hello hello');
  return zlib.inflateSync(await done, { dictionary: Buffer.from('hello') }).toString();
});
for (const [level, strategy] of [[10, 0], [1, 7], ['1', 0]]) {
  test(`params ${level} ${strategy}`,
    () => zlib.createDeflate().params(level, strategy, () => {}));
}
test('flush kind', () => zlib.createDeflate().flush(99));

test('reset', async () => {
  const stream = zlib.createDeflate();
  stream.write('lost');
  await new Promise((resolve) => stream.flush(resolve));
  stream.reset();
  stream.read();
  const done = collect(stream);
  stream.end('kept');
  return zlib.inflateSync(await done).toString();
});
test('close', () => new Promise((resolve) => {
  const stream = zlib.createGzip();
  const log = [];
  stream.on('close', () => { log.push('event'); setImmediate(() => resolve(log)); });
  stream.close(() => log.push('callback'));
  log.push(stream.destroyed, stream._closed);
  stream.write('a', (error) => log.push(error?.code));
}));
test('after destroy', () => new Promise((resolve) => {
  const stream = zlib.createDeflate();
  stream.on('error', () => {});
  stream.destroy();
  let reset;
  try { stream.reset(); } catch (error) { reset = error.code; }
  stream.flush(() => resolve([reset, stream.destroyed]));
}));
test('destroy during a job', () => new Promise((resolve) => {
  const stream = zlib.createGzip();
  const log = [];
  stream.on('error', (e) => log.push(e.message));
  stream.on('close', () => setTimeout(() => resolve(log), 50));
  stream.write(Buffer.alloc(100000), () => log.push('written'));
  stream.destroy();
}));
test('flush after end', () => new Promise((resolve) => {
  const stream = zlib.createDeflate();
  stream.end('a');
  stream.flush(() => resolve('flushed'));
  stream.resume();
}));

test('backpressure', async () => {
  const stream = zlib.createInflate();
  stream.write(zlib.deflateSync(Buffer.alloc(10_000_000, 'a')));
  await new Promise((resolve) => setTimeout(resolve, 100));
  const waiting = [stream.readableLength < 200_000, stream.bytesWritten < 50_000];
  let size = 0;
  let largest = 0;
  stream.on('data', (c) => { size += c.length; largest = Math.max(largest, c.length); });
  stream.end();
  await new Promise((resolve) => stream.on('end', resolve));
  return [waiting, size, largest];
});
test('chunkSize', async () => {
  const stream = zlib.createGunzip({ chunkSize: 64 });
  const sizes = [];
  stream.on('data', (c) => sizes.push(c.length));
  stream.end(zlib.gzipSync('x'.repeat(200)));
  await new Promise((resolve) => stream.on('end', resolve));
  return sizes;
});
test('pipeline', () => new Promise((resolve) => {
  const data = Buffer.from('abcdefgh '.repeat(60000));
  const out = [];
  pipeline(Readable.from([data.subarray(0, 200000), data.subarray(200000)]),
    zlib.createGzip(), zlib.createGunzip(),
    new Writable({ write(c, e, cb) { out.push(c); cb(); } }),
    (error) => resolve([error ?? null, Buffer.concat(out).equals(data)]));
}));
test('pipeline error', () => new Promise((resolve) => {
  pipeline(Readable.from([Buffer.from('nonsense')]), zlib.createGunzip(),
    new Writable({ write(c, e, cb) { cb(); } }),
    (error) => resolve(describe(error)));
}));

test('callbacks', async () => {
  const call = (name, input, options) => new Promise((resolve) => {
    zlib[name](input, options ?? {}, (error, result) => resolve(
      error ? describe(error) : [result.length, Buffer.isBuffer(result)]));
  });
  return [
    await call('gzip', 'hello'), await call('gunzip', g),
    await call('gunzip', Buffer.from('xx')),
    await call('inflate', d, { maxOutputLength: 1 }),
    await call('unzip', d, { info: true }),
  ];
});
test('many at once', async () => {
  const items = Array.from({ length: 30 }, (_, i) => `item ${i}`);
  return Promise.all(items.map((item) => new Promise((resolve) => {
    zlib.gzip(item, (e, packed) => zlib.gunzip(packed,
      (e2, out) => resolve(out.toString())));
  })));
});

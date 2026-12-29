const zlib = require('zlib');
const g = zlib.gzipSync('hello');
const d = zlib.deflateSync('hello');
const text = (buffer) => buffer.toString('latin1');
const cat = (...parts) => Buffer.concat(parts.map((p) => Buffer.from(p)));

// Outputs that have no freedom: the bytes of the wrappers and small inputs.
for (const [name, make] of [
  ['deflate', (o) => zlib.deflateSync('hello', o)],
  ['gzip', (o) => zlib.gzipSync('hello', o)],
  ['raw', (o) => zlib.deflateRawSync('hello', o)],
]) {
  for (const options of [{}, { level: 0 }, { level: 1 }, { level: 3 },
    { level: 6 }, { level: 9 }, { strategy: 2 }, { windowBits: 9 },
    { memLevel: 1 }]) {
    test(`bytes ${name} ${JSON.stringify(options)}`,
      () => make(options).toString('hex'));
  }
}
test('window 8', () => zlib.deflateSync('a', { windowBits: 8 }).toString('hex'));
test('dictionary bytes', () => zlib.deflateSync('hello world hello', {
  dictionary: Buffer.from('hello world'),
}).toString('hex'));

const junk = {
  members: cat(g, g), abc: cat(g, 'abc'), zero: cat(g, [0]),
  zeros: cat(g, [0, 0, 1, 2]), magic1: cat(g, [0x1f]), magic0: cat(g, [0x1f, 0]),
  magic2: cat(g, [0x1f, 0x8b]), part: cat(g, g.subarray(0, 12)),
  gzero: cat(g, [0], g), gabcg: cat(g, 'abc', g), dabc: cat(d, 'abc'),
  dd: cat(d, d), dg: cat(d, g), gd: cat(g, d), one: Buffer.from([1]),
  empty: Buffer.alloc(0), garbage: Buffer.from('garbage!!'),
  cutGzip: g.subarray(0, 10), cutZlib: d.subarray(0, 5),
  badCrc: (() => { const b = Buffer.from(g); b[b.length - 5] ^= 1; return b; })(),
  badLength: (() => { const b = Buffer.from(g); b[b.length - 1] ^= 1; return b; })(),
  badAdler: (() => { const b = Buffer.from(d); b[b.length - 1] ^= 1; return b; })(),
};
for (const [name, input] of Object.entries(junk)) {
  for (const fn of ['gunzipSync', 'inflateSync', 'unzipSync', 'inflateRawSync']) {
    test(`${fn} ${name}`, () => text(zlib[fn](input)));
    test(`${fn} ${name} reject`,
      () => text(zlib[fn](input, { rejectGarbageAfterEnd: true })));
  }
}
test('sync flush end', () => text(zlib.inflateSync(d.subarray(0, 5), {
  finishFlush: zlib.constants.Z_SYNC_FLUSH,
})));

const dictionary = Buffer.from('hello world');
const wrapped = zlib.deflateSync('hello hello', { dictionary });
const raw = zlib.deflateRawSync('hello hello', { dictionary });
test('no dictionary', () => text(zlib.inflateSync(wrapped)));
test('bad dictionary', () => text(zlib.inflateSync(wrapped, {
  dictionary: Buffer.from('other') })));
test('dictionary', () => text(zlib.inflateSync(wrapped, { dictionary })));
test('unused dictionary', () => text(zlib.inflateSync(d, { dictionary })));
test('raw dictionary', () => text(zlib.inflateRawSync(raw, { dictionary })));
test('raw without dictionary', () => text(zlib.inflateRawSync(raw)));

for (const n of [1, 4, 5, 6]) {
  test(`maxOutputLength ${n}`,
    () => text(zlib.gunzipSync(g, { maxOutputLength: n })));
  test(`maxOutputLength deflate ${n}`,
    () => zlib.deflateSync('hello', { maxOutputLength: n }).length);
}
test('bomb', () => zlib.inflateSync(zlib.deflateSync(Buffer.alloc(1e7)),
  { maxOutputLength: 1000 }));

const bad = [
  { level: 10 }, { level: -2 }, { level: '1' }, { level: NaN }, { level: 1.5 },
  { level: null }, { memLevel: 0 }, { memLevel: 10 }, { strategy: 5 },
  { windowBits: 7 }, { windowBits: 16 }, { windowBits: 8 }, { windowBits: 0 },
  { chunkSize: 10 }, { chunkSize: Infinity }, { chunkSize: NaN }, { flush: 7 },
  { finishFlush: -1 }, { dictionary: 'x' }, { maxOutputLength: 0 },
  { rejectGarbageAfterEnd: 1 },
];
bad.forEach((options, i) => {
  test(`options ${i}`, () => text(zlib.inflateSync(
    zlib.deflateSync('a', options), options)));
  test(`options inflate ${i}`, () => text(zlib.inflateSync(d, options)));
});
test('gzip window 8', () => zlib.gzipSync('a', { windowBits: 8 }));

for (const input of [5, undefined, null, {}]) {
  test(`input ${String(input)}`, () => zlib.deflateSync(input));
}
test('input kinds', () => [new Uint16Array([1, 2]), new ArrayBuffer(3),
  new DataView(new ArrayBuffer(3)), 'é'].map(
  (input) => text(zlib.inflateSync(zlib.deflateSync(input)))));
test('callback missing', () => zlib.deflate('a'));
test('callback wrong', () => zlib.deflate('a', {}, 5));
test('info', () => {
  const result = zlib.deflateSync('a', { info: true });
  return [Object.keys(result), result.engine.constructor.name,
    result.engine.bytesWritten];
});

test('crc32', () => [zlib.crc32('hello'), zlib.crc32('hello', 5),
  zlib.crc32(Buffer.from('hello'), 0), zlib.crc32(''), zlib.crc32('é', 1)]);
for (const [data, value] of [[5], ['a', -1], ['a', 1.5], ['a', '1'], [new ArrayBuffer(1)]]) {
  test(`crc32 ${String(data)} ${String(value)}`, () => zlib.crc32(data, value));
}

test('exports', () => [zlib.Z_NO_FLUSH, zlib.Z_SYNC_FLUSH, zlib.DEFLATE,
  zlib.constants.Z_MAX_CHUNK === Infinity, Object.keys(zlib).includes('Z_OK'),
  Object.isFrozen(zlib.codes), zlib.codes, zlib.constants,
  zlib.BROTLI_OPERATION_PROCESS === undefined]);
test('lengths', () => ['deflate', 'deflateSync', 'createDeflate', 'Deflate',
  'gunzip', 'Gzip'].map((name) => [zlib[name].length, zlib[name].name]));
test('odd options', () => [zlib.createGzip(5).constructor.name,
  zlib.createGzip(null) instanceof require('stream').Transform]);

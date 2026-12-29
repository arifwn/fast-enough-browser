const zlib = require('zlib');
const { ZSTD_c_compressionLevel: LEVEL } = zlib.constants;
const z = zlib.zstdCompressSync('hello');
const text = (input, options) => zlib.zstdDecompressSync(input, options).toString();
const cat = (...parts) => Buffer.concat(parts.map((p) => Buffer.from(p)));

test('roundtrip', () => text(z));
test('garbage', () => text(Buffer.from('garbage!garbage')));
test('truncated', () => text(z.subarray(0, 6)));
test('empty', () => text(Buffer.alloc(0)));
test('frames', () => text(cat(z, z)));
test('junk', () => text(cat(z, 'abc')));
test('junk rejected', () => text(cat(z, 'abc'), { rejectGarbageAfterEnd: true }));
test('level', () => text(zlib.zstdCompressSync('a', { params: { [LEVEL]: 30 } })));
test('unknown param', () => zlib.zstdCompressSync('a', { params: { 999: 1 } }));
test('param type', () => zlib.zstdCompressSync('a', { params: { [LEVEL]: 'x' } }));
test('maxOutputLength', () => text(z, { maxOutputLength: 2 }));
test('flush range', () => zlib.createZstdCompress({ flush: 5 }));
test('finish range', () => zlib.createZstdDecompress({ finishFlush: 3 }));
test('dictionary', () => {
  const dictionary = Buffer.from('hello world, hello again');
  return text(zlib.zstdCompressSync('hello world', { dictionary }), { dictionary });
});
test('callback', () => new Promise((resolve) => {
  zlib.zstdCompress('abc', (e, packed) => zlib.zstdDecompress(packed,
    (e2, out) => resolve(out.toString())));
}));
test('stream', () => new Promise((resolve) => {
  const compress = zlib.createZstdCompress();
  const decompress = zlib.createZstdDecompress();
  let out = '';
  compress.pipe(decompress).on('data', (c) => { out += c; })
    .on('end', () => resolve([out.length, out.slice(0, 8)]));
  compress.write('q'.repeat(100000));
  compress.flush(() => compress.end('!'));
}));

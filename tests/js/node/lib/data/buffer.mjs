// Generates buffer.json: Node's output for Buffer encodings, read/write
// families, prototype methods, and error cases.
// Run: node tests/js/node/lib/data/buffer.mjs > tests/js/node/lib/data/buffer.json
import { Buffer, atob, btoa, isAscii, isUtf8 } from 'node:buffer';

function codeUnits(s) {
  const out = new Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

const encodings = [
  'utf8',
  'UTF-8',
  'hex',
  'base64',
  'base64url',
  'latin1',
  'binary',
  'ascii',
  'utf16le',
  'ucs2',
  'UCS-2',
  'utf-16le',
];

// Strings expressed as UTF-16 code units so lone surrogates survive JSON.
const sampleCodeUnits = [
  [],
  codeUnits('hello world'),
  codeUnits('café naïve résumé'),
  codeUnits('日本語テスト'),
  codeUnits('😀🎉🚀'),
  [0xd800], // lone high surrogate
  [0xdfff], // lone low surrogate
  [0x61, 0xd800, 0x62, 0xdfff, 0x63],
  [0x00, 0x7f, 0x80, 0xff, 0x100, 0x20ac],
];

const encodingRoundTrips = [];
for (const units of sampleCodeUnits) {
  const str = String.fromCharCode(...units);
  for (const enc of ['utf8', 'latin1', 'ascii', 'utf16le', 'base64', 'base64url', 'hex']) {
    const b = Buffer.from(str, enc);
    encodingRoundTrips.push({
      units,
      enc,
      bytes: [...b],
      back: codeUnits(b.toString(enc)),
      byteLen: Buffer.byteLength(str, enc),
    });
  }
}

// Specific encoding inputs (case-insensitive names, forgiving hex/base64, invalid utf8)
const specialDecodeStrings = [
  ['48656c6c6f', 'hex'],
  ['48656C6C6F', 'HEX'],
  ['414', 'hex'],
  ['41zz42', 'hex'],
  ['4z42', 'hex'],
  ['SGVsbG8=', 'base64'],
  ['SGVsbG8', 'base64'],
  ['SGVs bG8\n=', 'base64'],
  ['SGVs_bG8-', 'base64'],
  ['SGVs+bG8/', 'base64url'],
  ['SGVs_bG8-', 'base64url'],
  ['A', 'base64'],
  ['ab', 'base64'],
  ['abc', 'base64'],
  ['ab=c', 'base64'],
  ['a!b', 'base64'],
  ['hello', 'UTF-8'],
  ['hello', 'UCS-2'],
  ['hello', 'binary'],
  ['hello', 'utf-16le'],
];

const specialFromStrings = specialDecodeStrings.map(([s, enc]) => {
  const b = Buffer.from(s, enc);
  return { s, enc, bytes: [...b], isEnc: Buffer.isEncoding(enc) };
});

const invalidByteBuffers = [
  [0xff],
  [0xc3, 0x28],
  [0xc0, 0xaf],
  [0xe0, 0x80, 0xaf],
  [0xed, 0xa0, 0x80],
  [0xe2, 0x82, 0x28],
  [0xf0, 0x90, 0x80, 0x28],
  [0xf4, 0x90, 0x80, 0x80],
  [0xf4, 0x8f, 0xbf, 0xbf],
  [0x61, 0x00, 0x62], // odd utf16le
  [0x80, 0xc1, 0x41], // ascii high bits
];

const byteDecodings = invalidByteBuffers.map((arr) => {
  const b = Buffer.from(arr);
  const out = { arr, isUtf8: isUtf8(b), isAscii: isAscii(b), decoded: {} };
  for (const enc of encodings) {
    out.decoded[enc] = codeUnits(b.toString(enc));
  }
  return out;
});

// Read / Write families
const rwCases = [];
{
  const b = Buffer.alloc(16);
  const checks = [
    ['UInt8', 0, [0, 127, 255]],
    ['Uint8', 0, [42]],
    ['Int8', 0, [-128, -1, 0, 127]],
    ['UInt16LE', 0, [0, 0x1234, 0xffff]],
    ['Uint16LE', 0, [0xabcd]],
    ['UInt16BE', 0, [0, 0x1234, 0xffff]],
    ['Int16LE', 0, [-32768, -1, 0, 32767]],
    ['Int16BE', 0, [-32768, -1, 0, 32767]],
    ['UInt32LE', 0, [0, 0x12345678, 0xffffffff]],
    ['Uint32LE', 0, [0x80000000]],
    ['UInt32BE', 0, [0, 0x12345678, 0xffffffff]],
    ['Int32LE', 0, [-0x80000000, -1, 0, 0x7fffffff]],
    ['Int32BE', 0, [-0x80000000, -1, 0, 0x7fffffff]],
    ['FloatLE', 0, [0, 1.5, -3.25]],
    ['FloatBE', 0, [0, 1.5, -3.25]],
    ['DoubleLE', 0, [0, Math.PI, -1e100]],
    ['DoubleBE', 0, [0, Math.PI, -1e100]],
  ];
  for (const [kind, off, vals] of checks) {
    for (const v of vals) {
      b.fill(0);
      const end = b[`write${kind}`](v, off);
      const readBack = b[`read${kind}`](off);
      rwCases.push({ kind, off, v, end, readBack, bytes: [...b.subarray(0, end)] });
    }
  }
  // IntLE / IntBE / UIntLE / UIntBE byte lengths 1..6
  for (let len = 1; len <= 6; len++) {
    const uMax = 2 ** (8 * len) - 1;
    const sMin = -(2 ** (8 * len - 1));
    const sMax = 2 ** (8 * len - 1) - 1;
    for (const [kind, vals] of [
      ['UIntLE', [0, 1, uMax]],
      ['UIntBE', [0, 1, uMax]],
      ['UintLE', [uMax]],
      ['IntLE', [sMin, -1, 0, sMax]],
      ['IntBE', [sMin, -1, 0, sMax]],
    ]) {
      for (const v of vals) {
        b.fill(0);
        const end = b[`write${kind}`](v, 1, len);
        const readBack = b[`read${kind}`](1, len);
        rwCases.push({ kind, off: 1, len, v, end, readBack, bytes: [...b.subarray(1, end)] });
      }
    }
  }
  // BigInt64 / BigUInt64
  for (const [kind, vals] of [
    ['BigInt64LE', [-(2n ** 63n), -1n, 0n, (2n ** 63n) - 1n]],
    ['BigInt64BE', [-(2n ** 63n), -1n, 0n, (2n ** 63n) - 1n]],
    ['BigUInt64LE', [0n, 1n, (2n ** 64n) - 1n]],
    ['BigUint64LE', [(2n ** 64n) - 1n]],
    ['BigUInt64BE', [0n, 1n, (2n ** 64n) - 1n]],
  ]) {
    for (const v of vals) {
      b.fill(0);
      const end = b[`write${kind}`](v, 2);
      const readBack = b[`read${kind}`](2);
      rwCases.push({
        kind,
        off: 2,
        v: v.toString(),
        end,
        readBack: readBack.toString(),
        bytes: [...b.subarray(2, end)],
      });
    }
  }
}

// Prototype ops & module utilities
const protoOps = {};
{
  const b = Buffer.from('abcdef');
  protoOps.toJSON = b.toJSON();
  protoOps.sliceHex = b.slice(1, 4).toString('hex');
  protoOps.subarrayNeg = b.subarray(-2).toString('utf8');
  protoOps.equals = [b.equals(Buffer.from('abcdef')), b.equals(Buffer.from('abcdeg'))];
  protoOps.compare = [
    Buffer.compare(Buffer.from('abc'), Buffer.from('abd')),
    Buffer.compare(Buffer.from('abc'), Buffer.from('abc')),
    Buffer.compare(Buffer.from('abd'), Buffer.from('abc')),
    Buffer.from('abcdef').compare(Buffer.from('cd'), 0, 2, 2, 4),
  ];
  const cp = Buffer.from('abcdef');
  cp.copy(cp, 2, 0, 4);
  protoOps.copyOverlap = cp.toString();
  protoOps.fill = [
    [...Buffer.alloc(5).fill('€')],
    [...Buffer.alloc(4, 1).fill('')],
    [...Buffer.alloc(4).fill(0xab, 1, 3)],
  ];
  const wr = Buffer.alloc(6);
  protoOps.writePartialUtf8 = [wr.write('€€', 0, 4, 'utf8'), [...wr]];
  const wr16 = Buffer.alloc(4);
  protoOps.writePartialUtf16 = [wr16.write('😀', 0, 2, 'utf16le'), [...wr16]];
  const hay = Buffer.from('hello world hello');
  protoOps.search = [
    hay.indexOf('hello'),
    hay.indexOf('hello', 1),
    hay.lastIndexOf('hello'),
    hay.lastIndexOf('hello', 5),
    hay.includes('world'),
    hay.includes('nope'),
    hay.indexOf(0x6f),
    hay.lastIndexOf(0x6f),
    Buffer.from([0x00, 0x61, 0x00]).indexOf('a', 0, 'utf16le'),
    Buffer.from('abc').indexOf('', 2),
    Buffer.from('abc').lastIndexOf('', 1),
  ];
  const s16 = Buffer.from([1, 2, 3, 4]).swap16();
  const s32 = Buffer.from([1, 2, 3, 4]).swap32();
  const s64 = Buffer.from([1, 2, 3, 4, 5, 6, 7, 8]).swap64();
  protoOps.swaps = [[...s16], [...s32], [...s64]];
  const sym = Symbol.for('nodejs.util.inspect.custom');
  protoOps.inspect = [
    Buffer.alloc(0)[sym](),
    Buffer.from('hi')[sym](),
    Buffer.alloc(50, 1)[sym](),
    Buffer.alloc(51, 1)[sym](),
    Buffer.alloc(55, 2)[sym](),
  ];
  protoOps.concat = [
    [...Buffer.concat([Buffer.from('a'), Buffer.from('bc')])],
    [...Buffer.concat([Buffer.from('abc'), Buffer.from('def')], 4)],
    [...Buffer.concat([Buffer.from('ab')], 5)],
  ];
  protoOps.atobBtoa = [
    btoa('hello'),
    atob('aGVsbG8='),
    atob('  YQ == '),
    atob('YQ'),
  ];
}

// Errors
const errorCases = {};
{
  const b = Buffer.from([1, 2, 3, 4]);
  const cap = (k, fn) => {
    try {
      fn();
      errorCases[k] = null;
    } catch (e) {
      errorCases[k] = { code: e.code || null, name: e.name, message: e.message };
    }
  };
  cap('fromBadEnc', () => Buffer.from('a', 'nope'));
  cap('fromEmptyEnc', () => Buffer.from('a', ''));
  cap('toStringBadEnc', () => Buffer.alloc(0).toString('nope'));
  cap('allocNeg', () => Buffer.alloc(-1));
  cap('allocStr', () => Buffer.alloc('1'));
  cap('abOff', () => Buffer.from(new ArrayBuffer(4), 10));
  cap('abLen', () => Buffer.from(new ArrayBuffer(4), 2, 10));
  cap('readEmpty', () => Buffer.alloc(0).readUInt8(0));
  cap('readOOB', () => b.readUInt8(4));
  cap('readFloatOff', () => b.readUInt8(1.5));
  cap('readStrOff', () => b.readUInt8('0'));
  cap('writeUInt8OOB', () => b.writeUInt8(256, 0));
  cap('writeInt8OOB', () => b.writeInt8(-129, 0));
  cap('writeIntLELen', () => b.writeIntLE(0, 0, 7));
  cap('swap16Bad', () => Buffer.alloc(3).swap16());
  cap('swap32Bad', () => Buffer.alloc(3).swap32());
  cap('swap64Bad', () => Buffer.alloc(3).swap64());
  cap('fillEmptyBuf', () => b.fill(Buffer.alloc(0)));
  cap('btoaWide', () => btoa('\u0100'));
  cap('atobBadLen', () => atob('A'));
  cap('atobBadChar', () => atob('a!b'));
}

console.log(
  JSON.stringify(
    {
      encodingRoundTrips,
      specialFromStrings,
      byteDecodings,
      rwCases,
      protoOps,
      errorCases,
    },
    null,
    2
  )
);

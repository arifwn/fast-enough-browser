// PBKDF2, scrypt and HKDF, for tests/js/node/crypto/test_kdf.py; see
// hash_cases.js.
'use strict';

const crypto = require('crypto');

const out = {};
const pending = [];

function plain(value) {
  if (value === undefined) return null;
  if (value instanceof ArrayBuffer) {
    return { arrayBuffer: Buffer.from(value).toString('hex') };
  }
  if (Buffer.isBuffer(value)) return { buffer: value.toString('hex') };
  return value;
}

function failure(error) {
  return {
    error: error.constructor.name, code: error.code ?? null,
    message: error.message,
  };
}

function run(name, fn) {
  try {
    out[name] = { value: plain(fn()) };
  } catch (error) {
    out[name] = failure(error);
  }
}

// The callback form: what it throws, or what its callback hears.
function later(name, fn) {
  out[name] = null;
  run(name, () => {
    let returned = false;
    fn((...args) => {
      pending.push(name);
      out[name] = {
        after: returned, count: args.length,
        error: args[0] && failure(args[0]), value: plain(args[1]),
      };
    });
    returned = true;
  });
}

const pbkdf2 = [
  ['pw', 'salt', 1, 20, 'sha1'], ['pw', 'salt', 2, 32, 'SHA-256'],
  ['password', 'salt', 1000, 64, 'sha512'], ['', '', 1, 16, 'md5'],
  [new ArrayBuffer(2), new DataView(new ArrayBuffer(2)), 1, 8, 'sha1'],
  [new Uint16Array([1]), new Uint32Array([2]), 1, 8, 'sha1'],
  ['h\u00e9', Buffer.from([0, 1]), 3, 40, 'sha3-256'],
  ['a', 'b', 1, 8, 'RSA-SHA256'], ['a', 'b', 1, 8, 'md5-sha1'],
  ['a', 'b', 1, 8, 'blake2b512'], ['a', 'b', 1, 8, 'sha512-224'],
  ['a', 'b', 1, 0, 'sha1'], ['a', 'b', 1, 1], ['a', 'b', 1, 1, null],
  ['a', 'b', 1, 1, 'nope'], ['a', 'b', 1, 1, 'shake128'],
  [1, 'b', 1, 1, 'sha1'], [undefined, 'b', 1, 1, 'sha1'],
  ['a', 1, 1, 1, 'sha1'], ['a', 'b', 0, 1, 'sha1'],
  ['a', 'b', -1, 1, 'sha1'], ['a', 'b', 1.5, 1, 'sha1'],
  ['a', 'b', '1', 1, 'sha1'], ['a', 'b', 2 ** 31, 1, 'sha1'],
  ['a', 'b', 1, -1, 'sha1'], ['a', 'b', 1, 1.5, 'sha1'],
  ['a', 'b', 1, '1', 'sha1'], ['a', 'b', 1, 2 ** 33, 'sha1'],
  [1, 1, 0, -1, 1],
];
pbkdf2.forEach((args, index) => {
  run(`pbkdf2Sync ${index}`, () => crypto.pbkdf2Sync(...args));
  if (args.length === 5) {
    later(`pbkdf2 ${index}`, (done) => crypto.pbkdf2(...args, done));
  }
});
run('pbkdf2 no callback', () => crypto.pbkdf2('a', 'b', 1, 1, 'sha1'));
run('pbkdf2 no digest', () => crypto.pbkdf2('a', 'b', 1, 1, () => {}));

const mib = 1024 * 1024;
const small = { N: 1024, r: 8, p: 1 };
const scrypt = [
  ['pw', 'salt', 16], ['', '', 64, { N: 16 }],
  ['pw', 'salt', 16, { N: 1024, r: 4, p: 2 }],
  ['pw', 'salt', 16, { cost: 1024, blockSize: 4, parallelization: 2 }],
  ['pw', 'salt', 0], ['a', 'b', 8, { N: 0, r: 0, p: 0, maxmem: 0 }],
  ['a', 'b', 1, { N: 3 }], ['a', 'b', 1, { N: 1 }],
  ['a', 'b', 1, { N: 2 ** 20 }], ['a', 'b', 1, { N: 2 ** 16, r: 1 }],
  ['a', 'b', 1, { N: -2 }], ['a', 'b', 1, { N: '2' }],
  ['a', 'b', 1, { N: 1024.5 }], ['a', 'b', 1, { p: 2 ** 30 }],
  ['a', 'b', 1, { N: 2, cost: 2 }], ['a', 'b', 1, { r: 2, blockSize: 2 }],
  ['a', 'b', 1, { p: 2, parallelization: 2 }], ['a', 'b', 1, { maxmem: -1 }],
  ['a', 'b', 1, { maxmem: 100 }], ['a', 'b', 1, { maxmem: 1.5 }],
  ['a', 'b', 1, { maxmem: 2 ** 53 }],
  ['a', 'b', 1, { ...small, maxmem: 128 * 8 * 1027 }],
  ['a', 'b', 1, { ...small, maxmem: 128 * 8 * 1027 - 1 }],
  ['a', 'b', 4, { N: 2 ** 15, maxmem: 64 * mib }],
  ['a', 'b', 4, null], ['a', 'b', 4, 5], ['a', 'b', -1], ['a', 'b', '1'],
  ['a', 'b', 2 ** 31], [1, 'b', 1], ['a', 1, 1],
];
scrypt.forEach((args, index) => {
  run(`scryptSync ${index}`, () => crypto.scryptSync(...args));
  later(`scrypt ${index}`, (done) => crypto.scrypt(...args, done));
});
run('scrypt no callback', () => crypto.scrypt('a', 'b', 1));

const hkdf = [
  ['sha256', 'key', 'salt', 'info', 20], ['sha1', 'key', '', '', 64],
  ['sha512', 'k', 's', 'i', 200], ['md5-sha1', 'k', 's', 'i', 4],
  ['sha1', new ArrayBuffer(2), new Uint16Array([5]),
    new DataView(new ArrayBuffer(1)), 8],
  ['sha256', 'k', 's', 'i'.repeat(1024), 1], ['sha256', 'k', 's', 'i', 0],
  ['sha256', 'k', 's', 'i', 255 * 32 + 1], ['sha256', 'k', 's', 'i', 2 ** 31],
  ['sha256', 'k', 's', 'i', -1], ['sha256', 'k', 's', 'i', '1'],
  ['sha256', 'k', 's', 'i'.repeat(1025), 1], ['nope', 'k', 's', 'i', 1],
  [1, 'k', 's', 'i', 1], ['shake128', 'k', 's', 'i', 1],
  ['sha256', 1, 's', 'i', 1], ['sha256', undefined, 's', 'i', 1],
  ['sha256', 'k', 1, 'i', 1], ['sha256', 'k', 's', 1, 1],
];
hkdf.forEach((args, index) => {
  run(`hkdfSync ${index}`, () => crypto.hkdfSync(...args));
  later(`hkdf ${index}`, (done) => crypto.hkdf(...args, done));
});
run('hkdfSync most', () => crypto.hkdfSync('sha256', 'k', 's', 'i', 255 * 32)
  .byteLength);
run('hkdf no callback', () => crypto.hkdf('sha256', 'k', 's', 'i', 1));

process.on('exit', () => {
  out.called = { value: pending.length };
  console.log(JSON.stringify(out, null, 1));
});

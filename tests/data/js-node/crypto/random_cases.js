// The errors and fixed results of random values and timingSafeEqual, for
// tests/js/node/crypto/test_random.py; see hash_cases.js.
'use strict';

const crypto = require('crypto');

const out = {};

function run(name, fn) {
  try {
    const value = fn();
    out[name] = { value: value === undefined ? null : value };
  } catch (error) {
    out[name] = {
      error: error.constructor.name, name: error.name,
      code: error.code ?? null, message: error.message,
    };
  }
}

const sizes = [-1, '1', undefined, null, NaN, 2 ** 31, Infinity];
sizes.forEach((size, index) => {
  run(`randomBytes ${index}`, () => crypto.randomBytes(size));
});
run('randomBytes fraction', () => crypto.randomBytes(1.5).length);
run('randomBytes zero', () => crypto.randomBytes(0).length);
run('randomBytes callback', () => crypto.randomBytes(1, 5));
run('randomBytes null callback', () => crypto.randomBytes(1, null));

const ten = () => Buffer.alloc(10);
const fills = [
  [[1]], [1], [ten(), 11], [ten(), -1], [ten(), '1'], [ten(), 5, 6],
  [ten(), 0, -1], [ten(), 0, 2 ** 32], [new Uint32Array(4), 4, 1],
  [new Uint32Array(4), 0, 5], [new Uint32Array(4), 5],
];
fills.forEach((args, index) => {
  run(`randomFillSync ${index}`, () => { crypto.randomFillSync(...args); });
});
run('randomFillSync same', () => {
  const buffer = ten();
  const view = new DataView(new ArrayBuffer(4));
  const array = new ArrayBuffer(4);
  return [crypto.randomFillSync(buffer) === buffer,
    crypto.randomFillSync(view) === view,
    crypto.randomFillSync(array) === array];
});
run('randomFill no callback', () => crypto.randomFill(ten()));
run('randomFill bad offset', () => crypto.randomFill(ten(), 20, () => {}));
run('randomFill bad buffer', () => crypto.randomFill(1, () => {}));

const ints = [
  [], [0], [1], [-1], [5, 5], [6, 5], [1.5], ['1'], [0, 1.5], [2 ** 48],
  [0, 2 ** 48], [1, 2 ** 48 + 1], [-(2 ** 48), 0], [2 ** 53], [1, 2, 3],
  [undefined, 5], [null], [1, null], [0, 1, 'x'], [10, 'x'],
];
ints.forEach((args, index) => {
  run(`randomInt ${index}`, () => crypto.randomInt(...args));
});
run('randomInt one value', () => [crypto.randomInt(7, 8),
  crypto.randomInt(-3, -2), crypto.randomInt(5, undefined) < 5]);

[1, null, 'a', { disableEntropyCache: 1 }].forEach((options, index) => {
  run(`randomUUID ${index}`, () => crypto.randomUUID(options));
});

const arrays = {
  u8: new Uint8Array(3), i8: new Int8Array(2), c: new Uint8ClampedArray(2),
  i16: new Int16Array(2), u16: new Uint16Array(2), i32: new Int32Array(2),
  u32: new Uint32Array(2), bi64: new BigInt64Array(2),
  bu64: new BigUint64Array(2), f32: new Float32Array(2),
  f64: new Float64Array(1), dv: new DataView(new ArrayBuffer(2)),
  ab: new ArrayBuffer(2), arr: [1], num: 1, undef: undefined,
  buf: Buffer.alloc(2), max: new Uint8Array(65536),
  over: new Uint8Array(65537), overFloat: new Float32Array(20000),
  overWide: new Uint32Array(16385),
};
for (const [name, array] of Object.entries(arrays)) {
  run(`getRandomValues ${name}`,
      () => crypto.getRandomValues(array) === array);
  run(`webcrypto ${name}`,
      () => crypto.webcrypto.getRandomValues(array) === array);
}

const pairs = [
  [ten(), ten()], [ten(), Buffer.alloc(9)], ['a', ten()], [ten(), 'a'],
  [new Uint16Array(2), new Uint8Array(4)],
  [new ArrayBuffer(2), new DataView(new ArrayBuffer(2))], [1, 2],
  [undefined, ten()], [Buffer.from('ab'), Buffer.from('ac')],
];
pairs.forEach(([first, second], index) => {
  run(`timingSafeEqual ${index}`,
      () => crypto.timingSafeEqual(first, second));
});

const web = crypto.webcrypto;
run('webcrypto', () => [web === globalThis.crypto, web.constructor.name,
  Object.prototype.toString.call(web), Object.keys(web),
  crypto.getRandomValues === web.getRandomValues]);
run('module getRandomValues without this',
    () => crypto.getRandomValues.call(null, new Uint8Array(1)).length);
run('getRandomValues without this', () => {
  const { getRandomValues } = web;
  return getRandomValues(new Uint8Array(1));
});
run('randomUUID without this', () => {
  const { randomUUID } = web;
  return randomUUID();
});
run('other this', () => web.getRandomValues.call({}, new Uint8Array(1)));
run('new Crypto', () => new web.constructor());

console.log(JSON.stringify(out, null, 1));

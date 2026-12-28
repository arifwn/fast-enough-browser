// Secret keys and the small functions of phase 3, for
// tests/js/node/crypto/test_keys.py; see hash_cases.js.
'use strict';

const crypto = require('crypto');

const out = {};

function run(name, fn) {
  try {
    let value = fn();
    if (Buffer.isBuffer(value)) value = { buffer: value.toString('hex') };
    out[name] = { value: value === undefined ? null : value };
  } catch (error) {
    out[name] = {
      error: error.constructor.name, code: error.code ?? null,
      message: error.message,
    };
  }
}

const key = crypto.createSecretKey(Buffer.from('hello'));
run('shape', () => [key.type, key.symmetricKeySize, Object.keys(key),
  Object.prototype.toString.call(key), key.constructor.name,
  key instanceof crypto.KeyObject, JSON.stringify(key)]);
run('export', () => key.export());
run('export buffer', () => key.export({ format: 'buffer' }));
run('export jwk', () => key.export({ format: 'jwk' }));
run('export null', () => key.export(null));
run('export number', () => key.export(1));
run('export pem', () => key.export({ format: 'pem' }));
run('export is a copy', () => {
  key.export()[0] = 0;
  return key.export();
});
run('source is copied', () => {
  const source = Buffer.from('abc');
  const copy = crypto.createSecretKey(source);
  source[0] = 0;
  return copy.export();
});
const sources = [
  ['6162', 'hex'], ['h\u00e9llo'], ['ab', 'nope'], ['ab', 'buffer'],
  ['YWI', 'base64'], [''], [new ArrayBuffer(2)],
  [new DataView(new ArrayBuffer(3))], [new Uint16Array([513])],
  [new Uint8Array([1, 2, 3, 4]).subarray(1, 3)], [1], [undefined], [null],
  [{}], [key],
];
sources.forEach((args, index) => {
  run(`createSecretKey ${index}`,
      () => crypto.createSecretKey(...args).export());
});
run('equals', () => ['hello', 'hellp', 'hell'].map(
  (text) => key.equals(crypto.createSecretKey(text))).concat(key.equals(key)));
run('equals string', () => key.equals('hello'));
run('equals nothing', () => key.equals());
run('hmac', () => crypto.createHmac('sha1', key).update('x').digest('hex'));
run('hmac encoding', () =>
  crypto.createHmac('sha1', key, { encoding: 'hex' }).digest('hex'));
run('hkdf', () => Buffer.from(crypto.hkdfSync('sha1', key, 's', 'i', 4)));
run('pbkdf2', () => crypto.pbkdf2Sync(key, 's', 1, 4, 'sha1'));
run('scrypt', () => crypto.scryptSync(key, 's', 4));
run('hash', () => crypto.createHash('sha1').update(key));
run('new KeyObject', () => new crypto.KeyObject('secret', {}));
run('new KeyObject nothing', () => new crypto.KeyObject());
run('getFips', () => crypto.getFips());
run('lengths', () => [crypto.createSecretKey.length, crypto.KeyObject.length]);

console.log(JSON.stringify(out, null, 1));

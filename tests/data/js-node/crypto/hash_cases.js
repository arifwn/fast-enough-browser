// Hash and HMAC cases for tests/js/node/crypto/test_hash.py, run by Node
// (generate.sh writes hash_cases.json) and by js.node. Prints one JSON object.
'use strict';

const crypto = require('crypto');

const out = {};

// An outcome as plain data: a value, or what was thrown.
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

// The names js.node has too: not Keccak and not the truncated SHA-256/192.
const hashes = crypto.getHashes().filter(
  (name) => !name.startsWith('keccak') && !name.includes('192'));
run('getHashes', () => hashes);

const options = (name) => (
  name.startsWith('shake') ? { outputLength: 24 } : undefined);
const digest = (name, data, encoding) =>
  crypto.createHash(name, options(name)).update(data).digest(encoding);

for (const name of hashes) {
  run(`name ${name}`, () => digest(name, 'abc', 'hex'));
  run(`upper ${name}`, () => digest(name.toUpperCase(), 'abc', 'hex'));
  run(`hmac ${name}`, () =>
    crypto.createHmac(name, 'key').update('abc').digest('hex'));
}

const algorithms = [
  'blake2b512', 'blake2s256', 'md5', 'md5-sha1', 'ripemd160', 'sha1', 'sha224',
  'sha256', 'sha384', 'sha512', 'sha512-224', 'sha512-256', 'sha3-224',
  'sha3-256', 'sha3-384', 'sha3-512', 'shake128', 'shake256', 'sm3',
];
const big = Buffer.alloc(1 << 20, 'fastenough');
const pieces = [
  ['abc'], ['h\u00e9\u20ac\ud83d\ude00', 'utf8'], ['\u00e9\u00ff', 'latin1'],
  ['\u00e9abc', 'ascii'], ['00ff10', 'hex'], ['YWJjZA==', 'base64'],
  ['-_-_', 'base64url'], ['hi\ud800', 'utf16le'], [Buffer.from('buf')],
  [new Uint16Array([1, 2, 515])], [new DataView(new ArrayBuffer(3))],
  [new Uint8Array([9, 8, 7, 6]).subarray(1, 3)], ['', 'hex'], [''],
];
for (const name of algorithms) {
  run(`empty ${name}`, () =>
    crypto.createHash(name, options(name)).digest('hex'));
  run(`big ${name}`, () => digest(name, big, 'base64'));
  run(`split ${name}`, () => {
    const hash = crypto.createHash(name, options(name));
    for (const [data, encoding] of pieces) hash.update(data, encoding);
    return hash.digest('hex');
  });
  if (!name.startsWith('shake')) {
    run(`hmac split ${name}`, () => {
      const hmac = crypto.createHmac(name, 'k'.repeat(200));
      for (const [data, encoding] of pieces) hmac.update(data, encoding);
      return hmac.digest('base64');
    });
  }
}

const encodings = [
  undefined, 'hex', 'HEX', 'base64', 'base64url', 'latin1', 'binary', 'ascii',
  'utf8', 'UTF-8', 'utf16le', 'ucs2', 'buffer', 'nope', '', 5, null,
  { toString() { return 'hex'; } },
];
encodings.forEach((encoding, index) => {
  run(`digest ${index}`, () =>
    crypto.createHash('sha1').update('abc').digest(encoding));
  run(`hmac digest ${index}`, () =>
    crypto.createHmac('sha1', 'k').update('abc').digest(encoding));
  run(`oneshot ${index}`, () => crypto.hash('sha1', 'abc', encoding));
});
run('oneshot default', () => crypto.hash('sha256', 'abc'));
run('oneshot view', () => crypto.hash('sha1', Buffer.from('abc'), 'base64'));
run('oneshot xof', () =>
  crypto.hash('shake128', 'abc', { outputEncoding: 'base64', outputLength: 5 }));
run('oneshot xof 0', () => crypto.hash('shake256', 'abc', { outputLength: 0 }));
run('oneshot bad length', () => crypto.hash('sha1', 'a', { outputLength: 3 }));
run('oneshot options', () => crypto.hash('sha1', 'abc', {}));
run('oneshot bad name', () => crypto.hash('nope', 'abc'));
run('oneshot name type', () => crypto.hash(1, 'abc'));
run('oneshot data type', () => crypto.hash('sha1', new ArrayBuffer(1)));

run('copy', () => {
  const first = crypto.createHash('sha256').update('one');
  const second = first.copy().update('two');
  first.update('three');
  return [first.digest('hex'), second.digest('hex')];
});
run('copy xof', () => [
  crypto.createHash('shake128', { outputLength: 3 })
    .copy({ outputLength: 5 }).digest('hex'),
]);
run('copy bad length', () =>
  crypto.createHash('sha1').copy({ outputLength: 3 }));
run('chain', () => {
  const hash = crypto.createHash('sha1');
  const hmac = crypto.createHmac('sha1', 'k');
  return [hash.update('a') === hash, hmac.update('a') === hmac,
    hash instanceof crypto.Hash, hmac instanceof crypto.Hmac];
});

const finished = () => {
  const hash = crypto.createHash('sha1');
  hash.digest();
  return hash;
};
run('digest twice', () => finished().digest());
run('update after', () => finished().update('a'));
run('update after bad', () => finished().update(1));
run('copy after', () => finished().copy());
run('hmac digest twice', () => {
  const hmac = crypto.createHmac('sha1', 'k');
  hmac.digest();
  return [hmac.digest('hex'), hmac.digest().length];
});
run('hmac update after', () => {
  const hmac = crypto.createHmac('sha1', 'k');
  hmac.digest();
  hmac.update('a');
});

const bad = [
  1, null, undefined, {}, [1], new ArrayBuffer(1), true, function f() {}, 1n,
];
bad.forEach((value, index) => {
  run(`data type ${index}`, () => crypto.createHash('sha1').update(value));
  run(`hmac data type ${index}`, () =>
    crypto.createHmac('sha1', 'k').update(value));
});
run('odd hex', () => crypto.createHash('sha1').update('abc', 'HeX'));
run('bad update encoding', () => digest('sha1', 'abc', 'hex') ===
  crypto.createHash('sha1').update('abc', 'nope').digest('hex'));

for (const name of ['nope', '', 'RSA-SHA2-256', 'md4', 'whirlpool']) {
  run(`unknown ${name}`, () => crypto.createHash(name));
  run(`unknown hmac ${name}`, () => crypto.createHmac(name, 'k'));
}
run('no name', () => crypto.createHash());
run('name type', () => crypto.createHash(1));
run('hmac name type', () => crypto.createHmac(1, 'k'));
run('hmac xof', () => crypto.createHmac('shake128', 'k'));

const keys = [
  'ab', Buffer.from('ab'), new Uint8Array([97, 98]), new Uint16Array([25185]),
  new DataView(Uint8Array.from([97, 98]).buffer),
  Uint8Array.from([97, 98]).buffer, '', undefined, null, 5, {},
];
keys.forEach((key, index) => {
  run(`key ${index}`, () => crypto.createHmac('sha1', key).digest('hex'));
});
run('key encoding', () =>
  crypto.createHmac('sha1', '6162', { encoding: 'hex' }).digest('hex'));
run('key encoding bad', () =>
  crypto.createHmac('sha1', 'ab', { encoding: 'nope' }));
run('key encoding type', () =>
  crypto.createHmac('sha1', 'ab', { encoding: 5 }));

for (const [index, length] of [-1, 1.5, '3', null, 2 ** 32].entries()) {
  run(`output length ${index}`, () =>
    crypto.createHash('shake128', { outputLength: length }));
}
run('output length sha', () =>
  crypto.createHash('sha256', { outputLength: 31 }));
run('output length same', () =>
  crypto.createHash('sha256', { outputLength: 32 }).digest('hex'));

console.log(JSON.stringify(out, null, 1));

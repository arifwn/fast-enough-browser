// Node's `crypto`, as far as js.node has it (`docs/modules/js.md`,
// "js.node: crypto"). The byte work is Python's (`bindings/crypto.py`).
'use strict';

const {
  Hash, Hmac, createHash, createHmac, getHashes, hash,
} = require('internal/crypto/hash');
const {
  getRandomValues, randomBytes, randomFill, randomFillSync, randomInt,
  randomUUID, timingSafeEqual,
} = require('internal/crypto/random');
const {
  hkdf, hkdfSync, pbkdf2, pbkdf2Sync, scrypt, scryptSync,
} = require('internal/crypto/kdf');
const { crypto: webcrypto } = require('internal/crypto/webcrypto');

module.exports = {
  createHash,
  createHmac,
  getHashes,
  getRandomValues,
  hash,
  hkdf,
  hkdfSync,
  pbkdf2,
  pbkdf2Sync,
  randomBytes,
  randomFill,
  randomFillSync,
  randomInt,
  randomUUID,
  scrypt,
  scryptSync,
  timingSafeEqual,
  webcrypto,
  Hash,
  Hmac,
};

// Node's old names for randomBytes, hidden from enumeration.
for (const name of ['pseudoRandomBytes', 'prng', 'rng']) {
  Object.defineProperty(module.exports, name, {
    configurable: true, enumerable: false, writable: true, value: randomBytes,
  });
}

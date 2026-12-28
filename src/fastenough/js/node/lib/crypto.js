// Node's `crypto`, as far as js.node has it (`docs/modules/js.md`,
// "js.node: crypto"). The byte work is Python's (`bindings/crypto.py`).
'use strict';

const { codes } = require('internal/errors');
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
const { KeyObject, createSecretKey } = require('internal/crypto/keys');

// Node's `constants` are all OpenSSL's flags and numbers, and there is no
// OpenSSL API here to give them to.
const constants = Object.freeze(Object.create(null));

// No ciphers, and no FIPS mode.
function getCiphers() {
  return [];
}

function getFips() {
  return 0;
}

module.exports = {
  createHash,
  createHmac,
  createSecretKey,
  getCiphers,
  getFips,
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
  KeyObject,
};

Object.defineProperty(module.exports, 'constants', {
  configurable: false, enumerable: true, writable: false, value: constants,
});

// Node's other functions and classes: each says that it is missing, rather
// than being undefined.
for (const name of [
  'argon2', 'argon2Sync', 'checkPrime', 'checkPrimeSync', 'createCipheriv',
  'createDecipheriv', 'createDiffieHellman', 'createDiffieHellmanGroup',
  'createECDH', 'createMac', 'createPrivateKey', 'createPublicKey',
  'createSign', 'createVerify', 'decapsulate', 'diffieHellman',
  'encapsulate', 'generateKey', 'generateKeyPair', 'generateKeyPairSync',
  'generateKeySync', 'generatePrime', 'generatePrimeSync', 'getCipherInfo',
  'getCurves', 'getDiffieHellman', 'getMacs', 'parsePKCS12',
  'privateDecrypt', 'privateEncrypt', 'publicDecrypt', 'publicEncrypt',
  'randomUUIDv7', 'secureHeapUsed', 'setEngine', 'setFips', 'sign', 'verify',
  'Certificate', 'Cipheriv', 'Decipheriv', 'DiffieHellman',
  'DiffieHellmanGroup', 'ECDH', 'Sign', 'Verify', 'X509Certificate',
]) {
  const missing = function () {
    throw new codes.ERR_NOT_SUPPORTED_YET(`crypto.${name}()`);
  };
  Object.defineProperty(missing, 'name', { configurable: true, value: name });
  module.exports[name] = missing;
}

// Node's old names for randomBytes, hidden from enumeration.
for (const name of ['pseudoRandomBytes', 'prng', 'rng']) {
  Object.defineProperty(module.exports, name, {
    configurable: true, enumerable: false, writable: true, value: randomBytes,
  });
}

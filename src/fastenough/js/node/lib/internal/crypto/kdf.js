// PBKDF2, scrypt and HKDF (`internal/crypto/kdf`). The work is done at once,
// in the calling thread; a callback hears of it in a later turn of the loop.
'use strict';

const binding = internalBinding('crypto');
const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const {
  later, opensslError, outOfRange, validateFunction, validateInteger,
  validateString, isAnyArrayBuffer, isArrayBufferView,
} = require('internal/crypto/util');
const { isKeyObject, keyBytes } = require('internal/crypto/keys');

const BufferFrom = Buffer.from;
const { defineProperty: ObjectDefineProperty } = Object;
const ErrorCtor = Error;

const kMaxInt32 = 2 ** 31 - 1;
const kMaxUint32 = 2 ** 32 - 1;
const kMaxSafe = 2 ** 53 - 1;

// A string (utf8) or bytes, as a view or an ArrayBuffer.
function byteSource(value, name, types) {
  if (typeof value === 'string') return BufferFrom(value, 'utf8');
  if (isArrayBufferView(value) || isAnyArrayBuffer(value)) return value;
  throw new codes.ERR_INVALID_ARG_TYPE(name, types, value);
}

const kSourceTypes =
  ['string', 'ArrayBuffer', 'Buffer', 'TypedArray', 'DataView'];

function digestName(digest) {
  const name = binding.resolve(digest);
  if (name === '') {
    throw opensslError('ERR_OSSL_EVP_UNSUPPORTED', '0308010C', 'unsupported');
  }
  if (name === undefined) throw new codes.ERR_CRYPTO_INVALID_DIGEST(digest);
  return name;
}

function derivationFailed(name) {
  return new ErrorCtor(`${name} derivation failed`);
}

// PBKDF2 ----------------------------------------------------------------
//
// The checks give the arguments, or `failure`: an error of the derivation,
// which the sync form throws and the callback form hands to its callback.

function pbkdf2Check(password, salt, iterations, keylen, digest) {
  validateString(digest, 'digest');
  password = byteSource(password, 'password', kSourceTypes);
  salt = byteSource(salt, 'salt', kSourceTypes);
  validateInteger(iterations, 'iterations', 1, kMaxInt32);
  validateInteger(keylen, 'keylen', 0, kMaxInt32);
  const name = digestName(digest);
  let failure;
  if (name === 'shake_128' || name === 'shake_256') {
    failure = derivationFailed('PBKDF2');
    for (const [key, value] of [
      ['library', 'Provider routines'],
      ['reason', 'xof digests not allowed'],
      ['code', 'ERR_OSSL_XOF_DIGESTS_NOT_ALLOWED'],
    ]) {
      ObjectDefineProperty(failure, key, {
        value, enumerable: true, writable: true, configurable: true,
      });
    }
  } else if (keylen === 0) {
    failure = derivationFailed('PBKDF2');
  }
  return { name, password, salt, failure };
}

function pbkdf2Derive({ name, password, salt }, iterations, keylen) {
  return BufferFrom(
    binding.pbkdf2(name, password, salt, iterations, keylen));
}

function pbkdf2Sync(password, salt, iterations, keylen, digest) {
  const checked = pbkdf2Check(password, salt, iterations, keylen, digest);
  if (checked.failure !== undefined) throw checked.failure;
  return pbkdf2Derive(checked, iterations, keylen);
}

function pbkdf2(password, salt, iterations, keylen, digest, callback) {
  if (typeof digest === 'function') {
    callback = digest;
    digest = undefined;
  }
  const checked = pbkdf2Check(password, salt, iterations, keylen, digest);
  validateFunction(callback, 'callback');
  if (checked.failure !== undefined) return later(callback, checked.failure);
  later(callback, null, pbkdf2Derive(checked, iterations, keylen));
}

// scrypt ----------------------------------------------------------------

const scryptDefaults = {
  cost: 16384, blockSize: 8, parallelization: 1, maxmem: 32 * 1024 * 1024,
};
const scryptNames = [
  ['N', 'cost'], ['r', 'blockSize'], ['p', 'parallelization'],
];

function memoryExceeded() {
  return new codes.ERR_CRYPTO_INVALID_SCRYPT_PARAMS(
    'error:030000AC:digital envelope routines::memory limit exceeded');
}

// What OpenSSL accepts.
function checkScryptParams(n, r, p, maxmem) {
  // N is a power of two above 1 (it fits 32 bits, so `&` is exact).
  if (n < 2 || ((n & (n - 1)) >>> 0) !== 0) {
    throw new codes.ERR_CRYPTO_INVALID_SCRYPT_PARAMS();
  }
  if (p > (2 ** 30 - 1) / r ||
      (16 * r <= 63 && n >= 2 ** (16 * r)) ||
      p * 128 * r > kMaxInt32 ||
      128 * r * (n + p + 2) > maxmem) {
    throw memoryExceeded();
  }
}

function scryptCheck(password, salt, keylen, options) {
  password = byteSource(password, 'password', kSourceTypes);
  salt = byteSource(salt, 'salt', kSourceTypes);
  validateInteger(keylen, 'keylen', 0, kMaxInt32);
  let { cost, blockSize, parallelization, maxmem } = scryptDefaults;
  if (options) {
    const given = [];
    for (const [short, long] of scryptNames) {
      let value = options[short];
      if (value !== undefined) validateInteger(value, short, 0, kMaxUint32);
      const other = options[long];
      if (other !== undefined) {
        if (value !== undefined) {
          throw new codes.ERR_INCOMPATIBLE_OPTION_PAIR(short, long);
        }
        validateInteger(other, long, 0, kMaxUint32);
        value = other;
      }
      given[given.length] = value;
    }
    if (options.maxmem !== undefined) {
      validateInteger(options.maxmem, 'maxmem', 0, kMaxSafe);
      maxmem = options.maxmem || maxmem;
    }
    // Zero means the default.
    cost = given[0] || cost;
    blockSize = given[1] || blockSize;
    parallelization = given[2] || parallelization;
    checkScryptParams(cost, blockSize, parallelization, maxmem);
  }
  return { password, salt, cost, blockSize, parallelization, keylen };
}

function scryptDerive(p) {
  return BufferFrom(binding.scrypt(
    p.password, p.salt, p.cost, p.blockSize, p.parallelization, p.keylen));
}

function scryptSync(password, salt, keylen, options = undefined) {
  return scryptDerive(scryptCheck(password, salt, keylen, options));
}

function scrypt(password, salt, keylen, options, callback = options) {
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  }
  const checked = scryptCheck(password, salt, keylen, options);
  validateFunction(callback, 'callback');
  later(callback, null, scryptDerive(checked));
}

// HKDF ------------------------------------------------------------------

const kByteTypes =
  ['string', 'ArrayBuffer', 'TypedArray', 'DataView', 'Buffer'];
const kKeyTypes = ['string', 'SecretKeyObject', 'ArrayBuffer', 'TypedArray',
                   'DataView', 'Buffer'];
// The digest sizes, for the most bytes HKDF gives: 255 of them.
const digestSizes = Object.create(null);

function digestSize(name) {
  return digestSizes[name] ??= binding.createHash(name).size;
}

function hkdfCheck(digest, ikm, salt, info, length) {
  validateString(digest, 'digest');
  const key = isKeyObject(ikm)
    ? keyBytes(ikm) : byteSource(ikm, 'ikm', kKeyTypes);
  salt = byteSource(salt, 'salt', kByteTypes);
  info = byteSource(info, 'info', kByteTypes);
  validateInteger(length, 'length', 0, kMaxSafe);
  if (info.byteLength > 1024) {
    throw outOfRange(
      'info', 'must not contain more than 1024 bytes', info.byteLength);
  }
  const name = digestName(digest);
  const size = digestSize(name);
  // An XOF has no size: the sync form calls the length invalid, the
  // callback form says the derivation failed, as Node does.
  if (size !== 0 && length > size * 255) {
    throw new codes.ERR_CRYPTO_INVALID_KEYLEN();
  }
  return { name, key, salt, info, length, size };
}

function hkdfDerive(p) {
  return binding.hkdf(p.name, p.key, p.salt, p.info, p.length);
}

function hkdfSync(digest, ikm, salt, info, length) {
  const checked = hkdfCheck(digest, ikm, salt, info, length);
  if (checked.size === 0) throw new codes.ERR_CRYPTO_INVALID_KEYLEN();
  if (checked.length === 0) throw derivationFailed('HKDF');
  return hkdfDerive(checked);
}

function hkdf(digest, ikm, salt, info, length, callback) {
  const checked = hkdfCheck(digest, ikm, salt, info, length);
  validateFunction(callback, 'callback');
  if (checked.size === 0 || checked.length === 0) {
    return later(callback, derivationFailed('HKDF'));
  }
  later(callback, null, hkdfDerive(checked));
}

module.exports = {
  hkdf, hkdfSync, pbkdf2, pbkdf2Sync, scrypt, scryptSync,
};

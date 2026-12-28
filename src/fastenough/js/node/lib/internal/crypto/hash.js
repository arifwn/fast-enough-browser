// Hash, Hmac and the one-shot hash() (`internal/crypto/hash`). Neither class
// is a stream here: js.node has no streams yet.
'use strict';

const binding = internalBinding('crypto');
const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const {
  deprecated, namedEncoding, opensslError, toBytes, validateInteger,
  validateObject, validateString, isAnyArrayBuffer, isArrayBufferView,
} = require('internal/crypto/util');
const { isKeyObject, keyBytes: secretBytes } =
  require('internal/crypto/keys');

const {
  create: ObjectCreate,
} = Object;
const BufferFrom = Buffer.from;
const { apply: ReflectApply } = Reflect;
const { toString: BufferToString } = Buffer.prototype;
const SymbolCtor = Symbol;
const ErrorCtor = Error;
const ArrayBufferCtor = ArrayBuffer;

const kHandle = SymbolCtor('kHandle');
const kFinalized = SymbolCtor('kFinalized');
const kOutputLength = SymbolCtor('kOutputLength');
const kXof = SymbolCtor('kXof');

const kMaxUint32 = 2 ** 32 - 1;

function notXof() {
  return opensslError('ERR_OSSL_EVP_NOT_XOF_OR_INVALID_LENGTH', '030000B2',
                      'not XOF or invalid length');
}

function unsupported() {
  return opensslError('ERR_OSSL_EVP_UNSUPPORTED', '0308010C', 'unsupported');
}

function warnXof() {
  deprecated('Creating SHAKE128/256 digests without an explicit ' +
             'options.outputLength is deprecated.', 'DEP0198');
}

function givenOutputLength(options) {
  if (options === null || typeof options !== 'object') return undefined;
  const length = options.outputLength;
  if (length !== undefined) {
    validateInteger(length, 'options.outputLength', 0, kMaxUint32);
  }
  return length;
}

// Give `hash` its handle, and how many bytes its digest gives: `length` if
// asked, else the digest's size, or `xof` for an XOF.
function initHash(hash, handle, length, xof) {
  const size = handle.size;
  if (size === 0) {
    if (length === undefined) warnXof();
  } else if (length !== undefined && length !== size) {
    throw notXof();
  }
  hash[kHandle] = handle;
  hash[kOutputLength] = length ?? (size === 0 ? xof : size);
  hash[kXof] = xof;
  hash[kFinalized] = false;
}

// The default length of an XOF, by the handle's name.
function xofLength(name) {
  return name === 'shake_128' ? 16 : 32;
}

function findDigest(algorithm) {
  const name = binding.resolve(algorithm);
  if (name === '') throw unsupported();
  if (name === undefined) throw new ErrorCtor('Digest method not supported');
  return name;
}

function newHash(object, algorithm, options) {
  validateString(algorithm, 'algorithm');
  const length = givenOutputLength(options);
  const name = findDigest(algorithm);
  initHash(object, binding.createHash(name), length, xofLength(name));
  return object;
}

function Hash(algorithm, options) {
  deprecated('crypto.Hash constructor is deprecated.', 'DEP0179');
  return newHash(new.target ? this : ObjectCreate(Hash.prototype),
                 algorithm, options);
}

function createHash(algorithm, options) {
  return newHash(ObjectCreate(Hash.prototype), algorithm, options);
}

function checkNotFinalized(hash) {
  if (hash[kFinalized]) throw new codes.ERR_CRYPTO_HASH_FINALIZED();
}

function update(data, encoding) {
  checkNotFinalized(this);
  this[kHandle].update(toBytes(data, encoding, 'data'));
  return this;
}

// The digest bytes in the encoding `encoding` names, else as a Buffer.
function encode(bytes, encoding) {
  const buffer = BufferFrom(bytes);
  if (encoding === undefined) return buffer;
  const found = namedEncoding(`${encoding}`);
  return found === undefined
    ? buffer : ReflectApply(BufferToString, buffer, [found]);
}

Hash.prototype.update = update;

Hash.prototype.digest = function digest(encoding) {
  checkNotFinalized(this);
  const bytes = this[kHandle].digest(this[kOutputLength]);
  this[kFinalized] = true;
  return encode(bytes, encoding);
};

Hash.prototype.copy = function copy(options) {
  checkNotFinalized(this);
  const source = this[kHandle];
  const length = givenOutputLength(options);
  const hash = ObjectCreate(Hash.prototype);
  initHash(hash, source.copy(), length, this[kXof]);
  return hash;
};

// The bytes of an HMAC key.
function keyBytes(key, encoding) {
  if (typeof key === 'string') {
    const found = encoding === 'buffer' ? undefined : encoding;
    return BufferFrom(key, found ?? 'utf8');
  }
  if (isArrayBufferView(key) || isAnyArrayBuffer(key)) return key;
  if (isKeyObject(key)) return secretBytes(key);
  throw new codes.ERR_INVALID_ARG_TYPE(
    'key',
    ['string', 'ArrayBuffer', 'Buffer', 'TypedArray', 'DataView', 'KeyObject',
     'CryptoKey'],
    key);
}

function newHmac(object, algorithm, key, options) {
  validateString(algorithm, 'hmac');
  let encoding;
  if (options && (encoding = options.encoding) != null) {
    validateString(encoding, 'options.encoding');
  }
  const bytes = keyBytes(key, encoding);
  const name = binding.resolve(algorithm);
  if (name === '') throw unsupported();
  if (name === undefined) {
    throw new codes.ERR_CRYPTO_INVALID_DIGEST(algorithm);
  }
  if (name === 'shake_128' || name === 'shake_256') {
    // What Node says: OpenSSL has no HMAC over an XOF and gives no reason.
    throw new ErrorCtor('error:00000000:lib(0)::reason(0)');
  }
  object[kHandle] = binding.createHmac(name, bytes);
  object[kFinalized] = false;
  return object;
}

function Hmac(algorithm, key, options) {
  deprecated('crypto.Hmac constructor is deprecated.', 'DEP0181');
  return newHmac(new.target ? this : ObjectCreate(Hmac.prototype),
                 algorithm, key, options);
}

function createHmac(algorithm, key, options) {
  return newHmac(ObjectCreate(Hmac.prototype), algorithm, key, options);
}

Hmac.prototype.update = update;

Hmac.prototype.digest = function digest(encoding) {
  // A second digest is empty, as in Node.
  if (this[kFinalized]) return encode(new ArrayBufferCtor(0), encoding);
  const bytes = this[kHandle].digest(0);
  this[kFinalized] = true;
  return encode(bytes, encoding);
};

function hash(algorithm, data, options) {
  validateString(algorithm, 'algorithm');
  if (typeof data !== 'string' && !isArrayBufferView(data)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'input', ['string', 'Buffer', 'TypedArray', 'DataView'], data);
  }
  let outputEncoding;
  let length;
  if (typeof options === 'string') {
    outputEncoding = options;
  } else if (options !== undefined) {
    validateObject(options, 'options');
    outputEncoding = options.outputEncoding;
    length = givenOutputLength(options);
  }
  let found = 'hex';
  if (outputEncoding !== undefined) {
    validateString(outputEncoding, 'outputEncoding');
    // For this function, as in Node, the empty string names utf8.
    found = outputEncoding === '' ? 'utf8' : namedEncoding(outputEncoding);
    if (found === undefined && outputEncoding !== 'buffer') {
      throw new codes.ERR_INVALID_ARG_VALUE('outputEncoding', outputEncoding);
    }
  }
  const name = binding.resolve(algorithm);
  if (name === '') throw unsupported();
  if (name === undefined) {
    throw new ErrorCtor(`Digest method ${algorithm} is not supported`);
  }
  const handle = binding.createHash(name);
  if (handle.size === 0) {
    if (length === undefined) {
      warnXof();
      length = xofLength(name);
    }
  } else if (length !== undefined && length !== handle.size) {
    throw new ErrorCtor(`Output length ${length} is invalid for ${algorithm}, ` +
                    'which does not support XOF');
  }
  handle.update(typeof data === 'string' ? BufferFrom(data, 'utf8') : data);
  const bytes = BufferFrom(handle.digest(length ?? handle.size));
  return found === undefined
    ? bytes : ReflectApply(BufferToString, bytes, [found]);
}

function getHashes() {
  return binding.getHashes();
}

module.exports = { Hash, Hmac, createHash, createHmac, getHashes, hash };

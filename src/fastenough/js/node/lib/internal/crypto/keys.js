// Secret keys (`internal/crypto/keys`): KeyObject and createSecretKey. There
// are no public or private keys.
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const {
  namedEncoding, validateObject, isAnyArrayBuffer, isArrayBufferView,
} = require('internal/crypto/util');

const {
  defineProperty: ObjectDefineProperty,
} = Object;
const BufferAlloc = Buffer.alloc;
const BufferFrom = Buffer.from;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const BufferToString = uncurry(Buffer.prototype.toString);
const BufferEquals = uncurry(Buffer.prototype.equals);
const Uint8ArraySet = uncurry(Uint8Array.prototype.set);
const Uint8ArrayCtor = Uint8Array;

const kConstruct = Symbol('kConstruct');
// Set by the classes' static blocks.
let isKeyObject;
let keyBytes;

class KeyObject {
  #type;
  #bytes;

  constructor(type, handle, construct = undefined) {
    // Only createSecretKey makes one; others get what Node tells them.
    if (construct !== kConstruct) {
      if (type !== 'secret' && type !== 'public' && type !== 'private') {
        throw new codes.ERR_INVALID_ARG_VALUE('type', type);
      }
      throw new codes.ERR_INVALID_ARG_TYPE('handle', 'object', handle);
    }
    this.#type = type;
    this.#bytes = handle;
  }

  static {
    isKeyObject = (value) =>
      value !== null && typeof value === 'object' && #bytes in value;
    // The key's own bytes: not for programs, who could change them.
    keyBytes = (key) => key.#bytes;
  }

  get type() {
    return this.#type;
  }

  equals(otherKeyObject) {
    if (!isKeyObject(otherKeyObject)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'otherKeyObject', 'KeyObject', otherKeyObject);
    }
    return otherKeyObject.#type === this.#type &&
      BufferEquals(this.#bytes, otherKeyObject.#bytes);
  }

  static from() {
    throw new codes.ERR_NOT_SUPPORTED_YET('crypto.KeyObject.from()');
  }

  toCryptoKey() {
    throw new codes.ERR_NOT_SUPPORTED_YET('crypto.KeyObject.toCryptoKey()');
  }
}

ObjectDefineProperty(KeyObject.prototype, Symbol.toStringTag, {
  configurable: true, value: 'KeyObject',
});

class SecretKeyObject extends KeyObject {
  get symmetricKeySize() {
    return keyBytes(this).length;
  }

  export(options) {
    let format;
    if (options !== undefined) {
      validateObject(options, 'options');
      format = options.format;
      if (format !== undefined && format !== 'buffer' && format !== 'jwk') {
        throw new codes.ERR_INVALID_ARG_VALUE(
          'options.format', format,
          "must be one of: undefined, 'buffer', 'jwk'");
      }
    }
    const bytes = keyBytes(this);
    if (format === 'jwk') {
      return { kty: 'oct', k: BufferToString(bytes, 'base64url') };
    }
    const copy = BufferAlloc(bytes.length);
    Uint8ArraySet(copy, bytes);
    return copy;
  }
}

function createSecretKey(key, encoding) {
  let view;
  if (typeof key === 'string') {
    if (encoding !== undefined && encoding !== 'buffer' &&
        namedEncoding(encoding) === undefined) {
      throw new codes.ERR_UNKNOWN_ENCODING(encoding);
    }
    view = BufferFrom(key, namedEncoding(encoding) ?? 'utf8');
  } else if (isArrayBufferView(key)) {
    view = new Uint8ArrayCtor(key.buffer, key.byteOffset, key.byteLength);
  } else if (isAnyArrayBuffer(key)) {
    view = new Uint8ArrayCtor(key);
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'key', ['ArrayBuffer', 'Buffer', 'TypedArray', 'DataView'], key);
  }
  const bytes = BufferAlloc(view.length);
  Uint8ArraySet(bytes, view);
  return new SecretKeyObject('secret', bytes, kConstruct);
}

module.exports = { KeyObject, createSecretKey, isKeyObject, keyBytes };

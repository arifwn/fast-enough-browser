// Argument checks and byte helpers that the parts of `crypto` share
// (`internal/crypto/util`).
'use strict';

const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const { isAnyArrayBuffer, isArrayBufferView } = require('internal/util/types');

const { isInteger: NumberIsInteger } = Number;
const { apply: ReflectApply } = Reflect;
const { toLowerCase: StringToLowerCase } = String.prototype;
const { defineProperty: ObjectDefineProperty } = Object;
const BufferFrom = Buffer.from;
const BufferIsEncoding = Buffer.isEncoding;

function validateString(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
}

function validateNumber(value, name) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
}

function validateObject(value, name) {
  if (value === null || typeof value !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
}

function validateFunction(value, name) {
  if (typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'function', value);
  }
}

// An integer from `min` to `max`.
function validateInteger(value, name, min, max) {
  validateNumber(value, name);
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  if (value < min || value > max) {
    throw new codes.ERR_OUT_OF_RANGE(name, `>= ${min} && <= ${max}`, value);
  }
}

// An Error with the properties Node gives an OpenSSL failure.
function opensslError(code, hex, reason) {
  const library = 'digital envelope routines';
  const error = new Error(`error:${hex}:${library}::${reason}`);
  for (const [key, value] of [
    ['library', library], ['reason', reason], ['code', code],
  ]) {
    ObjectDefineProperty(error, key, {
      value, enumerable: true, writable: true, configurable: true,
    });
  }
  return error;
}

// The Buffer encoding that `encoding` names, or undefined.
function namedEncoding(encoding) {
  if (typeof encoding !== 'string') return undefined;
  return BufferIsEncoding(encoding)
    ? ReflectApply(StringToLowerCase, encoding, []) : undefined;
}

// The bytes of a `data` argument: a string in `encoding` (utf8 for one that
// is unknown), or a view. `name` is the argument's in errors.
function toBytes(data, encoding, name) {
  if (typeof data === 'string') {
    const found = namedEncoding(encoding);
    if (found === 'hex' && data.length % 2 !== 0) {
      throw new codes.ERR_INVALID_ARG_VALUE(
        'encoding', encoding, `is invalid for data of length ${data.length}`);
    }
    return BufferFrom(data, found ?? 'utf8');
  }
  if (!isArrayBufferView(data)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      name, ['string', 'Buffer', 'TypedArray', 'DataView'], data);
  }
  return data;
}

// A warning Node gives once for something deprecated.
const warned = Object.create(null);
function deprecated(message, code) {
  if (warned[code] === true) return;
  warned[code] = true;
  require('process').emitWarning(message, 'DeprecationWarning', code);
}

module.exports = {
  deprecated, namedEncoding, opensslError, toBytes, validateFunction,
  validateInteger, validateNumber, validateObject, validateString,
  isAnyArrayBuffer, isArrayBufferView,
};

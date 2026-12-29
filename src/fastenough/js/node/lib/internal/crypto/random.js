// Random values and timingSafeEqual (`internal/crypto/random`). The bytes are
// the system's (`os.urandom`).
'use strict';

const binding = internalBinding('crypto');
const { codes } = require('internal/errors');
const { Buffer } = require('buffer');
const {
  invalidArgType, later, outOfRange, validateFunction, validateInteger,
  validateNumber, validateObject, isAnyArrayBuffer, isArrayBufferView,
} = require('internal/crypto/util');

const {
  isInteger: NumberIsInteger,
  isNaN: NumberIsNaN,
  isSafeInteger: NumberIsSafeInteger,
} = Number;
const { trunc: MathTrunc } = Math;
const BufferAlloc = Buffer.alloc;
const ErrorCtor = Error;
const { defineProperty: ObjectDefineProperty } = Object;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const NumberToString = uncurry(Number.prototype.toString);
const StringPadStart = uncurry(String.prototype.padStart);
const TypedArrayPrototype = Object.getPrototypeOf(Uint8Array.prototype);
const typedArrayName = uncurry(Object.getOwnPropertyDescriptor(
  TypedArrayPrototype, Symbol.toStringTag).get);
const typedArrayByteLength = uncurry(Object.getOwnPropertyDescriptor(
  TypedArrayPrototype, 'byteLength').get);

const kMaxSize = 2 ** 31 - 1;
const kRandomIntMaxRange = 2 ** 48 - 1;

// How many bytes `size` elements are.
function checkSize(size, elementSize, offset, length) {
  validateNumber(size, 'size');
  size *= elementSize;
  if (NumberIsNaN(size) || size > kMaxSize || size < 0) {
    throw outOfRange('size', `>= 0 && <= ${kMaxSize}`, size);
  }
  if (size + offset > length) {
    throw outOfRange('size + offset', `<= ${length}`, size + offset);
  }
  return size >>> 0;
}

function checkOffset(offset, elementSize, length) {
  validateNumber(offset, 'offset');
  offset *= elementSize;
  const max = length < kMaxSize ? length : kMaxSize;
  if (NumberIsNaN(offset) || offset > max || offset < 0) {
    throw outOfRange('offset', `>= 0 && <= ${max}`, offset);
  }
  return offset >>> 0;
}

function checkBuffer(buffer) {
  if (!isAnyArrayBuffer(buffer) && !isArrayBufferView(buffer)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'buf', ['ArrayBuffer', 'ArrayBufferView'], buffer);
  }
}

function randomFillSync(buffer, offset = 0, size) {
  checkBuffer(buffer);
  const elementSize = buffer.BYTES_PER_ELEMENT || 1;
  const length = buffer.byteLength;
  offset = checkOffset(offset, elementSize, length);
  size = size === undefined
    ? length - offset : checkSize(size, elementSize, offset, length);
  binding.randomFill(buffer, offset, size);
  return buffer;
}

function randomFill(buffer, offset, size, callback) {
  checkBuffer(buffer);
  const elementSize = buffer.BYTES_PER_ELEMENT || 1;
  const length = buffer.byteLength;
  if (typeof offset === 'function') {
    callback = offset;
    offset = 0;
    size = undefined;
  } else if (typeof size === 'function') {
    callback = size;
    size = undefined;
  } else {
    validateFunction(callback, 'callback');
  }
  offset = checkOffset(offset, elementSize, length);
  size = size === undefined
    ? length - offset : checkSize(size, elementSize, offset, length);
  binding.randomFill(buffer, offset, size);
  later(callback, null, buffer);
}

function randomBytes(size, callback) {
  validateNumber(size, 'size');
  if (NumberIsNaN(size) || size > kMaxSize || size < 0) {
    throw outOfRange('size', `>= 0 && <= ${kMaxSize}`, size);
  }
  if (callback !== undefined) validateFunction(callback, 'callback');
  const buffer = BufferAlloc(MathTrunc(size));
  binding.randomFill(buffer, 0, buffer.length);
  if (callback === undefined) return buffer;
  later(callback, null, buffer);
}

function safeInteger(value, name) {
  if (!NumberIsSafeInteger(value)) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'a safe integer', value);
  }
}

function randomInt(min, max, callback) {
  const minNotGiven = typeof max === 'undefined' || typeof max === 'function';
  if (minNotGiven) {
    callback = max;
    max = min;
    min = 0;
  }
  if (callback !== undefined) validateFunction(callback, 'callback');
  safeInteger(min, 'min');
  safeInteger(max, 'max');
  if (max <= min) {
    throw outOfRange(
      'max', `greater than the value of "min" (${min})`, max);
  }
  const range = max - min;
  if (!(range <= kRandomIntMaxRange)) {
    throw outOfRange(
      `max${minNotGiven ? '' : ' - min'}`, `<= ${kRandomIntMaxRange}`, range);
  }
  const value = min + binding.randomBelow(range);
  if (callback === undefined) return value;
  later(callback, undefined, value);
}

function uuidOptions(options) {
  if (options === undefined) return;
  validateObject(options, 'options');
  const disable = options.disableEntropyCache;
  if (disable !== undefined && typeof disable !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.disableEntropyCache', 'boolean', disable);
  }
}

function randomUUID(options) {
  uuidOptions(options);
  const bytes = BufferAlloc(16);
  binding.randomFill(bytes, 0, 16);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  let text = '';
  for (let i = 0; i < 16; i++) {
    if (i === 4 || i === 6 || i === 8 || i === 10) text += '-';
    text += StringPadStart(NumberToString(bytes[i], 16), 2, '0');
  }
  return text;
}

// The DOMException Node throws; js.node has no DOMException global yet.
function domException(message, name, code) {
  if (name === 'QuotaExceededError') {
    const { QuotaExceededError } = require('internal/web/dom_exception');
    return new QuotaExceededError(message);
  }
  const Global = globalThis.DOMException;
  if (typeof Global === 'function') return new Global(message, name);
  const constructorName =
    name === 'QuotaExceededError' ? name : 'DOMException';
  const holder = { [constructorName]: class extends ErrorCtor {} };
  const error = new holder[constructorName](message);
  for (const [key, value] of [['name', name], ['code', code]]) {
    ObjectDefineProperty(error, key, {
      value, enumerable: false, writable: true, configurable: true,
    });
  }
  return error;
}

const integerArrays = Object.create(null);
for (const name of [
  'Int8Array', 'Uint8Array', 'Uint8ClampedArray', 'Int16Array', 'Uint16Array',
  'Int32Array', 'Uint32Array', 'BigInt64Array', 'BigUint64Array',
]) {
  integerArrays[name] = true;
}

function getRandomValues(array) {
  if (!isArrayBufferView(array)) {
    throw invalidArgType(
      "Failed to execute 'getRandomValues' on 'Crypto': 1st argument is not " +
      'an ArrayBufferView.');
  }
  // `typedArrayName` gives undefined for a DataView.
  if (integerArrays[typedArrayName(array)] !== true) {
    throw domException('The data argument must be an integer-type TypedArray',
                       'TypeMismatchError', 17);
  }
  const length = typedArrayByteLength(array);
  if (length > 65536) {
    throw domException('The requested length exceeds 65,536 bytes',
                       'QuotaExceededError', 22);
  }
  binding.randomFill(array, 0, length);
  return array;
}

function checkView(value, name) {
  if (!isArrayBufferView(value) && !isAnyArrayBuffer(value)) {
    throw invalidArgType(
      `The "${name}" argument must be an instance of ArrayBuffer, Buffer, ` +
      'TypedArray, or DataView.');
  }
}

function timingSafeEqual(buf1, buf2) {
  checkView(buf1, 'buf1');
  checkView(buf2, 'buf2');
  if (buf1.byteLength !== buf2.byteLength) {
    throw new codes.ERR_CRYPTO_TIMING_SAFE_EQUAL_LENGTH();
  }
  return binding.timingSafeEqual(buf1, buf2);
}

module.exports = {
  getRandomValues, randomBytes, randomFill, randomFillSync, randomInt,
  randomUUID, timingSafeEqual,
};

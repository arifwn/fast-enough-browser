// CompressionStream and DecompressionStream (`internal/webstreams/compression`),
// the Compression Standard over the zlib streams, as Node's are: a zlib
// stream seen as a pair of Web streams, so a reader that does not read holds
// back the decompression.
'use strict';

const zlib = require('zlib');
const { codes } = require('internal/errors');
const { toStreamPair } = require('internal/webstreams/adapters');
const {
  customInspect,
  defineInterface,
  inspectAs,
  invalidThis,
  uncurry,
} = require('internal/webstreams/util');
const {
  isArrayBuffer, isArrayBufferView, isSharedArrayBuffer,
} = require('internal/util/types');

const Uint8ArrayCtor = Uint8Array;
const TypeErrorCtor = TypeError;
const startsWith = uncurry(String.prototype.startsWith);
const { defineProperty } = Object;

const kState = Symbol('kState');

function stateOf(value, type) {
  if (value === null || typeof value !== 'object' || !(kState in value) ||
      value[kState].type !== type) {
    throw invalidThis(type);
  }
  return value[kState];
}

// The stream of each format, to compress and to decompress.
const formats = {
  __proto__: null,
  deflate: ['Deflate', 'Inflate'],
  'deflate-raw': ['DeflateRaw', 'InflateRaw'],
  gzip: ['Gzip', 'Gunzip'],
};

function withCode(error, code) {
  defineProperty(error, 'code', {
    configurable: true, enumerable: true, writable: true, value: code,
  });
  return error;
}

function classFor(format, index, name) {
  const text = `${format}`;
  if (text === 'brotli') throw new codes.ERR_NOT_SUPPORTED_YET(`${name} 'brotli'`);
  const found = formats[text];
  if (found === undefined) {
    throw withCode(new TypeErrorCtor(
      `Failed to construct '${name}': 1st argument '${text}' is not a valid ` +
      'enum value of type CompressionFormat.'), 'ERR_INVALID_ARG_VALUE');
  }
  return zlib[found[index]];
}

// What a chunk is given to zlib as. A string is taken, as Node takes it.
function chunkOf(chunk) {
  if (isArrayBufferView(chunk)) {
    if (isSharedArrayBuffer(chunk.buffer)) throw wrongChunk(chunk);
    return new Uint8ArrayCtor(chunk.buffer, chunk.byteOffset, chunk.byteLength);
  }
  if (isArrayBuffer(chunk)) return new Uint8ArrayCtor(chunk);
  if (isSharedArrayBuffer(chunk)) throw wrongChunk(chunk);
  return chunk;
}

function wrongChunk(chunk) {
  return new codes.ERR_INVALID_ARG_TYPE(
    'chunk', ['ArrayBuffer', 'Buffer', 'TypedArray', 'DataView'], chunk);
}

// The standard's errors are plain TypeErrors: what zlib says of the data, and
// Node's own for a chunk it cannot take, with the code kept.
function standardError(error) {
  const code = error?.code;
  if (typeof code !== 'string') return error;
  if (startsWith(code, 'Z_')) {
    return withCode(new TypeErrorCtor('', { cause: error }), code);
  }
  if (code === 'ERR_INVALID_ARG_TYPE' || code === 'ERR_STREAM_NULL_VALUES' ||
      code === 'ERR_TRAILING_JUNK_AFTER_STREAM_END') {
    return withCode(new TypeErrorCtor(error.message), code);
  }
  return error;
}

// A zlib stream whose errors are the standard's TypeErrors.
function pairOver(Class) {
  const stream = new Class({ rejectGarbageAfterEnd: true });
  const { destroy, write } = stream;
  stream.destroy = function (error, callback) {
    return destroy.call(this, standardError(error), callback);
  };
  stream.write = function (chunk, encoding, callback) {
    try {
      return write.call(this, chunkOf(chunk), encoding, callback);
    } catch (error) {
      this.destroy(error);
      return false;
    }
  };
  return toStreamPair(stream);
}

class CompressionStream {
  constructor(format) {
    const Class = classFor(format, 0, 'CompressionStream');
    this[kState] = { type: 'CompressionStream', pair: pairOver(Class) };
  }

  get readable() {
    return stateOf(this, 'CompressionStream').pair.readable;
  }

  get writable() {
    return stateOf(this, 'CompressionStream').pair.writable;
  }

  [customInspect](depth, options) {
    stateOf(this, 'CompressionStream');
    return inspectAs(this, {
      readable: this.readable,
      writable: this.writable,
    }, depth, options);
  }
}
defineInterface(CompressionStream, 'CompressionStream', ['readable', 'writable']);

class DecompressionStream {
  constructor(format) {
    const Class = classFor(format, 1, 'DecompressionStream');
    this[kState] = { type: 'DecompressionStream', pair: pairOver(Class) };
  }

  get readable() {
    return stateOf(this, 'DecompressionStream').pair.readable;
  }

  get writable() {
    return stateOf(this, 'DecompressionStream').pair.writable;
  }

  [customInspect](depth, options) {
    stateOf(this, 'DecompressionStream');
    return inspectAs(this, {
      readable: this.readable,
      writable: this.writable,
    }, depth, options);
  }
}
defineInterface(DecompressionStream, 'DecompressionStream',
  ['readable', 'writable']);

module.exports = { CompressionStream, DecompressionStream };

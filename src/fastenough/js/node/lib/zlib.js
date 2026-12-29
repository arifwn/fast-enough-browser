// Node's `zlib` module: Gzip, Gunzip, Deflate, Inflate, DeflateRaw,
// InflateRaw, Unzip and the Zstandard streams as Transforms, the one-shot
// functions and crc32. The bytes are bindings/zlib.py's: a stream's work runs
// on a worker thread, one job at a time, and gives at most chunkSize bytes of
// inflated data per job, asking again only when the reader wants more.
'use strict';

const Transform = require('internal/streams/transform');
const finished = require('internal/streams/end_of_stream');
const { Buffer } = require('buffer');
const { nextTick } = require('process');
const { codes } = require('internal/errors');
const { isArrayBufferView, isAnyArrayBuffer } = require('internal/util/types');
const constants = require('internal/zlib/constants');
const binding = internalBinding('zlib');

const {
  Error, Int32Array, Number, Object, Uint8Array,
} = globalThis;
const {
  create: ObjectCreate, defineProperty, freeze, keys: ObjectKeys,
  setPrototypeOf,
} = Object;
const { isFinite: NumberIsFinite, isNaN: NumberIsNaN, MAX_SAFE_INTEGER } = Number;
const slice = (fn) => Function.prototype.call.bind(fn);
const subarray = slice(Uint8Array.prototype.subarray);

const {
  Z_NO_FLUSH, Z_SYNC_FLUSH, Z_FULL_FLUSH, Z_FINISH, Z_BLOCK,
  Z_MIN_WINDOWBITS, Z_MAX_WINDOWBITS, Z_DEFAULT_WINDOWBITS, Z_MIN_CHUNK,
  Z_DEFAULT_CHUNK, Z_MIN_MEMLEVEL, Z_MAX_MEMLEVEL, Z_DEFAULT_MEMLEVEL,
  Z_MIN_LEVEL, Z_MAX_LEVEL, Z_DEFAULT_LEVEL, Z_DEFAULT_STRATEGY, Z_FIXED,
  DEFLATE, INFLATE, GZIP, GUNZIP, DEFLATERAW, INFLATERAW, UNZIP,
  ZSTD_COMPRESS, ZSTD_DECOMPRESS, ZSTD_e_continue, ZSTD_e_flush, ZSTD_e_end,
} = constants;

const MORE = 1;
const END = 2;

// The empty buffers that carry a flush through the writable side, one a kind.
const kFlushBuffers = [];
for (let i = 0; i <= Z_BLOCK; i++) kFlushBuffers[i] = Buffer.alloc(0);
const kNothing = Buffer.alloc(0);

// ---- options ----

function checkFinite(number, name) {
  if (number === undefined) return false;
  if (typeof number === 'number') {
    if (NumberIsNaN(number)) return false;
    if (!NumberIsFinite(number)) {
      throw new codes.ERR_OUT_OF_RANGE(name, 'a finite number', number);
    }
    return true;
  }
  throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', number);
}

function inRange(number, name, lower, upper, fallback) {
  if (!checkFinite(number, name)) return fallback;
  if (number < lower || number > upper) {
    throw new codes.ERR_OUT_OF_RANGE(name, `>= ${lower} and <= ${upper}`, number);
  }
  return number;
}

function chunkOptions(opts, finishDefault, flushDefault, maxFlush) {
  let chunkSize = Z_DEFAULT_CHUNK;
  if (checkFinite(opts.chunkSize, 'options.chunkSize')) {
    chunkSize = opts.chunkSize;
    if (chunkSize < Z_MIN_CHUNK) {
      throw new codes.ERR_OUT_OF_RANGE(
        'options.chunkSize', `>= ${Z_MIN_CHUNK}`, chunkSize);
    }
  }
  const flush = inRange(opts.flush, 'options.flush', 0, maxFlush, flushDefault);
  const finishFlush = inRange(
    opts.finishFlush, 'options.finishFlush', 0, maxFlush, finishDefault);
  const maxOutputLength = inRange(
    opts.maxOutputLength, 'options.maxOutputLength', 1, MAX_SAFE_INTEGER,
    MAX_SAFE_INTEGER);
  const reject = opts.rejectGarbageAfterEnd;
  if (reject !== undefined && typeof reject !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.rejectGarbageAfterEnd', 'boolean', reject);
  }
  return {
    chunkSize, flush, finishFlush, maxOutputLength, reject: reject === true,
    info: opts.info === true,
  };
}

function dictionaryOf(opts) {
  const dictionary = opts.dictionary;
  if (dictionary === undefined) return null;
  if (isArrayBufferView(dictionary)) return dictionary;
  if (isAnyArrayBuffer(dictionary)) return new Uint8Array(dictionary);
  throw new codes.ERR_INVALID_ARG_TYPE(
    'options.dictionary', ['Buffer', 'TypedArray', 'DataView', 'ArrayBuffer'],
    dictionary);
}

const isInflating = (mode) =>
  mode === INFLATE || mode === GUNZIP || mode === UNZIP;
const isZstd = (mode) => mode === ZSTD_COMPRESS || mode === ZSTD_DECOMPRESS;

// The options of a zlib stream, checked, and its codec.
function zlibSetup(mode, options) {
  const opts = options !== null && typeof options === 'object' ? options : {};
  const base = chunkOptions(opts, Z_FINISH, Z_NO_FLUSH, Z_BLOCK);

  let windowBits = Z_DEFAULT_WINDOWBITS;
  if (isInflating(mode) && (opts.windowBits == null || opts.windowBits === 0)) {
    if (opts.windowBits === 0) windowBits = 0;
  } else {
    const lowest = mode === GZIP ? Z_MIN_WINDOWBITS + 1 : Z_MIN_WINDOWBITS;
    windowBits = inRange(
      opts.windowBits, 'options.windowBits', lowest, Z_MAX_WINDOWBITS,
      Z_DEFAULT_WINDOWBITS);
  }
  const level = inRange(
    opts.level, 'options.level', Z_MIN_LEVEL, Z_MAX_LEVEL, Z_DEFAULT_LEVEL);
  const memLevel = inRange(
    opts.memLevel, 'options.memLevel', Z_MIN_MEMLEVEL, Z_MAX_MEMLEVEL,
    Z_DEFAULT_MEMLEVEL);
  const strategy = inRange(
    opts.strategy, 'options.strategy', Z_DEFAULT_STRATEGY, Z_FIXED,
    Z_DEFAULT_STRATEGY);
  const dictionary = dictionaryOf(opts);

  if (mode === DEFLATE || mode === GZIP || mode === DEFLATERAW) {
    base.handle = binding.deflater(
      mode, windowBits, level, memLevel, strategy, dictionary);
  } else {
    base.handle = binding.inflater(mode, windowBits, dictionary, base.reject);
  }
  base.level = level;
  base.strategy = strategy;
  base.fullFlush = Z_FULL_FLUSH;
  return base;
}

function zstdSetup(mode, options) {
  if (!binding.hasZstd) {
    throw new codes.ERR_NOT_SUPPORTED_YET(
      mode === ZSTD_COMPRESS ? 'zlib.ZstdCompress' : 'zlib.ZstdDecompress');
  }
  const opts = options !== null && typeof options === 'object' ? options : {};
  const base = chunkOptions(opts, ZSTD_e_end, ZSTD_e_continue, ZSTD_e_end);
  const names = [];
  const values = [];
  const params = opts.params;
  if (params !== undefined && params !== null) {
    for (const key of ObjectKeys(params)) {
      const id = Number(key);
      if (!(id >= 0 && id <= 0x7fffffff && (id | 0) === id)) {
        throw new codes.ERR_ZSTD_INVALID_PARAM(key);
      }
      const value = params[key];
      if (typeof value !== 'number' && typeof value !== 'boolean') {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'options.params[key]', 'number', value);
      }
      names[names.length] = id;
      values[values.length] = Number(value) | 0;
    }
  }
  const dictionary = dictionaryOf(opts);
  let handle;
  if (mode === ZSTD_COMPRESS) {
    handle = binding.zstdCompressor(
      new Int32Array(names), new Int32Array(values), dictionary);
    if (typeof handle === 'number') {
      throw new codes.ERR_ZSTD_INVALID_PARAM(handle);
    }
  } else {
    handle = binding.zstdDecompressor(dictionary, base.reject);
  }
  base.handle = handle;
  base.fullFlush = ZSTD_e_flush;
  return base;
}

function setup(mode, options) {
  return isZstd(mode) ? zstdSetup(mode, options) : zlibSetup(mode, options);
}

function errorOf(result) {
  const code = result.code;
  if (code === 'ERR_TRAILING_JUNK_AFTER_STREAM_END') {
    return new codes[code]();
  }
  const error = new Error(result.message);
  error.errno = result.errno;
  error.code = code;
  return error;
}

function bufferOf(data) {
  return data === null ? Buffer.alloc(0) : Buffer.from(data);
}

// ---- streams ----

function ZlibBase(options, mode) {
  const found = setup(mode, options);
  const opts = options !== null && typeof options === 'object'
    ? { ...options } : {};
  // Never object mode, and no decoding of the output.
  opts.objectMode = false;
  opts.readableObjectMode = false;
  opts.writableObjectMode = false;
  opts.encoding = null;
  opts.decodeStrings = true;
  delete opts.transform;
  delete opts.flush;
  delete opts.final;
  Transform.call(this, opts);
  this._handle = found.handle;
  this._mode = mode;
  this._chunkSize = found.chunkSize;
  this._defaultFlushFlag = found.flush;
  this._finishFlushFlag = found.finishFlush;
  this._defaultFullFlushFlag = found.fullFlush;
  this._maxOutputLength = found.maxOutputLength;
  this._info = found.info ? options : undefined;
  this._pending = null;
  this._abort = null;
  this.bytesWritten = 0;
  this._level = found.level;
  this._strategy = found.strategy;
}
setPrototypeOf(ZlibBase.prototype, Transform.prototype);
setPrototypeOf(ZlibBase, Transform);

defineProperty(ZlibBase.prototype, '_closed', {
  configurable: true,
  enumerable: true,
  get() {
    return !this._handle;
  },
});

function assertHandle(stream) {
  if (stream._handle) return;
  const error = new Error(
    'zlib binding closed\nThis is caused by either a bug in Node.js or ' +
    'incorrect usage of Node.js internals.\nPlease open an issue with this ' +
    'stack trace at https://github.com/nodejs/node/issues\n');
  error.code = 'ERR_INTERNAL_ASSERTION';
  throw error;
}

ZlibBase.prototype.reset = function reset() {
  assertHandle(this);
  return this._handle.reset();
};

// As Node's: 'finish' comes before the flush, which Transform runs after it.
ZlibBase.prototype._final = function _final(callback) {
  callback();
};

ZlibBase.prototype._flush = function _flush(callback) {
  this._processAsync(kNothing, this._finishFlushFlag, true, callback);
};

ZlibBase.prototype.flush = function flush(kind, callback) {
  if (typeof kind === 'function') {
    callback = kind;
    kind = undefined;
  }
  if (kind === undefined) kind = this._defaultFullFlushFlag;
  const highest = isZstd(this._mode) ? ZSTD_e_end : Z_BLOCK;
  inRange(kind, 'kind', 0, highest, 0);
  if (this.writableFinished) {
    if (callback) nextTick(callback);
  } else if (this.writableEnded) {
    if (callback) this.once('end', callback);
  } else {
    this.write(kFlushBuffers[kind], '', callback);
  }
};

ZlibBase.prototype.close = function close(callback) {
  if (callback) finished(this, callback);
  this.destroy();
};

ZlibBase.prototype._destroy = function _destroy(error, callback) {
  if (this._handle) {
    this._handle.close();
    this._handle = null;
  }
  this._pending = null;
  // A write that waits for the reader is over.
  const abort = this._abort;
  if (abort !== null) {
    this._abort = null;
    nextTick(abort);
  }
  callback(error);
};

ZlibBase.prototype._transform = function _transform(chunk, encoding, callback) {
  let flush = this._defaultFlushFlag;
  if (chunk.byteLength === 0) {
    const kind = kFlushBuffers.indexOf(chunk);
    if (kind !== -1) flush = kind;
  }
  this._processAsync(chunk, flush, false, callback);
};

ZlibBase.prototype._read = function _read(size) {
  const next = this._pending;
  if (next !== null) {
    this._pending = null;
    next();
  } else {
    Transform.prototype._read.call(this, size);
  }
};

// Push `data` in pieces of at most chunkSize; false when the reader is full.
function pushPieces(stream, data) {
  const chunk = bufferOf(data);
  const size = stream._chunkSize;
  if (chunk.length <= size) return stream.push(chunk);
  let room = true;
  for (let at = 0; at < chunk.length; at += size) {
    room = stream.push(subarray(chunk, at, at + size));
  }
  return room;
}

ZlibBase.prototype._processAsync = function (input, flush, final, callback) {
  const handle = this._handle;
  if (!handle) {
    callback();
    return;
  }
  const run = (data) => {
    this._abort = null;
    this._handle.stepAsync(data, flush, this._chunkSize, final, done);
  };
  const done = (result) => {
    if (this.destroyed || !this._handle) {
      callback();
      return;
    }
    if (result.code !== '') {
      callback(errorOf(result));
      return;
    }
    this.bytesWritten += result.consumed;
    const more = (result.flags & MORE) !== 0;
    const ended = (result.flags & END) !== 0;
    if (!more) {
      if (result.data !== null) pushPieces(this, result.data);
      // Nothing follows the end of a compressed stream.
      if (ended && !this.readableEnded && !this._ended) {
        this._ended = true;
        this.push(null);
      }
      callback();
      return;
    }
    const next = () => run(null);
    this._pending = next;
    this._abort = callback;
    const room = pushPieces(this, result.data);
    if (room && this._pending === next) {
      this._pending = null;
      next();
    }
  };
  run(input);
};

// What older packages call: the output of one chunk, now or through callbacks.
ZlibBase.prototype._processChunk = function (chunk, flushFlag, callback) {
  if (typeof callback === 'function') {
    this._processAsync(chunk, flushFlag, false, callback);
    return undefined;
  }
  assertHandle(this);
  const parts = [];
  let data = chunk;
  for (;;) {
    const result = this._handle.step(data, flushFlag, this._chunkSize, false);
    if (result.code !== '') {
      const error = errorOf(result);
      this.destroy(error);
      throw error;
    }
    data = null;
    this.bytesWritten += result.consumed;
    parts[parts.length] = bufferOf(result.data);
    if ((result.flags & MORE) === 0) break;
  }
  return Buffer.concat(parts);
};

function Zlib(options, mode) {
  ZlibBase.call(this, options, mode);
}
setPrototypeOf(Zlib.prototype, ZlibBase.prototype);
setPrototypeOf(Zlib, ZlibBase);

Zlib.prototype.params = function params(level, strategy, callback) {
  inRange(level, 'level', Z_MIN_LEVEL, Z_MAX_LEVEL);
  inRange(strategy, 'strategy', Z_DEFAULT_STRATEGY, Z_FIXED);
  const done = () => {
    if (typeof callback === 'function') callback();
  };
  if (this._level !== level || this._strategy !== strategy) {
    this.flush(Z_SYNC_FLUSH, () => {
      if (this._handle) {
        this._handle.params(level, strategy);
        this._level = level;
        this._strategy = strategy;
      }
      done();
    });
  } else {
    nextTick(done);
  }
};

function Zstd(options, mode) {
  ZlibBase.call(this, options, mode);
}
setPrototypeOf(Zstd.prototype, ZlibBase.prototype);
setPrototypeOf(Zstd, ZlibBase);

let warned = false;

function subclass(name, parent, mode) {
  // A computed name gives the function the name Node's has.
  const Class = {
    [name]: function (options) {
      if (!(this instanceof Class)) {
        if (!warned) {
          warned = true;
          require('process').emitWarning(
            `Instantiating ${name} without the 'new' keyword has been deprecated.`,
            'DeprecationWarning', 'DEP0184');
        }
        return new Class(options);
      }
      parent.call(this, options, mode);
    },
  }[name];
  // A method's object has no prototype property of its own.
  defineProperty(Class, 'prototype', {
    value: ObjectCreate(parent.prototype, {
      constructor: { value: Class, writable: true, configurable: true },
    }),
    writable: true,
  });
  setPrototypeOf(Class, parent);
  return Class;
}

const Deflate = subclass('Deflate', Zlib, DEFLATE);
const Inflate = subclass('Inflate', Zlib, INFLATE);
const Gzip = subclass('Gzip', Zlib, GZIP);
const Gunzip = subclass('Gunzip', Zlib, GUNZIP);
const DeflateRaw = subclass('DeflateRaw', Zlib, DEFLATERAW);
const InflateRaw = subclass('InflateRaw', Zlib, INFLATERAW);
const Unzip = subclass('Unzip', Zlib, UNZIP);
const ZstdCompress = subclass('ZstdCompress', Zstd, ZSTD_COMPRESS);
const ZstdDecompress = subclass('ZstdDecompress', Zstd, ZSTD_DECOMPRESS);

// ---- the one-shot functions ----

function inputOf(buffer) {
  if (typeof buffer === 'string') return Buffer.from(buffer);
  if (isArrayBufferView(buffer)) return buffer;
  if (isAnyArrayBuffer(buffer)) return new Uint8Array(buffer);
  throw new codes.ERR_INVALID_ARG_TYPE(
    'buffer', ['string', 'Buffer', 'TypedArray', 'DataView', 'ArrayBuffer'],
    buffer);
}

// The codec for one call, and the engine to report with `info`.
function prepare(Class, mode, options) {
  if (options !== null && typeof options === 'object' && options.info) {
    const engine = new Class(options);
    return {
      engine,
      handle: engine._handle,
      finishFlush: engine._finishFlushFlag,
      maxOutputLength: engine._maxOutputLength,
    };
  }
  const found = setup(mode, options);
  return {
    engine: null,
    handle: found.handle,
    finishFlush: found.finishFlush,
    maxOutputLength: found.maxOutputLength,
  };
}

function outcome(job, result) {
  if (result.code !== '') {
    if (result.code === 'ERR_BUFFER_TOO_LARGE') {
      return { error: new codes.ERR_BUFFER_TOO_LARGE(job.maxOutputLength) };
    }
    return { error: errorOf(result) };
  }
  let value = bufferOf(result.data);
  if (job.engine !== null) {
    job.engine.bytesWritten = result.consumed;
    value = { buffer: value, engine: job.engine };
  }
  return { error: null, value };
}

function release(job) {
  if (job.engine === null) job.handle.close();
}

function oneShot(Class, mode, sync, name) {
  const syncBufferWrapper = function (buffer, options) {
    const input = inputOf(buffer);
    const job = prepare(Class, mode, options);
    const result = outcome(job, job.handle.run(
      input, job.finishFlush, job.maxOutputLength));
    release(job);
    if (result.error !== null) throw result.error;
    return result.value;
  };
  if (sync) return syncBufferWrapper;
  const asyncBufferWrapper = function (buffer, options, callback) {
    if (typeof options === 'function') {
      callback = options;
      options = {};
    }
    if (typeof callback !== 'function') {
      throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
    }
    const input = inputOf(buffer);
    const job = prepare(Class, mode, options);
    job.handle.runAsync(input, job.finishFlush, job.maxOutputLength, (raw) => {
      const result = outcome(job, raw);
      release(job);
      if (result.error !== null) callback(result.error);
      else callback(null, result.value);
    });
  };
  return asyncBufferWrapper;
}

function creator(name, Class) {
  return {
    [name]: function (options) {
      return new Class(options);
    },
  }[name];
}

function unsupported(name) {
  return {
    [name]: function () {
      throw new codes.ERR_NOT_SUPPORTED_YET(`zlib.${name}`);
    },
  }[name];
}

function crc32(data, value = 0) {
  if (typeof data !== 'string' && !isArrayBufferView(data)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'data', ['string', 'Buffer', 'TypedArray', 'DataView'], data);
  }
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('value', 'number', value);
  }
  if ((value | 0) !== value && (value >>> 0) !== value) {
    if (value % 1 !== 0) {
      throw new codes.ERR_OUT_OF_RANGE('value', 'an integer', value);
    }
    throw new codes.ERR_OUT_OF_RANGE('value', '>= 0 && <= 4294967295', value);
  }
  if (value < 0) {
    throw new codes.ERR_OUT_OF_RANGE('value', '>= 0 && <= 4294967295', value);
  }
  return binding.crc32(data, value);
}

const zlibCodes = {
  Z_OK: 0, Z_STREAM_END: 1, Z_NEED_DICT: 2, Z_ERRNO: -1, Z_STREAM_ERROR: -2,
  Z_DATA_ERROR: -3, Z_MEM_ERROR: -4, Z_BUF_ERROR: -5, Z_VERSION_ERROR: -6,
};
for (const key of ObjectKeys(zlibCodes)) zlibCodes[zlibCodes[key]] = key;
freeze(zlibCodes);

const exported = module.exports;
const add = (name, value, writable) => defineProperty(exported, name, {
  configurable: true, enumerable: true, writable, value,
});

add('crc32', crc32, true);
add('crc32c', unsupported('crc32c'), true);
for (const Class of [
  Deflate, Inflate, Gzip, Gunzip, DeflateRaw, InflateRaw, Unzip,
]) add(Class.name, Class, true);
add('BrotliCompress', unsupported('BrotliCompress'), true);
add('BrotliDecompress', unsupported('BrotliDecompress'), true);
add('ZstdCompress', ZstdCompress, true);
add('ZstdDecompress', ZstdDecompress, true);

for (const [name, Class, mode] of [
  ['deflate', Deflate, DEFLATE],
  ['gzip', Gzip, GZIP],
  ['deflateRaw', DeflateRaw, DEFLATERAW],
  ['unzip', Unzip, UNZIP],
  ['inflate', Inflate, INFLATE],
  ['gunzip', Gunzip, GUNZIP],
  ['inflateRaw', InflateRaw, INFLATERAW],
]) {
  add(name, oneShot(Class, mode, false, name), true);
  add(`${name}Sync`, oneShot(Class, mode, true, name), true);
}
for (const name of ['brotliCompress', 'brotliDecompress']) {
  add(name, unsupported(name), true);
  add(`${name}Sync`, unsupported(`${name}Sync`), true);
}
for (const [name, Class, mode] of [
  ['zstdCompress', ZstdCompress, ZSTD_COMPRESS],
  ['zstdDecompress', ZstdDecompress, ZSTD_DECOMPRESS],
]) {
  add(name, oneShot(Class, mode, false, name), true);
  add(`${name}Sync`, oneShot(Class, mode, true, name), true);
}

for (const Class of [
  Deflate, Inflate, DeflateRaw, InflateRaw, Gzip, Gunzip, Unzip,
]) add(`create${Class.name}`, creator(`create${Class.name}`, Class), false);
add('createBrotliCompress', unsupported('createBrotliCompress'), false);
add('createBrotliDecompress', unsupported('createBrotliDecompress'), false);
add('createZstdCompress', creator('createZstdCompress', ZstdCompress), false);
add('createZstdDecompress',
  creator('createZstdDecompress', ZstdDecompress), false);

defineProperty(exported, 'constants', {
  configurable: false, enumerable: true, writable: false, value: constants,
});
defineProperty(exported, 'codes', {
  configurable: false, enumerable: true, writable: false, value: zlibCodes,
});
// The old names: `zlib.Z_NO_FLUSH` and the rest.
for (const key of ObjectKeys(constants)) {
  if (!key.startsWith('BROTLI')) {
    defineProperty(exported, key, { value: constants[key] });
  }
}

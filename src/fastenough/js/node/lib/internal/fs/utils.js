// Shared helpers for `fs` callback and `fs/promises` APIs (`internal/fs/utils`).
'use strict';

const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { setImmediate } = require('internal/timers/main');
const binding = internalBinding('fs');

const { Error, Number, Promise, Uint8Array } = globalThis;
const { isView: ArrayBufferIsView } = ArrayBuffer;
const { isInteger: NumberIsInteger } = Number;
const { apply: ReflectApply } = Reflect;

const DEFER = {};
let captureSlot = null;
let replaySlot = null;

const ASYNC_OPS = [
  ['openSync', 'openAsync'],
  ['closeSync', 'closeAsync'],
  ['fsyncSync', 'fsyncAsync'],
  ['readSync', 'readAsync'],
  ['writeSync', 'writeAsync'],
  ['readFileSync', 'readFileAsync'],
  ['writeFileSync', 'writeFileAsync'],
  ['accessSync', 'accessAsync'],
  ['statSync', 'statAsync'],
  ['lstatSync', 'lstatAsync'],
  ['fstatSync', 'fstatAsync'],
  ['readdirSync', 'readdirAsync'],
  ['mkdirSync', 'mkdirAsync'],
  ['mkdtempSync', 'mkdtempAsync'],
  ['rmSync', 'rmAsync'],
  ['rmdirSync', 'rmdirAsync'],
  ['unlinkSync', 'unlinkAsync'],
  ['renameSync', 'renameAsync'],
  ['copyFileSync', 'copyFileAsync'],
  ['realpathSync', 'realpathAsync'],
  ['readlinkSync', 'readlinkAsync'],
  ['symlinkSync', 'symlinkAsync'],
  ['linkSync', 'linkAsync'],
  ['chmodSync', 'chmodAsync'],
  ['utimesSync', 'utimesAsync'],
  ['truncateSync', 'truncateAsync'],
  ['ftruncateSync', 'ftruncateAsync'],
];

for (const [syncName, asyncName] of ASYNC_OPS) {
  const origSync = binding[syncName];
  binding[syncName] = function (...args) {
    if (replaySlot !== null) {
      const value = replaySlot.value;
      replaySlot = null;
      if (syncName === 'readSync') {
        const buf = args[1];
        const offset = args[2];
        const bytes = new Uint8Array(value);
        new Uint8Array(buf.buffer, buf.byteOffset + offset, bytes.byteLength).set(bytes);
        return bytes.byteLength;
      }
      return value;
    }
    if (captureSlot !== null) {
      captureSlot.asyncName = asyncName;
      captureSlot.args = args;
      throw DEFER;
    }
    return ReflectApply(origSync, this, args);
  };
}

function validateCallback(cb) {
  if (typeof cb !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('cb', 'function', cb);
  }
  return cb;
}

function validateSymlinkType(type) {
  if (
    type === undefined ||
    type === null ||
    type === 'dir' ||
    type === 'file' ||
    type === 'junction'
  ) {
    return type;
  }
  throw new codes.ERR_INVALID_ARG_VALUE(
    'type',
    type,
    "must be one of: 'dir', 'file', 'junction', null, undefined"
  );
}

function _runCaptured(work, onResult, onError) {
  const captured = { asyncName: null, args: null };
  captureSlot = captured;
  let result;
  try {
    result = work();
  } catch (err) {
    captureSlot = null;
    if (err !== DEFER) {
      onError(err, true);
      return;
    }
    const asyncFn = binding[captured.asyncName];
    ReflectApply(asyncFn, binding, [
      ...captured.args,
      (asyncErr, rawResult) => {
        if (asyncErr != null) {
          onError(asyncErr, false);
          return;
        }
        replaySlot = { value: rawResult };
        let finalResult;
        try {
          finalResult = work();
        } catch (postErr) {
          replaySlot = null;
          onError(postErr, false);
          return;
        }
        replaySlot = null;
        onResult(finalResult, false);
      },
    ]);
    return;
  }
  captureSlot = null;
  onResult(result, true);
}

// Run synchronous fs work's binding syscall on the worker thread pool and
// invoke `cb` in the poll phase.
function schedule(work, cb) {
  _runCaptured(
    work,
    (result, sync) => {
      if (sync) {
        setImmediate(() => {
          if (result === undefined) cb(null);
          else cb(null, result);
        });
      } else if (result === undefined) {
        cb(null);
      } else {
        cb(null, result);
      }
    },
    (err, sync) => {
      if (sync) {
        setImmediate(() => cb(err));
      } else {
        cb(err);
      }
    }
  );
}

function runAsync(work) {
  return new Promise((resolve, reject) => {
    _runCaptured(
      work,
      (result) => resolve(result),
      (err) => reject(err)
    );
  });
}

function fileClosedError(syscall) {
  const err = new Error('file closed');
  err.code = 'EBADF';
  err.syscall = syscall;
  return err;
}

function validateBufferBounds(buffer, offset, length) {
  if (!ArrayBufferIsView(buffer)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'buffer',
      ['Buffer', 'TypedArray', 'DataView'],
      buffer
    );
  }
  if (
    typeof offset !== 'number' ||
    !NumberIsInteger(offset) ||
    offset < 0 ||
    offset > buffer.byteLength
  ) {
    throw new codes.ERR_OUT_OF_RANGE(
      'offset',
      `>= 0 and <= ${buffer.byteLength}`,
      offset
    );
  }
  if (
    typeof length !== 'number' ||
    !NumberIsInteger(length) ||
    length < 0 ||
    length > buffer.byteLength - offset
  ) {
    throw new codes.ERR_OUT_OF_RANGE(
      'length',
      `>= 0 and <= ${buffer.byteLength - offset}`,
      length
    );
  }
}

function parseReadArgs(bufferOrOpts, offsetOrOpts, length, position, callback, withCallback) {
  let cb = callback;
  if (withCallback) {
    if (typeof bufferOrOpts === 'function') {
      cb = bufferOrOpts;
      bufferOrOpts = undefined;
    } else if (typeof offsetOrOpts === 'function') {
      cb = offsetOrOpts;
      offsetOrOpts = undefined;
    } else if (typeof length === 'function') {
      cb = length;
      length = undefined;
    } else if (typeof position === 'function') {
      cb = position;
      position = undefined;
    }
    validateCallback(cb);
  }

  let buffer;
  let offset = 0;
  let len;
  let pos = null;

  if (bufferOrOpts === undefined || bufferOrOpts === null) {
    buffer = Buffer.alloc(16384);
    len = buffer.byteLength;
  } else if (typeof bufferOrOpts === 'object' && !ArrayBufferIsView(bufferOrOpts)) {
    buffer = bufferOrOpts.buffer === undefined ? Buffer.alloc(16384) : bufferOrOpts.buffer;
    if (!ArrayBufferIsView(buffer)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'buffer',
        ['Buffer', 'TypedArray', 'DataView'],
        buffer
      );
    }
    offset = bufferOrOpts.offset === undefined ? 0 : bufferOrOpts.offset;
    len =
      bufferOrOpts.length === undefined
        ? buffer.byteLength - offset
        : bufferOrOpts.length;
    pos = bufferOrOpts.position === undefined ? null : bufferOrOpts.position;
  } else {
    buffer = bufferOrOpts;
    if (!ArrayBufferIsView(buffer)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'buffer',
        ['Buffer', 'TypedArray', 'DataView'],
        buffer
      );
    }
    if (offsetOrOpts !== null && typeof offsetOrOpts === 'object') {
      offset = offsetOrOpts.offset === undefined ? 0 : offsetOrOpts.offset;
      len =
        offsetOrOpts.length === undefined
          ? buffer.byteLength - offset
          : offsetOrOpts.length;
      pos = offsetOrOpts.position === undefined ? null : offsetOrOpts.position;
    } else {
      offset = offsetOrOpts === undefined ? 0 : offsetOrOpts;
      len = length === undefined ? buffer.byteLength - offset : length;
      pos = position === undefined ? null : position;
    }
  }

  validateBufferBounds(buffer, offset, len);
  return { buffer, offset, length: len, position: pos, callback: cb };
}

function parseWriteArgs(data, offsetOrPosOrOpts, lengthOrEnc, position, callback, withCallback) {
  let cb = callback;
  if (withCallback) {
    if (typeof offsetOrPosOrOpts === 'function') {
      cb = offsetOrPosOrOpts;
      offsetOrPosOrOpts = undefined;
    } else if (typeof lengthOrEnc === 'function') {
      cb = lengthOrEnc;
      lengthOrEnc = undefined;
    } else if (typeof position === 'function') {
      cb = position;
      position = undefined;
    } else {
      cb = callback || position || lengthOrEnc || offsetOrPosOrOpts;
    }
    validateCallback(cb);
  }

  if (typeof data === 'string') {
    let pos = null;
    let enc = 'utf8';
    if (typeof offsetOrPosOrOpts === 'string') {
      enc = offsetOrPosOrOpts;
    } else {
      pos = offsetOrPosOrOpts === undefined ? null : offsetOrPosOrOpts;
      if (lengthOrEnc !== undefined) enc = lengthOrEnc;
    }
    return { isString: true, data, position: pos, encoding: enc, callback: cb };
  }

  if (!ArrayBufferIsView(data)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'buffer',
      ['Buffer', 'TypedArray', 'DataView', 'string'],
      data
    );
  }

  let offset = 0;
  let len = data.byteLength;
  let pos = null;
  if (offsetOrPosOrOpts !== null && typeof offsetOrPosOrOpts === 'object') {
    offset = offsetOrPosOrOpts.offset === undefined ? 0 : offsetOrPosOrOpts.offset;
    len =
      offsetOrPosOrOpts.length === undefined
        ? data.byteLength - offset
        : offsetOrPosOrOpts.length;
    pos = offsetOrPosOrOpts.position === undefined ? null : offsetOrPosOrOpts.position;
  } else {
    offset = offsetOrPosOrOpts === undefined ? 0 : offsetOrPosOrOpts;
    len = lengthOrEnc === undefined ? data.byteLength - offset : lengthOrEnc;
    pos = position === undefined ? null : position;
  }
  validateBufferBounds(data, offset, len);
  return {
    isString: false,
    data,
    offset,
    length: len,
    position: pos,
    callback: cb,
  };
}

// `options.signal` of readFile, writeFile and appendFile, checked as Node
// does: an aborted signal rejects before the work starts, and one aborted
// while it runs rejects when it ends (the work itself is not interrupted).
let AbortErrorCtor;
function abortError(signal) {
  if (AbortErrorCtor === undefined) {
    ({ AbortError: AbortErrorCtor } = require('internal/streams/utils'));
  }
  return new AbortErrorCtor(undefined, { cause: signal.reason });
}

function optionsSignal(options) {
  const signal = options !== null && typeof options === 'object'
    ? options.signal
    : undefined;
  require('internal/validators').validateAbortSignal(signal, 'options.signal');
  return signal;
}

function runAbortable(work, options) {
  let signal;
  try {
    signal = optionsSignal(options);
  } catch (err) {
    return Promise.reject(err);
  }
  if (signal === undefined) return runAsync(work);
  if (signal.aborted) return Promise.reject(abortError(signal));
  return runAsync(work).then((result) => {
    if (signal.aborted) throw abortError(signal);
    return result;
  });
}

function scheduleAbortable(work, options, cb) {
  const signal = optionsSignal(options);
  if (signal === undefined) return schedule(work, cb);
  if (signal.aborted) {
    setImmediate(() => cb(abortError(signal)));
    return undefined;
  }
  return schedule(work, (...args) => {
    if (args[0] == null && signal.aborted) cb(abortError(signal));
    else ReflectApply(cb, undefined, args);
  });
}

module.exports = {
  abortError,
  optionsSignal,
  runAbortable,
  scheduleAbortable,
  fileClosedError,
  parseReadArgs,
  parseWriteArgs,
  runAsync,
  schedule,
  validateCallback,
  validateSymlinkType,
};

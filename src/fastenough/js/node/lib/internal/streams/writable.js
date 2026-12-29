// Node's Writable stream (`internal/streams/writable`).
'use strict';

const EventEmitter = require('events');
const { Stream } = require('internal/streams/legacy');
const { Buffer } = require('buffer');
const destroyImpl = require('internal/streams/destroy');
const { getHighWaterMark } = require('internal/streams/state');
const { codes } = require('internal/errors');
const { nextTick } = require('process');
const { kOnDestroy, nop } = require('internal/streams/utils');

const {
  Array,
  Error,
  Object,
  Symbol,
} = globalThis;
const { isView: ArrayBufferIsView } = ArrayBuffer;
const {
  defineProperties: ObjectDefineProperties,
  defineProperty: ObjectDefineProperty,
  setPrototypeOf: ObjectSetPrototypeOf,
} = Object;

function WritableState(options, stream, isDuplex) {
  if (typeof isDuplex !== 'boolean') {
    const Duplex = require('internal/streams/duplex');
    isDuplex = stream instanceof Duplex;
  }

  this.objectMode = Boolean(options?.objectMode);
  if (isDuplex) {
    this.objectMode = this.objectMode || Boolean(options?.writableObjectMode);
  }

  this.highWaterMark = options
    ? getHighWaterMark(this, options, 'writableHighWaterMark', isDuplex)
    : getHighWaterMark(this, {}, 'writableHighWaterMark', isDuplex);

  this.finalCalled = false;
  this.needDrain = false;
  this.ending = false;
  this.ended = false;
  this.finished = false;
  this.destroyed = false;
  this.decodeStrings = !options || options.decodeStrings !== false;
  this.defaultEncoding = options?.defaultEncoding || 'utf8';
  this.length = 0;
  this.writing = false;
  this.corked = 0;
  this.sync = true;
  this.bufferProcessing = false;
  this.onwrite = onwrite.bind(undefined, stream);
  this.writecb = null;
  this.writelen = 0;
  this.afterWriteTickInfo = null;
  this.buffered = [];
  this.bufferedIndex = 0;
  this.pendingcb = 0;
  this.constructed = true;
  this.prefinished = false;
  this.errorEmitted = false;
  this.emitClose = !options || options.emitClose !== false;
  this.autoDestroy = !options || options.autoDestroy !== false;
  this.errored = null;
  this.closed = false;
  this.closeEmitted = false;
  this.allBuffers = true;
  this.allNoop = true;
  this.writable = true;
  this.onFinished = [];

  this[kOnDestroy] = function (err) {
    errorBuffer(this, err);
  };
}

WritableState.prototype.getBuffer = function getBuffer() {
  return this.buffered.slice(this.bufferedIndex);
};

function Writable(options) {
  const Duplex = require('internal/streams/duplex');
  const isDuplex = this instanceof Duplex;

  if (!isDuplex && !realHasInstance(Writable, this)) {
    return new Writable(options);
  }

  this._writableState = new WritableState(options, this, isDuplex);

  if (options) {
    if (typeof options.write === 'function') {
      this._write = options.write;
    }
    if (typeof options.writev === 'function') {
      this._writev = options.writev;
    }
    if (typeof options.destroy === 'function') {
      this._destroy = options.destroy;
    }
    if (typeof options.final === 'function') {
      this._final = options.final;
    }
    if (typeof options.construct === 'function') {
      this._construct = options.construct;
    }
    if (options.signal && !isDuplex) {
      const { addAbortSignalNoValidate } = require('internal/streams/add_abort_signal');
      addAbortSignalNoValidate(options.signal, this);
    }
  }

  Stream.call(this, options);

  destroyImpl.construct(this, () => {
    const state = this._writableState;
    if (!state.writing) {
      clearBuffer(this, state);
    }
    finishMaybe(this, state);
  });
}

ObjectSetPrototypeOf(Writable.prototype, Stream.prototype);
ObjectSetPrototypeOf(Writable, Stream);

function realHasInstance(ctor, obj) {
  if (typeof obj !== 'object' || obj === null) return false;
  let proto = Object.getPrototypeOf(obj);
  while (proto !== null) {
    if (proto === ctor.prototype) return true;
    proto = Object.getPrototypeOf(proto);
  }
  return false;
}

ObjectDefineProperty(Writable, Symbol.hasInstance, {
  value(object) {
    if (realHasInstance(this, object)) return true;
    if (this !== Writable) return false;
    return object && object._writableState instanceof WritableState;
  },
});

Writable.prototype.pipe = function () {
  destroyImpl.errorOrDestroy(this, new codes.ERR_STREAM_CANNOT_PIPE());
};

function writeAfterEnd(stream, cb) {
  const er = new codes.ERR_STREAM_WRITE_AFTER_END();
  nextTick(cb, er);
  destroyImpl.errorOrDestroy(stream, er);
}

function validChunk(stream, state, chunk, cb) {
  let er;
  if (chunk === undefined) {
    er = new codes.ERR_INVALID_ARG_TYPE(
      'chunk',
      ['string', 'Buffer', 'TypedArray', 'DataView'],
      chunk
    );
  } else if (!state.objectMode) {
    const isString = typeof chunk === 'string';
    if (!isString && !Buffer.isBuffer(chunk) && !ArrayBufferIsView(chunk)) {
      er = new codes.ERR_INVALID_ARG_TYPE(
        'chunk',
        ['string', 'Buffer', 'TypedArray', 'DataView'],
        chunk
      );
    }
  }
  if (er) {
    destroyImpl.errorOrDestroy(stream, er);
    nextTick(cb, er);
    return false;
  }
  return true;
}

Writable.prototype.write = function (chunk, encoding, cb) {
  return _write(this, chunk, encoding, cb);
};

function _write(stream, chunk, encoding, cb) {
  const state = stream._writableState;

  if (typeof encoding === 'function') {
    cb = encoding;
    encoding = state.objectMode ? undefined : state.defaultEncoding;
  } else {
    if (!encoding) {
      encoding = state.objectMode ? undefined : state.defaultEncoding;
    } else if (encoding !== 'buffer' && !Buffer.isEncoding(encoding)) {
      throw new codes.ERR_UNKNOWN_ENCODING(encoding);
    }
    if (typeof cb !== 'function') {
      cb = nop;
    }
  }

  if (chunk === null) {
    throw new codes.ERR_STREAM_NULL_VALUES();
  }

  if (!state.objectMode) {
    if (typeof chunk === 'string') {
      // keep as string for validChunk / decodeStrings
    } else if (Buffer.isBuffer(chunk)) {
      encoding = 'buffer';
    } else if (ArrayBufferIsView(chunk)) {
      chunk = Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
      encoding = 'buffer';
    } else {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'chunk',
        ['string', 'Buffer', 'TypedArray', 'DataView'],
        chunk
      );
    }
  }

  let ret = false;
  if (state.ended) {
    writeAfterEnd(stream, cb);
  } else if (state.destroyed) {
    const er = new codes.ERR_STREAM_DESTROYED('write');
    nextTick(cb, er);
  } else if (validChunk(stream, state, chunk, cb)) {
    state.pendingcb++;
    ret = writeOrBuffer(stream, state, chunk, encoding, cb);
  }

  return ret;
};

Writable.prototype.cork = function () {
  this._writableState.corked++;
};

Writable.prototype.uncork = function () {
  const state = this._writableState;
  if (state.corked) {
    state.corked--;
    if (!state.writing) {
      clearBuffer(this, state);
    }
  }
};

Writable.prototype.setDefaultEncoding = function setDefaultEncoding(encoding) {
  if (typeof encoding === 'string') {
    encoding = encoding.toLowerCase();
  }
  if (!Buffer.isEncoding(encoding)) {
    throw new codes.ERR_UNKNOWN_ENCODING(encoding);
  }
  this._writableState.defaultEncoding = encoding;
  return this;
};

function decodeChunk(state, chunk, encoding) {
  if (!state.objectMode && state.decodeStrings !== false && typeof chunk === 'string') {
    chunk = Buffer.from(chunk, encoding);
  }
  return chunk;
}

function writeOrBuffer(stream, state, chunk, encoding, callback) {
  if (!state.objectMode && state.decodeStrings !== false && typeof chunk === 'string') {
    chunk = Buffer.from(chunk, encoding);
    encoding = 'buffer';
  }

  const len = state.objectMode ? 1 : chunk.length;

  state.length += len;
  const ret = state.length < state.highWaterMark;
  if (!ret) {
    state.needDrain = true;
  }

  if (state.writing || state.corked || state.errored || !state.constructed) {
    state.buffered.push({ chunk, encoding, callback });
    if (state.allBuffers && encoding !== 'buffer') {
      state.allBuffers = false;
    }
    if (state.allNoop && callback !== nop) {
      state.allNoop = false;
    }
  } else {
    state.writelen = len;
    state.writecb = callback;
    state.writing = true;
    state.sync = true;
    stream._write(chunk, encoding, state.onwrite);
    state.sync = false;
  }

  return ret && !state.errored && !state.destroyed;
}

function doWrite(stream, state, writev, len, chunk, encoding, cb) {
  state.writelen = len;
  state.writecb = cb;
  state.writing = true;
  state.sync = true;
  if (state.destroyed) {
    state.onwrite(new codes.ERR_STREAM_DESTROYED('write'));
  } else if (writev) {
    stream._writev(chunk, state.onwrite);
  } else {
    stream._write(chunk, encoding, state.onwrite);
  }
  state.sync = false;
}

function onwriteError(stream, state, er, cb) {
  --state.pendingcb;
  cb(er);
  errorBuffer(state, er);
  destroyImpl.errorOrDestroy(stream, er);
}

function onwrite(stream, er) {
  const state = stream._writableState;
  const sync = state.sync;
  const cb = state.writecb;

  if (typeof cb !== 'function') {
    destroyImpl.errorOrDestroy(stream, new codes.ERR_MULTIPLE_CALLBACK());
    return;
  }

  state.writing = false;
  state.writecb = null;
  state.length -= state.writelen;
  state.writelen = 0;

  if (er) {
    if (!state.errored) {
      state.errored = er;
    }
    if (sync) {
      nextTick(onwriteError, stream, state, er, cb);
    } else {
      onwriteError(stream, state, er, cb);
    }
  } else {
    const finished = needFinish(state);

    if (
      !finished &&
      !state.corked &&
      !state.bufferProcessing &&
      state.buffered.length > state.bufferedIndex
    ) {
      clearBuffer(stream, state);
    }

    if (sync) {
      if (
        state.afterWriteTickInfo !== null &&
        state.afterWriteTickInfo.cb === cb
      ) {
        state.afterWriteTickInfo.count++;
      } else {
        state.afterWriteTickInfo = {
          count: 1,
          cb,
          stream,
          state,
        };
        nextTick(afterWriteTick, state.afterWriteTickInfo);
      }
    } else {
      afterWrite(stream, state, 1, cb);
    }
  }
}

function afterWriteTick({ stream, state, count, cb }) {
  state.afterWriteTickInfo = null;
  return afterWrite(stream, state, count, cb);
}

function afterWrite(stream, state, count, cb) {
  const needDrain =
    !state.ending && !stream.destroyed && state.length === 0 && state.needDrain;
  if (needDrain) {
    state.needDrain = false;
    stream.emit('drain');
  }

  while (count-- > 0) {
    state.pendingcb--;
    cb();
  }

  if (state.destroyed) {
    errorBuffer(state, state.errored);
  }

  finishMaybe(stream, state, !state.finalCalled);
}

function errorBuffer(state, err) {
  if (state.writing || !state.destroyed) {
    return;
  }

  const len = state.buffered.length;
  for (let i = state.bufferedIndex; i < len; i++) {
    const { callback } = state.buffered[i];
    state.pendingcb--;
    callback(err || new codes.ERR_STREAM_DESTROYED('write'));
  }

  state.buffered.length = 0;
  state.bufferedIndex = 0;
}

function clearBuffer(stream, state) {
  if (
    state.corked ||
    state.bufferProcessing ||
    state.destroyed ||
    !state.constructed
  ) {
    return;
  }

  const { buffered, bufferedIndex, objectMode } = state;
  const bufferedLength = buffered.length - bufferedIndex;
  if (!bufferedLength) {
    return;
  }

  let i = bufferedIndex;
  state.bufferProcessing = true;

  if (bufferedLength > 1 && stream._writev) {
    state.pendingcb -= bufferedLength - 1;

    const chunks = buffered.slice(i);
    const callback = state.allNoop
      ? nop
      : (err) => {
          for (let k = 0; k < chunks.length; ++k) {
            chunks[k].callback(err);
          }
        };

    if (!objectMode && state.decodeStrings !== false) {
      for (let k = 0; k < chunks.length; k++) {
        if (typeof chunks[k].chunk === 'string') {
          chunks[k] = {
            chunk: Buffer.from(chunks[k].chunk, chunks[k].encoding),
            encoding: 'buffer',
            callback: chunks[k].callback,
          };
        }
      }
    }
    chunks.allBuffers = state.allBuffers;

    doWrite(stream, state, true, state.length, chunks, '', callback);

    state.buffered.length = 0;
    state.bufferedIndex = 0;
    state.allBuffers = true;
    state.allNoop = true;
  } else {
    do {
      const { chunk, encoding, callback } = buffered[i];
      buffered[i++] = null;
      const len = objectMode ? 1 : chunk.length;
      doWrite(stream, state, false, len, chunk, encoding, callback);
    } while (i < buffered.length && !state.writing);

    if (i === buffered.length) {
      buffered.length = 0;
      state.bufferedIndex = 0;
    } else if (i > 256) {
      buffered.splice(0, i);
      state.bufferedIndex = 0;
    } else {
      state.bufferedIndex = i;
    }
  }

  state.bufferProcessing = false;
}

Writable.prototype._write = function (chunk, encoding, cb) {
  if (this._writev) {
    this._writev([{ chunk, encoding }], cb);
  } else {
    throw new codes.ERR_METHOD_NOT_IMPLEMENTED('_write()');
  }
};

Writable.prototype._writev = null;

Writable.prototype.end = function (chunk, encoding, cb) {
  const state = this._writableState;

  if (typeof chunk === 'function') {
    cb = chunk;
    chunk = null;
    encoding = null;
  } else if (typeof encoding === 'function') {
    cb = encoding;
    encoding = null;
  }

  if (chunk !== null && chunk !== undefined) {
    if (state.destroyed) {
      this.write(chunk, encoding, cb);
      return this;
    }
    this.write(chunk, encoding);
  }

  if (state.corked) {
    state.corked = 1;
    this.uncork();
  }

  let err;
  if (!state.errored && !state.finished) {
    err = state.destroyed ? new codes.ERR_STREAM_DESTROYED('end') : null;
  }

  if (!state.ending) {
    endWritable(this, state, cb);
  } else if (typeof cb === 'function') {
    if (state.finished || state.errored || state.destroyed) {
      nextTick(cb, err || state.errored);
    } else {
      state.onFinished.push(() => cb(err));
    }
  }

  return this;
};

function needFinish(state) {
  return (
    state.ending &&
    !state.destroyed &&
    state.constructed &&
    state.length === 0 &&
    !state.errored &&
    state.buffered.length === 0 &&
    !state.finished &&
    !state.writing &&
    !state.errorEmitted &&
    !state.closeEmitted
  );
}

function callFinal(stream, state) {
  let called = false;

  function onFinish(err) {
    if (called) {
      destroyImpl.errorOrDestroy(
        stream,
        err ?? new codes.ERR_MULTIPLE_CALLBACK()
      );
      return;
    }
    called = true;
    state.pendingcb--;
    if (err) {
      const uncorked = state.buffered.slice(state.bufferedIndex);
      errorBuffer(state, err);
      destroyImpl.errorOrDestroy(stream, err);
      for (let i = 0; i < uncorked.length; i++) {
        // already handled by errorBuffer if destroyed
      }
    } else {
      state.prefinished = true;
      stream.emit('prefinish');
      if (state.pendingcb === 0) {
        emitFinish(stream, state);
      }
    }
  }

  state.pendingcb++;
  try {
    stream._final(onFinish);
  } catch (err) {
    onFinish(err);
  }
}

function prefinish(stream, state) {
  if (!state.prefinished && !state.finalCalled) {
    if (typeof stream._final === 'function' && !state.destroyed) {
      state.finalCalled = true;
      callFinal(stream, state);
    } else {
      state.prefinished = true;
      stream.emit('prefinish');
    }
  }
}

function emitFinish(stream, state) {
  if (!state.finished && !state.destroyed && !state.errored) {
    state.finished = true;
    stream.writable = false;
    const cbs = state.onFinished;
    if (cbs.length > 0) {
      state.onFinished = [];
      for (let i = 0; i < cbs.length; i++) {
        cbs[i]();
      }
    }
    stream.emit('finish');
    if (state.autoDestroy) {
      const rState = stream._readableState;
      if (!rState || (rState.autoDestroy && rState.endEmitted)) {
        stream.destroy();
      }
    }
  }
}

function finishMaybe(stream, state, sync) {
  const need = needFinish(state);
  if (need) {
    prefinish(stream, state);
    if (state.pendingcb === 0) {
      if (sync) {
        nextTick(finishMaybe, stream, state);
      } else {
        emitFinish(stream, state);
      }
    }
  }
  return need;
}

function endWritable(stream, state, cb) {
  state.ending = true;
  finishMaybe(stream, state, true);
  if (cb) {
    if (state.finished) {
      nextTick(cb);
    } else if (state.errored) {
      nextTick(cb, new codes.ERR_STREAM_DESTROYED('end'));
    } else if (!state.destroyed) {
      state.onFinished.push(cb);
    }
  }
  state.ended = true;
  stream.writable = false;
}

Writable.prototype.destroy = destroyImpl.destroy;
Writable.prototype._undestroy = destroyImpl.undestroy;
Writable.prototype._destroy = function (err, cb) {
  cb(err);
};

Writable.prototype[EventEmitter.captureRejectionSymbol] = function (err) {
  this.destroy(err);
};

ObjectDefineProperties(Writable.prototype, {
  closed: {
    configurable: true,
    get() {
      return Boolean(this._writableState?.closed);
    },
  },
  destroyed: {
    configurable: true,
    get() {
      if (this._writableState === undefined) return false;
      return this._writableState.destroyed;
    },
    set(value) {
      if (!this._writableState) return;
      this._writableState.destroyed = value;
    },
  },
  writable: {
    configurable: true,
    get() {
      const w = this._writableState;
      return (
        w !== undefined &&
        w.writable !== false &&
        !w.destroyed &&
        !w.errored &&
        !w.ended &&
        !w.finished
      );
    },
    set(val) {
      if (this._writableState) {
        this._writableState.writable = Boolean(val);
      }
    },
  },
  writableFinished: {
    configurable: true,
    get() {
      return Boolean(this._writableState?.finished);
    },
  },
  writableObjectMode: {
    configurable: true,
    get() {
      return Boolean(this._writableState?.objectMode);
    },
  },
  writableBuffer: {
    configurable: true,
    get() {
      return this._writableState?.getBuffer();
    },
  },
  writableEnded: {
    configurable: true,
    get() {
      return Boolean(this._writableState?.ending);
    },
  },
  writableNeedDrain: {
    configurable: true,
    get() {
      const w = this._writableState;
      if (!w) return false;
      return !w.destroyed && !w.ending && w.needDrain;
    },
  },
  writableHighWaterMark: {
    configurable: true,
    get() {
      return this._writableState?.highWaterMark;
    },
  },
  writableCorked: {
    configurable: true,
    get() {
      return this._writableState ? this._writableState.corked : 0;
    },
  },
  writableLength: {
    configurable: true,
    get() {
      return this._writableState?.length;
    },
  },
  errored: {
    configurable: true,
    get() {
      return this._writableState ? this._writableState.errored : null;
    },
  },
  writableAborted: {
    configurable: true,
    get() {
      const w = this._writableState;
      return Boolean(w && (w.errored || w.destroyed) && !w.finished);
    },
  },
});

Writable.WritableState = WritableState;

// js-node-webstreams.
// The bridges to Web Streams, which are loaded when one is first called.
Writable.fromWeb = function (writableStream, options) {
  return require('internal/webstreams/adapters').fromWritableStream(writableStream, options);
};
Writable.toWeb = function (streamWritable) {
  return require('internal/webstreams/adapters').toWritableStream(streamWritable);
};

module.exports = Writable;

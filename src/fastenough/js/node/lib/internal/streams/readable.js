// Node's Readable stream (`internal/streams/readable`).
'use strict';

const EventEmitter = require('events');
const { Stream } = require('internal/streams/legacy');
const { Buffer } = require('buffer');
const { StringDecoder } = require('string_decoder');
const BufferList = require('internal/streams/buffer_list');
const destroyImpl = require('internal/streams/destroy');
const { getHighWaterMark } = require('internal/streams/state');
const { codes } = require('internal/errors');
const { nextTick } = require('process');
const {
  kIsDisturbed,
  kIsReadable,
  nop,
} = require('internal/streams/utils');
const from = require('internal/streams/from');

const {
  Array,
  Error,
  Math,
  Number,
  Object,
  Promise,
  Symbol,
} = globalThis;
const { isArray: ArrayIsArray } = Array;
const { isView: ArrayBufferIsView } = ArrayBuffer;
const {
  isNaN: NumberIsNaN,
  parseInt: NumberParseInt,
} = Number;
const { floor: MathFloor } = Math;
const {
  defineProperties: ObjectDefineProperties,
  setPrototypeOf: ObjectSetPrototypeOf,
} = Object;
const SymbolAsyncIterator = Symbol.asyncIterator;
const PromiseResolve = Promise.resolve.bind(Promise);

const kPaused = Symbol('kPaused');
const MAX_HWM = 0x40000000;

function prependListener(emitter, event, fn) {
  if (typeof emitter.prependListener === 'function') {
    return emitter.prependListener(event, fn);
  }
  if (!emitter._events || !emitter._events[event]) {
    emitter.on(event, fn);
  } else if (typeof emitter._events[event] === 'function') {
    emitter._events[event] = [fn, emitter._events[event]];
  } else {
    emitter._events[event].unshift(fn);
  }
}

function ReadableState(options, stream, isDuplex) {
  if (typeof isDuplex !== 'boolean') {
    const Duplex = require('internal/streams/duplex');
    isDuplex = stream instanceof Duplex;
  }

  this.objectMode = Boolean(options?.objectMode);
  if (isDuplex) {
    this.objectMode = this.objectMode || Boolean(options?.readableObjectMode);
  }

  this.highWaterMark = options
    ? getHighWaterMark(this, options, 'readableHighWaterMark', isDuplex)
    : getHighWaterMark(this, {}, 'readableHighWaterMark', isDuplex);

  this.buffer = new BufferList();
  this.length = 0;
  this.pipes = [];
  this.flowing = null;
  this.ended = false;
  this.endEmitted = false;
  this.reading = false;
  this.constructed = true;
  this.sync = true;
  this.needReadable = false;
  this.emittedReadable = false;
  this.readableListening = false;
  this.resumeScheduled = false;
  this[kPaused] = null;
  this.emitClose = !options || options.emitClose !== false;
  this.autoDestroy = !options || options.autoDestroy !== false;
  this.destroyed = false;
  this.errored = null;
  this.closed = false;
  this.closeEmitted = false;
  this.defaultEncoding = options?.defaultEncoding || 'utf8';
  this.awaitDrainWriters = null;
  this.multiAwaitDrain = false;
  this.readingMore = false;
  this.dataEmitted = false;
  this.decoder = null;
  this.encoding = null;
  this.errorEmitted = false;
  this.readable = true;

  if (options?.encoding) {
    this.decoder = new StringDecoder(options.encoding);
    this.encoding = this.decoder.encoding;
  }
}

function Readable(options) {
  if (!(this instanceof Readable)) {
    return new Readable(options);
  }

  const Duplex = require('internal/streams/duplex');
  const isDuplex = this instanceof Duplex;

  this._readableState = new ReadableState(options, this, isDuplex);

  if (options) {
    if (typeof options.read === 'function') {
      this._read = options.read;
    }
    if (typeof options.destroy === 'function') {
      this._destroy = options.destroy;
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
    if (this._readableState.needReadable) {
      maybeReadMore(this, this._readableState);
    }
  });
}

ObjectSetPrototypeOf(Readable.prototype, Stream.prototype);
ObjectSetPrototypeOf(Readable, Stream);

Readable.ReadableState = ReadableState;

Readable.prototype.destroy = destroyImpl.destroy;
Readable.prototype._undestroy = destroyImpl.undestroy;
Readable.prototype._destroy = function (err, cb) {
  cb(err);
};

Readable.prototype[EventEmitter.captureRejectionSymbol] = function (err) {
  this.destroy(err);
};

Readable.prototype.push = function (chunk, encoding) {
  return readableAddChunkPushMode(this, chunk, encoding, false);
};

Readable.prototype.unshift = function (chunk, encoding) {
  return readableAddChunkPushMode(this, chunk, encoding, true);
};

function readableAddChunkPushMode(stream, chunk, encoding, addToFront) {
  const state = stream._readableState;
  if (state.objectMode) {
    return readableAddChunkObjectMode(stream, state, chunk, addToFront);
  }
  return readableAddChunkByteMode(stream, state, chunk, encoding, addToFront);
}

function readableAddChunkByteMode(stream, state, chunk, encoding, addToFront) {
  if (chunk === null) {
    state.reading = false;
    onEofChunk(stream, state, addToFront);
    return false;
  }

  let er;
  if (typeof chunk === 'string') {
    encoding = encoding || state.defaultEncoding;
    if (state.encoding !== encoding) {
      if (addToFront && state.encoding) {
        chunk = Buffer.from(chunk, encoding).toString(state.encoding);
      } else {
        chunk = Buffer.from(chunk, encoding);
        encoding = '';
      }
    }
  } else if (Buffer.isBuffer(chunk)) {
    encoding = '';
  } else if (ArrayBufferIsView(chunk)) {
    chunk = Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
    encoding = '';
  } else {
    er = new codes.ERR_INVALID_ARG_TYPE(
      'chunk',
      ['string', 'Buffer', 'TypedArray', 'DataView'],
      chunk
    );
  }

  if (er) {
    destroyImpl.errorOrDestroy(stream, er);
    return false;
  }

  if (chunk.length > 0) {
    return addChunk(stream, state, chunk, addToFront);
  }

  if (!addToFront) {
    state.reading = false;
    maybeReadMore(stream, state);
  }

  return !state.ended && state.length < state.highWaterMark;
}

function readableAddChunkObjectMode(stream, state, chunk, addToFront) {
  if (chunk === null) {
    state.reading = false;
    onEofChunk(stream, state, addToFront);
    return false;
  }
  return addChunk(stream, state, chunk, addToFront);
}

function addChunk(stream, state, chunk, addToFront) {
  if (state.ended) {
    if (addToFront) {
      if (state.endEmitted) {
        destroyImpl.errorOrDestroy(
          stream,
          new codes.ERR_STREAM_UNSHIFT_AFTER_END_EVENT()
        );
      } else if (state.destroyed || state.errored) {
        return false;
      } else {
        doPush(stream, state, chunk, true);
      }
    } else {
      destroyImpl.errorOrDestroy(stream, new codes.ERR_STREAM_PUSH_AFTER_EOF());
    }
    return false;
  }

  if (state.destroyed || state.errored) {
    return false;
  }

  return doPush(stream, state, chunk, addToFront);
}

function doPush(stream, state, chunk, addToFront) {
  if (!addToFront) {
    state.reading = false;
  }
  if (state.decoder && !addToFront) {
    chunk = state.decoder.write(chunk);
    if (chunk.length === 0) {
      maybeReadMore(stream, state);
      return !state.ended && state.length < state.highWaterMark;
    }
  }

  if (
    !addToFront &&
    state.flowing &&
    state.length === 0 &&
    !state.sync &&
    stream.listenerCount('data') > 0
  ) {
    if (state.multiAwaitDrain) {
      state.awaitDrainWriters.clear();
    } else {
      state.awaitDrainWriters = null;
    }
    state.dataEmitted = true;
    stream.emit('data', chunk);
  } else {
    if (addToFront) {
      state.buffer.unshift(chunk);
    } else {
      state.buffer.push(chunk);
    }

    state.length += state.objectMode ? 1 : chunk.length;

    if (state.needReadable) {
      emitReadable(stream);
    }
  }

  maybeReadMore(stream, state);

  return !state.ended && state.length < state.highWaterMark;
}

Readable.prototype.isPaused = function () {
  const state = this._readableState;
  return state[kPaused] === true || state.flowing === false;
};

Readable.prototype.setEncoding = function (enc) {
  const decoder = new StringDecoder(enc);
  const state = this._readableState;
  state.decoder = decoder;
  state.encoding = decoder.encoding;

  const buffer = state.buffer;
  const content = buffer.toArray();
  buffer.clear();
  state.length = 0;
  for (let i = 0; i < content.length; i++) {
    const str = decoder.write(content[i]);
    if (str.length > 0) {
      buffer.push(str);
      state.length += str.length;
    }
  }
  return this;
};

function roundUpToNextPowerOf2(n) {
  if (n >= MAX_HWM) return MAX_HWM;
  n--;
  for (let p = 1; p < 32; p <<= 1) n |= n >> p;
  return n + 1;
}

function howMuchToRead(n, state) {
  if (n <= 0 || (state.length === 0 && state.ended)) return 0;
  if (state.objectMode) return 1;
  if (NumberIsNaN(n)) {
    if ((state.flowing || !state.decoder) && state.length) {
      return state.buffer.first().length;
    }
    return state.length;
  }
  if (n <= state.length) return n;
  return state.ended ? state.length : 0;
}

Readable.prototype.read = function (n) {
  const state = this._readableState;
  state.destroyed = state.destroyed; // keep property access predictable
  if (state.errored) {
    return null;
  }

  const nOrig = n;
  if (n !== undefined) {
    n = NumberParseInt(n, 10);
  } else {
    n = NaN;
  }
  const nParsed = n;

  if (n > state.highWaterMark) {
    state.highWaterMark = roundUpToNextPowerOf2(n);
  }

  if (n !== 0) {
    state.emittedReadable = false;
  }

  if (
    n === 0 &&
    state.needReadable &&
    ((state.highWaterMark !== 0
      ? state.length >= state.highWaterMark
      : state.length > 0) ||
      state.ended)
  ) {
    if (state.length === 0 && state.ended) {
      endReadable(this);
    } else {
      emitReadable(this);
    }
    return null;
  }

  n = howMuchToRead(n, state);

  if (n === 0 && state.ended) {
    if (state.length === 0) {
      endReadable(this);
    }
    return null;
  }

  let doRead = state.needReadable;
  if (state.length === 0 || state.length - n < state.highWaterMark) {
    doRead = true;
  }

  if (
    state.ended ||
    state.reading ||
    state.destroyed ||
    state.errored ||
    !state.constructed
  ) {
    doRead = false;
  } else if (doRead) {
    state.reading = true;
    state.sync = true;
    if (state.length === 0) {
      state.needReadable = true;
    }
    try {
      this._read(state.highWaterMark);
    } catch (err) {
      destroyImpl.errorOrDestroy(this, err);
    }
    state.sync = false;
    if (!state.reading) {
      n = howMuchToRead(nParsed, state);
    }
  }

  let ret;
  if (n > 0) {
    ret = fromList(n, state);
  } else {
    ret = null;
  }

  if (ret === null) {
    state.needReadable = state.length <= state.highWaterMark;
    n = 0;
  } else {
    state.length -= n;
    if (state.multiAwaitDrain) {
      state.awaitDrainWriters.clear();
    } else {
      state.awaitDrainWriters = null;
    }
  }

  if (state.length === 0) {
    if (!state.ended) {
      state.needReadable = true;
    }
    if (nOrig !== n && state.ended) {
      endReadable(this);
    }
  }

  if (ret !== null && !state.errorEmitted && !state.closeEmitted) {
    state.dataEmitted = true;
    this.emit('data', ret);
  }

  return ret;
};

function onEofChunk(stream, state, addToFront) {
  if (addToFront) return;
  if (state.ended) return;
  if (state.decoder) {
    const chunk = state.decoder.end();
    if (chunk && chunk.length) {
      state.buffer.push(chunk);
      state.length += state.objectMode ? 1 : chunk.length;
    }
  }
  state.ended = true;

  if (state.sync) {
    emitReadable(stream);
  } else {
    state.needReadable = false;
    state.emittedReadable = true;
    emitReadable_(stream);
  }
}

function emitReadable(stream) {
  const state = stream._readableState;
  state.needReadable = false;
  if (!state.emittedReadable) {
    state.emittedReadable = true;
    nextTick(emitReadable_, stream);
  }
}

function emitReadable_(stream) {
  const state = stream._readableState;
  if (!state.destroyed && !state.errored && (state.length || state.ended)) {
    stream.emit('readable');
    state.emittedReadable = false;
  }
  state.needReadable =
    !state.flowing && !state.ended && state.length <= state.highWaterMark;
  flow(stream);
}

function maybeReadMore(stream, state) {
  if (!state.readingMore && state.constructed) {
    state.readingMore = true;
    nextTick(maybeReadMore_, stream, state);
  }
}

function maybeReadMore_(stream, state) {
  while (
    !state.reading &&
    !state.ended &&
    !state.destroyed &&
    !state.errored &&
    (state.length < state.highWaterMark ||
      (state.flowing && state.length === 0))
  ) {
    const len = state.length;
    stream.read(0);
    if (len === state.length) {
      break;
    }
  }
  state.readingMore = false;
}

Readable.prototype._read = function () {
  destroyImpl.errorOrDestroy(
    this,
    new codes.ERR_METHOD_NOT_IMPLEMENTED('_read()')
  );
};

Readable.prototype.pipe = function (dest, pipeOpts) {
  const src = this;
  const state = this._readableState;

  if (state.pipes.length === 1) {
    if (!state.multiAwaitDrain) {
      state.multiAwaitDrain = true;
      state.awaitDrainWriters = new Set(
        state.awaitDrainWriters ? [state.awaitDrainWriters] : []
      );
    }
  }

  state.pipes.push(dest);

  const doEnd =
    (!pipeOpts || pipeOpts.end !== false) &&
    dest !== require('process').stdout &&
    dest !== require('process').stderr;

  const endFn = doEnd ? onend : unpipe;

  if (state.endEmitted) {
    nextTick(endFn);
  } else {
    src.once('end', endFn);
  }

  dest.on('unpipe', onunpipe);
  function onunpipe(readable, unpipeInfo) {
    if (readable === src) {
      if (unpipeInfo && unpipeInfo.hasUnpiped === false) {
        unpipeInfo.hasUnpiped = true;
        cleanup();
      }
    }
  }

  function onend() {
    dest.end();
  }

  let ondrain;
  let cleanedUp = false;
  function cleanup() {
    dest.removeListener('close', onclose);
    dest.removeListener('finish', onfinish);
    if (ondrain) {
      dest.removeListener('drain', ondrain);
    }
    dest.removeListener('error', onerror);
    dest.removeListener('unpipe', onunpipe);
    src.removeListener('end', onend);
    src.removeListener('end', unpipe);
    src.removeListener('data', ondata);

    cleanedUp = true;

    if (
      ondrain &&
      state.awaitDrainWriters &&
      (!dest._writableState || dest._writableState.needDrain)
    ) {
      ondrain();
    }
  }

  function onerror(er) {
    unpipe();
    dest.removeListener('error', onerror);
    if (EventEmitter.listenerCount(dest, 'error') === 0) {
      dest.emit('error', er);
    }
  }

  prependListener(dest, 'error', onerror);

  function onclose() {
    dest.removeListener('finish', onfinish);
    unpipe();
  }
  dest.once('close', onclose);

  function onfinish() {
    dest.removeListener('close', onclose);
    unpipe();
  }
  dest.once('finish', onfinish);

  function unpipe() {
    src.unpipe(dest);
  }

  dest.emit('pipe', src);

  src.on('data', ondata);
  function ondata(chunk) {
    const ret = dest.write(chunk);
    if (ret === false) {
      pause();
    }
  }

  function pause() {
    if (!cleanedUp) {
      if (
        state.pipes.length === 1 &&
        state.pipes[0] === dest
      ) {
        state.awaitDrainWriters = dest;
        state.multiAwaitDrain = false;
      } else if (state.pipes.length > 1 && state.pipes.includes(dest)) {
        state.awaitDrainWriters.add(dest);
      }
      src.pause();
    }
    if (!ondrain) {
      ondrain = pipeOnDrain(src, dest);
      dest.on('drain', ondrain);
    }
  }

  if (!state.flowing) {
    src.resume();
  }

  return dest;
};

function pipeOnDrain(src, dest) {
  return function pipeOnDrainFunctionResult() {
    const state = src._readableState;
    if (state.awaitDrainWriters === dest) {
      state.awaitDrainWriters = null;
    } else if (state.multiAwaitDrain) {
      state.awaitDrainWriters.delete(dest);
    }
    if (
      (!state.awaitDrainWriters || state.awaitDrainWriters.size === 0) &&
      EventEmitter.listenerCount(src, 'data')
    ) {
      src.resume();
    }
  };
}

Readable.prototype.unpipe = function (dest) {
  const state = this._readableState;
  const unpipeInfo = { hasUnpiped: false };

  if (state.pipes.length === 0) {
    return this;
  }

  if (!dest) {
    const dests = state.pipes;
    state.pipes = [];
    this.pause();
    for (let i = 0; i < dests.length; i++) {
      dests[i].emit('unpipe', this, { hasUnpiped: false });
    }
    return this;
  }

  const index = state.pipes.indexOf(dest);
  if (index === -1) {
    return this;
  }

  state.pipes.splice(index, 1);
  if (state.pipes.length === 0) {
    this.pause();
  }

  dest.emit('unpipe', this, unpipeInfo);
  return this;
};

Readable.prototype.on = function (ev, fn) {
  const res = Stream.prototype.on.call(this, ev, fn);
  const state = this._readableState;

  if (ev === 'data') {
    state.readableListening = this.listenerCount('readable') > 0;
    if (state.flowing !== false) {
      this.resume();
    }
  } else if (ev === 'readable') {
    if (!state.endEmitted && !state.readableListening) {
      state.readableListening = state.needReadable = true;
      state.flowing = false;
      state.emittedReadable = false;
      if (state.length) {
        emitReadable(this);
      } else if (!state.reading) {
        nextTick(nReadingNextTick, this);
      }
    }
  }

  return res;
};
Readable.prototype.addListener = Readable.prototype.on;

Readable.prototype.removeListener = function (ev, fn) {
  const res = Stream.prototype.removeListener.call(this, ev, fn);
  if (ev === 'readable') {
    nextTick(updateReadableListening, this);
  }
  return res;
};
Readable.prototype.off = Readable.prototype.removeListener;

Readable.prototype.removeAllListeners = function (ev) {
  const res = Stream.prototype.removeAllListeners.apply(this, arguments);
  if (ev === 'readable' || ev === undefined) {
    nextTick(updateReadableListening, this);
  }
  return res;
};

function updateReadableListening(self) {
  const state = self._readableState;
  state.readableListening = self.listenerCount('readable') > 0;
  if (state.resumeScheduled && state[kPaused] === false) {
    state.flowing = true;
  } else if (self.listenerCount('data') > 0) {
    self.resume();
  } else if (!state.readableListening) {
    state.flowing = null;
  }
}

function nReadingNextTick(self) {
  self.read(0);
}

Readable.prototype.resume = function () {
  const state = this._readableState;
  if (!state.flowing) {
    state.flowing = !state.readableListening;
    resume(this, state);
  }
  state[kPaused] = false;
  return this;
};

function resume(stream, state) {
  if (!state.resumeScheduled) {
    state.resumeScheduled = true;
    nextTick(resume_, stream, state);
  }
}

function resume_(stream, state) {
  if (!state.constructed) {
    state.needReadable = true;
    state.resumeScheduled = false;
    return;
  }
  if (!state.reading) {
    stream.read(0);
  }
  state.resumeScheduled = false;
  stream.emit('resume');
  flow(stream);
  if (state.flowing && !state.reading) {
    stream.read(0);
  }
}

Readable.prototype.pause = function () {
  if (this._readableState.destroyed) return this;
  if (this._readableState.flowing !== false) {
    this._readableState.flowing = false;
    this.emit('pause');
  }
  this._readableState[kPaused] = true;
  return this;
};

function flow(stream) {
  const state = stream._readableState;
  if (state.flowing && state.length > 0) {
    flowSync(stream, state);
  }
  while (state.flowing && stream.read() !== null) {
    // Draining buffered chunks via 'data' events.
  }
}

function flowSync(stream, state) {
  while (state.flowing && state.length > 0) {
    const n = state.objectMode ? 1 : state.buffer.first().length;
    const chunk = fromList(n, state);
    state.length -= n;
    if (state.multiAwaitDrain) {
      state.awaitDrainWriters.clear();
    } else {
      state.awaitDrainWriters = null;
    }

    if (state.length === 0 && state.ended) {
      endReadable(stream);
    }

    if (
      !state.ended &&
      !state.reading &&
      !state.destroyed &&
      !state.errored &&
      state.constructed &&
      state.length < state.highWaterMark
    ) {
      state.reading = true;
      state.sync = true;
      if (state.length === 0) {
        state.needReadable = true;
      }
      try {
        stream._read(state.highWaterMark);
      } catch (err) {
        destroyImpl.errorOrDestroy(stream, err);
      }
      state.sync = false;
    }

    if (!state.errorEmitted && !state.closeEmitted) {
      state.dataEmitted = true;
      stream.emit('data', chunk);
    }
  }
}

Readable.prototype.wrap = function (stream) {
  const state = this._readableState;
  let paused = false;

  stream.on('end', () => {
    if (state.decoder) {
      const chunk = state.decoder.end();
      if (chunk && chunk.length) this.push(chunk);
    }
    this.push(null);
  });

  stream.on('data', (chunk) => {
    if (state.decoder) chunk = state.decoder.write(chunk);
    if (state.objectMode && (chunk === null || chunk === undefined)) return;
    if (!state.objectMode && (!chunk || !chunk.length)) return;
    const ret = this.push(chunk);
    if (!ret) {
      paused = true;
      stream.pause();
    }
  });

  for (const i in stream) {
    if (this[i] === undefined && typeof stream[i] === 'function') {
      this[i] = function methodWrap(method) {
        return function methodWrapReturnFunction() {
          return stream[method].apply(stream, arguments);
        };
      }(i);
    }
  }

  for (const n of ['error', 'close', 'destroy', 'pause', 'resume']) {
    stream.on(n, this.emit.bind(this, n));
  }

  this._read = () => {
    if (paused) {
      paused = false;
      stream.resume();
    }
  };

  return this;
};

Readable.prototype.iterator = function (options) {
  if (options !== undefined) {
    if (options === null || typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
  }
  return createAsyncIterator(this, options);
};

async function* createAsyncIterator(stream, options) {
  let callback = nop;

  function next(resolve) {
    if (this === stream) {
      callback();
      callback = nop;
    } else {
      callback = resolve;
    }
  }

  stream.on('readable', next);

  let error;
  let ended = false;
  let cleanup = nop;

  function onEnd() {
    ended = true;
    callback();
    callback = nop;
  }

  function onError(err) {
    error = err;
    ended = true;
    callback();
    callback = nop;
  }

  function onClose() {
    ended = true;
    callback();
    callback = nop;
  }

  stream.on('end', onEnd);
  stream.on('error', onError);
  stream.on('close', onClose);

  const destroyOnReturn = !options || options.destroyOnReturn !== false;

  let finished = false;
  try {
    while (true) {
      const chunk = stream.destroyed ? null : stream.read();
      if (chunk !== null) {
        yield chunk;
        continue;
      }
      if (error) {
        throw error;
      }
      if (ended || stream.destroyed) {
        break;
      }
      await new Promise(next);
    }
    finished = true;
  } finally {
    stream.removeListener('readable', next);
    stream.removeListener('end', onEnd);
    stream.removeListener('error', onError);
    stream.removeListener('close', onClose);
    cleanup();
    if (!finished && destroyOnReturn && !stream.destroyed) {
      stream.destroy();
    }
  }
}

Readable.prototype[SymbolAsyncIterator] = function () {
  return this.iterator();
};

// Stream iteration helpers.
Readable.prototype.map = function (fn, options) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  const self = this;
  return from(Readable, (async function* () {
    for await (const chunk of self) {
      yield await fn(chunk, { signal: options?.signal });
    }
  })());
};

Readable.prototype.filter = function (fn, options) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  const self = this;
  return from(Readable, (async function* () {
    for await (const chunk of self) {
      if (await fn(chunk, { signal: options?.signal })) {
        yield chunk;
      }
    }
  })());
};

Readable.prototype.forEach = async function (fn, options) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  for await (const chunk of this) {
    await fn(chunk, { signal: options?.signal });
  }
};

Readable.prototype.toArray = async function () {
  const result = [];
  for await (const chunk of this) {
    result.push(chunk);
  }
  return result;
};

Readable.prototype.take = function (limit) {
  if (typeof limit !== 'number' || NumberIsNaN(limit) || limit < 0) {
    throw new codes.ERR_INVALID_ARG_VALUE('limit', limit);
  }
  const n = MathFloor(limit);
  const self = this;
  return from(Readable, (async function* () {
    if (n === 0) return;
    let count = 0;
    for await (const chunk of self) {
      yield chunk;
      if (++count >= n) break;
    }
  })());
};

Readable.prototype.drop = function (limit) {
  if (typeof limit !== 'number' || NumberIsNaN(limit) || limit < 0) {
    throw new codes.ERR_INVALID_ARG_VALUE('limit', limit);
  }
  const n = MathFloor(limit);
  const self = this;
  return from(Readable, (async function* () {
    let count = 0;
    for await (const chunk of self) {
      if (count < n) {
        count++;
        continue;
      }
      yield chunk;
    }
  })());
};

Readable.prototype.reduce = async function (fn, initialValue) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  let hasAcc = arguments.length >= 2;
  let acc = initialValue;
  for await (const chunk of this) {
    if (!hasAcc) {
      acc = chunk;
      hasAcc = true;
    } else {
      acc = await fn(acc, chunk);
    }
  }
  if (!hasAcc) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'reduce',
      'Reduce of empty stream with no initial value'
    );
  }
  return acc;
};

ObjectDefineProperties(Readable.prototype, {
  readable: {
    configurable: true,
    get() {
      const r = this._readableState;
      return (
        r !== undefined &&
        r.readable !== false &&
        !r.destroyed &&
        !r.errorEmitted &&
        !r.endEmitted
      );
    },
    set(val) {
      if (this._readableState) {
        this._readableState.readable = Boolean(val);
      }
    },
  },
  readableDidRead: {
    configurable: true,
    get() {
      return Boolean(this._readableState?.dataEmitted);
    },
  },
  readableAborted: {
    configurable: true,
    get() {
      const r = this._readableState;
      return Boolean(r && r.destroyed && !r.endEmitted);
    },
  },
  readableHighWaterMark: {
    configurable: true,
    get() {
      return this._readableState?.highWaterMark;
    },
  },
  readableBuffer: {
    configurable: true,
    get() {
      return this._readableState?.buffer.toArray();
    },
  },
  readableFlowing: {
    configurable: true,
    get() {
      return this._readableState?.flowing;
    },
  },
  readableLength: {
    configurable: true,
    get() {
      return this._readableState?.length;
    },
  },
  readableObjectMode: {
    configurable: true,
    get() {
      return Boolean(this._readableState?.objectMode);
    },
  },
  readableEncoding: {
    configurable: true,
    get() {
      return this._readableState ? this._readableState.encoding : null;
    },
  },
  errored: {
    configurable: true,
    get() {
      return this._readableState ? this._readableState.errored : null;
    },
  },
  closed: {
    configurable: true,
    get() {
      return Boolean(this._readableState?.closed);
    },
  },
  destroyed: {
    configurable: true,
    get() {
      if (this._readableState === undefined) return false;
      return this._readableState.destroyed;
    },
    set(value) {
      if (!this._readableState) return;
      this._readableState.destroyed = value;
    },
  },
  readableEnded: {
    configurable: true,
    get() {
      return Boolean(this._readableState?.endEmitted);
    },
  },
});

function fromList(n, state) {
  if (state.length === 0) return null;

  let ret;
  if (state.objectMode) {
    ret = state.buffer.shift();
  } else if (!n || n >= state.length) {
    if (state.decoder) {
      ret = state.buffer.join('');
    } else if (state.buffer.length === 1) {
      ret = state.buffer.first();
    } else {
      ret = state.buffer.concat(state.length);
    }
    state.buffer.clear();
  } else {
    ret = state.buffer.consume(n, Boolean(state.decoder));
  }

  return ret;
}

function endReadable(stream) {
  const state = stream._readableState;
  if (!state.endEmitted) {
    state.ended = true;
    nextTick(endReadableNT, state, stream);
  }
}

function endReadableNT(state, stream) {
  if (!state.errored && !state.closeEmitted && !state.endEmitted && state.length === 0) {
    state.endEmitted = true;
    stream.readable = false;
    stream.emit('end');
    if (state.autoDestroy) {
      const wState = stream._writableState;
      if (!wState || (wState.autoDestroy && wState.finished)) {
        stream.destroy();
      }
    }
  }
}

Readable.prototype.compose = function (stream, options) {
  const compose = require('internal/streams/compose');
  return compose(this, stream);
};

Readable._fromList = fromList;
Readable.from = function (iterable, opts) {
  return from(Readable, iterable, opts);
};

// js-node-webstreams.
// The bridges to Web Streams, which are loaded when one is first called.
Readable.fromWeb = function (readableStream, options) {
  return require('internal/webstreams/adapters').fromReadableStream(readableStream, options);
};
Readable.toWeb = function (streamReadable, options) {
  return require('internal/webstreams/adapters').toReadableStream(streamReadable, options);
};

module.exports = Readable;
